# Розгортання dCentralize на VPS

Покрокова інструкція: від нового сервера до працюючої системи на `strike.`, `spilka.`, `vnesok.` і `wiki.pposoneu.org`
з HTTPS, резервними копіями й наглядом. Скрипти лежать у теці [server/](../server/README.md).

Час: 2–3 години (з них ≈ 1 година йде на збирання образів і завантаження моделі ШІ) + час на оновлення DNS.

## Зміст

1. [Що потрібно](#1-що-потрібно)
2. [Безпечний доступ до сервера](#2-безпечний-доступ-до-сервера)
3. [DNS](#3-dns)
4. [Код на сервері](#4-код-на-сервері)
5. [Підготовка системи: install.sh](#5-підготовка-системи-installsh)
6. [Адреси й HTTPS: server.env і configure.sh](#6-адреси-й-https-serverenv-і-configuresh)
7. [Секрети](#7-секрети)
8. [Перенесення даних із ПК](#8-перенесення-даних-із-пк)
9. [Перший запуск](#9-перший-запуск)
10. [Перевірка](#10-перевірка)
11. [Після запуску: обов'язкові кроки](#11-після-запуску-обовязкові-кроки)
12. [profBOT на сервері](#12-profbot-на-сервері)
13. [Оновлення з GitHub](#13-оновлення-з-github)
14. [Резервні копії й відновлення](#14-резервні-копії-й-відновлення)
15. [Чек-лист безпеки](#15-чек-лист-безпеки)
16. [Типові проблеми](#16-типові-проблеми)

---

## 1. Що потрібно

| | Вимога |
|---|---|
| Сервер | VPS (KVM, не OpenVZ/LXC), 6 vCPU, 10 ГБ RAM, 100 ГБ SSD, публічна IPv4 (перевірено: Xeon E5, 6 ядер, 10 ГБ) |
| ОС | Ubuntu 24.04 LTS (чиста установка) |
| Мережа | відкриті вхідні 22/tcp, 80/tcp, 443/tcp+udp, 7881/tcp, 50100–50200/udp (і в брандмауері панелі хостера!) |
| Домени | доступ до DNS-зони `pposoneu.org` |
| На ПК | SSH-клієнт (у Windows 10/11 є: `ssh`, `scp`), доступ до репозиторію GitHub, теки `D:\dcentralized` з `.env` і даними |

## 2. Безпечний доступ до сервера

На ПК (PowerShell) створіть ключ SSH, якщо його ще немає:

```powershell
ssh-keygen -t ed25519 -C "ппос-онеу-сервер"            # Enter — шлях за замовчуванням; задайте парольну фразу
type $env:USERPROFILE\.ssh\id_ed25519.pub               # відкритий ключ — скопіюйте
```

Перший вхід (пароль root з листа хостера), створення окремого користувача з sudo:

```bash
ssh root@<IP-сервера>
adduser ppos                                   # пароль — надійний, збережіть
usermod -aG sudo ppos
mkdir -p /home/ppos/.ssh && nano /home/ppos/.ssh/authorized_keys     # вставте відкритий ключ з ПК
chown -R ppos:ppos /home/ppos/.ssh && chmod 700 /home/ppos/.ssh && chmod 600 /home/ppos/.ssh/authorized_keys
exit
ssh ppos@<IP-сервера>                          # перевірка входу за ключем — має пройти без пароля
```

Лише після успішного входу за ключем вимкніть вхід паролем і root-вхід:

```bash
sudo tee /etc/ssh/sshd_config.d/10-ppos.conf >/dev/null <<'EOF'
PasswordAuthentication no
PermitRootLogin no
KbdInteractiveAuthentication no
EOF
sudo systemctl restart ssh
```

Не закривайте поточну сесію, доки не перевірите вхід у новому вікні.

## 3. DNS

У DNS-зоні `pposoneu.org` створіть A-записи на IP сервера (TTL 300–3600):

| Ім'я | Тип | Значення |
|---|---|---|
| `strike` | A | `<IP-сервера>` |
| `spilka` | A | `<IP-сервера>` |
| `vnesok` | A | `<IP-сервера>` |
| `wiki` | A | `<IP-сервера>` |

Старі записи `docs` і `pay` (попередні адреси SPILKA і VNESOK) можна видалити після перевірки нових.
Перевірка (з ПК або сервера): `nslookup spilka.pposoneu.org` / `dig +short spilka.pposoneu.org` має повернути IP
сервера. Без цього Let's Encrypt не видасть сертифікати.

## 4. Код на сервері

```bash
sudo mkdir -p /opt/dcentralized && sudo chown ppos:ppos /opt/dcentralized
```

Репозиторій публічний, ключі для клонування не потрібні:
```bash
git clone https://github.com/pposoneu/dCentralize.git /opt/dcentralized
```

Якщо клонуєте приватну копію репозиторію, додайте на сервер deploy key лише для читання
(GitHub → Settings → Deploy keys, «Allow write access» не вмикайте).

Без git код копіюють із ПК (PowerShell, потрібен `scp`; секрети й дані переносять окремо, розділи 7–8):
```powershell
scp -r D:\dcentralized\server D:\dcentralized\SPILKA D:\dcentralized\VNESOK D:\dcentralized\PPOSwiki `
       D:\dcentralized\Strike D:\dcentralized\Ollama D:\dcentralized\profBOT ppos@<IP>:/opt/dcentralized/
```
Без git на сервері не працюватиме `dcentralized.sh update`, і оновлення доведеться копіювати так само.

## 5. Підготовка системи: install.sh

```bash
cd /opt/dcentralized
sudo bash server/install.sh
```

Що робить (повторний запуск безпечний): оновлює систему; ставить Docker Engine + Compose з офіційного репозиторію
Docker, git, ufw, fail2ban, unattended-upgrades, rsync, zstd, jq, openssl; відкриває в ufw лише 22, 80, 443/tcp+udp,
7881/tcp, 50100–50200/udp; вмикає автоматичні оновлення безпеки; створює swap 4 ГБ; мережі `dcentralized-link` і
`dcentralized-web`; пароль резервних копій `/root/.dcentralized-backup-pass`; systemd-таймери копій (щодня 03:30) і
нагляду (кожні 15 хв); додає вашого користувача до групи `docker`.

Вийдіть і зайдіть знову (`exit`, `ssh ppos@…`), щоб група `docker` почала діяти: `docker ps` має працювати без sudo.

## 6. Адреси й HTTPS: server.env і configure.sh

```bash
cd /opt/dcentralized
nano server/server.env        # створено з server.env.example
```

| Рядок | Значення |
|---|---|
| `STRIKE_HOST`, `SPILKA_HOST`, `VNESOK_HOST`, `WIKI_HOST` | `strike.pposoneu.org`, `spilka.pposoneu.org`, `vnesok.pposoneu.org`, `wiki.pposoneu.org` |
| `ACME_EMAIL` | `comitee@pposoneu.org` (попередження Let's Encrypt) |
| `BACKUP_KEEP_DAYS`, `BACKUP_RECORDINGS`, `BACKUP_RSYNC_TARGET` | ротація копій, чи копіювати записи засідань, копія на інший сервер |
| `HEALTH_NOTIFY` | кому бот Strike пише про збої |

```bash
bash server/configure.sh
```

Скрипт вписує в `.env` модулів адреси (`PAPERLESS_URL=https://spilka…`, `APP_URL=https://vnesok…`, домени Caddy,
`HTTP_BIND=127.0.0.1`, тобто порти 8000/8080/8090 лише локально) і нічого іншого не змінює. Відсутні `.env` створює з
`.env.example`; тоді заповніть секрети (розділ 7).

## 7. Секрети

Варіант А: перенести з ПК (система вже працювала на ПК; так і треба робити, якщо переносите дані).
`.env` і `secrets` у git немає, копіюйте їх лише через SSH:

```powershell
cd D:\dcentralized
scp SPILKA\.env ppos@<IP>:/opt/dcentralized/SPILKA/.env
scp VNESOK\.env VNESOK\.db.env ppos@<IP>:/opt/dcentralized/VNESOK/
scp PPOSwiki\.env ppos@<IP>:/opt/dcentralized/PPOSwiki/.env
scp profBOT\.env ppos@<IP>:/opt/dcentralized/profBOT/.env
scp -r Strike\secrets ppos@<IP>:/opt/dcentralized/Strike/
scp Strike\.env ppos@<IP>:/opt/dcentralized/Strike/.env
```

Потім на сервері ще раз `bash server/configure.sh` (адреси з ПК замінюються серверними) і `chmod 600 */.env`.

> Strike, запущений на ПК у тестовому режимі (`strike.localhost`), на сервер не переносьте: `STRIKE_SERVER_NAME`
> не змінюється. На сервері Strike стартує начисто з `STRIKE_SERVER_NAME=strike.pposoneu.org` (configure.sh упише сам);
> тоді `Strike/secrets` з ПК не копіюйте.

Варіант Б: нова система (без даних з ПК). Секрети генеруються на сервері:

```bash
cd /opt/dcentralized
sec() { openssl rand -base64 64 | tr -dc 'A-Za-z0-9' | head -c "${1:-48}"; }
get() { grep -E "^$2=" "$1" | tail -1 | cut -d= -f2-; }
put() { if grep -qE "^$2=" "$1"; then sed -i "s|^$2=.*|$2=$3|" "$1"; else echo "$2=$3" >> "$1"; fi; }
ensure() { local v; v="$(get "$1" "$2")"; if [ -z "$v" ] || echo "$v" | grep -qE 'CHANGE_ME|випадков|тимчасов'; then put "$1" "$2" "$3"; echo "$3"; else echo "$v"; fi; }
for f in SPILKA VNESOK PPOSwiki Ollama profBOT; do [ -f $f/.env ] || cp $f/.env.example $f/.env; done
[ -f VNESOK/.db.env ] || cp VNESOK/.db.env.example VNESOK/.db.env
ensure SPILKA/.env PAPERLESS_SECRET_KEY "$(sec 64)" >/dev/null
ensure SPILKA/.env PAPERLESS_DBPASS "$(sec 32)" >/dev/null
ensure SPILKA/.env CORP_ENGINE_SECRET "$(sec 48)" >/dev/null
ADMIN=$(ensure SPILKA/.env PAPERLESS_ADMIN_PASSWORD "$(sec 20)")
ensure VNESOK/.env APP_KEY "$(sec 32)" >/dev/null
ensure VNESOK/.env STATIC_CRON_TOKEN "$(sec 32)" >/dev/null
DB=$(ensure VNESOK/.env DB_PASSWORD "$(sec 32)");          put VNESOK/.db.env MYSQL_PASSWORD "$DB"
ENG=$(ensure VNESOK/.env CORP_ENGINE_SECRET "$(sec 48)");   put SPILKA/.env VNESOK_ENGINE_SECRET "$ENG"
W1=$(ensure SPILKA/.env CORP_WIKI_TOKEN "$(sec 40)");       put PPOSwiki/.env SPILKA_WIKI_TOKEN "$W1"
W2=$(ensure VNESOK/.env CORP_WIKI_TOKEN "$(sec 40)");       put PPOSwiki/.env VNESOK_WIKI_TOKEN "$W2"
B1=$(ensure SPILKA/.env PROFBOT_SECRET "$(sec 40)");        put profBOT/.env PROFBOT_SECRET "$B1"
B2=$(ensure VNESOK/.env PROFBOT_PAY_SECRET "$(sec 40)");    put profBOT/.env PROFBOT_PAY_SECRET "$B2"
chmod 600 */.env VNESOK/.db.env
echo "Тимчасовий пароль Голови SPILKA (логін director): $ADMIN"
```

Далі вручну:

| Файл | Що вписати |
|---|---|
| `VNESOK/.env` | `MONO_TOKEN` (токен юрособи з web.monobank.ua → «Токени») |
| `profBOT/.env` | `BOT_TOKEN`, ID груп, `BOT_ADMIN_IDS`, `FACULTY_CONTACTS`, `MONO_TOKEN` (див. розділ 12) |
| `Strike/.env` | `LIVEKIT_NODE_IP=<публічна IP>`, `LIVEKIT_USE_EXTERNAL_IP=false`; тестові значення («тест:») мають лишитися порожніми / бойовими |

Секрети Strike (`STRIKE_SHARED_SECRET` для SPILKA, `STRIKE_NOTIFY_SECRET` для VNESOK) з'являться після першого запуску
Strike (розділ 9).

Зробіть копію всіх `.env` і `Strike/secrets` поза сервером (менеджер паролів / зашифрований архів): без них
систему не відновити.

## 8. Перенесення даних із ПК

Пропустіть, якщо це нова система без даних. Робіть до першого запуску модулів на сервері.

Повну процедуру для баз і томів (дампи PostgreSQL/MariaDB, томи з файлами) описано в
[server/README.md → «Перенесення даних із ПК»](../server/README.md#перенесення-даних-із-пк). Коротко: на ПК зробити
дампи й `tar.gz` томів, `scp` на сервер, там створити томи й відновити (розділ «Відновлення», пп. 2–3).

Теки поза git:
```powershell
scp -r D:\dcentralized\PPOSwiki\vault   ppos@<IP>:/opt/dcentralized/PPOSwiki/
scp -r D:\dcentralized\PPOSwiki\data    ppos@<IP>:/opt/dcentralized/PPOSwiki/
scp -r D:\dcentralized\VNESOK\import    ppos@<IP>:/opt/dcentralized/VNESOK/
scp -r D:\dcentralized\SPILKA\import    ppos@<IP>:/opt/dcentralized/SPILKA/
scp -r D:\dcentralized\profBOT\data     ppos@<IP>:/opt/dcentralized/profBOT/
```

Ключі шифрування реєстру (`keys/data.key` у томах `paperless-pposoneu_engine_data` і `firefly-pposoneu_corp_data`)
переносяться разом із томами; перевірте, що вони на місці, інакше реєстр не розшифрується.

## 9. Перший запуск

```bash
cd /opt/dcentralized
bash server/dcentralized.sh start
```

Порядок: Ollama (завантаження моделі ≈ 4,3 ГБ) → SPILKA → VNESOK → PPOSwiki → Strike → profBOT. Модуль без `.env`
пропускається з повідомленням. Перший запуск триває 30–60 хв (збирання образів SPILKA з фронтендом, LibreOffice).

Після першого старту Strike:

```bash
cd /opt/dcentralized/Strike
bash strike.sh shared-secret             # → SPILKA/.env: STRIKE_SHARED_SECRET=
bash strike.sh notify-secret vnesok      # → VNESOK/.env: STRIKE_NOTIFY_SECRET=
nano ../SPILKA/.env; nano ../VNESOK/.env
cd .. && (cd SPILKA && docker compose up -d) && (cd VNESOK && docker compose up -d)
bash Strike/strike.sh sync               # акаунти й кімнати з SPILKA
ls Strike/export/credentials/            # найперший архів з логінами й паролями
bash Strike/strike.sh archive-password   # пароль до архіву
```

Архів завантажте на ПК через `scp` і передайте Голові; далі архіви приходять Голові в Strike.

## 10. Перевірка

```bash
bash server/dcentralized.sh status       # усі контейнери running / healthy
bash server/healthcheck.sh               # «проблем немає» (код виходу 0)
curl -sI https://spilka.pposoneu.org | head -1     # HTTP/2 200 або 302
curl -sI https://vnesok.pposoneu.org | head -1
curl -sI https://wiki.pposoneu.org | head -1
curl -s  https://strike.pposoneu.org/_matrix/client/versions | head -c 80; echo
```

У браузері:
1. `https://spilka.pposoneu.org` → `director` + тимчасовий пароль → змінити пароль → «Налаштування ППОС → Система»: усе зелене.
2. `https://vnesok.pposoneu.org` → вхід Голови (або реєстрація `comitee@pposoneu.org` на новій системі).
3. `https://wiki.pposoneu.org` → вікі з живими даними (через 1–30 хв після старту `wiki-sync`).
4. `https://strike.pposoneu.org` → вхід за логіном з архіву; у кімнаті «Засідання» зробіть тестовий відеовиклик.
5. Тестовий документ: SPILKA → бланк → «На підпис» собі → у Strike прийде PDF → підписати на czo.gov.ua/sign
   (PAdES-B-LTA) → надіслати відповіддю → документ в архіві Paperless.

## 11. Після запуску: обов'язкові кроки

1. Пароль резервних копій збережіть окремо від сервера (`sudo cat /root/.dcentralized-backup-pass`).
2. Перша копія вручну: `bash server/dcentralized.sh backup` → `ls -lh /var/backups/dcentralized/`.
3. Вихідний код для AGPL: `bash server/source.sh` → перевірте `https://spilka.pposoneu.org/source/`.
4. Таймери: `systemctl list-timers 'dcentralized-*'` має показати `dcentralized-backup` і `dcentralized-health`.
5. Пробне відновлення на тестовій машині: хоча б раз на семестр ([server/README.md](../server/README.md#відновлення-з-резервної-копії)).
6. Видаліть тимчасовий пароль Голови з `SPILKA/.env` (рядок `PAPERLESS_ADMIN_PASSWORD` діє лише для першого входу).

## 12. profBOT на сервері

```bash
cd /opt/dcentralized/profBOT
nano .env        # BOT_TOKEN (бойовий), BOT_ADMIN_IDS, FACULTY_CONTACTS, MONO_TOKEN; чати — у SPILKA («Телеграм-бот → Чати бота»),
                 # ADMIN_CHAT_ID/AID_CHAT_ID/… — лише запасні;
                 # PROFBOT_SECRET і PROFBOT_PAY_SECRET (= SPILKA/.env і VNESOK/.env), REGISTRY_BACKEND=spilka, FINANCE_BACKEND=vnesok
sudo chown -R 10010 data                       # користувач контейнера бота
docker compose -p profbot --env-file .env up -d --build
docker compose -p profbot --env-file .env logs -f bot      # «Закріплено ключ spilka / vnesok»
```

Ключі каналу звірте з SPILKA (`docker compose exec docs-engine python -m corp.bot_link`) і VNESOK
(`docker compose exec corp-engine python -m corp.bot_link`). Тестовий бот на сервері не запускайте.
Вебхуки monobank необов'язкові: без них статус підписок опитується кожні `MONO_POLL_MINUTES` хв.

## 13. Оновлення з GitHub

На сервері код не редагують: зміни йдуть через репозиторій (ПК → GitHub → сервер):

```bash
cd /opt/dcentralized
bash server/dcentralized.sh update       # git pull --ff-only, перезбирання змінених образів, запуск, прибирання
bash server/source.sh                    # архів вихідного коду нової версії (AGPL)
bash server/healthcheck.sh
```

Перед великим оновленням виконайте `bash server/dcentralized.sh backup`. Якщо нова версія не запрацювала:
`git log --oneline -5` → `git checkout <попередній-коміт>` → `bash server/dcentralized.sh start`
(потім повернутися: `git checkout main`). Нові змінні в `.env.example` після оновлення додайте у свої `.env`
(`diff <(grep -oE '^[A-Z_]+=' SPILKA/.env.example | sort) <(grep -oE '^[A-Z_]+=' SPILKA/.env | sort)`).

## 14. Резервні копії й відновлення

* Щодня о 03:30: дампи баз, знімки SQLite, томи з файлами, теки модулів (з `.env`, `secrets`, `vault`, `import`),
  шифрування AES-256, ротація `BACKUP_KEEP_DAYS` днів, за бажання rsync на інший сервер (`BACKUP_RSYNC_TARGET`).
* Копії лежать на тому самому диску: обов'язково налаштуйте копію на інший сервер чи сховище.
* Відновлення: [server/README.md](../server/README.md#відновлення-з-резервної-копії).

## 15. Чек-лист безпеки

- [ ] вхід лише за SSH-ключем, root-вхід вимкнено (розділ 2)
- [ ] `sudo ufw status`: відкриті лише 22, 80, 443, 7881, 50100–50200
- [ ] порти 8000/8080/8090 слухають лише `127.0.0.1` (`sudo ss -ltnp | grep -E ':80(00|80|90)'`)
- [ ] `chmod 600` для всіх `.env`, `server/server.env`; `Strike/secrets` доступні лише власнику
- [ ] пароль резервних копій і всі `.env` збережено поза сервером
- [ ] у SPILKA змінено тимчасовий пароль Голови; інших суперкористувачів немає
- [ ] `STRIKE_HEAD_SERVER_ADMIN=false`, федерацію вимкнено (типово)
- [ ] токени monobank і бота: лише в `.env`; якщо «засвітились», їх перевипущено
- [ ] увімкнено копію на інший сервер, перевірено відновлення

## 16. Типові проблеми

| Симптом | Причина й рішення |
|---|---|
| `bash: … /bin/bash^M: bad interpreter` | файли з CRLF; виконайте `sed -i 's/\r$//' server/*.sh Strike/strike.sh` (з git через `.gitattributes` не виникає) |
| `permission denied while trying to connect to the Docker daemon` | не перезайшли після `install.sh` (група `docker`) |
| Caddy: `obtaining certificate … NXDOMAIN` / `timeout` | DNS ще не оновився або порт 80 закритий у панелі хостера |
| `too many certificates already issued` | ліміт Let's Encrypt; не перезапускайте Caddy з неправильним доменом; зачекайте |
| Модуль «немає .env — пропущено» | розділ 7 |
| SPILKA: посилання в листах/Strike ведуть на `localhost` | не виконано `configure.sh` або `.env` перенесено з ПК після нього; запустіть ще раз |
| Відеозасідання без звуку/відео | 7881/tcp і 50100–50200/udp закриті в панелі хостера; `LIVEKIT_NODE_IP` ≠ публічна IP |
| Контейнери перезапускаються, `dmesg` показує OOM | мало пам'яті: перевірте swap (`swapon --show`), `OLLAMA_MEM_LIMIT`, запис засідань (egress) |
| `git pull` у `update` відмовляє (`not possible to fast-forward`) | на сервері змінено файли в git: `git status`; перенесіть зміни в репозиторій, потім `git reset --hard origin/main` |
| Після перенесення реєстр SPILKA не відкривається | немає `keys/data.key` у томі `engine_data` чи `CORP_DATA_KEY`; відновіть із копії |
| Вікі порожня | не скопійовано `PPOSwiki/vault` (розділ 8) |
