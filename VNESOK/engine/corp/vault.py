"""Шифрування персональних даних членів у сховищі VNESOK (AES-256-GCM).

Що шифрується: ПІБ членів у таблиці `members` (решта полів реєстру — факультет, група, курс, дати — потрібні
для аналітики й лишаються відкритими, як і в SPILKA). Конверт: ``e1.<kid>.<base64(nonce12 ‖ шифротекст ‖ тег)>``;
AAD прив'язує значення до поля й запису (``members:full_name:<ext_id>``), тож шифротекст не можна
перенести в інший рядок.

Ключ: ``CORP_DATA_KEY`` (.env; 32 байти base64/hex або парольна фраза → HKDF) або автоматичний
``/data/keys/data.key`` (створюється при першому запуску, права 0600). Ротація: старий ключ — у
``CORP_DATA_KEY_OLD``, після чого «Перешифрувати» (``rewrap``) переводить усі записи на поточний ключ.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import threading

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config

PREFIX = "e1"
_lock = threading.Lock()
_cache: dict[str, object] = {}


SALT = b"vnesok/data-key/v1"
LEGACY_SALT = b"profpay/data-key/v1"   # парольні фрази до 26.11.2026 — лише для розшифрування й перешифрування


def _derive(raw: str, salt: bytes = SALT) -> bytes:
    raw = (raw or "").strip()
    if not raw:
        return b""
    for dec in (base64.b64decode, base64.urlsafe_b64decode, bytes.fromhex):
        try:
            k = dec(raw) if dec is bytes.fromhex else dec(raw + "=" * (-len(raw) % 4))
            if len(k) == 32:
                return k
        except (binascii.Error, ValueError):
            pass
    # парольна фраза → 32 байти (HKDF-SHA256; фраза має бути довгою й випадковою)
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=b"members").derive(raw.encode())


def _file_key() -> bytes:
    p = config.settings.data_dir / "keys" / "data.key"
    if p.exists():
        return _derive(p.read_text().strip())
    p.parent.mkdir(parents=True, exist_ok=True)
    k = os.urandom(32)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(base64.b64encode(k).decode())
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)
    return k


def kid(key: bytes) -> str:
    return hashlib.sha256(b"kid:" + key).hexdigest()[:8]


def keys() -> tuple[bytes, dict[str, bytes]]:
    """(поточний ключ, {kid: ключ} — поточний і старий)."""
    with _lock:
        sig = (str(config.settings.data_dir), os.environ.get("CORP_DATA_KEY", ""), os.environ.get("CORP_DATA_KEY_OLD", ""))
        if _cache.get("sig") == sig:
            return _cache["cur"], _cache["all"]  # type: ignore[return-value]
        env_key = _derive(os.environ.get("CORP_DATA_KEY", ""))
        cur = env_key or _file_key()
        allk = {kid(cur): cur}
        old = _derive(os.environ.get("CORP_DATA_KEY_OLD", ""))
        if old:
            allk.setdefault(kid(old), old)
        fpath = config.settings.data_dir / "keys" / "data.key"
        if env_key and fpath.exists():          # перехід з автоматичного ключа на CORP_DATA_KEY: старі записи перешифруються
            allk.setdefault(kid(_derive(fpath.read_text().strip())), _derive(fpath.read_text().strip()))
        for name in ("CORP_DATA_KEY", "CORP_DATA_KEY_OLD"):   # парольна фраза з попередньою сіллю
            raw = os.environ.get(name, "")
            legacy = _derive(raw, LEGACY_SALT)
            if legacy and legacy != _derive(raw):
                allk.setdefault(kid(legacy), legacy)
        _cache.update(sig=sig, cur=cur, all=allk)
        return cur, allk


def reset() -> None:
    with _lock:
        _cache.clear()


def is_enc(v) -> bool:
    return isinstance(v, str) and v.startswith(PREFIX + ".")


def enc(value: str | None, aad: str) -> str | None:
    if value is None or value == "" or is_enc(value):
        return value
    k, _ = keys()
    nonce = os.urandom(12)
    ct = AESGCM(k).encrypt(nonce, str(value).encode("utf-8"), aad.encode())
    return f"{PREFIX}.{kid(k)}.{base64.b64encode(nonce + ct).decode()}"


def dec(token: str | None, aad: str) -> str | None:
    if not is_enc(token):
        return token
    try:
        _, k_id, b64 = token.split(".", 2)
        key = keys()[1].get(k_id)
        if key is None:
            return None                       # ключ невідомий (не задано CORP_DATA_KEY_OLD) — значення недоступне
        raw = base64.b64decode(b64)
        return AESGCM(key).decrypt(raw[:12], raw[12:], aad.encode()).decode("utf-8")
    except Exception:  # noqa: BLE001 — пошкоджене значення не має валити сторінку
        return None


def member_aad(ext_id) -> str:
    return f"members:full_name:{ext_id or ''}"


def member_name(row) -> str:
    """ПІБ члена з рядка таблиці members (розшифровано; для пошкодженого/недоступного — порожньо)."""
    r = dict(row)
    return dec(r.get("full_name"), member_aad(r.get("ext_id"))) or ""


def blind(value: str, purpose: str = "name") -> str:
    """Сліпий індекс (HMAC-SHA256) для зіставлення без розшифрування."""
    k, _ = keys()
    sub = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=f"blind:{purpose}".encode()).derive(k)
    return hmac.new(sub, value.encode("utf-8"), hashlib.sha256).hexdigest()


def migrate(conn) -> int:
    """Шифрує ПІБ, що зберігалися відкрито (імпорт до 23.11.2026), і перешифровує на поточний ключ."""
    cur, _ = keys()
    ck = kid(cur)
    n = 0
    for r in conn.execute("SELECT id, ext_id, full_name FROM members WHERE full_name IS NOT NULL AND full_name<>''").fetchall():
        v = r["full_name"]
        if is_enc(v) and v.split(".", 2)[1] == ck:
            continue
        plain = dec(v, member_aad(r["ext_id"])) if is_enc(v) else v
        if plain is None:
            continue
        conn.execute("UPDATE members SET full_name=? WHERE id=?", (enc(plain, member_aad(r["ext_id"])), r["id"]))
        n += 1
    return n


def status(conn) -> dict:
    cur, allk = keys()
    rows = conn.execute("SELECT full_name FROM members WHERE full_name IS NOT NULL AND full_name<>''").fetchall()
    plain = sum(1 for r in rows if not is_enc(r["full_name"]))
    stale = sum(1 for r in rows if is_enc(r["full_name"]) and r["full_name"].split(".", 2)[1] != kid(cur))
    return {"algorithm": "AES-256-GCM", "key_id": kid(cur), "key_source": "CORP_DATA_KEY" if os.environ.get("CORP_DATA_KEY") else "data/keys/data.key",
            "old_key": len(allk) > 1, "records": len(rows), "plaintext": plain, "other_key": stale}
