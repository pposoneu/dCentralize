"""dcentralized link v1 — захищений канал між модулями (SPILKA → VNESOK: реєстр членів).

Файл самодостатній (лише стандартна бібліотека + `cryptography`) і однаковий в обох модулях:
VNESOK викликає ``client_request`` / ``client_open``, SPILKA — ``serve``.

Захист (незалежно від транспорту; навіть відкритий HTTP усередині мережі Docker нічого не розкриває):

* **Взаємна автентифікація.** Кожен модуль має постійну пару ключів X25519 (зберігається у його томі
  даних, 0600). Публічні ключі закріплюються: явно в .env (``*_LINK_PUBKEY``) або під час першого обміну,
  який можливий лише зі спільним секретом (TOFU + PSK). Підміна ключа надалі — відмова.
* **Спільний секрет (PSK).** Однаковий ``*_LINK_SECRET`` в обох .env: ним підписано запит (HMAC-SHA256) і
  його ж підмішано як сіль у HKDF ключа відповіді — без PSK неможливо ні запитати, ні прочитати.
* **Пряма секретність.** На кожен обмін обидві сторони генерують одноразові ключі X25519; ключ шифрування
  відповіді = HKDF-SHA256(salt=PSK, ikm = DH(eₛ,e꜀) ‖ DH(eₛ,s꜀) ‖ DH(sₛ,e꜀), info = протокол ‖ канал ‖ хеш
  стенограми). Компрометація постійних ключів і PSK у майбутньому не розкриває попередні відповіді.
* **Шифрування.** AES-256-GCM; AAD = хеш стенограми (запит ‖ ключі сервера), тож відповідь не можна
  підставити до іншого запиту. Відкритий текст стискається й доповнюється до кратного 4 КіБ (приховує розмір).
* **Повтори.** Мітка часу ±300 с + одноразовий nonce (сервер пам'ятає використані до завершення вікна).
* **Зашифрований запит (з 25.11.2026, profBOT).** Якщо клієнт уже знає (закріпив) ключ сервера, запит
  передається не відкритим полем ``q``, а полем ``qe``: AES-256-GCM ключем HKDF-SHA256(salt=PSK,
  ikm = DH(e꜀,sₛ) ‖ DH(s꜀,sₛ), info = протокол ‖ канал ‖ хеш заголовка запиту); AAD = заголовок запиту ‖ ключ
  сервера. Так персональні дані в запиті (ПІБ, телефон, файли заяв) теж не передаються відкрито. Сервер може
  вимагати зашифрований запит (``require_sealed``). Старі клієнти (wiki-sync, VNESOK) працюють без змін.
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import os
import struct
import time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PROTO = "dcentralized-link/v1"
WINDOW = 300            # секунд
PAD = 4096


class LinkError(Exception):
    """Помилка каналу (текст безпечний для журналу: без ключів і даних)."""


# ------------------------------------------------------------------ утиліти
def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    return base64.b64decode(s + "=" * (-len(s) % 4))


def canon(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def psk_bytes(secret: str) -> bytes:
    s = (secret or "").strip()
    if len(s) < 32:
        raise LinkError("Спільний секрет каналу закороткий (потрібно щонайменше 32 символи)")
    return hashlib.sha256(b"dcentralized-link/psk:" + s.encode()).digest()


def derived_secret(base: str, channel: str) -> str:
    """Спільний секрет каналу, виведений зі спільного службового секрету модулів (VNESOK CORP_ENGINE_SECRET =
    SPILKA VNESOK_ENGINE_SECRET), — коли окремий *_LINK_SECRET не задано. Окрема мітка каналу: значення
    службового секрету напряму в каналі не використовується."""
    base = (base or "").strip()
    if len(base) < 16:
        return ""
    return hmac.new(base.encode(), f"{PROTO}/derived-psk|{channel}".encode(), hashlib.sha256).hexdigest()


def new_private() -> X25519PrivateKey:
    return X25519PrivateKey.generate()


def private_to_text(k: X25519PrivateKey) -> str:
    return b64e(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))


def private_from_text(t: str) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(b64d(t.strip()))


def pub_raw(k) -> bytes:
    pk = k.public_key() if isinstance(k, X25519PrivateKey) else k
    return pk.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def fingerprint(pub: bytes | str) -> str:
    raw = b64d(pub) if isinstance(pub, str) else pub
    h = hashlib.sha256(b"dcentralized-link/fp:" + raw).hexdigest()[:24].upper()
    return " ".join(h[i:i + 4] for i in range(0, len(h), 4))


def load_or_create_key(path) -> X25519PrivateKey:
    from pathlib import Path
    p = Path(path)
    if p.exists():
        return private_from_text(p.read_text())
    p.parent.mkdir(parents=True, exist_ok=True)
    k = new_private()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(private_to_text(k))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)
    return k


def _mac_key(psk: bytes, channel: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=psk, info=f"{PROTO}/req-mac|{channel}".encode()).derive(b"mac")


def _transcript(req: dict, s_static: bytes, s_eph: bytes) -> bytes:
    return hashlib.sha256(canon(req) + s_static + s_eph).digest()


def _req_head(req: dict, s_static: bytes) -> bytes:
    """Заголовок запиту (без вмісту) ‖ ключ сервера — AAD і контекст ключа зашифрованого запиту."""
    return canon({k: req[k] for k in ("v", "proto", "ch", "ts", "nonce", "c_s", "c_e")}) + s_static


def _req_key(psk: bytes, channel: str, head: bytes, ikm: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=psk,
                info=f"{PROTO}/req|{channel}|".encode() + hashlib.sha256(head).digest()).derive(ikm)


def _resp_key(psk: bytes, channel: str, th: bytes, ikm: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=psk, info=f"{PROTO}/resp|{channel}|".encode() + th).derive(ikm)


def _pad(data: bytes) -> bytes:
    body = struct.pack(">I", len(data)) + data
    return body + os.urandom((-len(body)) % PAD)


def _unpad(data: bytes) -> bytes:
    (n,) = struct.unpack(">I", data[:4])
    if n > len(data) - 4:
        raise LinkError("Пошкоджене доповнення")
    return data[4:4 + n]


# ------------------------------------------------------------------ клієнт (VNESOK)
def client_request(channel: str, secret: str, static: X25519PrivateKey, query: dict | None = None,
                   server_pub: bytes | None = None) -> tuple[dict, dict]:
    """Повертає (тіло запиту для POST, стан для client_open).

    server_pub — закріплений ключ сервера: тоді запит шифрується (поле qe) і читається лише цим сервером."""
    psk = psk_bytes(secret)
    eph = new_private()
    req = {"v": 1, "proto": PROTO, "ch": channel, "ts": int(time.time()), "nonce": b64e(os.urandom(16)),
           "c_s": b64e(pub_raw(static)), "c_e": b64e(pub_raw(eph))}
    if server_pub is not None:
        spub = X25519PublicKey.from_public_bytes(server_pub)
        head = _req_head(req, server_pub)
        key = _req_key(psk, channel, head, eph.exchange(spub) + static.exchange(spub))
        n = os.urandom(12)
        req["qe"] = b64e(n + AESGCM(key).encrypt(n, _pad(gzip.compress(canon(query or {}), mtime=0)), head))
    else:
        req["q"] = query or {}
    mac = hmac.new(_mac_key(psk, channel), canon(req), hashlib.sha256).digest()
    return {"req": req, "mac": b64e(mac)}, {"req": req, "eph": eph, "static": static, "psk": psk, "channel": channel}


def client_open(state: dict, resp: dict, pinned_server: bytes | None) -> tuple[dict, bytes]:
    """Розшифровує відповідь. Повертає (дані, публічний ключ сервера) — ключ варто закріпити після першого обміну."""
    try:
        s_s, s_e = b64d(resp["s_s"]), b64d(resp["s_e"])
        nonce, ct = b64d(resp["n"]), b64d(resp["ct"])
    except Exception as e:  # noqa: BLE001
        raise LinkError("Відповідь не відповідає протоколу") from e
    if resp.get("v") != 1:
        raise LinkError("Невідома версія протоколу у відповіді")
    if pinned_server is not None and not hmac.compare_digest(pinned_server, s_s):
        raise LinkError("Ключ сервера не збігається із закріпленим — можлива підміна; обмін зупинено")
    eph: X25519PrivateKey = state["eph"]
    stat: X25519PrivateKey = state["static"]
    spub_s, spub_e = X25519PublicKey.from_public_bytes(s_s), X25519PublicKey.from_public_bytes(s_e)
    ikm = eph.exchange(spub_e) + stat.exchange(spub_e) + eph.exchange(spub_s)
    th = _transcript(state["req"], s_s, s_e)
    key = _resp_key(state["psk"], state["channel"], th, ikm)
    try:
        pt = AESGCM(key).decrypt(nonce, ct, th)
    except Exception as e:  # noqa: BLE001
        raise LinkError("Відповідь не пройшла перевірку цілісності (інший секрет, ключ або підміна)") from e
    data = json.loads(gzip.decompress(_unpad(pt)).decode("utf-8"))
    if data.get("ch") != state["channel"] or data.get("req_nonce") != state["req"]["nonce"]:
        raise LinkError("Відповідь не належить до цього запиту")
    return data, s_s


# ------------------------------------------------------------------ сервер (SPILKA)
class NonceStore:
    """Пам'ять використаних nonce (у процесі). Для кількох процесів — передайте власну реалізацію з методом seen()."""

    def __init__(self) -> None:
        self._d: dict[str, float] = {}

    def seen(self, nonce: str, now: float) -> bool:
        for k in [k for k, t in self._d.items() if t < now - 2 * WINDOW]:
            self._d.pop(k, None)
        if nonce in self._d:
            return True
        self._d[nonce] = now
        return False


