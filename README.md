# dCentralize

Цифрова інфраструктура Первинної профспілкової організації студентів ОНЕУ (ППОС ОНЕУ, ЄДРПОУ 35991611).
Шість модулів, які працюють на одному сервері, обмінюються даними лише зашифрованим каналом усередині Docker і не
залежать від сторонніх хмарних сервісів: діловодство, фінанси, вікі, робочий простір для засідань, Telegram-бот для
членів Профспілки й локальний штучний інтелект.

Технічні імена збережено з попередньої назви проєкту, dcentralized: теки `D:\dcentralized` і `/opt/dcentralized`,
мережі Docker `dcentralized-link` і `dcentralized-web`, скрипт `server/dcentralized.sh`, протокол dcentralized link v1.

![Ліцензія: AGPL-3.0-or-later](https://img.shields.io/badge/ліцензія-AGPL--3.0--or--later-683993)
![Python 3.12](https://img.shields.io/badge/Python-3.12-35206a)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-ad78e0)
![Підпис: PAdES-B-LTA](https://img.shields.io/badge/КЕП-PAdES--B--LTA-ee8207)

---

## Зміст

1. [Модулі](#модулі)
2. [Як усе пов'язано](#як-усе-повязано)
3. [Принципи](#принципи)
4. [Структура репозиторію](#структура-репозиторію)
5. [Вимоги](#вимоги)
6. [Швидкий старт на ПК](#швидкий-старт-на-пк)
7. [Розгортання на VPS](#розгортання-на-vps)
8. [Секрети: що з чим має збігатися](#секрети-що-з-чим-має-збігатися)
9. [Мережі, порти й адреси](#мережі-порти-й-адреси)
10. [Протокол dcentralized link v1](#протокол-dcentralized-link-v1)
11. [Підписання документів: лише PAdES-B-LTA](#підписання-документів-лише-pades-b-lta)
12. [Персональні дані й безпека](#персональні-дані-й-безпека) · [Права доступу](#права-доступу-єдина-модель)
13. [Штучний інтелект](#штучний-інтелект)
14. [Сповіщення](#сповіщення)
15. [Резервні копії, оновлення, нагляд](#резервні-копії-оновлення-нагляд)
16. [Розробка й тести](#розробка-й-тести)
17. [Версії складників](#версії-складників)
18. [Типові проблеми](#типові-проблеми)
19. [Документація](#документація)
20. [Ліцензія](#ліцензія)

---

## Модулі

| Модуль | Що робить | Основа | На ПК | На сервері | Документація |
|---|---|---|---|---|---|
| SPILKA | Діловодство за Інструкцією з діловодства ППОС ОНЕУ: 60 бланків з автозаповненням, додатки, реєстрація, підписання КЕП, архів, реєстр членів (зашифрований), заяви на вступ із перевіркою КЕП, «ШІ-діловод» на ШІ | [Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx) 3.4.2 + власний рушій `docs-engine` (FastAPI) | <http://localhost:8000> | `https://spilka.pposoneu.org` | [SPILKA/README.md](SPILKA/README.md) |
| VNESOK | Фінанси: банки (monobank, Ощадбанк), дашборди, ШІ-аналітика, Звіт і Кошторис на півріччя, інвентар, ризик-аналітика (ДСТУ ISO 31000), облік внесків і справи про виключення | [Firefly III](https://github.com/firefly-iii/firefly-iii) 6.7.9 + рушій `corp-engine` (FastAPI) | <http://localhost:8080> | `https://vnesok.pposoneu.org` | [VNESOK/README.md](VNESOK/README.md) |
| PPOSwiki | Вікі ППОС ОНЕУ: Obsidian-сховище + HTML-сайт; живі дані (склад, кількість членів, фінанси, чинні редакції документів, новини) | [nginx](https://nginx.org) + сервіс `wiki-sync` | <http://localhost:8090> | `https://wiki.pposoneu.org` | [PPOSwiki/README.md](PPOSwiki/README.md) |
| Strike | Робочий простір апарату (аналог Teams): кімнати «Засідання» підрозділів (листування й відеозасідання), особисті розмови з E2EE, запис засідань → протокол, підписання документів в особистих повідомленнях; єдина точка входу HTTPS (Caddy) для всіх сайтів | [Synapse](https://github.com/element-hq/synapse), [Element Web](https://github.com/element-hq/element-web), [LiveKit](https://github.com/livekit/livekit), [Caddy](https://github.com/caddyserver/caddy) + `strike-core` | `https://strike.localhost` | `https://strike.pposoneu.org` | [Strike/README.md](Strike/README.md) |
| profBOT | Telegram-бот для рядових членів: вступ (PDF заяви за бланком, перевірка КЕП), вихід, внески (підписка monobank), витрати ППОС, комісії, клуби, документи, посилання | [aiogram](https://github.com/aiogram/aiogram) 3 | — | — | [profBOT/README.md](profBOT/README.md) |
| Ollama | Локальний ШІ для всіх модулів: дані не залишають сервер | [Ollama](https://github.com/ollama/ollama) + Gemma 4 E2B (`gemma4:e2b-it-qat`) | лише в мережі Docker | лише в мережі Docker | [Ollama/README.md](Ollama/README.md) |
| server | Скрипти для VPS: встановлення, адреси, запуск у правильному порядку, резервні копії, нагляд, архів вихідного коду | bash + systemd | — | `/opt/dcentralized/server` | [server/README.md](server/README.md) |

SPILKA і VNESOK зібрано на основі офіційних образів Paperless-ngx і Firefly III закріпленої версії. Поверх образу
додано перезібраний фронтенд, власні застосунки й рушії; форків цих проєктів у репозиторії немає. Щоб перейти на нову
версію оригіналу, змініть номер версії в `Dockerfile` і перевірте зміни. Synapse, Element, LiveKit, nginx і Ollama
працюють з офіційних образів без змін у коді, з нашими налаштуваннями та модулями розширення (`strike_guard` для
Synapse, модуль Strike для Element). Ліцензії оригіналів наведено в [NOTICE.md](NOTICE.md).

## Як усе пов'язано

```
                                   Інтернет
                                      │  80, 443 (HTTPS, Let's Encrypt)      7881/tcp, 50100–50200/udp (відео)
                                      ▼                                                 │
                ┌──────────────────── Caddy 2.11 (контейнер Strike) ────────────────────┐   │
                │ strike.pposoneu.org   spilka.…   vnesok.…   wiki.…   …/source/ (AGPL) │   │
                └────┬──────────────────┬───────────┬──────────┬────────────────────────┘   │
     мережа          │                  │           │          │   мережа dcentralized-web  │
     Strike          ▼                  ▼           ▼          ▼   (лише вебсервери)        ▼
              Element · Synapse   Paperless-ngx  Firefly III   nginx (вікі)          LiveKit SFU + Egress
              lk-jwt · strike-core   (SPILKA)     (VNESOK)
                     │                  │            │            ▲
                     │            docs-engine   corp-engine   wiki-sync        profBOT ──► Telegram API
                     │                  │            │            │               │
   ══════════════════╧══════════════════╧════════════╧════════════╧═══════════════╧═══════════ Ollama
                         мережа dcentralized-link — лише рушії й API; протокол link v1 / HMAC
```

* Користувачі відкривають сайти лише через Caddy (HTTPS). Порти 8000/8080/8090 на сервері слухають тільки
  `127.0.0.1`.
* Рушії (`docs-engine`, `corp-engine`, `wiki-sync`, `strike-core`, profBOT, `ollama`) бачать одне одного в мережі
  `dcentralized-link`. Бази даних, Paperless-ngx і Firefly III не входять у мережу.
* Потоки даних між модулями:

| Звідки → куди | Що | Як |
|---|---|---|
| SPILKA → VNESOK | реєстр членів (без контактів): ПІБ, факультет, група, статус, дати, посада, «внески зі стипендії» | link v1, щогодини |
| SPILKA → PPOSwiki | Голова з ЄДР, склад (без e-mail), чинні редакції документів, кількість членів | link v1, кожні 30 хв |
| VNESOK → PPOSwiki | фінанси за статтями по півріччях і місяцях, кількість членів, Голова | link v1, кожні 30 хв |
| SPILKA ↔ Strike | посадові особи → акаунти й кімнати; документи на підпис → особисті повідомлення; записи засідань → протоколи; заяви на вступ → «Питання до розгляду» | HTTP + HMAC-SHA256 |
| VNESOK → Strike | сповіщення (документи на підпис, справи про виключення, зміни в ЄДР) | HTTP + HMAC (право лише на сповіщення) |
| profBOT ↔ SPILKA | реєстрація, заяви (PDF за бланком і підписані), статус заяви, картки комісій і клубів, посилання, Статут і Положення | link v1 із зашифрованим запитом |
| profBOT ↔ VNESOK | витрати за місяцями, сплачені внески, списання підписки monobank | link v1 із зашифрованим запитом |
| усі → Ollama | запити до ШІ (OpenAI-сумісний API) | HTTP у мережі Docker |

## Принципи

* Сторонні сервіси не потрібні. Вихідної пошти немає (сповіщення надсилає бот Strike), ШІ і розпізнавання мовлення
  засідань працюють локально (Ollama, faster-whisper), відеозв'язок іде через власний LiveKit.
* Підписані документи приймаються лише у форматі PAdES-B-LTA: підпис усередині PDF із даними для перевірки й архівною
  позначкою часу, придатний для довгострокового зберігання (див. [нижче](#підписання-документів-лише-pades-b-lta)).
* Персональні дані зашифровано (AES-256-GCM), шукають їх за «сліпими» індексами. Реєстр не передається ШІ, а модулі
  отримують лише потрібний мінімум.
* Адміністратор один: Голова (`comitee@pposoneu.org`, логін `director`). Профком має повний доступ без налаштувань,
  решта отримує рівень «Гість».
* Дані про склад організації (посадові особи, підрозділи, реєстр членів) веде SPILKA. Strike, VNESOK, вікі й бот беруть
  їх звідти.
* Версії всіх образів і пакетів закріплені, конфігурацію з поясненнями описано в `.env.example`.
* Код відкритий під AGPL-3.0-or-later. На кожному сайті є посилання «Вихідний код (AGPL)» на архів запущеної версії.

## Структура репозиторію

```
dcentralized/
├── README.md                ← ви тут
├── LICENSE                  GNU AGPL-3.0 (повний текст)
├── NOTICE.md                ліцензії, сторонні компоненти, шрифти, обов'язки оператора
├── CONTRIBUTING.md · CODE_OF_CONDUCT.md · SECURITY.md · CHANGELOG.md
├── .gitignore · .gitattributes · .editorconfig
├── .github/                 шаблони issue й PR, GitHub Actions (тести), Dependabot
├── docs/
│   ├── run-local.md         запуск на ПК (Windows + Docker Desktop)
│   ├── run-vps.md           розгортання на VPS (Ubuntu 24.04)
│   └── github.md            як опублікувати проєкт на GitHub і які можуть бути труднощі
├── tools/texts.py           тексти інтерфейсів → таблиця для ручного редагування → назад у код (з перевірками)
├── SPILKA/                  діловодство (Paperless-ngx + docs-engine)
│   ├── docker-compose.yml   redis, postgres, gotenberg, tika, webserver, docs-engine
│   ├── paperless/           образ Paperless-ngx з оверлеєм SPILKA (фронтенд, Django-застосунок corp, тема, переклад)
│   ├── engine/              docs-engine: corp/ (код), templates/ (бланки 1–60, Інструкція), tests/
│   ├── consume/ export/ import/   теки обміну файлами (вміст — поза git)
│   └── .env.example
├── VNESOK/                  фінанси (Firefly III + corp-engine)
│   ├── docker-compose.yml   app, db (MariaDB), corp-engine, cron
│   ├── firefly/             образ Firefly III з оверлеєм VNESOK (Laravel provider, Blade, JS, тема)
│   ├── engine/              corp-engine: corp/, templates/ (Звіт.xls, Кошторис.docx, журнал інвентаря), tests/
│   ├── import/              виписки банку й журнал інвентаря (поза git)
│   └── .env.example · .db.env.example
├── PPOSwiki/                вікі
│   ├── docker-compose.yml   wiki (nginx), wiki-sync
│   ├── builder/             збирач HTML (build.py, live.py, doctext.py, web/)
│   ├── sync/                wiki-sync (живі дані, link v1)
│   ├── data/                строки повноважень, фото складу
│   ├── design/              макети
│   ├── nginx/               конфігурація сайту
│   └── vault/               Obsidian-сховище з текстами вікі (поза git — див. PPOSwiki/README.md)
├── Strike/                  робочий простір + Caddy
│   ├── docker-compose.yml   init, postgres, synapse, element, valkey, livekit, egress, lk-jwt, strike-core, caddy
│   ├── core/                strike-core (синхронізація з SPILKA, віджет «Засідання», підписи, запис, стенограма)
│   ├── synapse/ livekit/    шаблони конфігурації (+ модуль strike_guard для Synapse)
│   ├── web/                 бренд Strike для Element (brand.json, модуль, шрифти, значки)
│   ├── caddy/Caddyfile      єдина точка входу HTTPS для всіх модулів
│   ├── strike.ps1 · strike.sh   керування (Windows / Linux)
│   └── secrets/ generated/ export/ recordings/   створюються під час запуску (поза git)
├── profBOT/                 Telegram-бот (Python, aiogram)
├── Ollama/                  локальний ШІ (docker-compose.yml, .env.example)
└── server/                  скрипти VPS (install, configure, dcentralized.sh, backup, healthcheck, source, swap, systemd)
```

## Вимоги

| | ПК для розробки й тесту | Сервер (бойовий) |
|---|---|---|
| ОС | Windows 10/11 (WSL 2) або Linux | Ubuntu 24.04 LTS |
| Процесор | 4+ ядра | 6 ядер (перевірено на Xeon E5) |
| Пам'ять | 16 ГБ (без Ollama й запису засідань вистачить 8 ГБ) | 10 ГБ + swap 4 ГБ |
| Диск | 40 ГБ вільних | 100 ГБ |
| ПЗ | Docker Desktop, Git, PowerShell 5+ | Docker Engine + Compose (ставить `server/install.sh`) |
| Мережа | — | публічна IPv4, домени `strike.`, `spilka.`, `vnesok.`, `wiki.pposoneu.org` |

Відеокарта не потрібна: модель ШІ працює на процесорі.

## Швидкий старт на ПК

Кожен крок і типові помилки описано в [docs/run-local.md](docs/run-local.md).

```powershell
# 1. Код (після публікації на GitHub) — у D:\dcentralized
git clone https://github.com/pposoneu/dCentralize.git D:\dcentralized
cd D:\dcentralized

# 2. Спільні мережі Docker (один раз)
docker network create dcentralized-link
docker network create dcentralized-web

# 3. Налаштування кожного модуля: скопіюйте .env.example → .env і заповніть секрети (див. docs/run-local.md)
Copy-Item SPILKA\.env.example SPILKA\.env      # і так само VNESOK (.env, .db.env), PPOSwiki, profBOT, Ollama

# 4. Запуск у порядку залежностей
cd Ollama;   docker compose up -d;            cd ..
cd SPILKA;   docker compose up -d --build;    cd ..     # перша збірка 15–30 хв
cd VNESOK;   docker compose up -d --build;    cd ..
cd PPOSwiki; docker compose up -d --build;    cd ..
cd Strike;   .\strike.ps1 start;              cd ..
cd profBOT;  docker compose -p profbot-test --env-file .env.test up -d --build; cd ..
```

Адреси після запуску: SPILKA <http://localhost:8000> (логін `director`), VNESOK <http://localhost:8080>,
вікі <http://localhost:8090>, Strike `https://strike.localhost` (тестовий режим).

## Розгортання на VPS

Повний порядок дій описано в [docs/run-vps.md](docs/run-vps.md) і [server/README.md](server/README.md). Коротко:

```bash
sudo git clone https://github.com/pposoneu/dCentralize.git /opt/dcentralized
cd /opt/dcentralized
sudo bash server/install.sh               # Docker, брандмауер, fail2ban, swap, мережі, таймери копій і нагляду
nano server/server.env                    # домени й пошта для Let's Encrypt
bash server/configure.sh                  # адреси й HTTPS у .env модулів
# … перенести .env/secrets і дані з ПК (захищеним каналом), заповнити секрети …
bash server/dcentralized.sh start         # Ollama → SPILKA → VNESOK → PPOSwiki → Strike → profBOT
bash server/dcentralized.sh status && bash server/healthcheck.sh
bash server/source.sh                     # архів вихідного коду для /source/ (AGPL)
```

## Секрети: що з чим має збігатися

Кожен модуль має власний `.env`, у git лежить лише `.env.example`. Частина значень спільна для двох модулів, і вони
мають збігатися посимвольно. Згенерувати значення можна так: `openssl rand -base64 48` (Linux) або
`[Convert]::ToBase64String((1..48 | % { [byte](Get-Random -Max 256) }))` (PowerShell).

| Канал | Значення в одному модулі | = значення в іншому |
|---|---|---|
| SPILKA ↔ VNESOK (реєстр) | `SPILKA/.env` → `VNESOK_ENGINE_SECRET` | `VNESOK/.env` → `CORP_ENGINE_SECRET` |
| SPILKA ↔ VNESOK (окремий секрет каналу, необов'язково) | `SPILKA/.env` → `VNESOK_LINK_SECRET` | `VNESOK/.env` → `SPILKA_LINK_SECRET` |
| SPILKA → вікі | `SPILKA/.env` → `CORP_WIKI_TOKEN` | `PPOSwiki/.env` → `SPILKA_WIKI_TOKEN` |
| VNESOK → вікі | `VNESOK/.env` → `CORP_WIKI_TOKEN` | `PPOSwiki/.env` → `VNESOK_WIKI_TOKEN` |
| profBOT ↔ SPILKA | `SPILKA/.env` → `PROFBOT_SECRET` | `profBOT/.env` → `PROFBOT_SECRET` |
| profBOT ↔ VNESOK | `VNESOK/.env` → `PROFBOT_PAY_SECRET` | `profBOT/.env` → `PROFBOT_PAY_SECRET` |
| SPILKA ↔ Strike | `SPILKA/.env` → `STRIKE_SHARED_SECRET` | `Strike/secrets/strike_shared_secret` (`.\strike.ps1 shared-secret`) |
| VNESOK → Strike | `VNESOK/.env` → `STRIKE_NOTIFY_SECRET` | `Strike/secrets/notify_vnesok_secret` (`.\strike.ps1 notify-secret vnesok`) |

Після першого запуску не можна змінювати такі секрети: `PAPERLESS_SECRET_KEY`, `PAPERLESS_DBPASS`,
`CORP_ENGINE_SECRET` (SPILKA), `APP_KEY` і `DB_PASSWORD` (VNESOK), `STRIKE_SERVER_NAME` і вміст `Strike/secrets/`,
ключі шифрування `CORP_DATA_KEY` / `keys/data.key` (без них реєстр не розшифрувати, тому зберігайте копію окремо).

## Мережі, порти й адреси

| Мережа Docker | Хто в ній | Призначення |
|---|---|---|
| `dcentralized-link` (external) | docs-engine (псевдоніми `docs-engine`, `spilka-engine`), corp-engine, wiki-sync, strike-core, profBOT, ollama | обмін між рушіями (link v1, HMAC) |
| `dcentralized-web` (external) | Caddy, вебсервери SPILKA, VNESOK, вікі | Caddy → сайти модулів |
| внутрішні мережі модулів | бази даних, Redis/Valkey, Tika, Gotenberg, Synapse… | ізольовані в межах модуля |

| Порт | Хто | Назовні на сервері |
|---|---|---|
| 80, 443/tcp, 443/udp | Caddy (Strike) | так, усі сайти через HTTPS |
| 7881/tcp, 50100–50200/udp | LiveKit | так, для відеозасідань |
| 8000 | SPILKA (Paperless-ngx) | ні, лише `127.0.0.1` |
| 8080 | VNESOK (Firefly III) | ні, лише `127.0.0.1` |
| 8090 | вікі (nginx) | ні, лише `127.0.0.1` |
| 8085 | profBOT (вебхуки monobank) | ні, лише мережа Docker |
| 11434 | Ollama | ні, лише мережа Docker |

На ПК ті самі сайти доступні ще й через Caddy: `http://spilka.localhost`, `http://vnesok.localhost`, `http://wiki.localhost`.

## Протокол dcentralized link v1

Файл `linkproto.py` (однаковий у SPILKA, VNESOK, PPOSwiki і profBOT) реалізує захищений канал між рушіями:

* взаємна автентифікація постійними ключами X25519; ключ партнера закріплюється під час першого обміну
  (або явно змінними `*_PUBKEY`), а запит із підміненим ключем канал відхиляє;
* спільний секрет із `.env` підмішується в HKDF і підписує запит (HMAC-SHA256), сам секрет мережею не передається;
* ключ відповіді виводиться з трьох обмінів X25519 з одноразовими ключами обох сторін (пряма секретність);
* шифрування AES-256-GCM з прив'язкою до стенограми запиту й доповненням до 4 КіБ, тож довжина не розкриває вміст;
* вікно ±300 с і одноразові nonce захищають від повторів; для profBOT шифрується і сам запит (`qe`).

Звірка відбитків ключів:
`docker compose exec docs-engine python -m corp.vnesok_link` · `… corp.wiki_link` · `… corp.bot_link` (SPILKA),
`docker compose exec corp-engine python -m corp.wiki_link` · `… corp.bot_link` (VNESOK).

Strike працює за окремим контрактом: HTTP-запити з підписом HMAC-SHA256 (вікно ±300 с, одноразові nonce). Його описано
в [Strike/docs/spilka-integration.md](Strike/docs/spilka-integration.md).

## Підписання документів: лише PAdES-B-LTA

Документи ППОС ОНЕУ зберігаються в архіві роками, тому підпис має лишатися перевірним і після того, як
сертифікат підписувача закінчиться чи КНЕДП припинить роботу. Тому система приймає лише PAdES-B-LTA
(ДСТУ EN 319 142-1). У віджеті підпису ЦЗО цей формат називається «PAdES-B-LTA – е-підпис для тривалого (архівного)
зберігання», а на czo.gov.ua/verify його позначено як «З повними даними для архівного зберігання (PAdES-B-LTA)».

| Рівень | Що містить | Приймається? |
|---|---|---|
| PAdES-B-B | підпис усередині PDF (`/SubFilter /ETSI.CAdES.detached`) | ні |
| PAdES-B-T | + позначка часу підпису | ні |
| PAdES-B-LT | + `/DSS`: сертифікати й відповіді OCSP / списки CRL | ні |
| PAdES-B-LTA | + архівна позначка часу документа (`/DocTimeStamp`), що охоплює `/DSS` | так |
| CAdES `.p7s`, ASiC-E `.asice`, підпис у застосунку monobank | окремий файл підпису / контейнер | ні |

Як підписати документ (однаково для посадових осіб, вступників і Головного бухгалтера):
1. Збережіть PDF, що надійшов на підпис (не відкривайте й не пересохраняйте його в редакторі).
2. Відкрийте [czo.gov.ua/sign](https://czo.gov.ua/sign) або [id.gov.ua/sign](https://id.gov.ua/sign).
3. Оберіть ключ: файловий (ДПС, ПриватБанк тощо), хмарний (банки, ДПС) або Дія.Підпис.
4. Завантажте PDF → формат підпису PAdES → тип «PAdES-B-LTA – е-підпис для тривалого (архівного) зберігання» → «Підписати».
5. Завантажте отриманий PDF: на сторінці підписанта SPILKA, відповіддю боту Strike, у «Звітність» VNESOK або в profBOT.
6. Перевірте підпис на [czo.gov.ua/verify](https://czo.gov.ua/verify).

Якщо підписантів кілька, кожен наступний підписує вже підписаний PDF, і в архіві лишається один файл з усіма підписами.

Система (`kep.py`, без зовнішніх сервісів) перевіряє, що файл є PDF із підписом PAdES; що рівень підпису B-LTA (позначка
часу підпису відповідає значенню підпису, є `/DSS`, архівна позначка часу відповідає гешу документа); що підписано
саме той PDF, який надіслано на підпис (початок підписаного файлу збігається з ним байт у байт); що документ не
змінено після підписання; що ПІБ у сертифікаті належить особі, яка має підписати.

Криптографічну правильність значення підпису ДСТУ 4145 і ланцюжок сертифікатів до ЦЗО з OCSP система не перевіряє:
для цього потрібна сертифікована криптобібліотека. Остаточну перевірку робить czo.gov.ua/verify.

API monoКЕП (Corporate Open API monobank) підписує геш документа й повертає окремий CAdES-підпис, тому для
архіву не підходить і у VNESOK вимкнений (`MONOKEP_API_ENABLED = False` у `VNESOK/engine/corp/signing.py`).

## Персональні дані й безпека

| Що | Як захищено |
|---|---|
| Реєстр членів (SPILKA) | ПІБ, телефон, e-mail, Telegram ID, посилання, примітки шифруються AES-256-GCM з прив'язкою до запису й поля; пошук іде за сліпими індексами HMAC-SHA256; кожен перегляд контактів пишеться в журнал; доступ мають лише Голова й профком |
| ПІБ у VNESOK, база profBOT | AES-256-GCM, власні ключі (`CORP_DATA_KEY`, `BOT_DATA_KEY`) |
| Обмін між модулями | лише мережа Docker, link v1; передається мінімум (контакти не передаються нікуди) |
| ШІ | лише локальна модель; реєстр до ШІ не потрапляє; для перевірки ПІБ у заяві передаються лише два рядки ПІБ |
| Заяви з КЕП (РНОКПП у сертифікаті) | перевірка КЕП бере з сертифіката лише останні 4 цифри РНОКПП; заяви й протоколи перевірки зберігаються в архіві з тегом «Обмежений доступ» |
| Резервні копії | AES-256, пароль зберігається окремо від сервера (`/root/.dcentralized-backup-pass`) |
| Сервер | ufw, fail2ban, автоматичні оновлення безпеки, лише HTTPS; федерацію Matrix вимкнено |
| Репозиторій | `.gitignore` не пускає `.env`, секрети, бази, `import/`, виписки; CI перевіряє це на кожен коміт |

Про вразливості повідомляйте приватно, як описано в [SECURITY.md](SECURITY.md).

### Права доступу: єдина модель

З 03.12.2026 права в усіх програмах працюють однаково. Джерело правди: `engine/corp/rights.py` у SPILKA.

* Голова має закріплені права в усіх програмах. У VNESOK закріплені також права Головного бухгалтера (Звіт, Кошторис,
  ризик-аналітика).
* Решта прав прив'язана до посад і може переходити від людини до людини. За замовчуванням право має посада з
  «Налаштувань ППОС», але його можна передати (у попереднього власника воно забирається) або надати ще одній особі,
  за потреби до певної дати. Передає Голова або поточний власник, і кожна зміна потрапляє в журнал. Голова може зняти
  право з будь-кого, власник може відмовитися від свого. Непотрібне право можна вимкнути (тоді ним користується лише
  Голова) або скинути до початкового стану. Усе це робиться на сторінці SPILKA «Права доступу» в розділі
  «Адміністрування»; бачать її всі, але повний перелік прав бачить лише Голова.

| Право | Програма | За замовчуванням | Як доходить |
|---|---|---|---|
| Рівень «Профком» | SPILKA | посадові особи, підрозділи й службові скриньки | одразу |
| Редагування сторінок вікі | PPOSwiki | голова КМК (пароль задає Голова, надсилає бот Strike) | link v1 `wiki_login` під час входу й запису |
| Архіви паролів Strike | Strike | лише Голова | у довіднику Strike (синхронізація) |
| Керування засіданнями підрозділу | Strike | голова й секретар підрозділу | у довіднику Strike (поле `manage`) |
| Квартальні документи ризик-менеджменту | VNESOK | Голова, Головний бухгалтер (+ `CORP_EDITOR_EMAILS`) | разом із реєстром (щогодини) |
| Розсилки / документи в Телеграм-боті | profBOT | `BOT_ADMIN_IDS` (Голова) | link v1 `rights` (кожні 10 хв) |

## Штучний інтелект

Усі модулі за замовчуванням звертаються до модуля Ollama (`http://ollama:11434/v1`, OpenAI-сумісний API) з моделлю
`gemma4:e2b-it-qat` (≈ 4,3 ГБ, ≈ 5 ГБ пам'яті). Замість неї можна вказати Anthropic (`AI_PROVIDER=anthropic`) або
вимкнути ШІ (`AI_PROVIDER=none`): перевірки за правилами працюють і без нього. Що робить ШІ: заповнення бланків з
опису події, перевірка документа за Інструкцією, «ШІ-діловод» із посиланнями на джерела, класифікація вхідних,
аналітика фінансів, тексти справ про виключення (без ПІБ), порядок денний засідань, стенограма → протокол.

## Сповіщення

Вихідної пошти немає (рішення 25.11.2026). Документи на підпис, нагадування, повернення із зауваженнями, нові звернення,
справи про виключення, зміни в ЄДР і збої сервера надходять в особисті повідомлення від бота Strike. Підписантам без
акаунта Strike SPILKA показує особисті посилання, які передають вручну. Пошту (`MAIL_*`) можна підключити як
необов'язковий канал, але лише через власний поштовий сервер.

## Резервні копії, оновлення, нагляд

* Резервні копії робить `server/backup.sh` щодня о 03:30 (systemd): дампи PostgreSQL/MariaDB, знімки SQLite, томи з
  файлами, `.env` і `secrets`. Копії шифруються AES-256 і зберігаються 14 днів, за бажання їх можна передавати rsync на
  інший сервер. Відновлення описано в [server/README.md](server/README.md).
* Оновлення: `bash server/dcentralized.sh update` (`git pull --ff-only`, перезбирання, запуск, прибирання образів),
  потім `bash server/source.sh`.
* Нагляд: `server/healthcheck.sh` кожні 15 хв перевіряє контейнери, HTTPS, сертифікати, диск, пам'ять і свіжість копії,
  а про збої пише бот Strike (`HEALTH_NOTIFY`).

## Розробка й тести

```bash
# SPILKA
cd SPILKA/engine && python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt && python -m pytest -q
# VNESOK
cd VNESOK/engine && pip install -r requirements-dev.txt && python -m pytest -q
# Strike
cd Strike/core && pip install -r requirements.txt pytest pytest-asyncio && python -m pytest -q
# profBOT (на Windows — run_tests.cmd з вбудованим .python)
cd profBOT && pip install -r requirements.txt pytest pytest-asyncio pytest-aiohttp && python -m pytest -q
# PPOSwiki
cd PPOSwiki/sync && pip install -r requirements.txt pytest && python -m pytest -q test_sources.py
```

| Модуль | Тестів | Що покрито |
|---|---|---|
| SPILKA | 106 | бланки й автозаповнення, рівні доступу, підписання (PAdES-B-LTA), заяви на вступ (і `kep_check` для бота), КЕП і «Купина», реєстр, імпорт архіву, Strike, VNESOK, вікі, бот |
| VNESOK | 59 | банки, залишки, Звіт/Кошторис, підписання (PAdES-B-LTA), інвентар, ризики, внески, link v1, вікі |
| Strike | 25 | синхронізація з SPILKA, підписання в ОП, питання до розгляду, бренд |
| profBOT | 56 | link v1, імітація реєстру, запобіжники тестового режиму, monobank, PDF заяв, наскрізний сценарій |
| PPOSwiki | 7 | джерела живих даних, редактор |

GitHub Actions запускає всі набори на кожен push і PR ([.github/workflows/tests.yml](.github/workflows/tests.yml)).
Тести VNESOK, яким потрібна справжня виписка банку (її немає в git), у CI пропускаються.
Як надсилати зміни, описано в [CONTRIBUTING.md](CONTRIBUTING.md).

## Версії складників

| Складник | Версія | Модуль |
|---|---|---|
| Paperless-ngx | 3.4.2 | SPILKA |
| PostgreSQL | 18.7 (SPILKA), 17.12 (Strike) | SPILKA, Strike |
| Redis | 8.10.3 | SPILKA |
| Gotenberg / Apache Tika | 8.38.1 / 3.3.1.0 | SPILKA |
| Firefly III | 6.7.9 | VNESOK |
| MariaDB | 12.3.3 | VNESOK |
| Synapse / Element Web | 1.165.0 / 1.12.32 | Strike |
| LiveKit / Egress / lk-jwt-service | 1.13.11 / 1.15.0 / 0.10.0 | Strike |
| Valkey | 9.0.8 | Strike |
| Caddy | 2.11.9 | Strike (для всіх) |
| nginx | 1.30.8 | PPOSwiki |
| Ollama / модель | 0.40.17 / `gemma4:e2b-it-qat` | Ollama |
| Python | 3.12 | рушії, бот |
| aiogram | 3.13.1 | profBOT |

## Типові проблеми

| Симптом | Причина й рішення |
|---|---|
| `network dcentralized-link declared as external, but could not be found` | `docker network create dcentralized-link` і `docker network create dcentralized-web` |
| На VPS `bash: …/install.sh: /bin/bash^M: bad interpreter` | скрипт збережено з CRLF; виправлення: `sed -i 's/\r$//' server/*.sh Strike/strike.sh` (у git `.gitattributes` уже фіксує LF) |
| Модулі «не бачать» одне одного, у журналі «підпис не збігається» | значення з таблиці [секретів](#секрети-що-з-чим-має-збігатися) різні; вирівняйте їх і перезапустіть обидва модулі |
| «закріплений ключ не збігається» | рушій партнера перевстановлено з новим ключем; звірте відбитки й очистіть закріплений ключ (README модуля) |
| Сертифікат Let's Encrypt не видається | немає A-запису DNS або закритий порт 80 |
| ШІ «думає» хвилинами | для моделі на процесорі це нормально; зменште `ASSISTANT_CONTEXT_CHARS`, перевірте `docker compose -f Ollama/docker-compose.yml logs` |
| Підпис відхилено «потрібен PAdES-B-LTA» | підписано в іншому форматі, див. [Як підписати](#підписання-документів-лише-pades-b-lta) |
| «Підписано інший документ» | PDF відкривали й пересохраняли перед підписом; підпишіть саме той файл, що надійшов |

## Документація

| Документ | Для кого |
|---|---|
| [docs/run-local.md](docs/run-local.md) | запуск на ПК з нуля |
| [docs/run-vps.md](docs/run-vps.md) | розгортання на VPS з нуля, перенесення даних, HTTPS, копії |
| [docs/github.md](docs/github.md) | публікація на GitHub, типові труднощі |
| README модулів | усе про кожен модуль: можливості, налаштування, адміністрування |
| [Strike/docs/spilka-integration.md](Strike/docs/spilka-integration.md) | контракт API SPILKA ↔ Strike |
| [NOTICE.md](NOTICE.md) | ліцензії сторонніх компонентів і шрифтів |

## Ліцензія

© 2026 Первинна профспілкова організація студентів Одеського національного економічного університету та автори dCentralize.

Ліцензія: GNU Affero General Public License v3.0 або пізніша (`SPDX-License-Identifier: AGPL-3.0-or-later`), повний
текст у [LICENSE](LICENSE). Сторонні компоненти зберігають власні ліцензії: Paperless-ngx (GPL-3.0), Firefly III
(AGPL-3.0-or-later), Synapse і Element (AGPL-3.0), шрифти Cuprum і Le Murmure (SIL OFL 1.1) тощо. Повний перелік і
обов'язки оператора (розділ 13 AGPL: вихідний код для користувачів мережі) наведено в [NOTICE.md](NOTICE.md).
