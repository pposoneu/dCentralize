# Запуск dCentralize на ПК (Windows + Docker Desktop)

Інструкція з нуля: від чистого комп'ютера до працюючих SPILKA, VNESOK, вікі, Strike, profBOT і Ollama на одному ПК.
Час: 1–2 години (більшу частину займають перша збірка образів і завантаження моделі ШІ).

> Локальний запуск потрібен для розробки, тестування й навчання. Бойова система ППОС ОНЕУ працює на VPS,
> див. [run-vps.md](run-vps.md). Тестові дані на ПК не змішуйте з бойовими.

## Зміст

1. [Що вийде в результаті](#1-що-вийде-в-результаті)
2. [Вимоги до ПК](#2-вимоги-до-пк)
3. [Встановлення програм](#3-встановлення-програм)
4. [Отримати код](#4-отримати-код)
5. [Мережі Docker](#5-мережі-docker)
6. [Налаштування (.env) і секрети](#6-налаштування-env-і-секрети)
7. [Запуск модулів](#7-запуск-модулів)
8. [Перший вхід і перевірка](#8-перший-вхід-і-перевірка)
9. [Strike у тестовому режимі](#9-strike-у-тестовому-режимі)
10. [profBOT у тестовому режимі](#10-profbot-у-тестовому-режимі)
11. [Вікі: Obsidian-сховище](#11-вікі-obsidian-сховище)
12. [Щоденна робота: зупинка, оновлення, журнали](#12-щоденна-робота-зупинка-оновлення-журнали)
13. [Перейменування наявної теки D:\CyberPPOS → D:\dcentralized](#13-перейменування-наявної-теки-dcyberppos--ddcentralized)
14. [Тести без Docker](#14-тести-без-docker)
15. [Типові проблеми](#15-типові-проблеми)

---

## 1. Що вийде в результаті

| Модуль | Адреса на ПК | Вхід |
|---|---|---|
| SPILKA | <http://localhost:8000> (або <http://spilka.localhost> через Caddy Strike) | `director` + тимчасовий пароль з `SPILKA\.env` |
| VNESOK | <http://localhost:8080> (або <http://vnesok.localhost>) | реєстрація Голови `comitee@pposoneu.org` під час першого входу |
| Вікі | <http://localhost:8090> (або <http://wiki.localhost>) | без входу (публічна) |
| Strike | `https://strike.localhost` | логін і пароль з архіву `Strike\export\credentials` |
| profBOT | ваш тестовий бот у Telegram | — |
| Ollama | лише всередині Docker (`http://ollama:11434`) | — |

## 2. Вимоги до ПК

| | Мінімум | Рекомендовано |
|---|---|---|
| ОС | Windows 10 22H2 / Windows 11 (64-біт) з віртуалізацією в BIOS | Windows 11 |
| Процесор | 4 ядра | 6+ ядер |
| Пам'ять | 8 ГБ (без Ollama і запису засідань) | 16 ГБ |
| Диск | 40 ГБ вільних (краще не на C:) | SSD |
| Інтернет | для першої збірки й завантаження моделі (≈ 10 ГБ) | — |

## 3. Встановлення програм

### 3.1. Docker Desktop

1. Завантажте з <https://www.docker.com/products/docker-desktop/> і встановіть з параметром Use WSL 2 (WSL 2
   встановиться сам; якщо ні, виконайте в PowerShell від адміністратора `wsl --install` і перезавантажте ПК).
2. Запустіть Docker Desktop, дочекайтеся «Engine running».
3. У Settings → Resources → Advanced → Disk image location перенесіть образи на диск D: (займуть 20–30 ГБ).
4. Пам'ять для WSL 2: створіть файл `%UserProfile%\.wslconfig`:
   ```ini
   [wsl2]
   memory=10GB
   processors=4
   swap=4GB
   ```
   і виконайте `wsl --shutdown`, потім знову запустіть Docker Desktop.
5. Перевірка в PowerShell: `docker version` і `docker compose version` (потрібен Compose v2+).

### 3.2. Git for Windows

1. <https://git-scm.com/download/win> → встановіть. На кроці «Configuring the line ending conversions» оберіть
   «Checkout as-is, commit as-is» (кінці рядків керує `.gitattributes` репозиторію).
2. Один раз налаштуйте:
   ```powershell
   git config --global user.name  "Ім'я Прізвище"
   git config --global user.email "ваша@пошта"
   git config --global core.longpaths true      # довгі шляхи з кирилицею
   git config --global core.quotepath false     # кириличні назви файлів у виводі git без екранування
   ```

### 3.3. Необов'язково

* Obsidian (<https://obsidian.md>) для редагування вікі.
* Python 3.12 (<https://www.python.org/downloads/>) для запуску тестів без Docker.
* Visual Studio Code для редагування `.env` і коду (кодування UTF-8, кінці рядків як у файлі).

> Не тримайте теку проєкту в OneDrive/Dropbox/Google Drive: синхронізація ламає бази й блокує файли Docker.

## 4. Отримати код

```powershell
D:
git clone https://github.com/pposoneu/dCentralize.git D:\dcentralized
cd D:\dcentralized
```

Репозиторій публічний, вхід у GitHub для клонування не потрібен.
Без git можна завантажити ZIP (GitHub → Code → Download ZIP) і розпакуйте в `D:\dcentralized`.

Що не приходить із git (і чому): `.env` (секрети), `Strike\secrets`, `PPOSwiki\vault` (вміст вікі),
`VNESOK\import` (банківські виписки), `SPILKA\import` (архів документів із персональними даними), `profBOT\data`,
`profBOT\.python`. Для тестового запуску вони не обов'язкові (див. нижче); на бойовому ПК їх переносять окремо.

## 5. Мережі Docker

Один раз на комп'ютер:

```powershell
docker network create dcentralized-link
docker network create dcentralized-web
```

`dcentralized-link` служить для обміну між рушіями модулів, `dcentralized-web` з'єднує Caddy із сайтами. Якщо мережа вже існує, команда
скаже `already exists`, і це нормально.

## 6. Налаштування (.env) і секрети

Кожен модуль читає свій `.env`. У git є лише зразки `.env.example` з поясненням кожного рядка.

### 6.1. Автоматично (рекомендовано для першого запуску)

Скопіюйте в PowerShell (з теки `D:\dcentralized`) увесь блок. Він створює `.env` із зразків, генерує стійкі
випадкові секрети й однакові значення для пар модулів. Уже задані значення він не змінює, тому його можна
запускати повторно (секрети, які не можна міняти після першого старту, лишаються).

```powershell
cd D:\dcentralized
function New-Secret([int]$Length = 48) {
  $abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_'
  $b = New-Object byte[] $Length
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
  -join ($b | ForEach-Object { $abc[$_ % 64] })
}
function Get-EnvValue($File, $Key) {
  $line = [IO.File]::ReadAllLines((Resolve-Path $File).Path) | Where-Object { $_ -match "^$Key=" } | Select-Object -Last 1
  if ($line) { $line.Substring($Key.Length + 1).Trim() } else { '' }
}
function Set-EnvValue($File, $Key, $Value) {
  $path = (Resolve-Path $File).Path
  $lines = [Collections.Generic.List[string]]([IO.File]::ReadAllLines($path))
  $idx = -1
  for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^$Key=") { $idx = $i } }
  if ($idx -ge 0) { $lines[$idx] = "$Key=$Value" } else { $lines.Add("$Key=$Value") }
  [IO.File]::WriteAllLines($path, [string[]]$lines)  # UTF-8 без BOM
}
function Ensure($File, $Key, $Value) {               # записати, лише якщо значення порожнє або зразкове
  $cur = Get-EnvValue $File $Key
  if (-not $cur -or $cur -match 'CHANGE_ME|випадков|тимчасов') { Set-EnvValue $File $Key $Value; $Value } else { $cur }
}
foreach ($f in 'SPILKA\.env','VNESOK\.env','VNESOK\.db.env','PPOSwiki\.env','Ollama\.env','profBOT\.env','profBOT\.env.test') {
  $ex = if ($f -like '*.env.test') { 'profBOT\.env.test.example' } elseif ($f -like '*.db.env') { 'VNESOK\.db.env.example' } else { "$(Split-Path $f)\.env.example" }
  if (-not (Test-Path $f)) { Copy-Item $ex $f; "створено $f" }
}
# SPILKA
Ensure SPILKA\.env PAPERLESS_SECRET_KEY (New-Secret 64) | Out-Null
Ensure SPILKA\.env PAPERLESS_DBPASS     (New-Secret 32) | Out-Null
Ensure SPILKA\.env CORP_ENGINE_SECRET   (New-Secret 48) | Out-Null
$admin = Ensure SPILKA\.env PAPERLESS_ADMIN_PASSWORD (New-Secret 20)
# VNESOK (APP_KEY і STATIC_CRON_TOKEN — рівно 32 символи)
Ensure VNESOK\.env APP_KEY           (New-Secret 32) | Out-Null
Ensure VNESOK\.env STATIC_CRON_TOKEN (New-Secret 32) | Out-Null
$db = Ensure VNESOK\.env DB_PASSWORD (New-Secret 32);  Set-EnvValue VNESOK\.db.env MYSQL_PASSWORD $db
$engine = Ensure VNESOK\.env CORP_ENGINE_SECRET (New-Secret 48); Set-EnvValue SPILKA\.env VNESOK_ENGINE_SECRET $engine
# вікі ← SPILKA, VNESOK
$w1 = Ensure SPILKA\.env CORP_WIKI_TOKEN (New-Secret 40); Set-EnvValue PPOSwiki\.env SPILKA_WIKI_TOKEN $w1
$w2 = Ensure VNESOK\.env CORP_WIKI_TOKEN (New-Secret 40); Set-EnvValue PPOSwiki\.env VNESOK_WIKI_TOKEN $w2
# profBOT ↔ SPILKA, VNESOK (бойовий .env бота)
$b1 = Ensure SPILKA\.env PROFBOT_SECRET     (New-Secret 40); Set-EnvValue profBOT\.env PROFBOT_SECRET $b1
$b2 = Ensure VNESOK\.env PROFBOT_PAY_SECRET (New-Secret 40); Set-EnvValue profBOT\.env PROFBOT_PAY_SECRET $b2
"Готово. Тимчасовий пароль Голови в SPILKA (логін director): $admin"
```

Збережіть пароль Голови (після першого входу змініть його в профілі SPILKA).

### 6.2. Що ще вписати вручну

| Файл | Рядок | Коли |
|---|---|---|
| `VNESOK\.env` | `MONO_TOKEN` | якщо потрібна синхронізація з monobank (токен із web.monobank.ua → «Токени») |
| `SPILKA\.env`, `VNESOK\.env` | `AI_PROVIDER=none` | якщо Ollama не запускатимете (ШІ вимкнено, решта працює) |
| `profBOT\.env.test` | `BOT_TOKEN`, `ADMIN_CHAT_ID`, `BOT_ADMIN_IDS` | для тестового бота (розділ 10) |
| `SPILKA\.env` | `STRIKE_SHARED_SECRET` | після першого запуску Strike (розділ 9) |
| `VNESOK\.env` | `STRIKE_NOTIFY_SECRET` | після першого запуску Strike (розділ 9) |

### 6.3. Значення, які не можна змінювати після першого запуску

`PAPERLESS_SECRET_KEY`, `PAPERLESS_DBPASS`, `CORP_ENGINE_SECRET` (SPILKA) · `APP_KEY`, `DB_PASSWORD` (VNESOK) ·
`STRIKE_SERVER_NAME` (Strike) · ключі шифрування `CORP_DATA_KEY` / томи з `keys/data.key`. Якщо їх змінити, база не
відкриється або дані не розшифруються. Зробіть копію всіх `.env` у надійне місце (менеджер паролів, зашифрований диск).

## 7. Запуск модулів

Порядок важливий: спершу ШІ, потім SPILKA (джерело правди), далі решта.

```powershell
cd D:\dcentralized\Ollama;   docker compose up -d                         # ≈ 4,3 ГБ моделі — перший раз 5–30 хв
docker compose logs -f model-pull                                         # дочекайтеся «success», Ctrl+C
cd D:\dcentralized\SPILKA;   docker compose up -d --build                 # перша збірка 15–30 хв
cd D:\dcentralized\VNESOK;   docker compose up -d --build                 # 10–20 хв
cd D:\dcentralized\PPOSwiki; docker compose up -d --build
cd D:\dcentralized\Strike;   .\strike.ps1 start                           # див. розділ 9 (тестовий режим)
cd D:\dcentralized\profBOT;  docker compose -p profbot-test --env-file .env.test up -d --build   # розділ 10
```

Стан перевіряє `docker ps --format "table {{.Names}}\t{{.Status}}"`: усі контейнери мають бути в стані `Up` (у SPILKA й VNESOK
з'явиться `healthy` через 1–2 хв після старту).

## 8. Перший вхід і перевірка

### SPILKA
1. <http://localhost:8000> → логін director, пароль `PAPERLESS_ADMIN_PASSWORD` з `SPILKA\.env`.
2. Меню користувача → «Мій профіль» → змініть пароль.
3. «Налаштування ППОС» → «Система»: Paperless, ШІ, ЄДР, VNESOK мають бути зеленими (ШІ стане зеленим після завантаження моделі).
4. «Бланки» → будь-який бланк → «Заповнити» → «Сформувати файли»: з'являться DOCX і PDF.

### VNESOK
1. <http://localhost:8080> → «Register» → comitee@pposoneu.org (перший користувач стає власником), мова українська, UAH.
2. Відкрийте «Аналітика → Дашборди». Без файлів у `VNESOK\import\` архів Ощадбанку не імпортується, і для тесту це нормально.

### Вікі
1. <http://localhost:8090>. Без теки `PPOSwiki\vault` сайт порожній, див. розділ 11.
2. `docker compose -f D:\dcentralized\PPOSwiki\docker-compose.yml logs wiki-sync` має показати «закріплено ключ spilka / vnesok».

### Зв'язки між модулями
```powershell
cd D:\dcentralized\SPILKA
docker compose exec docs-engine python -m corp.vnesok_link     # відбитки ключів SPILKA ↔ VNESOK
docker compose exec docs-engine python -m corp.wiki_link       # SPILKA ↔ вікі
```

## 9. Strike у тестовому режимі

Без домену Strike працює як `https://strike.localhost` із самопідписаним сертифікатом.

1. `cd D:\dcentralized\Strike; .\strike.ps1 start`: створиться `.env` і відкриється Блокнот.
2. Поміняйте 6 значень на ті, що в рядках «тест:» над ними (кожен параметр задається один раз, не дублюйте рядки):
   | Рядок | Тестове значення |
   |---|---|
   | `STRIKE_DOMAIN` | `strike.localhost` |
   | `STRIKE_SERVER_NAME` | `strike.localhost` |
   | `CADDY_TLS_DIRECTIVE` | `tls internal` |
   | `LIVEKIT_NODE_IP` | `127.0.0.1` |
   | `LIVEKIT_USE_EXTERNAL_IP` | `false` |
   | `LIVEKIT_INSECURE_SKIP_VERIFY_TLS` | `YES_I_KNOW_WHAT_I_AM_DOING` |
3. Збережіть і знову `.\strike.ps1 start`. Перший старт триває 5–10 хв.
4. Підключіть SPILKA й VNESOK:
   ```powershell
   .\strike.ps1 shared-secret            # → SPILKA\.env: STRIKE_SHARED_SECRET=…
   .\strike.ps1 notify-secret vnesok     # → VNESOK\.env: STRIKE_NOTIFY_SECRET=…
   cd ..\SPILKA; docker compose up -d; cd ..\VNESOK; docker compose up -d; cd ..\Strike
   .\strike.ps1 sync                     # акаунти й кімнати з SPILKA
   ```
5. Логіни й паролі: ZIP у `Strike\export\credentials`, пароль до нього: `.\strike.ps1 archive-password`.
6. Відкрийте `https://strike.localhost` → погодьтеся з попередженням про сертифікат → увійдіть.

> Перед бойовим запуском тестовий Strike видаляється разом із даними: `docker compose down -v` у теці Strike,
> бо `STRIKE_SERVER_NAME` змінити потім неможливо.

## 10. profBOT у тестовому режимі

1. У Telegram: @BotFather → `/newbot` → отримайте токен тестового бота (не бойового!) →
   `/setjoingroups` → Enable.
2. Створіть тестову групу, додайте бота, напишіть у групі `/chatid` (після запуску бота) і впишіть отримане число в
   `profBOT\.env.test` → `ADMIN_CHAT_ID`; свій ID (команда `/chatid` у приваті з ботом) впишіть у `BOT_ADMIN_IDS`.
3. `profBOT\.env.test`: `BOT_TOKEN=…` тестового бота. З `REGISTRY_BACKEND=local` і `FINANCE_BACKEND=local` бот нічого
   не пише в SPILKA/VNESOK (локальна імітація).
4. Запуск у Docker:
   ```powershell
   cd D:\dcentralized\profBOT
   docker compose -p profbot-test --env-file .env.test up -d --build
   docker compose -p profbot-test logs -f bot          # «РЕЖИМ: ТЕСТОВИЙ», «Реєстр: локальна імітація SPILKA»
   ```
   Або без Docker на вбудованому Python, див. [profBOT/README.md](../profBOT/README.md).

Бойовий бот (`.env`, `REGISTRY_BACKEND=spilka`) на ПК запускайте лише тоді, коли саме цей ПК є бойовим сервером.

## 11. Вікі: Obsidian-сховище

Вміст вікі (`PPOSwiki\vault`) у git не зберігається. Варіанти:
* бойовий ПК: тека вже є; на новий ПК скопіюйте її з резервної копії чи з іншого ПК;
* відкрийте в Obsidian: «Відкрити папку як сховище» → `D:\dcentralized\PPOSwiki\vault` (саме `vault`, не `.obsidian`);
* після змін у нотатках `wiki-sync` перезбирає сайт кожні 30 хв (або `docker compose restart wiki-sync`).

## 12. Щоденна робота: зупинка, оновлення, журнали

| Дія | Команда (у теці модуля) |
|---|---|
| Зупинити (дані зберігаються) | `docker compose stop` / Strike: `.\strike.ps1 stop` |
| Запустити знову | `docker compose up -d` |
| Журнал | `docker compose logs -f --tail 200 <сервіс>` (`docs-engine`, `corp-engine`, `wiki-sync`, `strike-core`…) |
| Оновити код | `cd D:\dcentralized; git pull`, потім у змінених модулях `docker compose up -d --build` (для Strike `.\strike.ps1 start`) |
| Звільнити місце | `docker image prune -f` (старі образи), `docker builder prune -f` (кеш збірки) |
| Видалити модуль разом із даними | `docker compose down -v` (незворотно) |

Docker Desktop можна закрити, і контейнери зупиняться; під час наступного запуску Docker вони стартують самі
(`restart: unless-stopped`).

## 13. Перейменування наявної теки D:\CyberPPOS → D:\dcentralized

Для ПК, де система вже працювала під старою назвою. Дані в томах Docker не зачіпаються (назви проєктів Compose
закріплені: `paperless-pposoneu`, `firefly-pposoneu`; інші модулі називаються за своїми теками, які не змінюються).

1. Зупиніть усі модулі (без `-v`):
   ```powershell
   cd D:\CyberPPOS\profBOT;  docker compose -p profbot --env-file .env down; docker compose -p profbot-test --env-file .env.test down
   cd D:\CyberPPOS\Strike;   docker compose down
   cd D:\CyberPPOS\PPOSwiki; docker compose down
   cd D:\CyberPPOS\VNESOK;   docker compose down
   cd D:\CyberPPOS\SPILKA;   docker compose down
   cd D:\CyberPPOS\Ollama;   docker compose down
   cd D:\
   ```
2. Закрийте всі програми, що тримають файли в теці (Провідник, редактори, Obsidian, Visual Studio), і перейменуйте:
   `Rename-Item D:\CyberPPOS dcentralized`.
3. Нові мережі (код уже використовує `dcentralized-link` і `dcentralized-web`):
   `docker network create dcentralized-link; docker network create dcentralized-web`.
4. Запустіть модулі за розділом 7. Strike: `.\strike.ps1 start` (перегенерує конфігурації з новими назвами й шрифтом).
5. Старі мережі більше не потрібні: `docker network ls` → `docker network rm <стара-назва-link> <стара-назва-web>`
   (видаляються, лише коли до них не під'єднано жодного контейнера).
6. У Claude Desktop теку `D:\CyberPPOS` треба прибрати й додати `D:\dcentralized` («Add folder»).

## 14. Тести без Docker

Потрібні Python 3.12, а для SPILKA/VNESOK ще LibreOffice і poppler (на Windows простіше запускати тести в WSL Ubuntu:
`sudo apt install python3.12-venv libreoffice-writer libreoffice-calc poppler-utils`).

```bash
cd SPILKA/engine && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt && python -m pytest -q
```

Для решти модулів див. «Розробка й тести» в [README.md](../README.md#розробка-й-тести). Тести не потребують `.env`,
мережі й запущених контейнерів.

## 15. Типові проблеми

| Симптом | Причина й рішення |
|---|---|
| `network dcentralized-link declared as external, but could not be found` | розділ 5 |
| `Bind for 0.0.0.0:80 failed: port is already allocated` | порт 80/443 зайнятий (IIS, Skype, інший вебсервер); звільніть його або змініть `STRIKE_HTTP_PORT`/`STRIKE_HTTPS_PORT` |
| `ports are not available: … 8000` | порт зайнятий; змініть `HTTP_PORT` у `SPILKA\.env` (8080 зайнято VNESOK, 8090 задає `WIKI_PORT`) |
| Збірка обривається `failed to fetch` / `TLS handshake timeout` | мережа/VPN; повторіть `docker compose build` |
| Збірка SPILKA падає з нестачею пам'яті (фронтенд) | дайте WSL більше пам'яті (`.wslconfig`, `memory=10GB`), `wsl --shutdown` |
| VNESOK: «No application encryption key» / 500 | `APP_KEY` порожній або не 32 символи (розділ 6) |
| VNESOK: `Access denied for user 'firefly'` | `DB_PASSWORD` у `.env` ≠ `MYSQL_PASSWORD` у `.db.env`; якщо база вже створена зі старим паролем, поверніть його |
| SPILKA не відкриває реєстр після перенесення | немає ключа `keys/data.key` у томі `engine_data` або `CORP_DATA_KEY` |
| У журналах «підпис запиту не збігається» між модулями | пари секретів різні, див. розділ 6.1 або таблиця «Секрети» в README |
| Strike: браузер не відкриває `strike.localhost` | перевірте 6 тестових значень; `.\strike.ps1 logs caddy`; дозвольте самопідписаний сертифікат |
| `.env` зіпсувався після редагування (дивні символи) | зберігайте UTF-8 без BOM (у VS Code і Блокноті Windows 11 це варіант «UTF-8») |
| Повільна робота / вентилятор | для ШІ на процесорі це нормально; `OLLAMA_CPUS`, `OLLAMA_MEM_LIMIT` в `Ollama\.env` або `AI_PROVIDER=none` |
