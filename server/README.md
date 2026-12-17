# server · розгортання dCentralize на VPS

Скрипти для сервера (Ubuntu 24.04 LTS). Код на сервері лежить у `/opt/dcentralized` (найпростіше отримати його через
`git clone` з GitHub), скрипти лежать у `/opt/dcentralized/server`. Покрокову інструкцію з нуля наведено в
[../docs/run-vps.md](../docs/run-vps.md). Файли мають бути з закінченнями рядків LF: у git це гарантує `.gitattributes`
(`*.sh text eol=lf`). Не зберігайте їх у Windows-редакторі з CRLF, інакше буде `/bin/bash^M: bad interpreter`;
виправлення: `sed -i 's/\r$//' server/*.sh`.

| Файл | Що робить |
|---|---|
| `install.sh` | підготовка VPS: Docker Engine + Compose, git, ufw (22, 80, 443/tcp+udp, 7881/tcp, 50100–50200/udp), fail2ban, автоматичні оновлення безпеки, swap 4 ГБ, мережі `dcentralized-link` і `dcentralized-web`, пароль резервних копій, systemd-таймери. `sudo bash server/install.sh` |
| `server.env.example` | домени, пошта для сертифікатів, резервні копії, нагляд. Робоча копія: `server.env` (chmod 600) |
| `configure.sh` | вписує адреси з `server.env` у `.env` модулів: HTTPS-адреси, `127.0.0.1` для портів 8000/8080/8090, адреси сайтів для Caddy. Інші рядки не змінює |
| `dcentralized.sh` | `start` · `stop` · `restart` · `status` · `update` · `logs <модуль>` · `backup` · `health` · `source`; усі модулі в правильному порядку (Ollama → SPILKA → VNESOK → PPOSwiki → Strike → profBOT) |
| `backup.sh` | резервна копія (щодня о 03:30): дампи баз, знімки SQLite, томи з файлами, теки модулів з `.env` і секретами; AES-256; ротація 14 днів; за бажання копія йде rsync на інший сервер |
| `healthcheck.sh` | нагляд (кожні 15 хв): контейнери, HTTPS, сертифікати, диск, пам'ять, остання копія; про зміни пише бот Strike |
| `source.sh` | архів вихідного коду для посилання «Вихідний код (AGPL)» за адресою `https://<сайт>/source/` |
| `swap.sh` | файл підкачки 4 ГБ (інший розмір: `sudo bash swap.sh 6G`); викликається з `install.sh` |
| `systemd/` | таймери `dcentralized-backup` і `dcentralized-health` (встановлює `install.sh`) |
| `strike.sh` (у теці Strike) | керування Strike на Linux, як `strike.ps1` на Windows |

## HTTPS: одна точка входу

Caddy 2.11 працює в контейнері Strike і обслуговує всі домени: `strike.` (Element, Synapse, LiveKit, strike-core),
`spilka.` (SPILKA), `vnesok.` (VNESOK), `wiki.` (PPOSwiki). Вебсервери модулів під'єднані до окремої мережі
`dcentralized-web` (у ній немає баз і API-рушіїв), порти 8000/8080/8090 на сервері слухають лише `127.0.0.1`.
Сертифікати Let's Encrypt видаються й поновлюються самі. Конфігурація лежить у `Strike/caddy/Caddyfile`.
На ПК без доменів ті самі сайти доступні як `http://spilka.localhost`, `http://vnesok.localhost`, `http://wiki.localhost`
(через Caddy Strike) і, як і раніше, `http://localhost:8000`, `:8080`, `:8090`.

## Порядок розгортання

1. VPS: `sudo bash server/install.sh` (код спершу скопіюйте в `/opt/dcentralized`, див. п. 3).
2. DNS: A-записи `strike.`, `spilka.`, `vnesok.`, `wiki.pposoneu.org` на IP сервера. Без них сертифікати не видадуться.
3. Код: `git clone https://github.com/pposoneu/dCentralize.git /opt/dcentralized` (репозиторій публічний, ключі не
   потрібні) або з ПК: `rsync -a --exclude _backup --exclude _patches D:/dcentralized/ user@сервер:/opt/dcentralized/`.
   Секретів (`.env`, `secrets`), `PPOSwiki/vault` і `VNESOK/import` у git немає; переносьте їх лише захищеним каналом
   (scp/rsync через SSH).
4. Адреси: `nano server/server.env`, потім `bash server/configure.sh`.
5. Дані з ПК (див. «Перенесення») переносяться до першого `start` на сервері.
6. Запуск: `bash server/dcentralized.sh start`; перевірка: `bash server/dcentralized.sh status` і `bash server/healthcheck.sh`.
7. Вихідний код: `bash server/source.sh` після кожного оновлення коду.
8. Пароль копій: `sudo cat /root/.dcentralized-backup-pass`. Збережіть його окремо від сервера, без нього копії не відновити.

## Перенесення даних із ПК

На ПК (PowerShell, з теки модуля; контейнери запущені). Дамп пишеться всередині контейнера й копіюється звідти,
бо перенаправлення `>` у PowerShell псує двійкові файли й кодування:

