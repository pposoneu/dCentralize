import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Справжні виписка Ощадбанку й журнал інвентаря (VNESOK/import/) — дані організації, у git їх немає (.gitignore).
# Тести, яким вони потрібні, без них пропускаються (наприклад, у GitHub Actions); локально — виконуються.
IMPORT_DIR = Path(os.environ.get("CORP_TEST_IMPORT_DIR") or ROOT.parent / "import")
REAL_DATA = {"import_oschad": IMPORT_DIR / "oschad", "import_initial": IMPORT_DIR / "inventory"}


def _present(folder: Path) -> bool:
    return folder.is_dir() and any(folder.glob("*.xls*"))


def pytest_collection_modifyitems(config, items):
    import inspect
    missing = [k for k, v in REAL_DATA.items() if not _present(v)]
    if not missing:
        return
    needs = set(missing)                       # + допоміжні функції модулів, що їх викликають (_load тощо)
    for mod in {item.module for item in items if getattr(item, "module", None)}:
        for name, fn in inspect.getmembers(mod, inspect.isfunction):
            if name.startswith("_") and fn.__module__ == mod.__name__:
                try:
                    if any(k in inspect.getsource(fn) for k in missing):
                        needs.add(name + "(")
                except (OSError, TypeError):
                    pass
    for item in items:
        try:
            src = inspect.getsource(item.function)
        except (OSError, TypeError, AttributeError):
            continue
        if any(k in src for k in needs):
            item.add_marker(pytest.mark.skip(reason="немає справжніх даних у VNESOK/import/ (не зберігаються в git)"))


@pytest.fixture()
def env(monkeypatch):
    tmp = Path(tempfile.mkdtemp(prefix="corp_test_"))
    monkeypatch.setenv("CORP_DATA_DIR", str(tmp))
    monkeypatch.setenv("FIREFLY_INTERNAL_URL", "fake")
    monkeypatch.setenv("CORP_ENGINE_SECRET", "test-secret")
    monkeypatch.setenv("CORP_IMPORT_DIR", str(IMPORT_DIR))
    monkeypatch.setenv("CORP_SCHEDULER", "0")
    monkeypatch.setenv("AI_PROVIDER", "none")
    from corp import config, db, firefly
    config.reload()
    db.reset_connection()
    db.connect()
    firefly.set_client(None)
    yield tmp
    db.reset_connection()
    shutil.rmtree(tmp, ignore_errors=True)
