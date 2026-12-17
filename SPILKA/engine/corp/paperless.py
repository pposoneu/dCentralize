"""Клієнт REST API Paperless-ngx (внутрішня мережа Docker, токен Голови).

Створює таксономію ППОС ОНЕУ (теги, типи документів, користувацькі поля, шлях зберігання),
архівує документи SPILKA з тегами й реквізитами, читає вхідні документи для класифікації,
налаштовує поштові скриньки (IMAP) і правила для службових адрес."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from . import catalog, config, db

log = logging.getLogger("corp.paperless")
API_VERSION = "10"

TAG_COLORS = {
    "SPILKA": "#7b4bb3", "На підписі": "#e0a100", "Підписано": "#1f9d55", "Архів": "#4f6d7a",
    "Вхідні": "#2f6fd6", "Вихідні": "#0fa3b1", "Внутрішні": "#6b8e23", "Звернення": "#d64545",
    "Інструкція з діловодства": "#ad78e0", "Потребує уваги": "#c0392b",
    # імпорт архіву (corp/importer.py): документи, складені до SPILKA; «Обмежений доступ» — лише Голова
    # (Paperless-ngx не відкриває такі документи групі профкому — paperless/corp/access.py)
    "Імпорт": "#8d6e63", "Обмежений доступ": "#b71c1c",
}
RESTRICTED_TAG = "Обмежений доступ"
IMPORT_TAG = "Імпорт"
MIME = {".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".doc": "application/msword", ".odt": "application/vnd.oasis.opendocument.text", ".rtf": "application/rtf",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".png": "image/png",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".tif": "image/tiff", ".tiff": "image/tiff", ".txt": "text/plain"}
STATUS_TAGS = ["На підписі", "Підписано", "Архів"]
CUSTOM_FIELDS = [
    ("Реєстраційний індекс", "string"),
    ("Дата документа", "date"),
    ("Індекс справи", "string"),
    ("Строк зберігання", "string"),
    ("Підписанти", "longtext"),
    ("Бланк (додаток до Інструкції)", "string"),
    ("Документ SPILKA", "url"),
    ("Строк розгляду", "date"),
    ("Пов'язані документи", "documentlink"),
]
STORAGE_PATH_NAME = "Архів ППОС ОНЕУ (рік / вид документа)"
STORAGE_PATH = "ППОС ОНЕУ/{{ created_year }}/{{ document_type }}/{{ title }}"


class PaperlessError(RuntimeError):
    pass


def token() -> str:
    t = db.kv_get("paperless_token") or config.settings.paperless_token
    if t:
        return t
    f = config.settings.shared_dir / "paperless_token"
    try:
        t = f.read_text().strip()
    except OSError:
        t = ""
    if t:
        db.kv_set("paperless_token", t)
    return t


def configured() -> bool:
    return bool(token())


def _client() -> httpx.Client:
    t = token()
    if not t:
        raise PaperlessError("Немає токена доступу до Paperless-ngx (його видає ініціалізація контейнера webserver).")
    return httpx.Client(base_url=config.settings.paperless_url, timeout=120,
                        headers={"Authorization": f"Token {t}", "Accept": f"application/json; version={API_VERSION}"})


def _req(method: str, path: str, **kw) -> Any:
    try:
        with _client() as c:
            r = c.request(method, path, **kw)
    except httpx.HTTPError as e:
        raise PaperlessError(f"Paperless-ngx недоступний ({path}): {e}") from e
    if r.status_code >= 400:
        raise PaperlessError(f"Paperless {method} {path}: HTTP {r.status_code} {r.text[:400]}")
    if not r.content:
        return None
    ct = r.headers.get("content-type", "")
    return r.json() if "json" in ct else r.content


def get(path: str, **params) -> Any:
    return _req("GET", path, params=params)


def post(path: str, body: dict) -> Any:
    return _req("POST", path, json=body)


def patch(path: str, body: dict) -> Any:
    return _req("PATCH", path, json=body)


def delete(path: str) -> Any:
    return _req("DELETE", path)


def all_items(path: str, **params) -> list[dict]:
    out, page = [], 1
    while True:
        r = get(path, page=page, page_size=100, **params)
        out.extend(r.get("results", []))
        if not r.get("next"):
            return out
        page += 1


def status() -> dict:
    if not configured():
        return {"ok": False, "error": "немає токена"}
    try:
        r = get("/api/ui_settings/")
        return {"ok": True, "user": (r.get("user") or {}).get("username"), "superuser": (r.get("user") or {}).get("is_superuser")}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


# ------------------------------------------------------------------ таксономія
def _ensure(path: str, name: str, extra: dict | None = None, cache: dict | None = None) -> int:
    if cache is not None and name in cache:
        return cache[name]
    found = get(path, name__iexact=name).get("results", [])
    if found:
        oid = found[0]["id"]
    else:
        body = {"name": name, "matching_algorithm": 0}
        body.update(extra or {})
        oid = post(path, body)["id"]
    if cache is not None:
        cache[name] = oid
    return oid


# Нові назви модулів (26.11.2026): ті самі об'єкти Paperless під новими іменами — документи зберігають тег і поле
LEGACY_NAMES = [("/api/tags/", "profDOC", "SPILKA"), ("/api/custom_fields/", "Документ profDOC", "Документ SPILKA")]


def _rename_legacy() -> None:
    for path, old, new in LEGACY_NAMES:
        found = get(path, name__iexact=old).get("results", [])
        if found and not get(path, name__iexact=new).get("results", []):
            patch(f"{path}{found[0]['id']}/", {"name": new})


def taxonomy(refresh: bool = False) -> dict:
    """Ідентифікатори тегів, типів документів, полів і шляху зберігання (створюються за потреби)."""
    tax = db.kv_get("paperless_taxonomy") or {}
    if tax and not refresh:
        return tax
    _rename_legacy()
    tags: dict = {}
    for name, color in TAG_COLORS.items():
        _ensure("/api/tags/", name, {"color": color}, tags)
    for cat in catalog.CATEGORY_TAG.values():
        _ensure("/api/tags/", cat, {"color": "#6c757d"}, tags)
    from . import org
    for code, u in org.units().items():
        _ensure("/api/tags/", u.get("short") or u["nom"], {"color": "#7b4bb3"}, tags)
    for mb in org.mailboxes():
        for t in mb.get("tags") or []:
            _ensure("/api/tags/", t, {"color": "#5c6bc0"}, tags)
    types: dict = {}
    for b in catalog.BLANKS:
        _ensure("/api/document_types/", b.title, None, types)
    for t in catalog.INCOMING_TYPES + ["Інструкція з діловодства"]:
        _ensure("/api/document_types/", t, None, types)
    fields: dict = {}
    for name, dt in CUSTOM_FIELDS:
        if name in fields:
            continue
        found = get("/api/custom_fields/", name__iexact=name).get("results", [])
        fields[name] = found[0]["id"] if found else post("/api/custom_fields/", {"name": name, "data_type": dt})["id"]
    sp = get("/api/storage_paths/", name__iexact=STORAGE_PATH_NAME).get("results", [])
    sp_id = sp[0]["id"] if sp else post("/api/storage_paths/", {"name": STORAGE_PATH_NAME, "path": STORAGE_PATH,
                                                                  "matching_algorithm": 0})["id"]
    tax = {"tags": tags, "types": types, "fields": fields, "storage_path": sp_id, "at": db.now_iso()}
    db.kv_set("paperless_taxonomy", tax)
    return tax


def tag_ids(names: list[str]) -> list[int]:
    tax = taxonomy()
    out = []
    for n in names:
        if not n:
            continue
        if n not in tax["tags"]:
            tax["tags"][n] = _ensure("/api/tags/", n, {"color": "#6c757d"})
            db.kv_set("paperless_taxonomy", tax)
        out.append(tax["tags"][n])
    return sorted(set(out))


def type_id(name: str) -> int:
    tax = taxonomy()
    if name not in tax["types"]:
        tax["types"][name] = _ensure("/api/document_types/", name)
        db.kv_set("paperless_taxonomy", tax)
    return tax["types"][name]


def correspondent_id(name: str) -> int | None:
    if not name:
        return None
    cache = db.kv_get("paperless_correspondents") or {}
    oid = _ensure("/api/correspondents/", name[:120], None, cache)
    db.kv_set("paperless_correspondents", cache)
    return oid


def field_values(values: dict[str, Any]) -> dict[str, Any]:
    tax = taxonomy()
    return {str(tax["fields"][k]): v for k, v in values.items() if k in tax["fields"] and v not in (None, "")}


# ------------------------------------------------------------------ документи
class Duplicate(PaperlessError):
    """Paperless-ngx уже має документ із таким самим вмістом (контрольна сума)."""

    def __init__(self, msg: str, doc_id: int | None):
        super().__init__(msg)
        self.doc_id = doc_id


def mimetype(filename: str) -> str:
    return MIME.get(Path(filename).suffix.lower(), "application/octet-stream")


def upload(pdf: bytes, filename: str, *, title: str, created: str | None, tags: list[str], doc_type: str,
           correspondent: str | None = None, custom: dict | None = None, wait: int = 180,
           mime: str | None = None) -> int | None:
    """Завантажити файл в архів і дочекатися обробки (None — Paperless ще обробляє файл)."""
    task_id = post_document(pdf, filename, title=title, created=created, tags=tags, doc_type=doc_type,
                            correspondent=correspondent, custom=custom, mime=mime)
    return wait_task(task_id, wait)


def post_document(pdf: bytes, filename: str, *, title: str, created: str | None, tags: list[str], doc_type: str,
                  correspondent: str | None = None, custom: dict | None = None, mime: str | None = None) -> str:
    tax = taxonomy()
    data: list[tuple[str, str]] = [("title", title[:120])]
    if created:
        data.append(("created", created[:10]))
    for t in tag_ids(tags):
        data.append(("tags", str(t)))
    data.append(("document_type", str(type_id(doc_type))))
    data.append(("storage_path", str(tax["storage_path"])))
    cid = correspondent_id(correspondent) if correspondent else None
    if cid:
        data.append(("correspondent", str(cid)))
    if custom:
        data.append(("custom_fields", json.dumps(field_values(custom), ensure_ascii=False)))
    ctype = mime or (mimetype(filename) if Path(filename).suffix.lower() != ".pdf" else "application/pdf")
    with _client() as c:
        r = c.post("/api/documents/post_document/", data=data, files={"document": (filename, pdf, ctype)})
    if r.status_code >= 400:
        raise PaperlessError(f"Paperless: не вдалося завантажити документ: HTTP {r.status_code} {r.text[:400]}")
    task_id = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text.strip('"')
    if isinstance(task_id, dict):
        task_id = task_id.get("task_id") or task_id.get("id")
    return str(task_id)


def task_state(task_id: str) -> tuple[str, int | None, str]:
    """Стан завдання обробки: (SUCCESS|FAILURE|PENDING|…, id документа, повідомлення)."""
    t = get("/api/tasks/", task_id=task_id)
    items = t if isinstance(t, list) else t.get("results", [])
    if not items:
        return "PENDING", None, ""
    st = items[0]
    rd = st.get("related_document")
    return str(st.get("status") or "PENDING"), (int(rd) if str(rd or "").isdigit() else None), str(st.get("result") or "")


def wait_task(task_id: str, wait: int = 180) -> int | None:
    import re
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(2)
        try:
            status_, doc_id, msg = task_state(task_id)
        except PaperlessError:
            continue
        if status_ == "SUCCESS":
            return doc_id
        if status_ in ("FAILURE", "REVOKED"):
            if "duplicate" in msg.lower() or "дублікат" in msg.lower():
                m = re.search(r"#(\d+)", msg)
                raise Duplicate(f"Paperless: документ уже є в архіві ({msg[:200]})", int(m.group(1)) if m else None)
            raise PaperlessError(f"Paperless відхилив документ: {msg}")
    return None


def update_document(doc_id: int, *, add_tags: list[str] | None = None, remove_tags: list[str] | None = None,
                    custom: dict | None = None, title: str | None = None, doc_type: str | None = None,
                    correspondent: str | None = None) -> dict:
    d = get(f"/api/documents/{doc_id}/")
    tags = set(d.get("tags") or [])
    if add_tags:
        tags |= set(tag_ids(add_tags))
    if remove_tags:
        tags -= set(tag_ids(remove_tags))
    body: dict[str, Any] = {"tags": sorted(tags)}
    if title:
        body["title"] = title[:120]
    if doc_type:
        body["document_type"] = type_id(doc_type)
    if correspondent:
        body["correspondent"] = correspondent_id(correspondent)
    if custom:
        tax = taxonomy()
        cur = {cf["field"]: cf.get("value") for cf in d.get("custom_fields") or []}
        for k, v in custom.items():
            if k in tax["fields"] and v not in (None, ""):
                cur[tax["fields"][k]] = v
        body["custom_fields"] = [{"field": f, "value": v} for f, v in cur.items()]
    return patch(f"/api/documents/{doc_id}/", body)


def grant_view(doc_id: int, user_ids: list[int]) -> None:
    """Додає право перегляду документа обліковим записам (наявні дозволи зберігаються — merge)."""
    ids = sorted({int(u) for u in user_ids if u})
    if not ids:
        return
    post("/api/documents/bulk_edit/", {"documents": [doc_id], "method": "set_permissions",
                                       "parameters": {"set_permissions": {"view": {"users": ids, "groups": []},
                                                                          "change": {"users": [], "groups": []}},
                                                      "merge": True}})


def add_note(doc_id: int, text: str) -> None:
    try:
        post(f"/api/documents/{doc_id}/notes/", {"note": text})
    except PaperlessError as e:
        log.warning("note: %s", e)


def document(doc_id: int) -> dict:
    return get(f"/api/documents/{doc_id}/")


def download(doc_id: int, original: bool = False) -> bytes:
    return _req("GET", f"/api/documents/{doc_id}/download/", params={"original": "true"} if original else None)


def doc_url(doc_id: int) -> str:
    return f"{config.settings.public_url}/documents/{doc_id}/details"


# ------------------------------------------------------------------ пошта (IMAP) для службових скриньок
def setup_mail(accounts: list[dict], actor: str) -> list[dict]:
    """accounts: [{email, imap_server, imap_port, imap_security, username, password, tags[], unit, folder}]
    Створює/оновлює поштові скриньки і правила Paperless: вкладення й тіло листа → документ з тегами."""
    out = []
    for a in accounts:
        name = f"ППОС · {a['email']}"
        found = get("/api/mail_accounts/", name__iexact=name).get("results", [])
        body = {"name": name, "imap_server": a["imap_server"], "imap_port": int(a.get("imap_port") or 993),
                "imap_security": int(a.get("imap_security") or 2), "username": a.get("username") or a["email"],
                "character_set": "UTF-8", "account_type": 1}
        if a.get("password"):
            body["password"] = a["password"]
        if found:
            acc = patch(f"/api/mail_accounts/{found[0]['id']}/", body)
        else:
            if not a.get("password"):
                raise PaperlessError(f"Для {a['email']} потрібен пароль IMAP")
            acc = post("/api/mail_accounts/", body)
        rule_name = f"ППОС · {a['email']} → архів"
        rules = get("/api/mail_rules/", name__iexact=rule_name).get("results", [])
        rbody = {"name": rule_name, "account": acc["id"], "folder": a.get("folder") or "INBOX", "maximum_age": 30,
                 "action": 3, "action_parameter": "", "attachment_type": 2, "consumption_scope": 3,
                 "assign_title_from": 1, "assign_correspondent_from": 3, "assign_tags": tag_ids((a.get("tags") or []) + ["Вхідні"]),
                 "order": 0, "enabled": True, "pdf_layout": 0}
        rule = patch(f"/api/mail_rules/{rules[0]['id']}/", rbody) if rules else post("/api/mail_rules/", rbody)
        out.append({"email": a["email"], "account_id": acc["id"], "rule_id": rule["id"]})
    db.audit(actor, "mail_setup", "paperless", [o["email"] for o in out])
    return out


def mail_accounts() -> list[dict]:
    """Поштові скриньки, підключені в Paperless-ngx (з кількістю правил)."""
    accs = all_items("/api/mail_accounts/")
    rules = all_items("/api/mail_rules/")
    out = []
    for a in accs:
        name = a.get("name") or ""
        email = name.split("·", 1)[1].strip() if name.startswith("ППОС ·") else (a.get("username") or name)
        out.append({"id": a["id"], "name": name, "email": email, "imap_server": a.get("imap_server"),
                    "imap_port": a.get("imap_port"), "username": a.get("username"), "spilka": name.startswith("ППОС ·"),
                    "rules": sum(1 for r in rules if r.get("account") == a["id"])})
    return out


def delete_mail_account(account_id: int, actor: str) -> None:
    """Відключає скриньку: Paperless видаляє її разом із поштовими правилами; отримані документи лишаються в архіві."""
    delete(f"/api/mail_accounts/{int(account_id)}/")
    db.audit(actor, "mail_account_delete", "paperless", {"id": account_id})
