"""Нові назви модулів (26.11.2026): ключі каналів і локальна імітація реєстру під попередніми назвами переймаються."""
from botapi import BotApiClient


def test_link_keys_adopted(tmp_path):
    (tmp_path / "link_profdoc.key").write_text("KEY")
    (tmp_path / "link_profdoc_server.pub").write_text("PUB")
    c = BotApiClient("http://x", "", channel="profbot->spilka", keys_dir=tmp_path, name="spilka")
    assert c.key_file.read_text() == "KEY" and c.pin_file.read_text() == "PUB"
    assert not (tmp_path / "link_profdoc.key").exists() and not (tmp_path / "link_profdoc_server.pub").exists()


def test_local_registry_files_adopted(tmp_path):
    from registry import LocalRegistry
    (tmp_path / "local_profdoc").mkdir()
    (tmp_path / "local_profdoc" / "marker").write_text("1")
    r = LocalRegistry(data_dir=tmp_path)
    assert (r.dir / "marker").read_text() == "1" and not (tmp_path / "local_profdoc").exists()
