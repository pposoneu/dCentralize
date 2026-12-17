"""Шифрування персональних даних SPILKA (реєстр членів Профспілки, дані з Телеграм-бота profBOT).

Шари захисту
  1. Ключ даних — 32 випадкові байти: CORP_DATA_KEY (base64) у .env або файл <CORP_DATA_DIR>/keys/data.key, який
     рушій створює сам (права 0600). Ключ ніколи не потрапляє до бази даних, журналів чи відповідей API.
  2. Похідні ключі (HKDF-SHA256): окремо для шифрування (AES-256-GCM) і для «сліпих індексів» (HMAC-SHA256) —
     пошук за Telegram ID, e-mail чи ПІБ без розшифрування бази.
  3. Конверт значення «e1.<kid>.<base64url(nonce‖шифротекст‖тег)>» з AAD «<таблиця>:<uid запису>:<поле>»:
     зашифроване значення не можна непомітно перенести в інший запис чи поле.
  4. Ротація: новий ключ — у CORP_DATA_KEY, попередні — у CORP_DATA_KEY_OLD (через кому); rewrap() у members
     переписує всі конверти новим ключем. Ідентифікатор ключа (kid) — перші 8 символів SHA-256 від ключа.
  5. Транспортний шар для profBOT: бот шифрує дані відкритим ключем рушія (X25519 + HKDF + AES-256-GCM,
     «sealed box»), тож вони не читаються ні в мережі, ні в журналах проміжних сервісів — див. open_sealed().

Наступні шари (за потреби profBOT) додаються як нові версії конверта («e2.…»): decrypt() розпізнає версію,
encrypt() завжди пише найновішу.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import threading
import unicodedata
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import config

log = logging.getLogger("corp.crypto")
_lock = threading.Lock()
_keys: dict | None = None
VERSION = "e1"
SEALED_INFO = b"spilka/profbot/sealed/v1"


class CryptoError(RuntimeError):
    pass


def _b64d(s: str) -> bytes:
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)) if ("-" in s or "_" in s) else base64.b64decode(s + "=" * (-len(s) % 4))


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _hkdf(master: bytes, info: bytes, n: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=b"SPILKA/PPOS-ONEU", info=info).derive(master)


def key_file() -> Path:
    return config.settings.data_dir / "keys" / "data.key"


def _load_master() -> tuple[bytes, str]:
    env = os.environ.get("CORP_DATA_KEY", "").strip().strip('"').strip("'")
    if env:
        try:
            k = _b64d(env)
        except Exception as e:  # noqa: BLE001
            raise CryptoError("CORP_DATA_KEY: очікується 32 байти в base64") from e
        if len(k) != 32:
            raise CryptoError("CORP_DATA_KEY: очікується рівно 32 байти (base64 від 32 випадкових байтів)")
        return k, "env"
    f = key_file()
    if f.exists():
        k = _b64d(f.read_text().strip())
        if len(k) != 32:
            raise CryptoError(f"{f}: пошкоджений ключ даних")
        return k, "file"
    f.parent.mkdir(parents=True, exist_ok=True)
    k = os.urandom(32)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(base64.b64encode(k).decode() + "\n")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(f)
    log.warning("Створено ключ шифрування персональних даних %s — збережіть його резервну копію окремо від бази "
                "(або перенесіть у CORP_DATA_KEY у .env)", f)
    return k, "file"


def _kid(master: bytes) -> str:
    return hashlib.sha256(b"kid:" + master).hexdigest()[:8]


def keys() -> dict:
    global _keys
    with _lock:
        if _keys is None:
            master, source = _load_master()
            old = []
            for s in os.environ.get("CORP_DATA_KEY_OLD", "").split(","):
                s = s.strip().strip('"').strip("'")
                if s:
                    k = _b64d(s)
                    if len(k) == 32:
                        old.append(k)
            ring = {}
            for m in [master, *old]:
                ring[_kid(m)] = AESGCM(_hkdf(m, b"enc/v1"))
            _keys = {"kid": _kid(master), "ring": ring, "idx": _hkdf(master, b"idx/v1"), "source": source,
                     "old": len(old)}
        return _keys


def reset() -> None:
    """Скинути кеш ключів (тести, ротація)."""
    global _keys
    with _lock:
        _keys = None


def info() -> dict:
    k = keys()
    return {"kid": k["kid"], "source": k["source"], "old_keys": k["old"], "cipher": "AES-256-GCM",
            "index": "HMAC-SHA256", "envelope": VERSION}


def encrypt(value: str | None, aad: str) -> str | None:
    if value is None or value == "":
        return None
    k = keys()
    nonce = os.urandom(12)
    ct = k["ring"][k["kid"]].encrypt(nonce, value.encode("utf-8"), aad.encode("utf-8"))
    return f"{VERSION}.{k['kid']}.{_b64e(nonce + ct)}"


def decrypt(token: str | None, aad: str) -> str | None:
    if not token:
        return None
    try:
        ver, kid, body = token.split(".", 2)
    except ValueError as e:
        raise CryptoError("Невідомий формат зашифрованого значення") from e
    if ver != VERSION:
        raise CryptoError(f"Невідома версія конверта {ver}")
    k = keys()
    aes = k["ring"].get(kid)
    if aes is None:
        raise CryptoError(f"Немає ключа {kid} (додайте попередній ключ у CORP_DATA_KEY_OLD)")
    raw = _b64d(body)
    return aes.decrypt(raw[:12], raw[12:], aad.encode("utf-8")).decode("utf-8")


def needs_rewrap(token: str | None) -> bool:
    return bool(token) and token.split(".", 2)[1] != keys()["kid"]


def norm(value: str) -> str:
    s = unicodedata.normalize("NFC", value or "").lower()
    for a in ("ʼ", "’", "'", "`", "‘", "ʹ"):
        s = s.replace(a, "")
    return " ".join(s.replace("ё", "е").split())


def blind(value: str | None, kind: str) -> str | None:
    """Сліпий індекс: однаковий для однакових значень, не розкриває значення без ключа."""
    if not value:
        return None
    v = norm(value)
    if not v:
        return None
    return hmac.new(keys()["idx"], f"{kind}:{v}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]


# ------------------------------------------------------------------ транспортний шар profBOT (sealed box)
def _transport_file() -> Path:
    return config.settings.data_dir / "keys" / "transport_x25519.pem"


def transport_private() -> X25519PrivateKey:
    f = _transport_file()
    if f.exists():
        return serialization.load_pem_private_key(f.read_bytes(), password=None)  # type: ignore[return-value]
    f.parent.mkdir(parents=True, exist_ok=True)
    k = X25519PrivateKey.generate()
    f.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    return k


def transport_public_b64() -> str:
    pub = transport_private().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(pub).decode()


def seal(data: bytes, public_b64: str) -> str:
    """Зашифрувати для власника відкритого ключа (так робитиме profBOT; тут — для тестів і довідки)."""
    peer = X25519PublicKey.from_public_bytes(base64.b64decode(public_b64))
    eph = X25519PrivateKey.generate()
    shared = eph.exchange(peer)
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key = _hkdf(shared + eph_pub, SEALED_INFO)
    nonce = os.urandom(12)
    return base64.b64encode(eph_pub + nonce + AESGCM(key).encrypt(nonce, data, SEALED_INFO)).decode()


def open_sealed(blob_b64: str) -> bytes:
    raw = base64.b64decode(blob_b64)
    if len(raw) < 32 + 12 + 16:
        raise CryptoError("Пошкоджений зашифрований пакет")
    eph_pub, nonce, ct = raw[:32], raw[32:44], raw[44:]
    shared = transport_private().exchange(X25519PublicKey.from_public_bytes(eph_pub))
    key = _hkdf(shared + eph_pub, SEALED_INFO)
    try:
        return AESGCM(key).decrypt(nonce, ct, SEALED_INFO)
    except Exception as e:  # noqa: BLE001
        raise CryptoError("Не вдалося розшифрувати пакет profBOT") from e
