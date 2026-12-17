"""Командний рядок strike-core.

  python -m strike_core serve                 — HTTP-сервіс (типовий режим у Docker)
  python -m strike_core render                — згенерувати конфігурації з .env (сервіс init)
  python -m strike_core sync [--force]        — синхронізувати з SPILKA зараз
  python -m strike_core regenerate EMAIL ...  — нові паролі вказаним особам (архів — поштою)
  python -m strike_core regenerate --all --confirm ТАК
  python -m strike_core status                — коротко про стан
  python -m strike_core notify --to EMAIL --text ТЕКСТ — повідомлення від бота Strike (нагляд за сервером)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "serve"
    if cmd == "serve":
        import uvicorn

        uvicorn.run("strike_core.app:app", host="0.0.0.0", port=int(os.environ.get("STRIKE_PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="*", log_level="info")
        return 0
    if cmd == "render":
        from .render import main as render

        render()
        return 0

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    from .app import Core

    async def run() -> int:
        core = Core()
        try:
            await core.mx.wait_ready(60)
            await core.mx.ensure_bot()
            if cmd == "sync":
                report = await core.sync(force="--force" in argv, actor="cli")
                print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
            elif cmd == "regenerate":
                d = await core.get_directory()
                emails = list(d.officials) if "--all" in argv else [a.lower() for a in argv[1:] if "@" in a]
                if "--all" in argv and "ТАК" not in argv:
                    print("Для нових паролів усім додайте: --confirm ТАК")
                    return 2
                print(json.dumps(await core.prov.regenerate(emails, d, actor="cli"), ensure_ascii=False, indent=1))
            elif cmd == "status":
                rows = core.db.q("SELECT name, user_id, active FROM accounts ORDER BY name")
                units = core.db.q("SELECT unit_id, name, active FROM units ORDER BY kind, name")
                print(f"Акаунтів: {sum(r['active'] for r in rows)} активних із {len(rows)}")
                for u in units:
                    print(f"  {'✓' if u['active'] else '×'} {u['unit_id']}: {u['name']}")
            elif cmd == "notify":
                to = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--to"]
                text = argv[argv.index("--text") + 1] if "--text" in argv[:-1] else ""
                if not to or not text.strip():
                    print("notify --to EMAIL --text ТЕКСТ")
                    return 2
                res = await core.notifier.send("Сервер dcentralized", {"to": to, "text": text, "ref": "server-health"}, [])
                print(json.dumps({"sent": len(res.get("sent") or []), "unknown": res.get("unknown")}, ensure_ascii=False))
            else:
                print(__doc__)
                return 2
        finally:
            await core.mx.close()
        return 0

    return asyncio.run(run())


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
