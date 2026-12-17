"""Редактор сторінок вікі ППОС ОНЕУ (з 03.12.2026) — працює всередині wiki-sync, сайт лишається статичним.

Хто редагує: власники динамічного права SPILKA «Редагування сторінок вікі» (wiki.edit; за замовчуванням — голова КМК,
право можна передати чи надати іншій особі — corp/rights.py у SPILKA) і Голова. Логін — їхній e-mail, пароль задає
Голова в SPILKA («Налаштування ППОС → Права → Паролі редакторів вікі»), бот Strike надсилає його отримувачу.
Перевірка входу й права — у SPILKA (канал link v1: оп «wiki_login», «wiki_can_edit»); пароль у вікі не зберігається.

nginx (сайт вікі) пропускає до редактора лише /edit/api/ (POST/PUT). Маршрути:
    GET  /edit/api/ping            чи працює редактор (кнопка «✎ Редагувати» з'являється лише тоді)
    POST /edit/api/login           {email, password} → сеанс (cookie HttpOnly, SameSite=Strict, 12 год)
    POST /edit/api/logout
    GET  /edit/api/me
    GET  /edit/api/note?id=<назва>  текст нотатки (без властивостей) і її геш
    PUT  /edit/api/note            {id, body, sha} → запис у сховище, копія попередньої версії, перезбирання вікі

Захист: службовий заголовок X-PPOS-Edit на кожному POST/PUT (запити з інших сайтів його не надішлють), обмеження
спроб входу, перевірка права в SPILKA перед кожним записом, блоки %% ppos:… %% (живі дані) не змінюються,
властивості нотатки (frontmatter) — теж; попередня версія — у vault/.ppos/history/, журнал — vault/.ppos/edits.log.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("wiki-editor")

BLOCK_RE = re.compile(r"%% ppos:([\w-]+)((?:\s+[\w-]+=\"[^\"]*\")*)\s*%%\n(.*?)%% /ppos:\1 %%", re.S)
SKIP_DIRS = {"Шаблони", "Архів редакцій"}
SESSION_S = 12 * 3600
MAX_BODY = 400_000
LOGIN_TRIES, LOGIN_WINDOW = 5, 15 * 60
CAN_EDIT_TTL = 60


class EditError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def split_frontmatter(text: str) -> tuple[str, str]:
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end >= 0:
            return text[: end + 5], text[end + 5:]
    return "", text


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Editor:
    def __init__(self, vault: Path, keys: Path, spilka: Callable[[dict], dict], rebuild: Callable[[], None]):
        self.vault, self.keys, self.spilka, self.rebuild = vault, keys, spilka, rebuild
        self._fails: dict[str, list[float]] = {}
        self._can: dict[str, tuple[float, bool]] = {}
        self._lock = threading.Lock()
        self._build_lock = threading.Lock()
        self._build_pending = False

    # ------------------------------------------------------------------ сеанси
    def _key(self) -> bytes:
        p = self.keys / "editor-session.key"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(secrets.token_bytes(32))
        return p.read_bytes()

    def issue(self, email: str, name: str) -> str:
        payload = base64.urlsafe_b64encode(json.dumps({"e": email, "n": name, "x": int(time.time()) + SESSION_S},
                                                      ensure_ascii=False).encode()).decode().rstrip("=")
        sig = hmac.new(self._key(), payload.encode(), hashlib.sha256).hexdigest()
        return f"{payload}.{sig}"

    def session(self, token: str | None) -> dict | None:
        if not token or "." not in token:
            return None
        payload, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, hmac.new(self._key(), payload.encode(), hashlib.sha256).hexdigest()):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except ValueError:
            return None
        return data if data.get("x", 0) > time.time() else None

    # ------------------------------------------------------------------ вхід і право
    def login(self, email: str, password: str, ip: str) -> dict:
        email = (email or "").strip().lower()
        now = time.time()
        with self._lock:
            for k in (email, ip):
                self._fails[k] = [t for t in self._fails.get(k, []) if now - t < LOGIN_WINDOW]
                if len(self._fails[k]) >= LOGIN_TRIES:
                    raise EditError(429, "Забагато спроб. Спробуйте за 15 хвилин.")
        try:
            res = self.spilka({"op": "wiki_login", "email": email, "password": password or ""})
        except Exception as e:  # noqa: BLE001
            log.warning("вхід редактора: SPILKA недоступний: %s", e)
            raise EditError(503, "Перевірка входу тимчасово недоступна (SPILKA). Спробуйте пізніше.")
        if not res.get("ok"):
            with self._lock:
                for k in (email, ip):
                    self._fails.setdefault(k, []).append(now)
            raise EditError(401, "Невірний логін або пароль, або у вас немає права редагувати вікі.")
        with self._lock:
            self._can[email] = (now, True)
        self.log("login", email)
        return {"email": email, "name": res.get("name") or email}

    def can_edit(self, email: str, fresh: bool = False) -> bool:
        now = time.time()
        with self._lock:
            hit = self._can.get(email)
        if hit and not fresh and now - hit[0] < CAN_EDIT_TTL:
            return hit[1]
        try:
            ok = bool(self.spilka({"op": "wiki_can_edit", "email": email}).get("ok"))
        except Exception as e:  # noqa: BLE001
            log.warning("перевірка права: SPILKA недоступний: %s", e)
            raise EditError(503, "Не вдалося перевірити право редагування (SPILKA недоступний). Зміни не збережено.")
        with self._lock:
            self._can[email] = (now, ok)
        return ok

    # ------------------------------------------------------------------ нотатки
    def notes(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        root = self.vault / "Вікі"
        for p in sorted(root.rglob("*.md")):
            if SKIP_DIRS & set(p.relative_to(root).parts[:-1]):
                continue
            out.setdefault(p.stem, p)
        return out

    def path_of(self, note_id: str) -> Path:
        p = self.notes().get((note_id or "").strip())
        if not p:
            raise EditError(404, "Сторінку не знайдено")
        return p

    def get(self, note_id: str) -> dict:
        p = self.path_of(note_id)
        text = p.read_text(encoding="utf-8")
        front, body = split_frontmatter(text)
        return {"id": p.stem, "path": str(p.relative_to(self.vault)), "body": body, "sha": sha(text),
                "blocks": [m.group(1) for m in BLOCK_RE.finditer(body)], "has_properties": bool(front)}

    def save(self, note_id: str, body: str, base_sha: str, who: dict) -> dict:
        if not isinstance(body, str) or len(body.encode("utf-8")) > MAX_BODY:
            raise EditError(400, "Текст сторінки завеликий")
        if not self.can_edit(who["e"], fresh=True):
            raise EditError(403, "У вас більше немає права редагувати вікі (його передано в SPILKA).")
        p = self.path_of(note_id)
        with self._lock:
            text = p.read_text(encoding="utf-8")
            if base_sha and base_sha != sha(text):
                raise EditError(409, "Сторінку щойно змінили (інший редактор або синхронізація). Оновіть і внесіть правки ще раз.")
            front, old_body = split_frontmatter(text)
            body = body.replace("\r\n", "\n")
            # живі блоки: мітки мають лишитися, вміст — з поточного файлу (його оновлює wiki-sync)
            current = {m.group(1): m.group(0) for m in BLOCK_RE.finditer(old_body)}
            found = {m.group(1) for m in BLOCK_RE.finditer(body)}
            missing = sorted(set(current) - found)
            if missing:
                raise EditError(400, "Не видаляйте службові блоки живих даних: " + ", ".join(f"%% ppos:{n} %%" for n in missing)
                                + ". Їхній вміст оновлюється автоматично.")
            body = BLOCK_RE.sub(lambda m: current.get(m.group(1), m.group(0)), body)
            if not body.endswith("\n"):
                body += "\n"
            new = front + body
            if new == text:
                return {"ok": True, "changed": False, "sha": sha(text)}
            hist = self.vault / ".ppos" / "history" / p.stem
            hist.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d_%H%M%S")
            (hist / f"{stamp}.md").write_text(text, encoding="utf-8")
            tmp = p.with_suffix(".md.tmp")
            tmp.write_text(new, encoding="utf-8")
            tmp.replace(p)
        self.log("save", who["e"], note=p.stem, history=f".ppos/history/{p.stem}/{stamp}.md")
        self.schedule_build()
        return {"ok": True, "changed": True, "sha": sha(new)}

    def log(self, action: str, email: str, **kw) -> None:
        line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action, "email": email, **kw},
                          ensure_ascii=False)
        f = self.vault / ".ppos" / "edits.log"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def schedule_build(self) -> None:
        """Перезбирання у фоні; кілька збережень поспіль — одне перезбирання."""
        with self._lock:
            if self._build_pending:
                return
            self._build_pending = True

        def run():
            time.sleep(2)
            with self._lock:
                self._build_pending = False
            with self._build_lock:
                try:
                    self.rebuild()
                except Exception as e:  # noqa: BLE001
                    log.exception("перезбирання після редагування: %s", e)
        threading.Thread(target=run, daemon=True).start()


# ------------------------------------------------------------------ HTTP
def make_handler(ed: Editor):
    class H(BaseHTTPRequestHandler):
        server_version = "PPOSwiki-editor"
        sys_version = ""

        def log_message(self, fmt, *args):  # noqa: N802
            log.info("%s %s", self.address_string(), fmt % args)

        def _ip(self) -> str:
            return (self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0]
                    or self.client_address[0]).strip()

        def _send(self, status: int, data: dict, cookie: str | None = None):
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if cookie is not None:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _cookie(self, token: str, max_age: int) -> str:
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto", "") == "https" else ""
            return f"ppos_edit={token}; Path=/edit/api/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}"

        def _sess(self) -> dict | None:
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "ppos_edit":
                    return ed.session(v)
            return None

        def _json(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY * 2:
                raise EditError(413, "Запит завеликий")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                raise EditError(400, "Некоректний запит")

        def _route(self, method: str):
            u = urlparse(self.path)
            path = u.path.rstrip("/")
            if method in ("POST", "PUT") and self.headers.get("X-PPOS-Edit") != "1":
                raise EditError(403, "Службовий заголовок відсутній")
            if method == "GET" and path == "/edit/api/ping":
                return self._send(200, {"ok": True})
            if method == "POST" and path == "/edit/api/login":
                q = self._json()
                who = ed.login(str(q.get("email") or ""), str(q.get("password") or ""), self._ip())
                return self._send(200, {"ok": True, **who}, self._cookie(ed.issue(who["email"], who["name"]), SESSION_S))
            if method == "POST" and path == "/edit/api/logout":
                return self._send(200, {"ok": True}, self._cookie("", 0))
            s = self._sess()
            if not s:
                raise EditError(401, "Увійдіть, щоб редагувати")
            if method == "GET" and path == "/edit/api/me":
                return self._send(200, {"email": s["e"], "name": s.get("n") or s["e"]})
            if method == "GET" and path == "/edit/api/note":
                if not ed.can_edit(s["e"]):
                    raise EditError(403, "У вас немає права редагувати вікі")
                return self._send(200, ed.get((parse_qs(u.query).get("id") or [""])[0]))
            if method == "PUT" and path == "/edit/api/note":
                q = self._json()
                return self._send(200, ed.save(str(q.get("id") or ""), q.get("body"), str(q.get("sha") or ""), s))
            raise EditError(404, "Не знайдено")

        def _handle(self, method: str):
            try:
                self._route(method)
            except EditError as e:
                self._send(e.status, {"detail": str(e)})
            except Exception as e:  # noqa: BLE001
                log.exception("редактор: %s", e)
                self._send(500, {"detail": "Внутрішня помилка редактора"})

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

        def do_PUT(self):  # noqa: N802
            self._handle("PUT")

    return H


def serve(ed: Editor, host: str = "0.0.0.0", port: int = 8091) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((host, port), make_handler(ed))
    threading.Thread(target=srv.serve_forever, daemon=True, name="wiki-editor").start()
    log.info("редактор вікі: http://%s:%s/edit/api/", host, port)
    return srv
