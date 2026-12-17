"""Розбір сайту ОНЕУ і стрічки Telegram (фрагменти реальної верстки станом на 19.11.2026)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "builder"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources  # noqa: E402

ONEU = '''<div class="vc_row wpb_row vc_inner vc_row-fluid"><div class="wpb_column vc_column_container vc_col-sm-3"><div class="vc_column-inner "><div class="wpb_wrapper">
<div class="wpb_single_image wpb_content_element vc_align_center"><figure class="wpb_wrapper vc_figure">
<div class="vc_single_image-wrapper   vc_box_border_grey"><img decoding="async" width="886" height="1280" src="https://oneu.edu.ua/wp-content/uploads/2026/02/sushkov-2.jpg" class="vc_single_image-img attachment-full" alt="" srcset="x 886w"></div>
</figure></div>
<div class="wpb_text_column wpb_content_element "><div class="wpb_wrapper">
<p><strong>Сушков Іван Олегович</strong><br>
голова профспілки студентів ОНЕУ</p>
</div></div></div></div></div>
<div class="wpb_column"><img loading="lazy" src="https://oneu.edu.ua/wp-content/uploads/2026/02/humenna.jpg" alt="">
<p><strong>Гуменна валерія Іванівна</strong><br>
член профспілкового комітету</p></div>
<div><img src="https://oneu.edu.ua/wp-content/uploads/2026/02/lukashova-1.jpg"><p><strong>Лукашова Марія Олександрівна</strong><br>голова профбюро ФМОІТ</p></div>
<div><img src="https://s.w.org/images/core/emoji/17.0.2/svg/1f539.svg"><p>Розгляд заяв</p></div>'''

TG = '''<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap user-color-9 js-widget_message" data-post="pposoneu/716" data-view="x">
<a class="tgme_widget_message_photo_wrap 123" href="https://t.me/pposoneu/716" style="width:800px;background-image:url('https://cdn4.telesco.pe/file/abc.jpg')"></a>
<div class="tgme_widget_message_text js-message_text" dir="auto"><i class="emoji"><b>💹</b></i> Започатковуємо серію аналітичних записок<br/><br/>Відкриваємо для вас результати</div>
<div class="tgme_widget_message_footer"><a class="tgme_widget_message_date" href="https://t.me/pposoneu/716"><time datetime="2026-11-19T20:14:33+00:00" class="time">22:14</time></a></div></div></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message text_not_supported_wrap js-widget_message" data-post="pposoneu/715">
<div class="tgme_widget_message_text js-message_text" dir="auto">🎲<br/>Нові ігри — нові враження!</div><time datetime="2026-11-17T18:48:51+00:00"></time></div></div>
<div class="tgme_widget_message_wrap"><div class="tgme_widget_message js-widget_message" data-post="pposoneu/717"><time datetime="2026-11-19T20:14:33+00:00"></time></div></div>'''


def test_oneu():
    items = sources.parse_oneu(ONEU)
    assert [i["name"] for i in items] == ["Сушков Іван Олегович", "Гуменна валерія Іванівна", "Лукашова Марія Олександрівна"]
    p = [sources.person(i) for i in items]
    assert p[0]["units"] == ["director", "pk"] and p[0]["position"].startswith("Голова ППОС ОНЕУ")
    assert p[0]["display"] == "Іван Сушков" and p[0]["photo_url"].endswith("sushkov-2.jpg")
    assert p[1]["name"] == "Гуменна Валерія Іванівна" and p[1]["display"] == "Валерія Гуменна" and p[1]["units"] == ["pk"]
    assert p[2]["units"] == ["pk", "fmoit"]


def test_units():
    assert sources.units_for("голова комісії масових заходів") == ["pk", "kmz"]
    assert sources.units_for("голова ревізійної комісії") == ["rk"]
    assert sources.units_for("секретар засідань") == ["pk"]


def test_telegram():
    posts = sources.parse_telegram(TG)
    assert [p["id"] for p in posts] == [716, 715]
    assert posts[0]["title"].startswith("💹 Започатковуємо") and posts[0]["photo_url"] == "https://cdn4.telesco.pe/file/abc.jpg"
    assert posts[0]["link"] == "https://t.me/pposoneu/716" and posts[0]["date"].startswith("2026-11-19")
    assert posts[1]["title"] == "Нові ігри — нові враження!" and posts[1]["photo_url"] is None


def test_name_key_and_roles():
    k = sources.name_key
    assert k("Сушков Іван Олегович") == k("Іван СУШКОВ") == k("СУШКОВ ІВАН ОЛЕГОВИЧ")
    assert k("Даніїл ГОРДІЄНКО") == k("Гордієнко Даніїл Сергійович") != k("Даніїл Сушков")
    assert sources.role_units("director") == ["director", "pk"]
    assert sources.role_units("finance_director") == ["pk", "fek"]
    assert sources.role_units("unit_dir:06") == ["pk", "kmz"]
    assert sources.role_units("unit_dir:10") == ["rk"]
    assert sources.role_units("unit_dir:11-feup") == ["pk", "feup"]
    assert sources.role_units("unit_secretary:11-fme") == ["fme"]
    assert sources.role_units("records_officer") is None and sources.role_units("unit_dir:12") is None


if __name__ == "__main__":
    test_oneu(); test_units(); test_telegram(); test_name_key_and_roles(); print("ok")