```
cd D:\dcentralized\SPILKA;  docker compose exec -T db pg_dump -U paperless -Fc -f /tmp/spilka.dump paperless;  docker compose cp db:/tmp/spilka.dump .
cd ..\VNESOK;            docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mariadb-dump --single-transaction -u"$MYSQL_USER" "$MYSQL_DATABASE" > /tmp/vnesok.sql';  docker compose cp db:/tmp/vnesok.sql .
cd ..\Strike;            docker compose exec -T postgres pg_dump -U synapse -Fc -f /tmp/strike.dump synapse;  docker compose cp postgres:/tmp/strike.dump .
```

Томи з файлами (архів Paperless, рушії, медіа Synapse, ключі) пакуються так, для кожного тому окремо:
`docker run --rm -v <том>:/v -v ${PWD}:/b alpine:3.24.4 tar -C /v -czf /b/<том>.tar.gz .`
(список: `docker volume ls`; бази й Redis не потрібні). На сервері їх розпаковують у зворотному порядку (див. «Відновлення», пп. 2–3).

## Відновлення з резервної копії

Копія лежить у теці `/var/backups/dcentralized/<дата_час>/`; файли `*.enc` розшифровуються так:

```
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass file:/root/.dcentralized-backup-pass -in X.enc -out X
sha256sum -c SHA256SUMS      # перед розшифруванням — цілісність
```

1. Код і налаштування: `zstd -dc dcentralized-files.tar.zst | tar -C /opt/dcentralized -xf -`.
2. Томи, для кожного `volume-<назва>.tar.gz`:
   `docker volume create <назва> && docker run --rm -v <назва>:/v -v $PWD:/b alpine:3.24.4 sh -c 'tar -C /v -xzf /b/volume-<назва>.tar.gz'`.
   Узгоджені копії SQLite лежать у `_backup_snapshot/` всередині тому (або теки `profBOT/data`); скопіюйте їх на місце
   оригіналів (`__` у назві означає `/`).
3. Бази (запустити лише базу: `docker compose up -d db` / `postgres`):
   - SPILKA: `docker compose exec -T db pg_restore -U paperless -d paperless --clean --if-exists < spilka-postgres.dump`
   - Strike: `docker compose exec -T postgres pg_restore -U synapse -d synapse --clean --if-exists < strike-postgres.dump`
   - VNESOK: `zstd -dc vnesok-mariadb.sql.zst | docker compose exec -T -e MYSQL_PWD=<DB_PASSWORD> db mariadb -u firefly firefly`
4. `bash server/dcentralized.sh start`.

Перевіряйте відновлення хоча б раз на семестр (на тестовій машині).

## Оновлення

`bash server/dcentralized.sh update` виконує `git pull` (якщо код у git), перезбирання змінених образів, запуск і прибирання старих
образів. Потім `bash server/source.sh`. Версії всіх образів закріплені в `docker-compose.yml` модулів.

## Корисні команди

```
bash server/dcentralized.sh status              стан усіх контейнерів
bash server/dcentralized.sh logs SPILKA docs-engine   журнал сервісу модуля
bash server/dcentralized.sh restart             перезапуск усього
bash server/healthcheck.sh                      нагляд зараз (код виходу 1 — є проблеми)
sudo systemctl list-timers 'dcentralized-*'     коли наступні копія й нагляд
sudo journalctl -u dcentralized-backup -n 50    журнал останньої копії
ls -lh /var/backups/dcentralized/               наявні копії
docker system df                                скільки місця займають образи й томи
```

## Типові проблеми

| Симптом | Що робити |
|---|---|
| `configure.sh`: «Створено server/server.env» | заповніть домени й запустіть ще раз |
| Модуль «немає .env — пропущено» | `bash server/configure.sh` створює `.env` з `.env.example`; заповніть секрети (таблиця «Секрети» в кореневому README) |
| Сертифікати не видаються | DNS ще не оновився (`dig +short spilka.pposoneu.org`), порт 80 закритий у панелі хостера |
| Мало пам'яті, контейнери падають (OOM) | `free -h`, swap (`swap.sh`), `OLLAMA_MEM_LIMIT`; найбільше пам'яті бере запис засідань (`egress`) |
| `git pull` у `update`: «not possible to fast-forward» | на сервері змінено файли з git: перевірте `git status`, перенесіть зміни в репозиторій, потім `git reset --hard origin/main` |
| Копія не створилась | `sudo journalctl -u dcentralized-backup`; місце на диску; файл `/root/.dcentralized-backup-pass` |

## Swap

`swap.sh`: файл підкачки 4 ГБ (`/swapfile`), запис у `/etc/fstab`, `vm.swappiness=10`. Повторний запуск безпечний.
На тарифах-контейнерах (OpenVZ/LXC) власний swap заборонений, і скрипт про це повідомить. Ollama в swap не потрапляє
(`memswap_limit` = `mem_limit`): модель або в пам'яті, або не завантажується.
