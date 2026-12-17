"""Допоміжне: паролі, localpart, підписи запитів, сесійні токени."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import string
import time
import unicodedata

# Повний набір друкованих символів ASCII (94): A-Z a-z 0-9 і всі спецсимволи.
LOWER = string.ascii_lowercase
UPPER = string.ascii_uppercase
DIGITS = string.digits
SYMBOLS = "".join(chr(c) for c in range(33, 127) if not chr(c).isalnum())
ALPHABET = LOWER + UPPER + DIGITS + SYMBOLS


def generate_password(length: int = 127) -> str:
    """Криптостійкий пароль максимальної складності: усі 94 друковані символи ASCII,
    щонайменше по одному з кожного класу. 127 символів ≈ 832 біти ентропії."""
    if length < 4:
        raise ValueError("length < 4")
    rnd = secrets.SystemRandom()
    chars = [secrets.choice(LOWER), secrets.choice(UPPER), secrets.choice(DIGITS), secrets.choice(SYMBOLS)]
    chars += [secrets.choice(ALPHABET) for _ in range(length - 4)]
    rnd.shuffle(chars)
    return "".join(chars)


_TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ie", "ж": "zh", "з": "z",
    "и": "y", "і": "i", "ї": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "shch", "ь": "", "ю": "iu", "я": "ia", "ё": "e", "ы": "y", "э": "e", "ъ": "", "'": "", "’": "",
})


def localpart_from_email(email: str) -> str:
    """comitee@pposoneu.org -> comitee. Лише символи, дозволені специфікацією Matrix."""
    local = email.split("@", 1)[0].lower().translate(_TRANSLIT)
    local = unicodedata.normalize("NFKD", local).encode("ascii", "ignore").decode()
    local = re.sub(r"[^a-z0-9._=\-/]", "_", local).strip("._-/")
    return local[:64] or "user"


def localpart_candidates(email: str):
    base = localpart_from_email(email)
    yield base
    domain = email.split("@", 1)[1].split(".")[0].lower() if "@" in email else ""
    domain = re.sub(r"[^a-z0-9]", "", domain)
    if domain:
        yield f"{base}.{domain}"
    for i in range(2, 100):
        yield f"{base}{i}"


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


# ---------- Підпис запитів між SPILKA і Strike ----------

def sign(secret: str, method: str, path: str, body: bytes, ts: int | None = None, nonce: str = "") -> tuple[str, str]:
    """Повертає (timestamp, signature). Підписується рядок "<ts>.<METHOD>.<path>." + тіло
    (з nonce: "<ts>.<nonce>.<METHOD>.<path>." + тіло). path — шлях без хоста і query,
    напр. "/strike/api/sync" або "/api/strike/directory"."""
    ts = int(ts if ts is not None else time.time())
    prefix = f"{ts}.{nonce}." if nonce else f"{ts}."
    msg = f"{prefix}{method.upper()}.{path}.".encode() + (body or b"")
    sig = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    return str(ts), sig


def signed_headers(secret: str, method: str, path: str, body: bytes = b"") -> dict[str, str]:
    nonce = secrets.token_hex(8)
    ts, sig = sign(secret, method, path, body, nonce=nonce)
    return {"X-Strike-Timestamp": ts, "X-Strike-Nonce": nonce, "X-Strike-Signature": sig}


class ReplayGuard:
    def __init__(self, window: int = 300):
        self.window = window
        self._seen: dict[str, float] = {}

    def check(self, secret: str, method: str, path: str, body: bytes, ts: str, sig: str, nonce: str = "") -> bool:
        try:
            t = int(ts)
        except (TypeError, ValueError):
            return False
        now = time.time()
        if abs(now - t) > self.window:
            return False
        _, expected = sign(secret, method, path, body, t, nonce)
        if not hmac.compare_digest(expected, sig or ""):
            return False
        for k, v in list(self._seen.items()):
            if now - v > self.window * 2:
                del self._seen[k]
        if sig in self._seen:
            return False
        self._seen[sig] = now
        return True


# ---------- Сесійні токени віджета ----------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def make_session(secret: str, user_id: str, ttl: int = 12 * 3600) -> str:
    payload = _b64(json.dumps({"sub": user_id, "exp": int(time.time()) + ttl}).encode())
    sig = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
    return f"{payload}.{sig}"


def read_session(secret: str, token: str) -> str | None:
    try:
        payload, sig = token.split(".", 1)
        expected = _b64(hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(expected, sig):
            return None
        data = json.loads(_unb64(payload))
        if data.get("exp", 0) < time.time():
            return None
        return data.get("sub")
    except Exception:
        return None


def jwt_hs256(secret: str, claims: dict) -> str:
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(claims, separators=(",", ":")).encode())
    sig = _b64(hmac.new(secret.encode(), f"{header}.{body}".encode(), hashlib.sha256).digest())
    return f"{header}.{body}.{sig}"


def livekit_room_alias(room_id: str, slot_id: str = "m.call#room") -> str:
    """Як lk-jwt-service (MSC4195): base64 без доповнення від SHA-256(JSON ["room", "slot"])."""
    data = json.dumps([room_id, slot_id], separators=(",", ":"), ensure_ascii=False).encode()
    return base64.b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")


def short_hash(*parts: str, n: int = 10) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:n]
