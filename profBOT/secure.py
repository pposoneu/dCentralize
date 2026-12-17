# secure.py
# ==========================================
# Шифрування персональних даних у локальній базі бота
# (ПІБ, телефон, e-mail): AES-256-GCM, конверт "e1.<kid>.<b64>" — як у SPILKA.
# Ключ: BOT_DATA_KEY (base64, 32 байти) або файл <DATA_DIR>/keys/data.key,
# який створюється автоматично при першому запуску.
# ==========================================

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class FieldCipher:
    def __init__(self, key: bytes):
        if len(key) != 32:
            raise ValueError("ключ має бути 32 байти")
        self._aes = AESGCM(key)
        self._idx_key = hashlib.sha256(b"profbot-blind-index|" + key).digest()
        self.kid = hashlib.sha256(key).hexdigest()[:8]

    @classmethod
    def from_env_or_file(cls, env_value: str, key_file: Path) -> "FieldCipher":
        if env_value:
            return cls(base64.b64decode(env_value))
        if key_file.exists():
            return cls(base64.b64decode(key_file.read_text().strip()))
        key = os.urandom(32)
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key_file.write_text(base64.b64encode(key).decode())
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
        return cls(key)

    def encrypt(self, text: str | None) -> str:
        if text is None or text == "":
            return ""
        iv = os.urandom(12)
        ct = self._aes.encrypt(iv, text.encode(), self.kid.encode())
        return f"e1.{self.kid}.{base64.b64encode(iv + ct).decode()}"

    def decrypt(self, value: str | None) -> str:
        if not value:
            return ""
        if not value.startswith("e1."):
            return value  # старі незашифровані записи
        _, kid, b64 = value.split(".", 2)
        raw = base64.b64decode(b64)
        return self._aes.decrypt(raw[:12], raw[12:], kid.encode()).decode()

    def blind_index(self, kind: str, value: str) -> str:
        norm = normalize_for_index(kind, value)
        if not norm:
            return ""
        return hmac.new(self._idx_key, f"{kind}|{norm}".encode(), hashlib.sha256).hexdigest()


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 10 and digits.startswith("0"):
        digits = "38" + digits
    if len(digits) == 9:
        digits = "380" + digits
    return "+" + digits if digits else ""


def normalize_name(raw: str) -> str:
    """«Прізвище Ім'я» без регістру, апострофів і зайвих пробілів (по батькові ігнорується)."""
    text = (raw or "").lower().replace("’", "'").replace("ʼ", "'").replace("`", "'")
    text = re.sub(r"[^a-zа-яіїєґ' -]", " ", text)
    parts = [p.replace("'", "") for p in text.split() if p]
    return " ".join(parts[:2])


def normalize_for_index(kind: str, value: str) -> str:
    if kind == "phone":
        return normalize_phone(value)
    if kind == "email":
        return (value or "").strip().lower()
    if kind == "name":
        return normalize_name(value)
    if kind == "group":
        return re.sub(r"\s+", "", (value or "").lower())
    return (value or "").strip()
