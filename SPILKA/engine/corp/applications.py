"""Заяви на вступ із profBOT: перевірка ШІ-агентом SPILKA → реєстрація → питання профкому в Strike → засідання
профкому або профбюро → рішення у «Відмітці про реєстрацію» заяви та в реєстрі членів.

1. profBOT надсилає підписані файли (канал link v1, op application_submit). Відповідь боту — одразу; перевірка йде
   у фоновому потоці (повтор — планувальник), бот дізнається результат через op application_status.
2. Перевірка (kep.inspect + цей модуль):
   * чи є в заяві кваліфікований електронний підпис у форматі **PAdES-B-LTA** (підпис усередині PDF з позначкою
     часу, даними для перевірки й архівною позначкою часу — для довготривалого зберігання) і чи підписано саме цей
     документ (геш ревізії PDF; збіг початку файлу з заявою, яку видав бот, див. record_issued). CAdES (.p7s),
     ASiC (.asice) і нижчі рівні PAdES не приймаються — бот пояснює, як підписати правильно;
   * чи власник сертифіката — та сама особа, що в реєстрі членів (ПІБ). Розбіжність (порядок слів, по батькові,
     одрук, латиниця) оцінює локальний ШІ (Ollama) — йому передаються лише два рядки з ПІБ;
   * строк дії сертифіката на момент підписання; чи це справді заява (текст PDF, якщо його можна прочитати).
   Не пройшла — статус needs_fix, бот пояснює заявнику, що виправити. Заяву без КЕП можна подати лише свідомо
   (allow_unsigned: оригінал із власноручним підписом — у профбюро) — профком бачить попередження.
3. Пройшла — документ SPILKA за бланком 33 (дані з реєстру), реєстрація в журналі заяв (№ N-З), підпис заявника
   (файл КЕП) прикріплено; PDF заяви з відміткою «зареєстровано …» і оригінал заявника йдуть у групу профкому
   в Strike. Профком у віджеті «Засідання» → «Питання до розгляду» включає питання до порядку денного (посилання
   app:<id> їде разом із питанням) або передає профбюро факультету — тоді питання й файли йдуть у групу профбюро.
4. Запис засідання → протокол (strike.meeting_protocol) зв'язує заяву з протоколом. Коли протокол підписано
   (signing._after_sign), рішення з пункту «Ухвалили» (прийняти / відмовити) вноситься у «Відмітку про реєстрацію»
   (дата й номер протоколу; для профбюро — «розглянуто профспілковим бюро …»), статус у реєстрі членів — «член»
   або «відхилено», заява й файли — в архів Paperless-ngx. Якщо рішення з тексту не зрозуміле — needs_decision,
   рішення вносить Голова в SPILKA («Реєстр членів» → «Заяви на вступ»).

Екстрений режим (перемикач Голови в SPILKA: «Реєстр членів» → «Заяви на вступ», review_mode): поки Strike не
впроваджено остаточно або він недоступний, зареєстрована заява не йде в Strike — profBOT забирає її (op
application_review_queue) і надсилає, як раніше, у Telegram-групу розгляду заяв (група профбюро факультету або
адмін-група) з кнопками «✅ Прийняти» / «❌ Повернути на доопрацювання». Рішення з групи (op
application_review_decide) проходить той самий шлях: прийнято — finalize (реєстр «член», відмітка, архів
Paperless-ngx); повернуто — заява needs_fix, документ анульовано, бот пояснює заявнику, що виправити. Перевірка
ШІ-агентом і реєстрація — ті самі, що й у звичайному режимі.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import shutil
import threading
from datetime import date, datetime, timezone
from pathlib import Path

from . import config, db, kep, members, org, words
from .blanks import names

log = logging.getLogger("corp.applications")
ACTOR = "ШІ-агент SPILKA"
BOT_ACTOR = "profBOT"

STATUSES = {
    "checking": "Перевіряється ШІ-агентом",
    "needs_fix": "Повернуто заявнику на доопрацювання",
    "registered": "На розгляді профспілкового комітету",
    "delegated": "На розгляді профбюро",
    "considered": "Розглянуто на засіданні — протокол на підписі",
    "needs_decision": "Потрібне рішення",
    "approved": "Прийнято до Профспілки",
    "rejected": "Відмовлено у прийнятті",
    "superseded": "Замінено новою заявою",
}
OPEN = ("registered", "delegated", "considered", "needs_decision")
ACTIVE = ("checking",) + OPEN
KINDS = {"zayava_vstup": "Заява на вступ", "zayava_stypendia": "Заява про відрахування внесків зі стипендії"}
MAIN = "zayava_vstup"
PROFKOM = "02"
MAX_FILES = 8
MAX_FILE = 19 * 1024 * 1024
MAX_TOTAL = 40 * 1024 * 1024
MAX_ATTEMPTS = 6
ISSUED_KEEP = 20

_lock = threading.Lock()


class AppError(ValueError):
    pass


# ------------------------------------------------------------------ допоміжне
def _dir(app_id: int) -> Path:
    d = config.settings.data_dir / "applications" / str(app_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(name: str) -> str:
    name = Path(name or "file").name
    return (re.sub(r"[^\w.\-() ]+", "_", name, flags=re.U).strip(" .") or "file")[:100]


def _row(app_id: int) -> dict:
    r = db.q1("SELECT * FROM applications WHERE id=?", int(app_id))
    if not r:
        raise AppError("Заяву не знайдено")
    return dict(r)


def _files(app_id: int) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM application_files WHERE app_id=? ORDER BY id", app_id)]


def _set(app_id: int, **kw) -> None:
    kw["updated_at"] = db.now_iso()
    cols = ", ".join(f"{k}=?" for k in kw)
    db.ex(f"UPDATE applications SET {cols} WHERE id=?", *kw.values(), app_id)


def _member(uid: str) -> dict:
    r = members._uid_row(uid)
    return {"id": r["id"], "uid": r["uid"], "name": members._dec(r, "name") or "", "faculty": r.get("faculty") or "",
            "group": r.get("grp") or "", "phone": members._dec(r, "phone") or "", "email": members._dec(r, "email") or "",
            "status": r.get("status") or ""}


def unit_name(code: str | None, case: str = "nom") -> str:
    u = org.units().get(code or "") or {}
    return u.get(case) or u.get("nom") or (code or "")


def bureau_for(faculty: str) -> str | None:
    code = members.FACULTIES.get((faculty or "").upper())
    return code if code and code in org.units() else None


def _instrumental(code: str) -> str:
    """«профспілковим комітетом» / «профспілковим бюро ФЕУП» — для «розглянуто …» у відмітці."""
    nom = unit_name(code)
    return re.sub(r"^профспілкове бюро", "профспілковим бюро", nom) if nom.startswith("профспілкове бюро") \
        else "профспілковим комітетом"


def _human_date(iso: str | None) -> str:
    return words.date_numeric(iso) if iso else ""


# ------------------------------------------------------------------ заяви, які видав бот (лише геші)
def record_issued(uid: str, kind: str, pdf: bytes) -> None:
    """Геш PDF заяви, який бот видав заявнику (botblanks.render_pdf): потрібен, коли заявник надсилає лише файл
    підпису (.p7s окремо від документа) — так видно, що підписано саме видану заяву."""
    if not uid or not pdf:
        return
    from .kupyna import kupyna256
    db.ex("INSERT INTO issued_blanks(member_uid,kind,sha256,kupyna,size,created_at) VALUES(?,?,?,?,?,?)", str(uid), kind,
          hashlib.sha256(pdf).hexdigest(), kupyna256(pdf).hex(), len(pdf), db.now_iso())
    db.ex("DELETE FROM issued_blanks WHERE member_uid=? AND id NOT IN (SELECT id FROM issued_blanks WHERE member_uid=? "
          "ORDER BY id DESC LIMIT ?)", str(uid), str(uid), ISSUED_KEEP)


def _issued(uid: str) -> list[dict]:
    return [{"sha256": r["sha256"], "kupyna256": r["kupyna"], "kind": r["kind"], "size": r["size"]}
            for r in db.q("SELECT sha256, kupyna, kind, size FROM issued_blanks WHERE member_uid=? ORDER BY id DESC", uid)]


def _issued_prefix(pdf: bytes | None, issued: list[dict]) -> bool:
    """Підписаний PDF починається саме з тієї заяви, яку видав бот (PAdES додає підпис новою ревізією)."""
    if not pdf:
        return False
    for it in issued:
        n = it.get("size") or 0
        if n and len(pdf) > n and hashlib.sha256(pdf[:n]).hexdigest() == it["sha256"]:
            return True
    return False


REQUIRED_LEVEL = "B-LTA"
HOWTO = "як підписати — кнопка «✍️ Як підписати КЕП» у боті"
DETACHED_EXT = (".p7s", ".p7m", ".sig", ".asice", ".asics", ".zip")


def archive_format(filename: str, content: bytes) -> dict:
    """Швидка перевірка формату підписаного файлу для бота (op kep_check): чи придатний для архіву (PAdES-B-LTA).
    Файл без електронного підпису (фото, скан) — unsigned: його приймають як копію з власноручним підписом."""
    detached = Path(filename or "").suffix.lower() in DETACHED_EXT
    try:
        r = kep.inspect(filename or "file", content)
    except Exception:  # noqa: BLE001 — пошкоджений чи незвичний файл
        r = {"signed": False, "format": "файл не розпізнано", "pades": None}
    level = (r.get("pades") or {}).get("level")
    signed = bool(r.get("signed"))
    ok = level == REQUIRED_LEVEL
    problem = ""
    if not ok and (signed or detached):
        fmt = kep.PADES_LABELS.get(level) if level else r.get("format")
        problem = (f"підпис у форматі «{fmt}», а для архіву потрібен підписаний PDF у форматі PAdES-B-LTA "
                   f"(формат PAdES, тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»); {HOWTO}")
    return {"ok": ok, "signed": signed, "unsigned": not signed and not detached, "level": level,
            "format": r.get("format"), "problem": problem}



# ------------------------------------------------------------------ подання з бота
def submit(q: dict, actor: str = BOT_ACTOR) -> dict:
    uid = str(q.get("member_id") or "")
    if not uid:
        raise AppError("Спершу збережіть дані в реєстрі (немає member_id)")
    m = members._uid_row(uid)
    if (m.get("status") or "") == "member":
        raise AppError("Ви вже є членом Профспілки")
    items = q.get("files") or []
    if not isinstance(items, list) or not items:
        raise AppError("Немає файлів заяви")
    if len(items) > MAX_FILES:
        raise AppError(f"Забагато файлів (до {MAX_FILES})")
    files, total = [], 0
    for it in items:
        kind = str(it.get("kind") or "")
        if kind not in KINDS:
            raise AppError("Невідомий вид документа")
        try:
            data = base64.b64decode(it.get("content_b64") or "", validate=True)
        except ValueError:
            raise AppError("Файл пошкоджено під час передачі")
        if not data or len(data) > MAX_FILE:
            raise AppError("Порожній або завеликий файл")
        if hashlib.sha256(data).hexdigest() != str(it.get("sha256") or ""):
            raise AppError("Файл пошкоджено під час передачі (sha256)")
        total += len(data)
        files.append((kind, _safe(str(it.get("filename") or "file")), str(it.get("mime") or ""), data))
    if total > MAX_TOTAL:
        raise AppError("Завеликий обсяг файлів")
    if not any(f[0] == MAIN for f in files):
        raise AppError("Немає заяви на вступ")
    current = db.q1(f"SELECT id, status FROM applications WHERE member_uid=? AND status IN ({','.join('?' * len(ACTIVE))}) "
                    "ORDER BY id DESC LIMIT 1", uid, *ACTIVE)
    if current:
        return {"application_id": current["id"], "status": current["status"], "duplicate": True}
    now = db.now_iso()
    for old in db.q("SELECT id FROM applications WHERE member_uid=? AND status='needs_fix'", uid):
        _set(old["id"], status="superseded")
    aid = db.ex("INSERT INTO applications(member_uid,kind,status,faculty,allow_unsigned,attempts,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)", uid, "join", "checking", m.get("faculty") or "", 1 if q.get("allow_unsigned") else 0,
                0, now, now)
    folder = _dir(aid)
    for n, (kind, name, mime, data) in enumerate(files, 1):
        p = folder / f"{n}_{name}"
        p.write_bytes(data)
        db.ex("INSERT INTO application_files(app_id,kind,filename,mime,sha256,path,created_at) VALUES(?,?,?,?,?,?,?)",
              aid, kind, name, mime, hashlib.sha256(data).hexdigest(), str(p), now)
    members.event(m["id"], actor, "application", {"application": aid, "files": len(files),
                                                  "unsigned": bool(q.get("allow_unsigned"))})
    db.audit(actor, "application_submit", f"application:{aid}", {"files": len(files)})
    if q.get("_sync"):
        process(aid)
    else:
        threading.Thread(target=process, args=(aid,), daemon=True).start()
    return {"application_id": aid, "status": _row(aid)["status"]}


# ------------------------------------------------------------------ перевірка
def _tokens(s: str) -> set[str]:
    s = names.normalize_apostrophe(s or "").lower().replace("ё", "е")
    s = re.sub(r"[^\w'ʼ’\- ]+", " ", s)
    return {t.replace("’", "ʼ").replace("'", "ʼ") for t in re.split(r"[\s\-]+", s) if len(t) > 1}


def name_match(registry_name: str, signer: dict) -> str:
    """exact — усі слова ПІБ із реєстру є в сертифікаті; partial — частина; mismatch — жодного спільного."""
    reg = _tokens(registry_name)
    sig = _tokens(signer.get("name") or "") | _tokens(signer.get("surname") or "") | _tokens(signer.get("given") or "")
    if not reg or not sig:
        return "mismatch"
    if reg <= sig:
        return "exact"
    return "partial" if reg & sig else "mismatch"


def ai_same_person(registry_name: str, signer_name: str) -> dict | None:
    """Локальний ШІ (Ollama): та сама особа? Передаються лише два рядки ПІБ. None — ШІ недоступний."""
    from . import ai
    if ai.provider() == "none":
        return None
    prompt = (
        "Порівняй два записи ПІБ і визнач, чи це та сама особа.\n"
        f"1) ПІБ у реєстрі членів Профспілки: «{registry_name[:120]}»\n"
        f"2) ПІБ власника кваліфікованого електронного підпису (із сертифіката): «{signer_name[:120]}»\n"
        "Та сама особа, якщо відрізняються лише порядок слів, регістр, апостроф, відсутнє по батькові, одна "
        "очевидна одруківка або транслітерація латиницею. Інше прізвище або інше ім'я — інша особа.\n"
        "Поверни лише JSON {\"same\": true або false, \"reason\": \"коротко українською\"}."
    )
    try:
        res = ai._json(ai.complete(prompt, max_tokens=200, temperature=0,
                                   system="Ти — ШІ-агент реєстру членів ППОС ОНЕУ. Відповідаєш лише JSON."))
    except Exception as e:  # noqa: BLE001
        log.warning("ШІ-перевірка ПІБ: %s", e)
        return None
    if not isinstance(res, dict) or "same" not in res:
        return None
    return {"same": bool(res.get("same")), "reason": " ".join(str(res.get("reason") or "").split())[:240]}


def _pdf_text(data: bytes | None) -> str:
    if not data or data[:4] != b"%PDF":
        return ""
    try:
        import io
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        return " ".join((p.extract_text() or "") for p in r.pages[:3])
    except Exception:  # noqa: BLE001
        return ""


def _stem(word: str) -> str:
    w = word.lower()
    return w[:max(4, len(w) - 2)] if len(w) > 4 else w


def _looks_like_application(text: str, registry_name: str) -> bool | None:
    """None — текст не прочитано; True/False — чи схоже на заяву саме цієї особи."""
    t = " ".join(text.lower().split())
    if len(t) < 40:
        return None
    if "заяв" not in t:
        return False
    toks = [x for x in _tokens(registry_name) if len(x) > 2]
    return any(_stem(x) in t.replace("’", "ʼ").replace("'", "ʼ") for x in toks) if toks else None


def _when(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _cert_problem(sg: dict) -> str | None:
    at = _when(sg.get("signing_time")) or datetime.now(timezone.utc)
    a, b = _when(sg.get("valid_from")), _when(sg.get("valid_to"))
    if b and at > b:
        return f"строк дії сертифіката підписувача минув {words.date_numeric(b.date().isoformat())}"
    if a and at < a:
        return "підпис зроблено раніше, ніж почав діяти сертифікат"
    return None


def check(app_id: int) -> dict:
    """Результат: {ok, problems[], warnings[], kinds{kind: {...}}, signer, name_check}."""
    a = _row(app_id)
    m = _member(a["member_uid"])
    issued = _issued(a["member_uid"])
    out: dict = {"ok": False, "problems": [], "warnings": [], "kinds": {}, "signer": None, "name_check": None,
                 "registry_name": m["name"], "checked_at": db.now_iso()}
    by_kind: dict[str, list[dict]] = {}
    for f in _files(app_id):
        by_kind.setdefault(f["kind"], []).append(f)
    for kind, fl in by_kind.items():
        label = KINDS.get(kind, kind)
        blobs = {f["filename"]: Path(f["path"]).read_bytes() for f in fl}
        results = []
        for f in fl:
            others = {n: b for n, b in blobs.items() if n != f["filename"]}
            res = kep.inspect(f["filename"], blobs[f["filename"]], others=others, issued=issued)
            if res.get("pades") and _issued_prefix(res.get("document"), issued):
                for s in res["signers"]:
                    if s.get("binding") == "ok":
                        s["binding"] = "issued"
            results.append(res)
        bound = [(r, s) for r in results for s in r["signers"] if s.get("binding") in ("ok", "issued")]
        good = [(r, s) for r, s in bound if (r.get("pades") or {}).get("level") == REQUIRED_LEVEL]
        info = {"files": [{"file": r["file"], "format": r["format"], "signed": r["signed"],
                           "signers": [{k: s.get(k) for k in ("name", "tax_id_tail", "issuer", "signing_time", "valid_to",
                                                               "algorithm", "binding")} for s in r["signers"]],
                           "problems": r["problems"], "notes": r["notes"],
                           "pades": {k: (r.get("pades") or {}).get(k) for k in ("level", "signature_ts", "archive_ts")}}
                          for r in results],
                "signed": bool(good)}
        out["kinds"][kind] = info
        if not good and bound:
            r0 = bound[0][0]
            lvl = (r0.get("pades") or {}).get("level")
            if lvl:
                out["problems"].append(f"{label}: підпис {kep.PADES_LABELS.get(lvl, lvl)}, а для архіву потрібен "
                                       f"PAdES-B-LTA — під час підписання оберіть формат PAdES і тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»; "
                                       f"{HOWTO}")
            else:
                out["problems"].append(f"{label}: підпис у форматі «{r0['format']}», а потрібен PAdES-B-LTA — "
                                       f"підпис усередині PDF, тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання»; {HOWTO}")
            continue
        if not good:
            bindings = {s.get("binding") for r in results for s in r["signers"]}
            if "mismatch" in bindings:
                msg = f"{label}: документ змінено після підписання — підпишіть заяву ще раз"
            elif "unknown" in bindings:
                msg = (f"{label}: надіслано лише файл підпису без самого документа — потрібен підписаний PDF "
                       f"у форматі PAdES-B-LTA; {HOWTO}")
            elif "unsupported" in bindings:
                msg = f"{label}: підпис знайдено, але алгоритм гешування не підтримується — {HOWTO}"
            else:
                msg = f"{label}: кваліфікованого електронного підпису (КЕП) не знайдено — потрібен PDF, підписаний у форматі PAdES-B-LTA"
            if a["allow_unsigned"] and kind == MAIN and "mismatch" not in bindings:
                out["warnings"].append(f"{label} без КЕП: заявник подає оригінал із власноручним підписом до профбюро")
            elif a["allow_unsigned"] and kind != MAIN and "mismatch" not in bindings:
                out["warnings"].append(f"{label} без КЕП (оригінал — у профбюро)")
            else:
                out["problems"].append(msg)
            continue
        res, sg = good[0]
        cp = _cert_problem(sg)
        if cp:
            out["problems"].append(f"{label}: {cp}")
        for r in results:
            out["warnings"].extend(f"{label}: {n}" for n in r["notes"])
        if kind == MAIN:
            out["signer"] = {k: sg.get(k) for k in ("name", "surname", "given", "tax_id_tail", "issuer", "signing_time",
                                                    "valid_from", "valid_to", "algorithm", "binding")}
            out["signer"]["file"] = res["file"]
            pv = res.get("pades") or {}
            out["signer"].update(format=res["format"], archive_ts=pv.get("archive_ts"),
                                 signature_ts=(pv.get("signature_ts") or [None])[0])
            looks = _looks_like_application(_pdf_text(res.get("document")), m["name"]) if sg["binding"] == "ok" else None
            if looks is False:
                out["problems"].append(f"{label}: підписано інший документ, а не заяву — підпишіть заяву, яку надіслав бот")
        nm = name_match(m["name"], sg)
        verdict = {"level": nm, "registry": m["name"], "signer": sg.get("name") or "", "ai": None}
        if nm != "exact":
            verdict["ai"] = ai_same_person(m["name"], sg.get("name") or "")
            if verdict["ai"] is None:
                if nm == "partial":
                    out["warnings"].append(f"{label}: ПІБ у підписі («{sg.get('name')}») збігається з реєстром "
                                           f"(«{m['name']}») лише частково — перевірте")
                else:
                    out["problems"].append(f"{label}: заяву підписано КЕП іншої особи («{sg.get('name')}»), а в "
                                           f"реєстрі — «{m['name']}»")
            elif verdict["ai"]["same"]:
                out["warnings"].append(f"{label}: ПІБ записано по-різному («{sg.get('name')}» / «{m['name']}»), "
                                       f"ШІ-агент: {verdict['ai']['reason'] or 'та сама особа'}")
            else:
                out["problems"].append(f"{label}: заяву підписано КЕП іншої особи («{sg.get('name')}», а в реєстрі — "
                                       f"«{m['name']}»)" + (f"; ШІ-агент: {verdict['ai']['reason']}" if verdict['ai']['reason'] else ""))
        if kind == MAIN:
            out["name_check"] = verdict
    if MAIN not in by_kind:
        out["problems"].append("Немає заяви на вступ")
    out["ok"] = not out["problems"]
    return out


def summary_lines(chk: dict) -> list[str]:
    """Короткий підсумок перевірки для групи Strike і SPILKA."""
    lines = []
    s = chk.get("signer")
    if s:
        when = _human_date((s.get("signing_time") or "")[:10])
        lines.append(f"✅ КЕП: {s.get('name')}" + (f" (РНОКПП …{s['tax_id_tail']})" if s.get("tax_id_tail") else "")
                     + (f", {s['issuer']}" if s.get("issuer") else "") + (f", підписано {when}" if when else "")
                     + f" — {kep.BINDING_LABELS.get(s.get('binding'), s.get('binding'))}")
        if s.get("format"):
            ats = _human_date((s.get("archive_ts") or "")[:10])
            lines.append(f"✅ Формат: {s['format']}" + (f", архівна позначка часу {ats}" if ats else ""))
    elif chk.get("kinds", {}).get(MAIN):
        lines.append("⚠️ Заява на вступ без КЕП — оригінал із власноручним підписом подається до профбюро")
    nc = chk.get("name_check")
    if nc:
        if nc["level"] == "exact":
            lines.append("✅ ПІБ підписувача збігається з реєстром членів")
        elif nc.get("ai") and nc["ai"]["same"]:
            lines.append("✅ ПІБ збігається (оцінка ШІ-агента)")
    for k, v in (chk.get("kinds") or {}).items():
        if k != MAIN and v.get("signed"):
            lines.append(f"✅ {KINDS.get(k, k)}: КЕП є")
    lines += [f"⚠️ {w}" for w in chk.get("warnings") or []]
    lines += [f"❌ {p}" for p in chk.get("problems") or []]
    return lines


# ------------------------------------------------------------------ обробка
def process(app_id: int) -> None:
    with _lock:
        try:
            a = _row(app_id)
        except AppError:
            return
        if a["status"] != "checking":
            if a["status"] in ("registered", "delegated") and not a.get("posted_at"):
                _post_safe(app_id)
            return
        try:
            chk = check(app_id)
            if not chk["ok"]:
                _set(app_id, status="needs_fix", check_json=json.dumps(chk, ensure_ascii=False), error=None)
                db.audit(ACTOR, "application_needs_fix", f"application:{app_id}", {"problems": chk["problems"]})
                return
            doc_id = _register(a, chk)
            _set(app_id, status="registered", unit=PROFKOM, doc_id=doc_id, check_json=json.dumps(chk, ensure_ascii=False),
                 error=None)
            db.audit(ACTOR, "application_registered", f"application:{app_id}", {"doc": doc_id})
        except Exception as e:  # noqa: BLE001
            log.exception("Заява %s: перевірка/реєстрація", app_id)
            n = (a.get("attempts") or 0) + 1
            _set(app_id, attempts=n, error=str(e)[:500],
                 **({"status": "needs_decision"} if n >= MAX_ATTEMPTS else {}))
            return
    _post_safe(app_id)


def _register(a: dict, chk: dict) -> int:
    from . import botblanks, docs, signing
    m = _member(a["member_uid"])
    signer = chk.get("signer") or {}
    sign_day = (signer.get("signing_time") or "")[:10]
    q = {"fio": m["name"], "group": m["group"], "faculty": m["faculty"], "phone": m["phone"], "email": m["email"]}
    vals = botblanks.values(MAIN, q)
    try:
        if sign_day and date.fromisoformat(sign_day) <= date.today():
            vals["doc_date"] = sign_day
    except ValueError:
        pass
    d = docs.create("33", BOT_ACTOR, {"email": "", "name": ""}, values=vals)
    did = d["id"]
    docs.register(did, BOT_ACTOR)
    now = db.now_iso()
    files = [f for f in _files(a["id"]) if f["kind"] == MAIN]
    sig_dir = signing._sig_dir(did)
    main_path = None
    for f in files:
        dst = sig_dir / f"applicant_{f['filename']}"
        shutil.copyfile(f["path"], dst)
        db.ex("INSERT INTO doc_files(doc_id,role,fmt,path,filename,sha256,created_at,created_by) VALUES(?,?,?,?,?,?,?,?)",
              did, "signature", (dst.suffix.lstrip(".") or "bin").lower(), str(dst), f"Заява заявника — {f['filename']}",
              f["sha256"], now, BOT_ACTOR)
        if signer.get("file") == f["filename"]:
            main_path = dst
    if signer:
        db.ex("INSERT INTO signatures(doc_id,ord,role,position,name,email,method,status,signature_path,signature_name,"
              "signed_at,comment,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", did, 1, "applicant", "Заявник",
              m["name"], m["email"], "email", "signed", str(main_path or ""), signer.get("name") or m["name"],
              signer.get("signing_time") or now, "КЕП перевірено ШІ-агентом SPILKA (структура й прив'язка до документа)",
              now, now)
    else:
        db.ex("INSERT INTO signatures(doc_id,ord,role,position,name,email,method,status,comment,created_at,updated_at) "
              "VALUES(?,?,?,?,?,?,?,?,?,?,?)", did, 1, "applicant", "Заявник", m["name"], m["email"], "paper", "pending",
              "оригінал із власноручним підписом подається до профбюро", now, now)
    try:
        docs.render_doc(did, BOT_ACTOR)
    except Exception as e:  # noqa: BLE001
        log.warning("Заява %s: файли документа %s не сформовано: %s", a["id"], did, e)
    db.ex("UPDATE docs SET status='review', updated_at=? WHERE id=?", db.now_iso(), did)
    return did


def _doc_file(doc_id: int) -> tuple[bytes, str, str] | None:
    from . import docs
    got = docs.signing_pdf(doc_id)
    if got:
        return got[0], got[1], "application/pdf"
    r = db.q1("SELECT path, filename FROM doc_files WHERE doc_id=? AND role='generated' AND fmt='docx' ORDER BY id DESC "
              "LIMIT 1", doc_id)
    if r and Path(r["path"]).exists():
        return Path(r["path"]).read_bytes(), r["filename"], \
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return None


def question_title(a: dict, m: dict | None = None, d: dict | None = None) -> str:
    from . import docs
    m = m or _member(a["member_uid"])
    d = d or (docs.get(a["doc_id"]) if a.get("doc_id") else {})
    who = names.format_name(m["name"]) if m["name"] else "заявник"
    bits = [who] + [x for x in (m["faculty"], f"гр. {m['group']}" if m["group"] else "") if x]
    reg = f"; № {d['reg_number']} від {_human_date(d.get('reg_date'))}" if d.get("reg_number") else ""
    return f"Про заяву про вступ до Профспілки ({', '.join(bits)}{reg})"


def _post(app_id: int, actor_name: str = "") -> dict:
    """Питання з файлами — у групу підрозділу в Strike (профком або профбюро)."""
    from . import docs, strike
    if telegram_mode():
        raise AppError("Увімкнено екстрений режим: заяви розглядає Telegram-група, у Strike не надсилаються")
    if not strike.configured():
        raise AppError("Strike не підключено")
    a = _row(app_id)
    d = docs.get(a["doc_id"])
    m = _member(a["member_uid"])
    unit = a.get("unit") or PROFKOM
    chk = json.loads(a.get("check_json") or "{}")
    files: dict = {}
    got = _doc_file(a["doc_id"])
    if got:
        files["file"] = (got[1], got[0], got[2])
    for n, f in enumerate(_files(app_id), 1):
        files[f"orig{n}"] = (f"{KINDS.get(f['kind'], f['kind'])} — {f['filename']}", Path(f["path"]).read_bytes(),
                             f["mime"] or "application/octet-stream")
    bureau = bureau_for(m["faculty"])
    howto = ("Що далі: віджет «Засідання» → «Питання до розгляду» → «До порядку денного»"
             + (f" або «Передати профбюро» ({unit_name(bureau)})" if unit == PROFKOM and bureau else "")
             + ". Рішення з протоколу SPILKA внесе у «Відмітку про реєстрацію» заяви й у реєстр членів.")
    note = "\n".join(
        ([f"Передано на розгляд профспілковим комітетом{(' (' + actor_name + ')') if actor_name else ''}."]
         if unit != PROFKOM else [])
        + ["Перевірка ШІ-агента SPILKA:"] + summary_lines(chk) + [howto,
           "Остаточна криптографічна перевірка підпису — czo.gov.ua/verify (файл заявника додано)."])
    meta = {"doc_id": a["doc_id"], "title": "Заява на вступ до Профспілки", "number": d.get("reg_number") or "",
            "doc_date": _human_date(d.get("reg_date")),
            "summary": ", ".join(x for x in (names.format_name(m["name"]), m["faculty"],
                                             f"гр. {m['group']}" if m["group"] else "") if x),
            "note": note, "units": [unit], "mention_all": False, "actor": {"email": "", "name": ""}}
    res = strike._http("POST", "/strike/api/broadcast", files=files, meta=meta, timeout=120)
    if not res.get("sent"):
        raise AppError("; ".join(r.get("error") or "" for r in res.get("results") or []) or "група підрозділу недоступна")
    _set(app_id, posted_unit=unit, posted_at=db.now_iso(), post_error=None)
    db.audit(ACTOR, "application_posted", f"application:{app_id}", {"unit": unit})
    return res


def _post_safe(app_id: int, actor_name: str = "") -> None:
    if telegram_mode():
        return                                   # екстрений режим: заяву забере profBOT для Telegram-групи
    try:
        _post(app_id, actor_name)
    except Exception as e:  # noqa: BLE001
        log.warning("Заява %s: у Strike не надіслано: %s", app_id, e)
        try:
            _set(app_id, post_error=str(e)[:300])
        except Exception:  # noqa: BLE001
            pass


def retry() -> dict:
    """Планувальник: зависла перевірка (потік обірвався) і питання, які не дійшли до Strike."""
    from . import strike
    n = {"checked": 0, "posted": 0}
    stale = db.now_iso()[:15]
    for r in db.q("SELECT id FROM applications WHERE status='checking' AND attempts<? AND updated_at<?", MAX_ATTEMPTS, stale):
        process(r["id"])
        n["checked"] += 1
    if strike.configured() and not telegram_mode():
        for r in db.q("SELECT id FROM applications WHERE status IN ('registered','delegated') AND posted_at IS NULL"):
            _post_safe(r["id"])
            n["posted"] += 1
    return n


# ------------------------------------------------------------------ екстрений режим: Telegram-група розгляду заяв
CHANNELS = {"strike": "Strike: профком і засідання (звичайний режим)",
            "telegram": "Telegram-група розгляду заяв (екстрений режим)"}
REVIEWABLE = ("registered", "delegated", "needs_decision")      # заяви, які можна вирішити в Telegram-групі
TG_LIMIT = 2                                                     # заяв за один запит бота (файли — у відповіді)


def review_mode() -> dict:
    v = db.kv_get("applications_review") or {}
    ch = v.get("channel") if v.get("channel") in CHANNELS else "strike"
    return {"channel": ch, "label": CHANNELS[ch], "changed_at": v.get("changed_at"), "changed_by": v.get("changed_by"),
            "reason": v.get("reason") or ""}


def telegram_mode() -> bool:
    return review_mode()["channel"] == "telegram"


def set_review_mode(channel: str, actor: str, reason: str = "") -> dict:
    """Перемикач Голови: звичайний режим (Strike) або екстрений (Telegram-група). Заяви, вже надіслані в один канал,
    але ще не вирішені, підхоплює інший: в екстреному режимі їх перешле бот, у звичайному — планувальник у Strike."""
    if channel not in CHANNELS:
        raise AppError("Режим розгляду: strike або telegram")
    reason = " ".join(str(reason or "").split())[:300]
    db.kv_set("applications_review", {"channel": channel, "changed_at": db.now_iso(), "changed_by": actor[:200],
                                      "reason": reason})
    db.audit(actor, "applications_review_mode", "applications", {"channel": channel, "reason": reason})
    if channel == "strike":
        threading.Thread(target=retry, daemon=True).start()
    return review_mode()


def _member_full(uid: str) -> dict:
    m = _member(uid)
    r = members._uid_row(uid)
    m["form"], m["study_type"] = r.get("funding") or "", r.get("study_form") or ""
    return m


def review_queue(limit: int = TG_LIMIT) -> dict:
    """Для profBOT: зареєстровані заяви, які ще не надіслано в Telegram-групу (лише в екстреному режимі)."""
    from . import docs
    mode = review_mode()
    if mode["channel"] != "telegram":
        return {"channel": mode["channel"], "items": []}
    items = []
    rows = db.q(f"SELECT * FROM applications WHERE status IN ({','.join('?' * len(REVIEWABLE))}) AND doc_id IS NOT NULL "
                "AND tg_posted_at IS NULL ORDER BY id LIMIT ?", *REVIEWABLE, max(1, min(int(limit or TG_LIMIT), 5)))
    for r in rows:
        a = dict(r)
        try:
            m = _member_full(a["member_uid"])
            d = docs.get(a["doc_id"])
        except Exception as e:  # noqa: BLE001
            log.warning("Заява %s: для Telegram-групи не підготовлено: %s", a["id"], e)
            continue
        chk = json.loads(a.get("check_json") or "{}")
        files = []
        got = _doc_file(a["doc_id"])
        if got:
            files.append({"name": f"Заява № {d.get('reg_number') or a['id']} (зареєстровано).pdf"
                          if got[2] == "application/pdf" else got[1], "mime": got[2], "data": got[0]})
        for f in _files(a["id"]):
            files.append({"name": f["filename"], "mime": f["mime"] or "application/octet-stream",
                          "data": Path(f["path"]).read_bytes()})
        items.append({"application_id": a["id"], "member_id": a["member_uid"], "fio": m["name"],
                      "name": names.format_name(m["name"]) if m["name"] else "", "faculty": m["faculty"],
                      "group": m["group"], "form": m["form"], "study_type": m["study_type"],
                      "status": a["status"], "reg_number": d.get("reg_number") or "", "reg_date": d.get("reg_date") or "",
                      "unsigned": bool(a.get("allow_unsigned")), "check": summary_lines(chk),
                      "warnings": chk.get("warnings") or [],
                      "files": [{"name": f["name"], "mime": f["mime"], "sha256": hashlib.sha256(f["data"]).hexdigest(),
                                 "content_b64": base64.b64encode(f["data"]).decode()} for f in files]})
    return {"channel": "telegram", "items": items}


def review_posted(app_id: int, chat: str, actor: str = BOT_ACTOR) -> dict:
    a = _row(app_id)
    _set(app_id, tg_posted_at=db.now_iso(), tg_chat=str(chat or "")[:40])
    db.audit(actor, "application_tg_posted", f"application:{app_id}", {"chat": str(chat or "")[:40], "status": a["status"]})
    return status(app_id)


def return_to_applicant(app_id: int, actor: str, reason: str = "") -> dict:
    """«Повернути на доопрацювання»: заява → needs_fix, зареєстрований документ анульовано, бот пояснює заявнику."""
    from . import docs
    reason = " ".join(str(reason or "").split())[:500] or \
        "документ, найімовірніше, підписано некоректно — підпишіть заяву ще раз і надішліть її повторно"
    with _lock:
        a = _row(app_id)
        if a["status"] not in OPEN:
            raise AppError("Цю заяву вже розглянуто")
        chk = json.loads(a.get("check_json") or "{}")
        chk["problems"] = [reason]                       # заявнику — лише причина; хто повернув — у decided_by
        chk["returned_by"] = actor[:200]
        if a.get("doc_id"):
            try:
                docs.void(a["doc_id"], actor, "заяву повернуто на доопрацювання")
            except Exception as e:  # noqa: BLE001
                log.warning("Заява %s: документ не анульовано: %s", app_id, e)
        _set(app_id, status="needs_fix", check_json=json.dumps(chk, ensure_ascii=False), decision="returned",
             decided_at=db.now_iso(), decided_by=actor[:200], error=None)
        db.audit(actor, "application_returned", f"application:{app_id}", {"reason": reason})
    return status(app_id)


def review_decide(app_id: int, decision: str, actor: str, comment: str = "") -> dict:
    """Рішення з Telegram-групи розгляду заяв (екстрений режим): approved або returned."""
    if not telegram_mode():
        raise AppError("Екстрений режим вимкнено: заяву розглядає профком у Strike")
    a = _row(app_id)
    if a["status"] in ("approved", "rejected") or (a["status"] == "needs_fix" and a.get("decision") == "returned"):
        raise AppError("Цю заяву вже розглянуто")
    if a["status"] not in REVIEWABLE:
        raise AppError(f"Заява у стані «{STATUSES.get(a['status'], a['status'])}» — рішення в групі неможливе")
    if not a.get("doc_id"):
        raise AppError("Заяву ще не зареєстровано — рішення в групі неможливе")
    who = " ".join(str(actor or "").split())[:120] or "Telegram-група"
    if decision == "approved":
        return finalize(app_id, "approved", "", "", f"Telegram-група розгляду заяв: {who}",
                        text=comment or "Прийнято в Telegram-групі розгляду заяв (екстрений режим)",
                        via="рішення в Telegram-групі розгляду заяв (екстрений режим)")
    if decision == "returned":
        return return_to_applicant(app_id, f"Telegram-група розгляду заяв: {who}", comment)
    raise AppError("Рішення: approved або returned")


# ------------------------------------------------------------------ Strike: питання до розгляду
def _ref(app_id: int) -> str:
    return f"app:{app_id}"


def parse_ref(ref: str) -> int | None:
    mm = re.fullmatch(r"app:(\d{1,9})", str(ref or "").strip())
    return int(mm.group(1)) if mm else None


def questions(unit: str) -> list[dict]:
    """Питання, які чекають на розгляд підрозділу (для віджета «Засідання» і проєкту порядку денного)."""
    from . import docs, strike
    out = []
    if telegram_mode():
        return out                               # екстрений режим: заяви розглядає Telegram-група
    for r in db.q("SELECT * FROM applications WHERE status IN ('registered','delegated') AND unit=? ORDER BY id", unit):
        a = dict(r)
        try:
            m = _member(a["member_uid"])
            d = docs.get(a["doc_id"])
        except Exception:  # noqa: BLE001
            continue
        chk = json.loads(a.get("check_json") or "{}")
        bureau = bureau_for(m["faculty"])
        out.append({"ref": _ref(a["id"]), "title": question_title(a, m, d), "kind": "join",
                    "applicant": names.format_name(m["name"]), "faculty": m["faculty"], "group": m["group"],
                    "number": d.get("reg_number") or "", "date": _human_date(d.get("reg_date")),
                    "status": a["status"], "status_label": STATUSES[a["status"]],
                    "check": summary_lines(chk), "warnings": len(chk.get("warnings") or []),
                    "delegable": unit == PROFKOM and bool(bureau),
                    "bureau": {"unit_id": bureau, "name": unit_name(bureau), "short": (org.units().get(bureau) or {}).get("short")}
                    if bureau else None, "doc_url": strike.doc_url(a["doc_id"])})
    return out


def delegate(ref: str, actor: dict | None) -> dict:
    aid = parse_ref(ref)
    if not aid:
        raise AppError("Невідоме питання")
    with _lock:
        a = _row(aid)
        if a["status"] != "registered" or (a.get("unit") or PROFKOM) != PROFKOM:
            raise AppError("Передати профбюро можна лише питання, яке чекає на розгляд профкому")
        m = _member(a["member_uid"])
        bureau = bureau_for(m["faculty"])
        if not bureau:
            raise AppError(f"Для факультету «{m['faculty'] or '—'}» немає профбюро в SPILKA")
        who = " ".join(str((actor or {}).get("name") or (actor or {}).get("email") or "").split())[:120]
        _set(aid, status="delegated", unit=bureau, posted_at=None, post_error=None)
        db.audit(f"strike: {who}" if who else "strike", "application_delegated", f"application:{aid}", {"unit": bureau})
        members.event(m["id"], f"strike: {who}" if who else "strike", "application_delegated", {"unit": bureau})
    threading.Thread(target=_post_safe, args=(aid, who), daemon=True).start()
    return {"ref": ref, "status": "delegated", "unit_id": bureau, "unit_name": unit_name(bureau),
            "short": (org.units().get(bureau) or {}).get("short") or bureau}


def link_meeting(protocol_doc_id: int, agenda: list[dict]) -> int:
    """Питання app:<id> у порядку денному засідання → заява розглянута, протокол — protocol_doc_id."""
    n = 0
    for it in agenda or []:
        aid = parse_ref((it or {}).get("ref") or "")
        if not aid:
            continue
        cur = db.q1("SELECT status FROM applications WHERE id=?", aid)
        if not cur or cur["status"] not in ("registered", "delegated", "needs_decision"):
            continue
        _set(aid, status="considered", protocol_doc_id=protocol_doc_id,
             protocol_question=" ".join(str(it.get("title") or "").split())[:500])
        db.audit("strike", "application_considered", f"application:{aid}", {"protocol": protocol_doc_id})
        n += 1
    return n


# ------------------------------------------------------------------ рішення
NEG = re.compile(r"(відмов|відхил|не\s+прийма|не\s+прийн|не\s+включ|не\s+задовол|не\s+зарахов)", re.I)
POS = re.compile(r"(прийня|прийма|прийнят|включ|зарахув|задовольн|задоволь)", re.I)


def classify(question: dict | None) -> str | None:
    """approved / rejected з пункту «Ухвалили»; None — не зрозуміло (рішення вносить людина)."""
    if not question:
        return None
    dec = question.get("decided")
    text = " ".join(dec if isinstance(dec, list) else [str(dec or "")])
    text = " ".join(str(text).split())
    if not text:
        return None
    if NEG.search(text):
        return "rejected"
    if POS.search(text):
        return "approved"
    return None


def _find_question(a: dict, qs: list) -> dict | None:
    ref = _ref(a["id"])
    for qq in qs:
        if isinstance(qq, dict) and qq.get("ref") == ref:
            return qq
    title = " ".join((a.get("protocol_question") or "").split()).lower()
    if title:
        for qq in qs:
            if isinstance(qq, dict) and " ".join(str(qq.get("title") or "").split()).lower() == title:
                return qq
    try:
        sur = [t for t in _tokens(_member(a["member_uid"])["name"]) if len(t) > 3]
    except Exception:  # noqa: BLE001
        sur = []
    hits = [qq for qq in qs if isinstance(qq, dict) and any(_stem(t) in str(qq.get("title") or "").lower() for t in sur)]
    return hits[0] if len(hits) == 1 else None


def _protocol_info(pdoc: dict) -> tuple[str, str]:
    num = pdoc.get("reg_number") or pdoc["values"].get("doc_number") or ""
    day = pdoc["values"].get("doc_date") or pdoc.get("doc_date") or ""
    return str(num), str(day)[:10]


def on_protocol_signed(protocol_doc_id: int, actor: str = "system") -> int:
    """signing._after_sign: протокол підписано — рішення щодо заяв, розглянутих на засіданні."""
    from . import docs
    rows = [dict(r) for r in db.q("SELECT * FROM applications WHERE protocol_doc_id=? AND status IN ('considered','needs_decision')",
                                  protocol_doc_id)]
    if not rows:
        return 0
    p = docs.get(protocol_doc_id)
    num, day = _protocol_info(p)
    qs = p["values"].get("questions") or []
    n = 0
    for a in rows:
        q = _find_question(a, qs)
        decision = classify(q)
        if decision:
            finalize(a["id"], decision, num, day, f"протокол № {num} від {_human_date(day)}" if num else actor,
                     text=" ".join(q.get("decided") or []) if isinstance(q.get("decided"), list) else str(q.get("decided") or ""))
            n += 1
        else:
            _set(a["id"], status="needs_decision", error="Рішення в протоколі не визначено — внесіть його в SPILKA")
            db.audit("system", "application_needs_decision", f"application:{a['id']}", {"protocol": protocol_doc_id})
    return n


def finalize(app_id: int, decision: str, protocol_number: str, protocol_date: str, actor: str, text: str = "",
             via: str = "") -> dict:
    """Рішення → «Відмітка про реєстрацію» (протокол), статус у реєстрі, архів Paperless-ngx, файли заявника."""
    from . import archive, botdocs, docs
    if decision not in ("approved", "rejected"):
        raise AppError("Рішення: approved або rejected")
    with _lock:
        a = _row(app_id)
        if a["status"] in ("approved", "rejected"):
            return status(app_id)
        if a["status"] not in OPEN:
            raise AppError("Заява ще не на розгляді")
        did = a["doc_id"]
        d = docs._row(did)
        vals = d["values"]
        if protocol_date:
            vals["review_protocol_date"] = protocol_date
        if protocol_number:
            vals["review_protocol_number"] = protocol_number
        unit = a.get("unit") or PROFKOM
        if unit != PROFKOM:
            vals["mark_body"] = _instrumental(unit)
        db.ex("UPDATE docs SET vals=?, updated_at=? WHERE id=?", json.dumps(vals, ensure_ascii=False), db.now_iso(), did)
        db.ex("UPDATE signatures SET status='signed', signed_at=?, updated_at=? WHERE doc_id=? AND role='applicant' "
              "AND status='pending'", db.now_iso(), db.now_iso(), did)
        try:
            docs.render_doc(did, actor)
        except Exception as e:  # noqa: BLE001
            log.warning("Заява %s: відмітку не сформовано: %s", app_id, e)
        db.ex("UPDATE docs SET status='signed', updated_at=? WHERE id=?", db.now_iso(), did)
        _set(app_id, status=decision, decision=(text or "")[:1000], decided_at=db.now_iso(), decided_by=actor[:200],
             error=None)
        db.audit(actor, f"application_{decision}", f"application:{app_id}",
                 {"protocol": protocol_number, "date": protocol_date, "unit": unit})
        m = _member(a["member_uid"])
        note = via or (f"рішення {unit_name(unit, 'gen')}" + (f", протокол № {protocol_number} від "
                                                               f"{_human_date(protocol_date)}" if protocol_number else ""))
        members.bot_status(a["member_uid"], "member" if decision == "approved" else "rejected", actor, note)
        meta = {"application_id": app_id, "decision": decision, "protocol": protocol_number, "source": "profBOT"}
        for f in _files(app_id):
            try:
                data = Path(f["path"]).read_bytes()
                botdocs.add(a["member_uid"], f["kind"], f["filename"], f["mime"], data, f["sha256"], meta, actor)
            except Exception as e:  # noqa: BLE001
                log.warning("Заява %s: файл %s в архів не передано: %s", app_id, f["filename"], e)
    try:
        archive.archive(did, actor)
    except Exception as e:  # noqa: BLE001
        log.info("Заява %s: архівування відкладено (%s)", app_id, e)
    return status(app_id)


def decide(app_id: int, decision: str, protocol_number: str, protocol_date: str, actor: str) -> dict:
    """Рішення вносить Голова в SPILKA (засідання без Strike або протокол без явного «Ухвалили»)."""
    num = " ".join(str(protocol_number or "").split())[:30]
    day = str(protocol_date or "")[:10]
    if not num or not words.parse_date(day):
        raise AppError("Зазначте номер і дату протоколу")
    return finalize(app_id, decision, num, day, actor)


def recheck(app_id: int, actor: str) -> dict:
    a = _row(app_id)
    if a["status"] not in ("needs_fix", "needs_decision") or a.get("doc_id"):
        raise AppError("Повторна перевірка — лише для заяви, яку ще не зареєстровано")
    _set(app_id, status="checking", attempts=0, error=None)
    db.audit(actor, "application_recheck", f"application:{app_id}")
    threading.Thread(target=process, args=(app_id,), daemon=True).start()
    return status(app_id)


# ------------------------------------------------------------------ стан (бот, SPILKA)
def status(app_id: int, uid: str | None = None) -> dict:
    from . import docs
    a = _row(app_id)
    if uid is not None and a["member_uid"] != uid:
        raise AppError("Заяву не знайдено")
    chk = json.loads(a.get("check_json") or "{}")
    out = {"application_id": a["id"], "status": a["status"], "status_label": STATUSES.get(a["status"], a["status"]),
           "problems": chk.get("problems") or [], "warnings": chk.get("warnings") or [],
           "unit_id": a.get("unit"), "unit_name": unit_name(a.get("unit")) if a.get("unit") else "",
           "reg_number": None, "reg_date": None, "protocol": None, "updated_at": a["updated_at"],
           "review_channel": review_mode()["channel"], "returned": a.get("decision") == "returned",
           "decided_by": a.get("decided_by") or ""}
    if a["status"] == "delegated":
        out["status_label"] = f"На розгляді: {unit_name(a.get('unit'))}"
    if a.get("doc_id"):
        try:
            d = docs.get(a["doc_id"])
            out["reg_number"], out["reg_date"] = d.get("reg_number"), d.get("reg_date")
            v = d["values"]
            if v.get("review_protocol_number"):
                out["protocol"] = {"number": v.get("review_protocol_number"), "date": v.get("review_protocol_date")}
        except Exception:  # noqa: BLE001
            pass
    return out


def listing(status_filter: str = "") -> list[dict]:
    from . import docs
    sql = "SELECT * FROM applications"
    args: list = []
    if status_filter == "open":
        sql += f" WHERE status IN ({','.join('?' * len(ACTIVE))})"
        args += list(ACTIVE)
    elif status_filter:
        sql += " WHERE status=?"
        args.append(status_filter)
    out = []
    for r in db.q(sql + " ORDER BY id DESC LIMIT 300", *args):
        a = dict(r)
        try:
            m = _member(a["member_uid"])
        except Exception:  # noqa: BLE001
            m = {"id": None, "name": "", "faculty": a.get("faculty") or "", "group": ""}
        chk = json.loads(a.get("check_json") or "{}")
        d = None
        if a.get("doc_id"):
            try:
                d = docs.get(a["doc_id"])
            except Exception:  # noqa: BLE001
                d = None
        out.append({"id": a["id"], "member_id": m.get("id"), "name": m["name"], "faculty": m["faculty"],
                    "group": m["group"], "status": a["status"],
                    "status_label": STATUSES.get(a["status"], a["status"]) if a["status"] != "delegated"
                    else f"На розгляді: {unit_name(a.get('unit'))}",
                    "check": summary_lines(chk) if chk else [], "error": a.get("error") or a.get("post_error"),
                    "doc_id": a.get("doc_id"), "reg_number": (d or {}).get("reg_number"),
                    "reg_date": (d or {}).get("reg_date"), "protocol_doc_id": a.get("protocol_doc_id"),
                    "decision": a.get("decision"), "decided_by": a.get("decided_by"),
                    "unit": a.get("unit"), "unit_name": unit_name(a.get("unit")) if a.get("unit") else "",
                    "posted": bool(a.get("posted_at")), "tg_posted": bool(a.get("tg_posted_at")),
                    "created_at": a["created_at"], "updated_at": a["updated_at"],
                    "files": [{"id": f["id"], "kind": KINDS.get(f["kind"], f["kind"]), "filename": f["filename"]}
                              for f in _files(a["id"])]})
    return out


def file(app_id: int, file_id: int) -> tuple[bytes, str, str]:
    r = db.q1("SELECT * FROM application_files WHERE id=? AND app_id=?", file_id, app_id)
    if not r or not Path(r["path"]).exists():
        raise AppError("Файл не знайдено")
    return Path(r["path"]).read_bytes(), r["filename"], r["mime"] or "application/octet-stream"
