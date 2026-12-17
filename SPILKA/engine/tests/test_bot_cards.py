"""Картки комісій для profBOT з import/bot-cards/cards.json: лише порожні поля, той самий файл — один раз."""
import io
import json

from PIL import Image

from corp import botcontent, db


def _png(color) -> bytes:
    b = io.BytesIO()
    Image.new("RGBA", (64, 64), color).save(b, "PNG")
    return b.getvalue()


def _write(root, units: dict, images: dict):
    d = root / botcontent.CARDS_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / "cards.json").write_text(json.dumps({"units": units}, ensure_ascii=False), encoding="utf-8")
    for name, data in images.items():
        (d / name).write_bytes(data)


def test_import_fills_only_empty_cards_once(client, tmp_path):
    db.kv_set("bot_content", {})
    db.kv_set("bot_cards_import", None)
    botcontent.set_unit("06", "Текст, уже заданий у SPILKA", "director")
    _write(tmp_path, {
        "05": {"text": "​🛡 Опис КЗПС", "image": "kzps.png"},
        "06": {"text": "Новий опис КМЗ", "image": "kmz.png"},
        "02": {"text": "Профком — не комісія", "image": "profkom.png"},
        "09": {"text": "Опис ФЕК"},
        "77": {"text": "Такого підрозділу немає"},
        "10": {"text": "Опис РК", "image": "../outside.png"},
    }, {"kzps.png": _png("red"), "kmz.png": _png("teal"), "profkom.png": _png("orange")})
    (tmp_path / "outside.png").write_bytes(_png("blue"))

    res = botcontent.import_cards(tmp_path, actor="test")
    assert sorted(res["text"]) == ["05", "09", "10"]
    assert sorted(res["image"]) == ["05", "06"]
    assert "02" in res["skipped"] and "77" in res["skipped"] and "10:../outside.png" in res["skipped"]

    kzps = botcontent.unit_card("05")
    assert kzps["text"] == "🛡 Опис КЗПС"                       # без невидимого пробілу нульової ширини
    assert kzps["image"]["mime"] == "image/png"
    assert botcontent.unit_card("06")["text"] == "Текст, уже заданий у SPILKA"   # задане в SPILKA не перезаписано
    assert botcontent.unit_card("10").get("image") is None       # шлях за межі теки — не береться
    shown = {c["key"]: c for c in botcontent.commissions()}
    assert {"05", "06", "09", "10"} <= set(shown) and "02" not in shown

    # Голова очистила картку — повторний запуск з тим самим файлом її не повертає
    botcontent.set_unit("09", "", "director")
    assert botcontent.import_cards(tmp_path, actor="test") == {"text": [], "image": [], "skipped": []}
    assert botcontent.unit_card("09")["text"] == ""

    # змінений файл — знову лише в порожні поля
    _write(tmp_path, {"09": {"text": "Опис ФЕК, нова редакція"}, "05": {"text": "Інший опис КЗПС"}}, {})
    res = botcontent.import_cards(tmp_path, actor="test")
    assert res["text"] == ["09"]
    assert botcontent.unit_card("05")["text"] == "🛡 Опис КЗПС"


def test_import_without_folder_does_nothing(client, tmp_path):
    assert botcontent.import_cards(tmp_path) == {"text": [], "image": [], "skipped": []}
