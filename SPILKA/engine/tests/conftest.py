import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp(prefix="spilka-test-")
os.environ.update({"CORP_DATA_DIR": _tmp, "CORP_ENGINE_SECRET": "test-secret", "CORP_SCHEDULER": "0",
                   "AI_PROVIDER": "none", "CORP_TEMPLATES_DIR": str(ROOT / "templates"), "CORP_SHARED_DIR": _tmp + "/shared",
                   "PAPERLESS_URL": "http://localhost:8000"})

from corp import config  # noqa: E402

config.reload()


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from corp import api, db
    db.reset_connection()
    with TestClient(api.app) as c:
        yield c


DIRECTOR = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "comitee@pposoneu.org", "X-Corp-User-Superuser": "1",
            "X-Corp-User-Name": "%D0%86%D0%B2%D0%B0%D0%BD%20%D0%A1%D1%83%D1%88%D0%BA%D0%BE%D0%B2"}
EDITOR = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "events@pposoneu.org", "X-Corp-User-Can-Add": "1",
          "X-Corp-User-Name": "%D0%9E%D0%BB%D1%8C%D0%B3%D0%B0%20%D0%A8%D0%B5%D0%BB%D0%B5%D0%BF%D0%B0%D0%BB%D0%BE"}
MEMBER = EDITOR                     # член профкому (events@ — скринька КМЗ із «Налаштувань ППОС»)
GUEST = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "student@example.com", "X-Corp-User-Id": "41",
         "X-Corp-User-Name": "%D0%9F%D0%B5%D1%82%D1%80%D0%BE%20%D0%A1%D1%82%D1%83%D0%B4%D0%B5%D0%BD%D1%82"}
GUEST2 = {"X-Corp-Secret": "test-secret", "X-Corp-User-Email": "other@example.com", "X-Corp-User-Id": "42"}
