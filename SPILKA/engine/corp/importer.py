"""Імпорт архіву ППОС ОНЕУ з пакетів import/<пакет>/manifest.json (документи, складені до запуску SPILKA).

Пакет — тека з файлами, уже перейменованими за п. 6.13 Інструкції («вид документа_індекс_дата»), і маніфестом:

    {"version": 1, "batch": "2026-11-22-arkhiv", "title": "…",
     "registry": "_private/Реєстр членів.xlsx",          — необов'язково: Excel-реєстр членів (шифрується в БД)
     "items": [{"key": "z01", "file": "Заяви/ФМЕ/Заява_06.09.2026_БРИЧАК.pdf", "title": "…", "created": "2026-09-06",
                "doc_type": "Заява на вступ до Профспілки", "tags": ["Членство", …], "correspondent": "…",
                "custom": {"Індекс справи": "04-13", …}, "restricted": false, "links": ["z01-kep"],
                "member": {"name": "Прізвище Ім'я", "tg": "…", "faculty": "ФМЕ", "kind": "Заява на вступ"},
                "extras": ["Заяви/ФМЕ/…_КЕП.asice"], "note": "…",
                "journal": {"key": "proto:02", "seq": 5, "number": "5/2026", "date": "2026-03-23", "unit": "02",
                            "case": "02-01", "kind": "…", "summary": "…"}}]}

Кожен документ потрапляє в Paperless-ngx один раз (стан — таблиця import_items): теги «Імпорт» і «Архів» додаються
завжди; «Обмежений доступ» (restricted) — документ бачить лише Голова (протоколи перевірки КЕП з РНОКПП, анкети,
особові листки). Після завантаження всіх документів пакета: взаємні посилання (поле «Пов'язані документи»),
реєстрація протоколів у журналах за їхніми справжніми номерами, прив'язка заяв до реєстру членів.
Файли, яких Paperless-ngx не приймає (контейнери ASiC-E, підписи XAdES), зберігає рушій.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import threading
from datetime import date
from pathlib import Path

from . import config, db, members, numbering, paperless

log = logging.getLogger("corp.importer")
_run_lock = threading.Lock()
_state = {"running": False, "batch": None, "started": None, "done": 0, "total": 0, "error": None}
MAX_ATTEMPTS = 5
TEXT_WAIT = 600     # docx/odt: Tika + Gotenberg перетворюють у PDF довше
PDF_WAIT = 240


class ImportError_(ValueError):
    pass


def root() -> Path:
    return config.settings.import_dir


def batches() -> list[Path]:
    r = root()
    if not r.is_dir():
        return []
    return sorted(p for p in r.iterdir() if p.is_dir() and (p / "manifest.json").is_file())


def load(batch_dir: Path) -> dict:
    try:
        m = json.loads((batch_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise ImportError_(f"{batch_dir.name}: не вдалося прочитати manifest.json: {e}") from e
    m.setdefault("batch", batch_dir.name)
    keys = set()
    for it in m.get("items") or []:
        if not it.get("key") or not it.get("file"):
            raise ImportError_(f"{batch_dir.name}: кожен елемент маніфесту потребує key і file")
        if it["key"] in keys:
            raise ImportError_(f"{batch_dir.name}: ключ {it['key']} повторюється")
        keys.add(it["key"])
        p = (batch_dir / it["file"]).resolve()
        if batch_dir.resolve() not in p.parents:
            raise ImportError_(f"{batch_dir.name}: шлях {it['file']} виходить за межі пакета")
    return m


def _row(batch: str, key: str) -> dict:
    r = db.q1("SELECT * FROM import_items WHERE batch=? AND key=?", batch, key)
    if r:
        d = dict(r)
        d["state"] = json.loads(d.get("state") or "{}")
        return d
    db.ex("INSERT INTO import_items(batch,key,status,state,updated_at) VALUES(?,?,?,?,?)", batch, key, "new", "{}",
          db.now_iso())
    return {"batch": batch, "key": key, "status": "new", "state": {}, "attempts": 0, "paperless_id": None,
            "task_id": None}


def _save(batch: str, key: str, **kw) -> None:
    if "state" in kw:
        kw["state"] = json.dumps(kw["state"], ensure_ascii=False)
    kw["updated_at"] = db.now_iso()
    db.ex(f"UPDATE import_items SET {','.join(f'{k}=?' for k in kw)} WHERE batch=? AND key=?", *kw.values(), batch, key)


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tags(it: dict) -> list[str]:
    tags = list(dict.fromkeys([*(it.get("tags") or []), paperless.IMPORT_TAG, "Архів"]))
    if it.get("restricted") and paperless.RESTRICTED_TAG not in tags:
        tags.append(paperless.RESTRICTED_TAG)
    return tags


def _store_extras(batch: str, batch_dir: Path, it: dict) -> list[str]:
    out = []
    dest_root = config.settings.files_dir / "import" / batch
    for rel in it.get("extras") or []:
        src = (batch_dir / rel).resolve()
        if batch_dir.resolve() not in src.parents or not src.is_file():
            log.warning("import %s/%s: додатковий файл %s не знайдено", batch, it["key"], rel)
            continue
        dst = dest_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copy2(src, dst)
        out.append(rel)
    return out


def extra_path(batch: str, rel: str) -> Path:
    base = (config.settings.files_dir / "import" / batch).resolve()
    p = (base / rel).resolve()
    if base not in p.parents or not p.is_file():
        raise ImportError_("Файл не знайдено")
    return p


def _upload(batch: str, batch_dir: Path, it: dict, row: dict) -> None:
    """Один документ: надіслати в Paperless-ngx (або дочекатися обробки, якщо вже надіслано)."""
    key = it["key"]
    path = batch_dir / it["file"]
    wait = TEXT_WAIT if path.suffix.lower() in (".docx", ".doc", ".odt", ".rtf") else PDF_WAIT
    task_id = row.get("task_id") if row["status"] == "waiting" else None
    if not task_id:
        if not path.is_file():
            _save(batch, key, status="error", error=f"Файл не знайдено: {it['file']}", attempts=row["attempts"] + 1)
            return
        data = path.read_bytes()
        task_id = paperless.post_document(
            data, path.name, title=it.get("title") or path.stem, created=it.get("created"), tags=_tags(it),
            doc_type=it.get("doc_type") or "Інше вхідне", correspondent=it.get("correspondent"),
            custom=it.get("custom") or None)
        _save(batch, key, status="waiting", task_id=task_id, sha256=hashlib.sha256(data).hexdigest(), file=it["file"],
              attempts=row["attempts"] + 1, error=None)
    try:
        pid = paperless.wait_task(task_id, wait)
    except paperless.Duplicate as e:
        pid = e.doc_id
        if not pid:
            _save(batch, key, status="error", error=str(e)[:500])
            return
        paperless.update_document(pid, add_tags=_tags(it), custom=it.get("custom") or None)
    except paperless.PaperlessError as e:
        _save(batch, key, status="error", task_id=None, error=str(e)[:500])
        return
    if not pid:
        return  # ще обробляється — перевіримо в наступному проході
    state = row.get("state") or {}
    state["extras"] = _store_extras(batch, batch_dir, it)
    note = [f"Імпортовано з архіву ППОС ОНЕУ (пакет «{batch}», {db.now_iso()[:10]}): документ складено до запуску "
            f"SPILKA; файл перейменовано за п. 6.13 Інструкції — {path.name}."]
    if it.get("note"):
        note.append(it["note"])
    if state["extras"]:
        note.append("Файли підпису, які Paperless-ngx не відкриває, зберігаються в SPILKA (реєстр членів → документи): "
                    + ", ".join(Path(x).name for x in state["extras"]) + ".")
    paperless.add_note(pid, "\n".join(note))
    _save(batch, key, status="done", paperless_id=pid, task_id=None, state=state, error=None)


def _finish(batch: str, m: dict, actor: str) -> dict:
    """Після завантаження всіх документів: посилання, журнали, реєстр членів (кожен крок — один раз)."""
    rows = {r["key"]: dict(r) for r in db.q("SELECT * FROM import_items WHERE batch=?", batch)}
    pid = {k: r["paperless_id"] for k, r in rows.items() if r["status"] == "done" and r["paperless_id"]}
    res = {"links": 0, "journal": 0, "members": 0, "warnings": []}
    for it in m.get("items") or []:
        k = it["key"]
        if k not in pid:
            continue
        r = rows[k]
        st = json.loads(r.get("state") or "{}")
        dirty = False
        # 1. Пов'язані документи
        if it.get("links") and not st.get("linked"):
            ids = sorted({pid[x] for x in it["links"] if x in pid})
            if ids:
                try:
                    paperless.update_document(pid[k], custom={"Пов'язані документи": ids})
                    st["linked"] = True
                    dirty = True
                    res["links"] += 1
                except paperless.PaperlessError as e:
                    res["warnings"].append(f"{k}: посилання — {e}")
        # 2. Журнал реєстрації (протоколи за справжніми номерами)
        j = it.get("journal")
        if j and not st.get("journal"):
            try:
                on = date.fromisoformat(j["date"])
                reg = numbering.register(j["key"], on, direction="int", unit=j.get("unit"), case=j.get("case") or "",
                                         paperless_id=pid[k], kind=j.get("kind") or it.get("doc_type") or "",
                                         summary=j.get("summary") or it.get("title") or "", actor=actor,
                                         extra={"import": batch, "key": k}, seq=j.get("seq"),
                                         manual_number=j.get("number"))
                st["journal"] = reg["reg_number"]
                res["journal"] += 1
            except ValueError as e:
                st["journal"] = f"не зареєстровано: {e}"
                res["warnings"].append(f"{k}: журнал — {e}")
            dirty = True
        # 3. Реєстр членів: заява (протокол перевірки КЕП, контейнер підпису) ↔ запис члена
        mm = it.get("member")
        if mm and not st.get("member"):
            mid = members.find(tg=mm.get("tg") or "", name=mm.get("name") or "", faculty=mm.get("faculty") or "")
            if not mid and mm.get("name"):
                mid = members.create({"name": mm["name"], "tg": mm.get("tg"), "faculty": mm.get("faculty"),
                                      "grp": mm.get("group"), "status": mm.get("status") or "applied",
                                      "applied_at": mm.get("applied_at")}, actor, source=f"import:{batch}")
            if mid:
                members.update(mid, {"applied_at": mm.get("applied_at"), "grp": mm.get("group")}, actor, only_empty=True,
                               source=f"import:{batch}")
                members.link_document(mid, pid[k], mm.get("kind") or it.get("doc_type") or "Документ",
                                      it.get("title") or "", bool(it.get("restricted")))
                for rel in st.get("extras") or []:
                    _link_extra(mid, batch, rel)
                st["member"] = mid
                res["members"] += 1
            else:
                st["member"] = "не знайдено"
                res["warnings"].append(f"{k}: члена Профспілки не визначено")
            dirty = True
        if dirty:
            _save(batch, k, state=st)
    return res


def _link_extra(member_id: int, batch: str, rel: str) -> None:
    r = db.q1("SELECT docs FROM members WHERE id=?", member_id)
    docs = json.loads(r["docs"] or "[]") if r else []
    if any(d.get("file") == rel and d.get("batch") == batch for d in docs):
        return
    kind = "Контейнер КЕП (ASiC-E)" if rel.lower().endswith((".asice", ".asics")) else \
        "Підпис КЕП (XAdES)" if rel.lower().endswith(".xml") else "Файл підпису"
    docs.append({"id": None, "batch": batch, "file": rel, "kind": kind, "title": Path(rel).name, "restricted": True})
    db.ex("UPDATE members SET docs=? WHERE id=?", json.dumps(docs, ensure_ascii=False), member_id)


def _registry(batch: str, batch_dir: Path, m: dict, actor: str) -> dict | None:
    rel = m.get("registry")
    if not rel:
        return None
    p = (batch_dir / rel).resolve()
    if batch_dir.resolve() not in p.parents or not p.is_file():
        return {"error": f"Файл реєстру {rel} не знайдено"}
    sha = _sha(p)
    done = db.kv_get("import_registry_done") or {}
    if sha in done:
        return {"skipped": True, **done[sha]}
    r = members.import_xlsx(p.read_bytes(), actor, source=f"import:{batch}")
    done[sha] = {"at": db.now_iso(), "batch": batch, "created": r["created"], "updated": r["updated"]}
    db.kv_set("import_registry_done", done)
    return done[sha]


def run_batch(batch_dir: Path, actor: str = "import") -> dict:
    m = load(batch_dir)
    batch = m["batch"]
    paperless.taxonomy(refresh=True)  # нові теги («Імпорт», «Обмежений доступ») і поле «Пов'язані документи»
    out: dict = {"batch": batch}
    try:
        out["registry"] = _registry(batch, batch_dir, m, actor)
    except members.MemberError as e:
        out["registry"] = {"error": str(e)}
    items = m.get("items") or []
    _state.update(batch=batch, total=len(items), done=0)
    for it in items:
        row = _row(batch, it["key"])
        if row["status"] == "done":
            _state["done"] += 1
            continue
        if row["status"] == "error" and row["attempts"] >= MAX_ATTEMPTS:
            continue
        try:
            _upload(batch, batch_dir, it, row)
        except paperless.PaperlessError as e:
            _save(batch, it["key"], status="error", error=str(e)[:500])
        except Exception as e:  # noqa: BLE001 — один файл не зупиняє пакет
            log.exception("import %s/%s", batch, it["key"])
            _save(batch, it["key"], status="error", error=f"{type(e).__name__}: {e}"[:500])
        if db.q1("SELECT status FROM import_items WHERE batch=? AND key=?", batch, it["key"])["status"] == "done":
            _state["done"] += 1
    out["finish"] = _finish(batch, m, actor)
    out["summary"] = summary(batch, m)
    db.kv_set(f"import_last:{batch}", {"at": db.now_iso(), "by": actor, **{k: v for k, v in out.items() if k != "batch"}})
    if out["summary"]["done"] == out["summary"]["total"]:
        db.audit(actor, "import_done", f"import:{batch}", out["summary"])
    return out


def summary(batch: str, m: dict | None = None) -> dict:
    rows = [dict(r) for r in db.q("SELECT key,status,paperless_id,error,attempts,state FROM import_items WHERE batch=?", batch)]
    total = len((m or {}).get("items") or []) or len(rows)
    by = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    errors = [{"key": r["key"], "error": r["error"], "attempts": r["attempts"]} for r in rows if r["status"] == "error"]
    journal = [json.loads(r["state"] or "{}").get("journal") for r in rows]
    return {"total": total, "done": by.get("done", 0), "waiting": by.get("waiting", 0), "errors": errors,
            "journal": [j for j in journal if j]}


def _needs_work(batch_dir: Path, m: dict) -> bool:
    batch = m["batch"]
    rows = {r["key"]: dict(r) for r in db.q("SELECT * FROM import_items WHERE batch=?", batch)}
    for it in m.get("items") or []:
        r = rows.get(it["key"])
        if not r or r["status"] in ("new", "waiting") or (r["status"] == "error" and r["attempts"] < MAX_ATTEMPTS):
            return True
        if r["status"] != "done":
            continue
        st = json.loads(r.get("state") or "{}")
        if (it.get("links") and not st.get("linked")) or (it.get("journal") and not st.get("journal")) or \
                (it.get("member") and not st.get("member")):
            return True
    rel = m.get("registry")
    if rel and (batch_dir / rel).is_file() and _sha(batch_dir / rel) not in (db.kv_get("import_registry_done") or {}):
        return True
    return False


def pending() -> list[Path]:
    out = []
    for b in batches():
        try:
            if _needs_work(b, load(b)):
                out.append(b)
        except ImportError_ as e:
            log.warning("%s", e)
    return out


def status() -> dict:
    res = []
    for b in batches():
        try:
            m = load(b)
        except ImportError_ as e:
            res.append({"batch": b.name, "error": str(e)})
            continue
        res.append({"batch": m["batch"], "title": m.get("title") or m["batch"], "summary": summary(m["batch"], m),
                    "last": db.kv_get(f"import_last:{m['batch']}"), "registry": bool(m.get("registry"))})
    return {"dir": str(root()), "available": root().is_dir(), "batches": res, "running": dict(_state)}


def run_pending(actor: str = "import", only: str | None = None) -> bool:
    """Запустити імпорт у фоновому потоці (не блокує планувальник). False — уже виконується або нічого робити."""
    if not paperless.configured():
        return False
    todo = [b for b in (batches() if only else pending()) if not only or b.name == only]
    if not todo or not _run_lock.acquire(blocking=False):
        return False

    def work():
        try:
            _state.update(running=True, started=db.now_iso(), error=None)
            for b in todo:
                try:
                    run_batch(b, actor)
                except Exception as e:  # noqa: BLE001
                    log.exception("import %s", b.name)
                    _state["error"] = f"{b.name}: {e}"
        finally:
            _state["running"] = False
            _run_lock.release()

    threading.Thread(target=work, daemon=True, name="corp-import").start()
    return True
