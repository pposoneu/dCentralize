# Як долучитися до dCentralize

dCentralize — цифрова інфраструктура Первинної профспілкової організації студентів ОНЕУ (ППОС ОНЕУ): діловодство
(SPILKA), фінанси (VNESOK), вікі (PPOSwiki), робочий простір (Strike), Telegram-бот (profBOT) і локальний ШІ (Ollama).
Код відкритий під GNU AGPL-3.0-or-later. Тут описано, як надіслати зміни.

Інтерфейс, документи, issue й PR пишемо українською. Коментарі в коді й повідомлення комітів можна писати
англійською, українською або обома мовами.

## Перш ніж почати

1. Прочитайте кореневий [README.md](README.md) і README модуля, який змінюєте.
2. Для великої зміни спершу відкрийте issue «Пропозиція», щоб домовитися про підхід до початку роботи.
3. Про вразливості пишіть приватно, як описано в [SECURITY.md](SECURITY.md). В issue їх не публікуйте.

## Персональні дані й секрети

Система працює з персональними даними членів Профспілки (реєстр, заяви з КЕП, внески). Тому діють такі правила:

* не додавайте в git `.env`, `secrets/`, ключі (`*.key`, `*.pem`), бази (`*.db`, `*.sqlite3`), теки `import/`,
  `export/`, `data/`, банківські виписки, архіви, скриншоти реєстру. `.gitignore` це блокує, тож не обходьте його
  через `git add -f`;
* у тестах використовуйте лише вигадані ПІБ, телефони (`+38050111…`), e-mail (`@example.com`), РНОКПП (`1000000001`);
* журнали з персональними даними чи токенами не вставляйте в issue й PR, замініть такі місця на `***`;
* якщо секрет потрапив у коміт, одразу змініть його (токен, пароль) і повідомте мейнтейнерів. Видалення коміту
  витоку не скасовує.

## Підготовка середовища

Потрібні: Git, Python 3.12, Docker Desktop (Windows) або Docker Engine (Linux), Node.js 22 (лише для фронтенду).
Докладніше в [docs/run-local.md](docs/run-local.md).

```bash
git clone https://github.com/pposoneu/dCentralize.git dcentralized
cd dcentralized
```

Кожен модуль має свої залежності, тому для кожного потрібне окреме віртуальне середовище:

| Модуль | Тека | Встановлення | Тести |
|---|---|---|---|
| SPILKA (docs-engine) | `SPILKA/engine` | `pip install -r requirements-dev.txt` | `python -m pytest -q` |
| VNESOK (corp-engine) | `VNESOK/engine` | `pip install -r requirements-dev.txt` | `python -m pytest -q` |
| Strike (strike-core) | `Strike/core` | `pip install -r requirements.txt pytest pytest-asyncio` | `python -m pytest -q` |
| profBOT | `profBOT` | `pip install -r requirements.txt pytest pytest-asyncio pytest-aiohttp` | `python -m pytest -q` |
| PPOSwiki (wiki-sync) | `PPOSwiki/sync` | `pip install -r requirements.txt pytest` | `python -m pytest -q test_sources.py` |

Тестам SPILKA і VNESOK потрібні LibreOffice (`soffice`) і poppler (`pdftotext`). На Ubuntu:
`sudo apt install libreoffice-writer libreoffice-calc poppler-utils`. Частина тестів VNESOK працює зі справжньою
випискою банку з `VNESOK/import/`; у git її немає, тож без неї ці тести пропускаються.

## Як вносити зміни

1. Гілка від `main`: `git switch -c feature/коротка-назва` (або `fix/…`, `docs/…`).
2. Робіть невеликі логічні коміти. Повідомлення пишіть англійською та/або українською, у наказовому способі, з модулем на початку:
   ```
   SPILKA: перевіряти рівень PAdES-B-LTA під час завантаження підпису
   VNESOK: виправити залишок на початок Кошторису
   docs: оновити інструкцію з розгортання на VPS
   ```
3. Переконайтеся, що тести модуля проходять (`python -m pytest -q`) і нову поведінку покрито тестами.
4. Нові змінні середовища додайте в `.env.example` з поясненням англійською та/або українською, оновіть README модуля.
5. Додайте рядок у `CHANGELOG.md`, розділ «Невипущене».
6. Виконайте `git push` і відкрийте Pull Request до `main` за шаблоном. GitHub Actions запустить тести всіх модулів.

## Стиль коду

* Python 3.12, 4 пробіли, рядки до ~120 символів, типи в підписах публічних функцій; `from __future__ import annotations`.
* Коментарі й docstring пишемо англійською та/або українською. Вони пояснюють, чому код написано саме так.
* JavaScript інтерфейсів (`corp.js`): без збирача, сучасний ES, 2 пробіли.
* Кінці рядків LF (крім `*.ps1`, `*.cmd`), кодування UTF-8; див. `.editorconfig` і `.gitattributes`.
* Версії образів Docker і пакетів закріплюємо точно (`postgres:18.7`, `fastapi==0.162.2`), оновлюємо окремим PR.

## Спільні частини модулів

| Що | Де лежить копія |
|---|---|
| Протокол dcentralized link v1 (`linkproto.py`) | `SPILKA/engine/corp`, `VNESOK/engine/corp`, `PPOSwiki/sync`, `profBOT` (файли мають бути однакові) |
| Перевірка КЕП і рівнів PAdES (`kep.py`) | `SPILKA/engine/corp`, `VNESOK/engine/corp` |
| ДСТУ 7564 «Купина» (`kupyna.py`) | `SPILKA/engine/corp`, `VNESOK/engine/corp` |
| Тестові підписи (`kepfix.py`) | `SPILKA/engine/tests`, `VNESOK/engine/tests` |
| Фірмові шрифти й `ppos-fonts.css` | SPILKA, VNESOK, Strike, PPOSwiki (див. `NOTICE.md`) |

Ці файли змінюють одночасно в усіх модулях. Перевірити однаковість: `sha256sum */engine/corp/linkproto.py PPOSwiki/sync/linkproto.py profBOT/linkproto.py`.

## Рішення, які не варто змінювати без обговорення

* Підписані документи приймаються лише у форматі PAdES-B-LTA, придатному для довгострокового архівного зберігання.
* Персональні дані реєстру зберігаються лише зашифрованими (AES-256-GCM), пошук іде за «сліпими» індексами, до ШІ
  реєстр не передається.
* Модулі обмінюються даними лише через мережу Docker `dcentralized-link` і протокол link v1; рушії не мають відкритих портів.
* Вихідної пошти немає, сповіщення надсилає бот Strike.
* Назви проєктів Docker Compose `paperless-pposoneu` і `firefly-pposoneu` не змінюються (від них залежать назви томів із даними).

## Ліцензія внесків

Надсилаючи Pull Request, ви погоджуєтеся, що ваш внесок поширюється на умовах GNU AGPL-3.0-or-later
(див. [LICENSE](LICENSE) і [NOTICE.md](NOTICE.md)) і що ви маєте право його так поширювати.

Також дотримуйтеся [Кодексу поведінки](CODE_OF_CONDUCT.md).
