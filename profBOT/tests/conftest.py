# Тести запускаються БЕЗ .env/.env.test: усе задається тут (жодних справжніх токенів).
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="profbot-test-")
os.environ.update({
    "PROFBOT_ENV_FILE": str(Path(_TMP) / "none.env"),
    "PROFBOT_MODE": "test",
    "BOT_TOKEN": "123456:TEST",
    "ADMIN_CHAT_ID": "-100111",
    "AID_CHAT_ID": "-100222",
    "COMPLAINTS_CHAT_ID": "-100333",
    "PROFBOT_DATA_DIR": str(Path(_TMP) / "data"),
    "REGISTRY_BACKEND": "local",
    "FINANCE_BACKEND": "local",
    "MONO_TOKEN": "test-token",
    "MONO_API_URL": "http://127.0.0.1:1",   # підміняється в тестах monobank
    "AI_ENABLED": "false",
    "BOT_ADMIN_IDS": "42",
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import database  # noqa: E402
database.init_db()