def serve(body: dict, channel: str, secret: str, static: X25519PrivateKey, pinned_client: bytes | None,
          payload_fn, nonces: NonceStore, now: float | None = None, require_sealed=False) -> tuple[dict, bytes]:
    """Перевіряє запит і повертає (зашифрована відповідь, публічний ключ клієнта для закріплення).

    payload_fn(query: dict) -> dict — дані для передачі (лише потрібні отримувачу поля).
    require_sealed — True або функція(query) -> bool: відкритий (не зашифрований) запит відхиляється."""
    now = time.time() if now is None else now
    psk = psk_bytes(secret)
    try:
        req, mac = body["req"], b64d(body["mac"])
        c_s, c_e = b64d(req["c_s"]), b64d(req["c_e"])
    except Exception as e:  # noqa: BLE001
        raise LinkError("Запит не відповідає протоколу") from e
    if req.get("v") != 1 or req.get("proto") != PROTO or req.get("ch") != channel:
        raise LinkError("Невідомий канал або версія")
    if not hmac.compare_digest(mac, hmac.new(_mac_key(psk, channel), canon(req), hashlib.sha256).digest()):
        raise LinkError("Підпис запиту невірний")
    if abs(now - int(req.get("ts", 0))) > WINDOW:
        raise LinkError("Запит прострочено (перевірте годинник)")
    if nonces.seen(str(req.get("nonce")), now):
        raise LinkError("Повтор запиту")
    if pinned_client is not None and not hmac.compare_digest(pinned_client, c_s):
        raise LinkError("Ключ клієнта не збігається із закріпленим")
    s_s = pub_raw(static)
    if "qe" in req:
        try:
            raw = b64d(req["qe"])
            head = _req_head(req, s_s)
            cpub_s0, cpub_e0 = X25519PublicKey.from_public_bytes(c_s), X25519PublicKey.from_public_bytes(c_e)
            qkey = _req_key(psk, channel, head, static.exchange(cpub_e0) + static.exchange(cpub_s0))
            query = json.loads(gzip.decompress(_unpad(AESGCM(qkey).decrypt(raw[:12], raw[12:], head))).decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            raise LinkError("Зашифрований запит не розшифровано (інший ключ сервера — перевірте закріплений ключ)") from e
    else:
        query = req.get("q") or {}
        need = require_sealed(query) if callable(require_sealed) else bool(require_sealed)
        if need:
            raise LinkError("Цей запит дозволено лише зашифрованим")
    eph = new_private()
    s_e = pub_raw(eph)
    cpub_s, cpub_e = X25519PublicKey.from_public_bytes(c_s), X25519PublicKey.from_public_bytes(c_e)
    ikm = eph.exchange(cpub_e) + eph.exchange(cpub_s) + static.exchange(cpub_e)
    th = _transcript(req, s_s, s_e)
    key = _resp_key(psk, channel, th, ikm)
    data = dict(payload_fn(query))
    data.update(ch=channel, req_nonce=req["nonce"], sent_at=int(now))
    pt = _pad(gzip.compress(canon(data), mtime=0))
    nonce = os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, pt, th)
    return {"v": 1, "s_s": b64e(s_s), "s_e": b64e(s_e), "n": b64e(nonce), "ct": b64e(ct)}, c_s
