# documents.py
# ==========================================
# ДОКУМЕНТИ ДЛЯ СТУДЕНТІВ (PDF) І КЕШ file_id
#
# Статут ППОНУ, Положення про ППОС ОНЕУ та інші положення бот надсилає у PDF.
#   * Бойовий режим (REGISTRY_BACKEND=spilka): чинна редакція з SPILKA «Основні документи» (op maindoc_pdf),
#     кешується в <дані>/maindocs/ і перевіряється раз на 10 хвилин (SPILKA відповідає «без змін» за sha256).
#   * Тестовий режим або SPILKA недоступний: PDF із теки documents/.
# У Telegram кожен файл вантажиться один раз: file_id зберігається за ключем «ключ@sha256», тож нова редакція
# автоматично піде новим файлом, а стара не «прилипне».
# ==========================================

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Optional

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile

import config

router = Router()
log = logging.getLogger("profbot.documents")

DOCUMENTS_DIR = config.BASE_DIR / "documents"
FILE_IDS_PATH = config.DATA_DIR / "file_ids.json"      # file_id дійсні лише для бота, що їх отримав
MAINDOCS_DIR = config.DATA_DIR / "maindocs"
CHECK_TTL_S = 600

DOCUMENTS_ADMIN_IDS = config.DOCUMENTS_ADMIN_IDS

# ключ бота -> PDF у теці documents/ (запасний варіант і тестовий режим)
DOCUMENT_FILES = {
    "statut_pponu": "Статут_ППОНУ_2020.pdf",
    "polozhennya_ppos": "Положення_ППОС_ОНЕУ_2025.pdf",
    "polozhennya_kmz": "2_Положення_про_КМЗ_ППОС_ОНЕУ.pdf",
    "polozhennya_kzps": "3_Положення_про_комісію_захисту_прав_студентів_ППОС_ОНЕУ.pdf",
    "polozhennya_vyplaty": "4_Положення_про_виплати_ППОС_ОНЕУ.pdf",
    "polozhennya_lk": "Положення_про_юридичну_комісію_ППОС_ОНЕУ.pdf",
}

# ключ бота -> вид основного документа в SPILKA (maindocs)
MAINDOC_KEYS = {
    "statut_pponu": "statut",
    "polozhennya_ppos": "polozhennia-ppos",
    "polozhennya_kmz": "polozhennia-kmz",
    "polozhennya_kzps": "polozhennia-kzps",
    "polozhennya_vyplaty": "polozhennia-vyplaty",
}

_file_ids: dict = {}
_sha_memo: dict[str, tuple[float, str]] = {}


