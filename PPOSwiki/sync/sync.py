#!/usr/bin/env python3
"""wiki-sync — живі дані для вікі ППОС ОНЕУ (Obsidian-сховище + HTML).

Кожні SYNC_EVERY_MIN хвилин:
  1. SPILKA  → чинні редакції основних документів (Статут, Положення, Інструкція), Голова з ЄДР;
               файли нових чинних редакцій завантажуються в сховище, текст DOCX-редакцій оновлюється;
     склад профкому, комісій і профбюро — посадові особи з «Налаштування ППОС» SPILKA;
  2. VNESOK  → фінанси за півріччями (факт за статтями vs затверджений Кошторис), кількість членів,
               факультет і група посадових осіб (з Реєстру членів), посади профбюро;
  3. сайт ОНЕУ → лише фото (склад і посади — з SPILKA: сайт застарілий); власні фото — data/фото/;
  4. Telegram  → останні дописи каналу t.me/pposoneu;
  5. data/строки-повноважень.yaml → строки повноважень (з протоколів);
  → vault/.ppos/live.json, блоки %% ppos:… %% у нотатках, site/index.html і «ППОС ОНЕУ — Вікі.html».

Окремо (потік у тому самому процесі) — редактор сторінок (sync/editor.py, порт WIKI_EDITOR_PORT, за замовчуванням
8091): вхід — e-mail власника права SPILKA «Редагування сторінок вікі» і пароль від Голови; після збереження вікі
перезбирається одразу. WIKI_EDITOR=0 — вимкнути.

Обмін з SPILKA і VNESOK — лише захищеним каналом dcentralized link v1 (sync/linkproto.py, той самий файл, що в
рушіях): X25519 з одноразовими ключами (пряма секретність), спільний секрет, виведений із SPILKA_WIKI_TOKEN /
VNESOK_WIKI_TOKEN, AES-256-GCM, ±300 с, одноразові nonce, закріплення ключів обох сторін. Ключ wiki-sync і закріплені
ключі рушіїв — у WIKI_KEYS (том Docker, не в теці вікі). Сайт і сховище отримують лише публічні дані.

Джерело, що не відповіло, не стирає попередні дані: у live.json лишається останній успішний знімок.
    python sync/sync.py --once        # один прохід (для перевірки)
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get("WIKI_ROOT", Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(ROOT / "builder"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import build  # noqa: E402
import linkproto as lp  # noqa: E402
import live as LIVE  # noqa: E402
import sources  # noqa: E402
import editor as EDITOR  # noqa: E402

log = logging.getLogger("wiki-sync")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

E = os.environ.get
VAULT = Path(E("WIKI_VAULT", str(ROOT / "vault")))
SITE = Path(E("WIKI_SITE", str(ROOT / "site")))
DATA = Path(E("WIKI_DATA", str(ROOT / "data")))
COPY_TO = [p for p in (E("WIKI_COPY", str(ROOT / "ППОС ОНЕУ — Вікі.html")) or "").split(";") if p]
SPILKA_URL = E("SPILKA_URL", "http://docs-engine:8000").rstrip("/")
SPILKA_TOKEN = E("SPILKA_WIKI_TOKEN", "")
VNESOK_URL = E("VNESOK_URL", "http://corp-engine:8000").rstrip("/")
VNESOK_TOKEN = E("VNESOK_WIKI_TOKEN", "")
KEYS = Path(E("WIKI_KEYS", str(ROOT / ".keys")))      # у Docker — том /keys
ONEU_URL = E("ONEU_URL", sources.ONEU_URL)
TG_URL = E("TELEGRAM_URL", sources.TG_URL)
EVERY = max(5, int(E("SYNC_EVERY_MIN", "30") or 30))
AUTO_TEXT = E("WIKI_AUTO_TEXT", "1") not in ("0", "false", "no")
UA = "Mozilla/5.0 (PPOSwiki sync; +https://t.me/pposoneu)"

LIVE_PATH = VAULT / ".ppos" / "live.json"
PHOTOS = VAULT / "Матеріали" / "Фото"
NEWS_DIR = VAULT / "Матеріали" / "Новини"
DOCS_DIR = VAULT / "Матеріали" / "Документи" / "Чинні редакції"


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def http(url: str, *, headers: dict | None = None, body: dict | None = None, timeout: int = 40) -> tuple[bytes, dict]:
    data = json.dumps(body).encode() if body is not None else None
    h = {"User-Agent": UA, **(headers or {})}
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), dict(r.headers)


class LinkFail(RuntimeError):
    pass


LEGACY_PINS = {"spilka": "profdoc", "vnesok": "profpay"}   # попередні назви модулів (до 26.11.2026)


def link_call(base_url: str, channel: str, token: str, query: dict, pin: str, timeout: int = 60) -> dict:
    """Запит до рушія захищеним каналом dcentralized link v1; ключ рушія закріплюється після першого обміну
    (або явно: SPILKA_WIKI_PUBKEY / VNESOK_WIKI_PUBKEY)."""
    secret = lp.derived_secret(token, channel)
    if not secret:
        raise LinkFail("токен вікі закороткий (потрібно щонайменше 16 символів)")
    static = lp.load_or_create_key(KEYS / "wiki-sync.key")
    pin_file = KEYS / f"{pin}.pub"
    legacy = KEYS / f"{LEGACY_PINS.get(pin, pin)}.pub"
    if legacy != pin_file and legacy.exists() and not pin_file.exists():
        legacy.rename(pin_file)           # закріплений ключ, збережений до перейменування модулів (26.11.2026)
    pinned_txt = E(f"{pin.upper()}_WIKI_PUBKEY", "") or (pin_file.read_text().strip() if pin_file.exists() else "")
    body, state = lp.client_request(channel, secret, static, query)
    try:
        raw, _ = http(f"{base_url}/api/link/wiki", body=body, timeout=timeout)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:200]
        raise LinkFail(f"{pin}: {e.code} {detail}") from e
    try:
        data, server_pub = lp.client_open(state, json.loads(raw.decode("utf-8")), lp.b64d(pinned_txt) if pinned_txt else None)
    except lp.LinkError as e:
        raise LinkFail(f"{pin}: {e}") from e
    if not pinned_txt:
        pin_file.parent.mkdir(parents=True, exist_ok=True)
        pin_file.write_text(lp.b64e(server_pub))
        log.info("закріплено ключ %s: %s (ключ wiki-sync: %s)", pin, lp.fingerprint(server_pub),
                 lp.fingerprint(lp.pub_raw(static)))
    if data.get("error"):
        raise LinkFail(f"{pin}: {data['error']}")
    return data


def save_webp(raw: bytes, out: Path, box: int) -> None:
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    im.thumbnail((box, box), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    im.save(tmp, "WEBP", quality=84, method=6)
    tmp.replace(out)


# ------------------------------------------------------------------ джерела
def from_oneu(live: dict) -> None:
    """Сайт ОНЕУ — лише джерело фото: беремо фото тих, хто є в актуальному складі (SPILKA), за збігом імені."""
    page = http(ONEU_URL, timeout=60)[0].decode("utf-8", "ignore")
    items = sources.parse_oneu(page)
    if len(items) < 3:
        raise RuntimeError(f"на сторінці знайдено лише {len(items)} осіб — верстка змінилась?")
    by_key = {sources.name_key(it["name"]): it for it in items}
    matched = 0
    for p in live.get("people") or []:
        it = by_key.get(sources.name_key(p["name"]))
        if not it or p.get("photo_manual"):
            continue
        f = PHOTOS / f"{p['id']}.webp"
        src_key = hashlib.sha1((it.get("photo_url") or "").encode()).hexdigest()[:12]
        if it.get("photo_url") and (not f.exists() or p.get("photo_src") != src_key):
            try:
                save_webp(http(it["photo_url"], timeout=60)[0], f, 900)
            except Exception as e:  # noqa: BLE001
                log.warning("фото %s: %s", p["name"], e)
        if f.exists():
            p["photo"], p["photo_src"] = str(f.relative_to(VAULT)).replace("\\", "/"), src_key
            matched += 1
    live.setdefault("sources", {})["oneu"] = {"ok": True, "at": now(), "url": ONEU_URL, "count": len(items), "photos": matched}


def manual_photos(live: dict) -> None:
    """data/фото/<Ім'я Прізвище>.jpg|png|webp — власні фото (мають перевагу над сайтом ОНЕУ)."""
    d = DATA / "фото"
    if not d.exists():
        return
    files = {sources.name_key(f.stem): f for f in d.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")}
    for p in live.get("people") or []:
        f = files.get(sources.name_key(p["name"]))
        if not f:
            p.pop("photo_manual", None)
            continue
        out = PHOTOS / f"{p['id']}.webp"
        stamp = f"manual:{int(f.stat().st_mtime)}"
        if not out.exists() or p.get("photo_src") != stamp:
            save_webp(f.read_bytes(), out, 900)
        p.update({"photo": str(out.relative_to(VAULT)).replace("\\", "/"), "photo_src": stamp, "photo_manual": True})


def prune_photos(live: dict) -> None:
    """Фото людей, яких більше немає в складі, прибираються зі сховища."""
    keep = {Path(p["photo"]).name for p in live.get("people") or [] if p.get("photo")}
    if PHOTOS.exists():
        for f in PHOTOS.glob("*.webp"):
            if f.name not in keep:
                f.unlink(missing_ok=True)


def from_telegram(live: dict) -> None:
    page = http(TG_URL, timeout=60)[0].decode("utf-8", "ignore")
    posts = sources.parse_telegram(page, limit=12)
    if not posts:
        raise RuntimeError("дописів не знайдено")
    keep = set()
    for p in posts:
        if p.get("photo_url"):
            f = NEWS_DIR / f"{p['id']}.webp"
            if not f.exists():
                try:
                    save_webp(http(p["photo_url"], timeout=60)[0], f, 1200)
                except Exception as e:  # noqa: BLE001
                    log.warning("фото допису %s: %s", p["id"], e)
            if f.exists():
                p["photo"] = str(f.relative_to(VAULT)).replace("\\", "/")
                keep.add(f.name)
            p.pop("photo_url", None)        # посилання CDN Telegram тимчасові
    if NEWS_DIR.exists():
        for f in NEWS_DIR.glob("*.webp"):
            if f.name not in keep:
                f.unlink(missing_ok=True)
    live["news"] = posts
    live.setdefault("sources", {})["telegram"] = {"ok": True, "at": now(), "url": TG_URL, "count": len(posts)}


def _note_file_sha(note: str) -> str | None:
    p = VAULT / "Вікі" / "Документи" / f"{note}.md"
    if not p.exists():
        return None
    m = re.search(r'^файл:\s*"?\[\[([^\]|]+)', p.read_text(encoding="utf-8"), re.M)
    if not m:
        return None
    for f in VAULT.rglob(m.group(1)):
        return hashlib.sha256(f.read_bytes()).hexdigest()
    return None


def _set_props(note: str, cur: dict, rel_file: str) -> None:
    """Властивості нотатки документа = реквізити чинної редакції з SPILKA."""
    p = VAULT / "Вікі" / "Документи" / f"{note}.md"
    s = p.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", s, re.S)
    if not m:
        return
    fm = m.group(1)

    def put(key, val):
        nonlocal fm
        line = f"{key}: {val}"
        fm = re.sub(rf"^{key}:.*$", line, fm, flags=re.M) if re.search(rf"^{key}:", fm, re.M) else fm + "\n" + line
    if cur.get("approved_on"):
        put("затверджено", cur["approved_on"])
    num = re.search(r"№\s*[\w/\-]+", cur.get("approved_by") or "")
    put("протокол", json.dumps(num.group(0) if num else (cur.get("approved_by") or ""), ensure_ascii=False))
    put("файл", f'"[[{Path(rel_file).name}]]"')
    put("статус", "чинна")
    put("редакція_spilka", str(cur.get("id")))
    s2 = "---\n" + fm + "\n---\n" + s[m.end():]
    if s2 != s:
        p.write_text(s2, encoding="utf-8")


def from_spilka(live: dict) -> None:
    if not SPILKA_TOKEN:
        raise RuntimeError("не задано SPILKA_WIKI_TOKEN")
    ex = link_call(SPILKA_URL, "spilka->wiki", SPILKA_TOKEN, {"op": "export"}, "spilka")
    live["org"] = {**(live.get("org") or {}), **{k: v for k, v in (ex.get("org") or {}).items() if v}}
    live["officials"] = ex.get("officials") or []
    old = {d["key"]: d for d in live.get("documents") or []}
    docs = ex.get("documents") or []
    for d in docs:
        cur = d.get("current")
        prev = (old.get(d["key"]) or {}).get("current") or {}
        if not cur:
            continue
        ext = Path(cur.get("file_name") or "").suffix.lower() or (".pdf" if "pdf" in (cur.get("mime") or "") else ".docx")
        fname = f"{d['short']} (чинна, {LIVE.dmy(cur.get('approved_on')) or cur['id']}){ext}"
        target = DOCS_DIR / fname
        if prev.get("id") == cur["id"] and prev.get("local_file") and (VAULT / prev["local_file"]).exists():
            cur["local_file"] = prev["local_file"]
            cur["text_sync"] = prev.get("text_sync")
            cur["sha256"] = prev.get("sha256") or hashlib.sha256((VAULT / prev["local_file"]).read_bytes()).hexdigest()
        else:
            f = link_call(SPILKA_URL, "spilka->wiki", SPILKA_TOKEN, {"op": "maindoc", "id": cur["id"]}, "spilka", timeout=180)
            raw = lp.b64d(f["content"])
            if hashlib.sha256(raw).hexdigest() != f.get("sha256"):
                raise LinkFail(f"файл редакції {cur['id']}: контрольна сума не збігається")
            DOCS_DIR.mkdir(parents=True, exist_ok=True)
            for old_f in DOCS_DIR.glob(f"{d['short']} (чинна, *"):
                if old_f.name != fname:
                    old_f.unlink(missing_ok=True)
            target.write_bytes(raw)
            cur["local_file"] = str(target.relative_to(VAULT)).replace("\\", "/")
            cur["sha256"] = hashlib.sha256(raw).hexdigest()
            log.info("нова чинна редакція: %s (%s)", d["short"], cur.get("approved_by"))
        note = d.get("note")
        if not note or not (VAULT / "Вікі" / "Документи" / f"{note}.md").exists():
            continue
        same_text = _note_file_sha(note) == cur.get("sha256")
        if not same_text and ext == ".docx" and AUTO_TEXT and cur.get("text_sync") != cur["id"]:
            try:
                import doctext
                arch = doctext.regenerate(VAULT, note, VAULT / cur["local_file"], cur.get("approved_by") or "")
                cur["text_sync"] = cur["id"]
                same_text = True
                log.info("текст «%s» оновлено, попередній — %s", note, arch.name if arch else "—")
            except Exception as e:  # noqa: BLE001
                log.warning("текст «%s»: %s", note, e)
        elif cur.get("text_sync") == cur["id"]:
            same_text = True
        d["text_outdated"] = not same_text
        if same_text:
            _set_props(note, cur, cur["local_file"])
    live["documents"] = docs
    live.setdefault("sources", {})["spilka"] = {"ok": True, "at": now()}
    # склад — посадові особи з «Налаштування ППОС» (Голова вносить і змінює їх у SPILKA)
    officials = list(live["officials"])
    if not any(o.get("role") == "director" and o.get("name") for o in officials):   # Голова — з ЄДР
        head = (live.get("org") or {}).get("director_raw") or (live.get("org") or {}).get("director")
        if head:
            officials.insert(0, {"role": "director", "title": "Голова Профспілки", "name": head})
    old_people = {sources.name_key(p["name"]): p for p in live.get("people") or []}
    people: dict = {}
    order = {r: i for i, r in enumerate(sources.ROLE_ORDER)}
    for o in sorted(officials, key=lambda o: (order.get(o.get("role"), 99), o.get("role") or "")):
        units = sources.role_units(o.get("role") or "")
        raw = (o.get("name") or "").strip()
        if not units or not raw:
            continue
        key = sources.name_key(raw)
        if key in people:               # одна людина на кількох посадах
            p = people[key]
            p["units"] = list(dict.fromkeys(p["units"] + units))
            p["position"] += "; " + sources.official_position(o)[:1].lower() + sources.official_position(o)[1:]
            continue
        display = LIVE.display_name(raw)
        prev = old_people.get(key, {})
        people[key] = {"id": sources.slug(display), "name": raw, "display": display, "position": sources.official_position(o),
                       "role": o.get("role"), "units": units, "faculty": prev.get("faculty", ""), "group": prev.get("group", ""),
                       "term": prev.get("term") or {}, "photo": prev.get("photo"), "photo_src": prev.get("photo_src"),
                       "photo_manual": prev.get("photo_manual"), "source": "SPILKA"}
    if people:
        live["people"] = list(people.values())
    # Реєстр членів (SPILKA): лише кількість членів і факультет/група посадових осіб
    m = ex.get("members")
    if m and m.get("count") is not None:
        live["members"] = m
    reg = {sources.name_key(k): v for k, v in (ex.get("registry") or {}).items()}
    for p in live.get("people") or []:
        r = reg.get(sources.name_key(p["name"]))
        if r:
            p["faculty"], p["group"], p["fg_src"] = r.get("faculty") or "", r.get("group") or "", "SPILKA"


def from_vnesok(live: dict) -> None:
    if not VNESOK_TOKEN:
        raise RuntimeError("не задано VNESOK_WIKI_TOKEN")
    names = [p["name"] for p in live.get("people") or []]
    ex = link_call(VNESOK_URL, "vnesok->wiki", VNESOK_TOKEN, {"op": "export", "names": names}, "vnesok")
    live["finance"] = ex.get("finance")
    live["finance_monthly"] = ex.get("monthly") or []          # витрати за статтями по місяцях + текст ШІ VNESOK
    if (live.get("members") or {}).get("system") != "SPILKA":     # пріоритет — Реєстр членів SPILKA
        live["members"] = ex.get("members") or live.get("members")
    live["staff"] = ex.get("bureau_staff") or []
    if not (live.get("sources", {}).get("spilka") or {}).get("ok"):
        live["org"] = {**(live.get("org") or {}), **{k: v for k, v in (ex.get("org") or {}).items() if v}}
    ppl = ex.get("people") or {}
    for p in live.get("people") or []:
        r = ppl.get(p["name"])
        if r and p.get("fg_src") != "SPILKA":
            p["faculty"], p["group"] = r.get("faculty") or "", r.get("group") or ""
    live.setdefault("sources", {})["vnesok"] = {"ok": True, "at": now()}


def apply_terms(live: dict) -> None:
    """data/строки-повноважень.yaml: строки з протоколів (заповнюється за протоколами з SPILKA)."""
    f = DATA / "строки-повноважень.yaml"
    if not f.exists():
        return
    import yaml
    d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    by = {sources.name_key(k): v for k, v in (d.get("особи") or {}).items() if isinstance(v, dict)}
    for p in live.get("people") or []:
        t = by.get(sources.name_key(p["name"]))
        if t and (t.get("з") or t.get("до")):
            p["term"] = {"from": str(t.get("з") or "") or None, "to": str(t.get("до") or "") or None, "source": t.get("підстава") or ""}


# ------------------------------------------------------------------ прохід
def run_once(force_build: bool = False) -> dict:
    live = LIVE.load(VAULT) or {"version": 1}
    live.setdefault("links", {"telegram": "https://t.me/pposoneu", "instagram": "https://www.instagram.com/ppos.oneu"})
    before = json.dumps({k: v for k, v in live.items() if k not in ("generated_at", "sources")}, sort_keys=True, ensure_ascii=False)
    # спершу SPILKA (склад), потім фото з сайту ОНЕУ для цього складу
    for name, fn in (("spilka", from_spilka), ("oneu", from_oneu), ("telegram", from_telegram), ("vnesok", from_vnesok)):
        try:
            fn(live)
        except (urllib.error.URLError, OSError, RuntimeError, ValueError, KeyError) as e:
            live.setdefault("sources", {})[name] = {**(live.get("sources", {}).get(name) or {}), "ok": False, "error": str(e)[:300],
                                                    "failed_at": now()}
            log.warning("%s: %s", name, e)
    for step in (manual_photos, apply_terms, prune_photos):
        try:
            step(live)
        except Exception as e:  # noqa: BLE001
            log.warning("%s: %s", step.__name__, e)
    after = json.dumps({k: v for k, v in live.items() if k not in ("generated_at", "sources")}, sort_keys=True, ensure_ascii=False)
    changed = before != after
    if changed:
        live["generated_at"] = now()
    LIVE_PATH.parent.mkdir(parents=True, exist_ok=True)
    LIVE_PATH.write_text(json.dumps(live, ensure_ascii=False, indent=1), encoding="utf-8")
    notes = LIVE.apply(VAULT, live)
    stamp = SITE / ".built"
    newest = max((p.stat().st_mtime for p in (VAULT / "Вікі").rglob("*.md")), default=0)
    if force_build or changed or notes or not (SITE / "index.html").exists() or (stamp.exists() and newest > stamp.stat().st_mtime) or not stamp.exists():
        res = build.main(["--vault", str(VAULT), "--out", str(SITE / "index.html"), "--no-live"] + sum((["--copy", c] for c in COPY_TO), []))
        stamp.write_text(now(), encoding="utf-8")
        log.info("вікі зібрано: %s МБ", res["mb"])
    return {"changed": changed, "notes": notes, "sources": live.get("sources")}


_RUN_LOCK = threading.Lock()       # прохід синхронізації і перезбирання після редагування — по черзі


def run_locked(force_build: bool = False) -> dict:
    with _RUN_LOCK:
        return run_once(force_build)


def start_editor() -> None:
    if E("WIKI_EDITOR", "1") in ("0", "false", "no"):
        return
    if not SPILKA_TOKEN:
        log.info("редактор вікі вимкнено: немає SPILKA_WIKI_TOKEN (вхід перевіряє SPILKA)")
        return
    ed = EDITOR.Editor(VAULT, KEYS, lambda q: link_call(SPILKA_URL, "spilka->wiki", SPILKA_TOKEN, q, "spilka", timeout=30),
                       lambda: run_locked(force_build=True))
    EDITOR.serve(ed, "0.0.0.0", int(E("WIKI_EDITOR_PORT", "8091") or 8091))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--build", action="store_true", help="зібрати HTML навіть без змін")
    a = ap.parse_args()
    if a.once:
        print(json.dumps(run_once(a.build), ensure_ascii=False, indent=1))
        return
    start_editor()
    while True:
        try:
            run_locked()
        except Exception as e:  # noqa: BLE001
            log.exception("прохід синхронізації: %s", e)
        time.sleep(EVERY * 60)


if __name__ == "__main__":
    main()
