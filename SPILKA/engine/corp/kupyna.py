"""ДСТУ 7564:2014 «Купина» — геш-функція (варіант 256 біт).

Потрібна для monoКЕП: monobank приймає геш документа в HEX, обчислений за
ДСТУ 7564 (hashType = "Dstu256"). Порт еталонної реалізації на T-таблицях;
перевіряється еталонними тестовими векторами (див. tests/test_kupyna.py).
"""
from __future__ import annotations

from .kupyna_tables import MDS, SBOXES

_ROWS = 8
_COLS = 8          # стан 512 біт для геш-коду <= 256 біт
_ROUNDS = 10
_NBYTES = 64
_MASK64 = (1 << 64) - 1


def _gf_mul(x: int, y: int) -> int:
    r = 0
    for _ in range(8):
        if y & 1:
            r ^= x
        hbit = x & 0x80
        x = (x << 1) & 0xFF
        if hbit:
            x ^= 0x1D  # x^8 + x^4 + x^3 + x^2 + 1 (0x11D) без старшого біта
        y >>= 1
    return r


def _build_t_tables() -> list[list[int]]:
    tables = []
    for b in range(_ROWS):
        sbox = SBOXES[b % 4]
        tb = []
        for v in range(256):
            s = sbox[v]
            word = 0
            for row in range(_ROWS):
                word |= _gf_mul(s, MDS[row][b]) << (8 * row)
            tb.append(word)
        tables.append(tb)
    return tables


_T = _build_t_tables()


def _round(cols: list[int]) -> list[int]:
    """SubBytes + ShiftBytes + MixColumns для стану 8x8 (стовпці — 64-бітні слова)."""
    t0, t1, t2, t3, t4, t5, t6, t7 = _T
    out = []
    for j in range(_COLS):
        out.append(
            t0[cols[j] & 0xFF]
            ^ t1[(cols[(j - 1) % 8] >> 8) & 0xFF]
            ^ t2[(cols[(j - 2) % 8] >> 16) & 0xFF]
            ^ t3[(cols[(j - 3) % 8] >> 24) & 0xFF]
            ^ t4[(cols[(j - 4) % 8] >> 32) & 0xFF]
            ^ t5[(cols[(j - 5) % 8] >> 40) & 0xFF]
            ^ t6[(cols[(j - 6) % 8] >> 48) & 0xFF]
            ^ t7[(cols[(j - 7) % 8] >> 56) & 0xFF]
        )
    return out


def _p(cols: list[int]) -> list[int]:
    for r in range(_ROUNDS):
        cols = [c ^ ((i << 4) ^ r) for i, c in enumerate(cols)]
        cols = _round(cols)
    return cols


def _q(cols: list[int]) -> list[int]:
    for r in range(_ROUNDS):
        cols = [
            (c + (0x00F0F0F0F0F0F0F3 ^ ((((_COLS - j - 1) * 0x10) ^ r) << 56))) & _MASK64
            for j, c in enumerate(cols)
        ]
        cols = _round(cols)
    return cols


def _block(data: bytes, off: int) -> list[int]:
    return [int.from_bytes(data[off + 8 * j: off + 8 * j + 8], "little") for j in range(_COLS)]


def kupyna256(data: bytes) -> bytes:
    """Повертає 32-байтовий геш ДСТУ 7564:2014 (Купина-256)."""
    nbits = len(data) * 8
    zero_bits = (-nbits - 97) % (_NBYTES * 8)
    pad = b"\x80" + b"\x00" * (zero_bits // 8) + nbits.to_bytes(12, "little")
    msg = bytes(data) + pad
    assert len(msg) % _NBYTES == 0
    state = [0] * _COLS
    state[0] = _NBYTES  # state[0][0] = nbytes
    for off in range(0, len(msg), _NBYTES):
        m = _block(msg, off)
        p = _p([s ^ x for s, x in zip(state, m)])
        q = _q(m)
        state = [s ^ a ^ b for s, a, b in zip(state, p, q)]
    p = _p(list(state))
    state = [s ^ a for s, a in zip(state, p)]
    raw = b"".join(c.to_bytes(8, "little") for c in state)
    return raw[_NBYTES - 32:]


def kupyna256_hex(data: bytes) -> str:
    return kupyna256(data).hex().upper()