def _load_file_ids() -> None:
    global _file_ids
    try:
        _file_ids = json.loads(FILE_IDS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        _file_ids = {}
    except Exception as e:  # noqa: BLE001
        log.error("Не вдалося прочитати %s: %s", FILE_IDS_PATH, e)
        _file_ids = {}


def _save_file_ids() -> None:
    try:
        FILE_IDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        FILE_IDS_PATH.write_text(json.dumps(_file_ids, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.error("Не вдалося зберегти %s: %s", FILE_IDS_PATH, e)


_load_file_ids()


def _sha(path: Path) -> str:
    mtime = path.stat().st_mtime
    hit = _sha_memo.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    h = hashlib.sha256(path.read_bytes()).hexdigest()
    _sha_memo[str(path)] = (mtime, h)
    return h


def _meta_path(key: str) -> Path:
    return MAINDOCS_DIR / f"{key}.json"


def _read_meta(key: str) -> dict:
    try:
        return json.loads(_meta_path(key).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _write_meta(key: str, meta: dict) -> None:
    MAINDOCS_DIR.mkdir(parents=True, exist_ok=True)
    _meta_path(key).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


async def _refresh_from_spilka(key: str) -> None:
    from registry import RegistryError, registry
    meta = _read_meta(key)
    if time.time() - meta.get("checked", 0) < CHECK_TTL_S:
        return
    pdf = MAINDOCS_DIR / f"{key}.pdf"
    have = meta.get("sha256") if pdf.exists() else None
    try:
        res = await registry().main_document(MAINDOC_KEYS[key], have=have)
    except RegistryError as e:
        log.warning("«%s» не отримано з SPILKA (%s) — надсилаю збережену копію", key, e)
        meta["checked"] = time.time()            # не смикати SPILKA на кожну реєстрацію
        _write_meta(key, meta)
        return
    if not res:
        return
    if not res.get("unchanged"):
        MAINDOCS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = pdf.with_suffix(".tmp")
        tmp.write_bytes(res["content"])
        tmp.replace(pdf)
        meta = {"sha256": res["sha256"], "filename": res.get("filename") or pdf.name,
                "edition": res.get("edition", ""), "approved_on": res.get("approved_on", "")}
    meta["checked"] = time.time()
    _write_meta(key, meta)


async def current_document(key: str) -> Optional[tuple[Path, str, str]]:
    """(шлях до PDF, ім'я файлу для Telegram, sha256) чинної редакції або None."""
    if key in MAINDOC_KEYS and config.REGISTRY_BACKEND == "spilka":
        await _refresh_from_spilka(key)
        meta, pdf = _read_meta(key), MAINDOCS_DIR / f"{key}.pdf"
        if meta.get("sha256") and pdf.exists():
            return pdf, meta.get("filename") or pdf.name, meta["sha256"]
    name = DOCUMENT_FILES.get(key)
    path = DOCUMENTS_DIR / name if name else None
    if path and path.is_file():
        return path, path.name, _sha(path)
    return None


async def send_document(bot: Bot, chat_id: int, key: str, caption: str | None = None) -> bool:
    """Надсилає документ за ключем (PDF): спершу за збереженим file_id, інакше вантажить і запам'ятовує."""
    doc = await current_document(key)
    if doc is None:
        manual = _file_ids.get(key)          # прив'язаний вручну (SET:ключ)
        if manual:
            await bot.send_document(chat_id, manual, caption=caption)
            return True
        log.warning("Документ «%s» не знайдено (ні в SPILKA, ні в documents/)", key)
        return False
    path, filename, sha = doc
    cache_key = f"{key}@{sha[:16]}"
    fid = _file_ids.get(cache_key)
    if fid:
        try:
            await bot.send_document(chat_id, fid, caption=caption)
            return True
        except TelegramBadRequest:
            _file_ids.pop(cache_key, None)       # file_id іншого бота / прострочений — завантажимо заново
    msg = await bot.send_document(chat_id, FSInputFile(path, filename=filename), caption=caption)
    _file_ids[cache_key] = msg.document.file_id
    _save_file_ids()
    return True


def get_document_file_id(key: str) -> Optional[str]:
    """Сумісність: file_id вкладеного PDF (або прив'язаного вручну)."""
    name = DOCUMENT_FILES.get(key)
    path = DOCUMENTS_DIR / name if name else None
    if path and path.is_file():
        fid = _file_ids.get(f"{key}@{_sha(path)[:16]}")
        if fid:
            return fid
    return _file_ids.get(key)


def is_documents_admin(user_id: int) -> bool:
    """Закріплені ID з .env (Голова) і власники динамічного права SPILKA «profbot.documents»."""
    import rights
    return rights.allowed("profbot.documents", user_id)


async def ensure_documents_uploaded(bot: Bot, upload_chat_id: int) -> None:
    """Під час старту: завантажує в адмін-чат документи, яких ще немає в кеші file_id (один раз на редакцію)."""
    if not upload_chat_id:
        return
    for key in DOCUMENT_FILES:
        try:
            doc = await current_document(key)
            if doc and not _file_ids.get(f"{key}@{doc[2][:16]}"):
                await send_document(bot, upload_chat_id, key, caption=f"📎 {key}: файл для бота (кеш)")
                log.info("✅ Завантажено «%s»", key)
        except Exception as e:  # noqa: BLE001
            log.error("Помилка завантаження «%s»: %s", key, e)


# ------------------------------------------------------------------
# Запасний варіант: адмін надсилає боту документ з підписом "SET:ключ" —
# file_id прив'язується вручну (використовується, лише якщо файлу немає ні в SPILKA, ні в documents/).
# ------------------------------------------------------------------

@router.message(F.document, F.caption.startswith("SET:"))
async def admin_set_file_id(message: types.Message):
    if not is_documents_admin(message.from_user.id):
        return
    key = message.caption.split("SET:", 1)[1].strip()
    _file_ids[key] = message.document.file_id
    _save_file_ids()
    await message.answer(f"✅ file_id для '{key}' збережено вручну.")
