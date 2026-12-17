# dCentralize — ліцензія і сторонні компоненти

© 2026 Первинна профспілкова організація студентів Одеського національного економічного університету (ППОС ОНЕУ) та автори dCentralize.

SPDX-License-Identifier: AGPL-3.0-or-later

Власний код dCentralize (SPILKA, VNESOK, PPOSwiki, Strike, profBOT, конфігурації Ollama і сервера) поширюється на умовах
GNU Affero General Public License версії 3 або (на ваш вибір) будь-якої пізнішої версії. Повний текст лежить у файлі
`LICENSE`. Це офіційний англійський текст: переклади GNU-ліцензій юридичної сили не мають.

Програма надається «як є», без жодних гарантій.

## Чому саме AGPL-3.0-or-later

| Компонент, на якому побудовано модуль | Ліцензія першоджерела | Що з цього випливає для dCentralize |
|---|---|---|
| Firefly III 6.7.9 → VNESOK | AGPL-3.0-or-later | зміни Firefly III можна поширювати лише на умовах AGPL-3.0 |
| Synapse, lk-jwt-service → Strike | AGPL-3.0 (Element пропонує й комерційну) | модуль `strike_guard` працює всередині Synapse, тож діють умови AGPL |
| Element Web → Strike | AGPL-3.0 або GPL-3.0 | модуль і тема Strike сумісні з AGPL-3.0 |
| Paperless-ngx 3.4.2 → SPILKA | GPL-3.0 | розділ 13 GPL-3.0 прямо дозволяє поєднувати з кодом під AGPL-3.0 |

З усіма модулями одночасно сумісна лише GNU AGPL версії 3. Формулювання «або пізнішої версії» (рекомендація FSF)
зберігає сумісність і з Firefly III (AGPL-3.0-or-later), і з компонентами під «лише версією 3».
Пермісивні ліцензії залежностей (MIT, BSD, Apache-2.0, PostgreSQL) з AGPL-3.0 сумісні.

Ліцензії самих першоджерел не змінюються: Paperless-ngx лишається під GPL-3.0, Firefly III під AGPL-3.0-or-later тощо.

## Обов'язки ППОС ОНЕУ як оператора

* Надавати вихідний код користувачам мережі (розділ 13 AGPL). VNESOK і Strike є зміненими програмами під AGPL, з
  якими люди працюють через мережу, тому кожному користувачеві треба помітно запропонувати повний вихідний код саме
  тієї версії, що працює на сервері. Для цього `server/source.sh` готує архів, Caddy роздає його за адресою `/source/`
  на кожному сайті (strike., spilka., vnesok., wiki.), а посилання «Вихідний код (AGPL)» є на сторінці входу Strike.
  Після кожного оновлення коду архів треба оновити (`bash server/source.sh`).
* Зберігати повідомлення про авторські права й ліцензії першоджерел (цей файл, `LICENSE`, ліцензії шрифтів і бібліотек).
* Передаючи збірку іншим (наприклад, іншій профспілковій організації), передавати її разом із вихідним кодом і цим
  файлом. Власні зміни поширюються на тих самих умовах.

## Що не підпадає під AGPL

* Зміст вікі, документи, бланки й дані ППОС ОНЕУ не є програмним кодом, тож AGPL на них не поширюється.
* Obsidian є пропрієтарним редактором і до складу збірки не входить; сховище вікі складається зі звичайних файлів Markdown.

## Сторонні компоненти

| Компонент | Де використано | Ліцензія |
|---|---|---|
| Paperless-ngx 3.4.2 | SPILKA | GPL-3.0 |
| Firefly III 6.7.9 | VNESOK | AGPL-3.0-or-later |
| Synapse 1.165.0 | Strike | AGPL-3.0 |
| Element Web 1.12.32 | Strike | AGPL-3.0 або GPL-3.0 |
| lk-jwt-service 0.10.0 | Strike | AGPL-3.0 |
| LiveKit Server 1.13.11, LiveKit Egress 1.15.0 | Strike | Apache-2.0 |
| Caddy 2.11.9 | Strike (єдина точка входу HTTPS для всіх модулів) | Apache-2.0 |
| PostgreSQL 18.7 / 17.12 | SPILKA / Strike | PostgreSQL License |
| MariaDB 12.3.3 | VNESOK | GPL-2.0 |
| Redis 8.10.3 | SPILKA | AGPL-3.0 (на вибір із RSALv2 / SSPLv1) |
| Valkey 9.0.8 | Strike (шина LiveKit і Egress) | BSD-3-Clause |
| Gotenberg 8.38.1 | SPILKA | MIT |
| Apache Tika 3.3.1.0 | SPILKA | Apache-2.0 |
| LibreOffice | рушії SPILKA і VNESOK | MPL-2.0 |
| nginx 1.30.8 | PPOSwiki | BSD-2-Clause |
| Ollama 0.40.17 | Ollama | MIT |
| Gemma 4 (gemma4:e2b-it-qat) | Ollama | Apache-2.0 |
| FastAPI, Pydantic, openpyxl, python-docx, PyYAML, aiogram, pyzipper, gspread | рушії, Strike, profBOT | MIT |
| Uvicorn, httpx, lxml, pypdf, Markdown | рушії, Strike, PPOSwiki | BSD-3-Clause |
| ReportLab, qrcode | рушії, profBOT | BSD |
| cryptography | усі модулі | Apache-2.0 або BSD-3-Clause |
| python-multipart, aiohttp, google-auth, tzdata | рушії, Strike, profBOT | Apache-2.0 |
| Pillow | рушії, Strike, PPOSwiki | MIT-CMU |
| Chart.js | VNESOK | MIT |
| Bootstrap Icons | SPILKA | MIT |
| Cuprum | SPILKA, VNESOK, Strike, PPOSwiki | SIL OFL-1.1 |
| Liberation Serif | profBOT | SIL OFL-1.1 |
| Le Murmure (Jérémy Landes, кирилиця — Alex Slobzheninov; Velvetyne) | SPILKA, VNESOK, Strike, PPOSwiki | SIL OFL-1.1 |
