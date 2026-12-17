"""Тестовий клієнт каналу dcentralized link v1 для вікі (як PPOSwiki sync/sync.py): один постійний ключ на процес."""
from corp import linkproto as lp

_STATIC = lp.new_private()


def call(client, query: dict, token: str = "wiki-test-token-0123456789", channel: str = "spilka->wiki", static=None):
    """Повертає (відповідь HTTP, розшифровані дані або None)."""
    body, st = lp.client_request(channel, lp.derived_secret(token, channel), static or _STATIC, query)
    r = client.post("/api/link/wiki", json=body)
    return r, (lp.client_open(st, r.json(), None)[0] if r.status_code == 200 else None)
