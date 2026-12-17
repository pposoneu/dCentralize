# Публікація dCentralize на GitHub

Як завантажити проєкт на GitHub, налаштувати репозиторій і з якими труднощами можна зіткнутися (з рішеннями).

> Стан на 17.12.2026. Репозиторій `pposoneu/dCentralize` публічний; `.gitignore` не пускає в нього секрети й дані.
> Публічна історія починається з одного коміту без імен приватних осіб (розділ 2). Розділи 3–5 описують перше надсилання
> й знадобляться, якщо репозиторій доведеться створювати заново.

## Зміст

1. [Що потрапляє в репозиторій і що лишається поза ним](#1-що-потрапляє-в-репозиторій-і-що-лишається-поза-ним)
2. [Публічний чи приватний](#2-публічний-чи-приватний)
3. [Підготовка: акаунт, 2FA, Git](#3-підготовка-акаунт-2fa-git)
4. [Перевірка локального репозиторію перед першим надсиланням](#4-перевірка-локального-репозиторію-перед-першим-надсиланням)
5. [Створення репозиторію на GitHub і перше надсилання](#5-створення-репозиторію-на-github-і-перше-надсилання)
6. [Налаштування репозиторію після надсилання](#6-налаштування-репозиторію-після-надсилання)
7. [Щоденна робота з git](#7-щоденна-робота-з-git)
8. [Труднощі й рішення](#8-труднощі-й-рішення)
9. [Якщо секрет або персональні дані потрапили на GitHub](#9-якщо-секрет-або-персональні-дані-потрапили-на-github)

---

## 1. Що потрапляє в репозиторій і що лишається поза ним

| У репозиторії (≈ 570 файлів, ≈ 25 МБ) | Поза репозиторієм (`.gitignore`) |
|---|---|
| код усіх модулів, Dockerfile, `docker-compose.yml` | `.env`, `.db.env`, `.env.test`, `server/server.env` (секрети) |
| шаблони бланків, Інструкція з діловодства (PDF), Статут і Положення для бота | `Strike/secrets/`, ключі `*.key`, `*.pem`, `credentials.json` |
| `.env.example`, `.env.test.example` (зразки без секретів) | `SPILKA/import/` (архів документів з персональними даними) |
| шрифти (OFL), значки, логотипи, тестові дані (вигадані) | `VNESOK/import/` (банківські виписки, журнал інвентаря) |
| документація, файли GitHub (`.github/`, `CONTRIBUTING.md` …) | `profBOT/data/`, бази `*.db`, `*.sqlite3` |
| | `PPOSwiki/vault/` (вміст вікі, 47 МБ), `PPOSwiki/site/`, зібраний HTML, кеш |
| | `Strike/generated/`, `export/`, `recordings/`; `server/public/source/*.tar.gz` |
| | `profBOT/.python/` (137 МБ вбудованого Python), `_backup/`, `_to_delete/`, `Claude outputs/` |

Перевірити, чому файл ігнорується: `git check-ignore -v <шлях>`. Перевірити, що буде надіслано: `git ls-files`.

## 2. Публічний чи приватний

| | Публічний | Приватний |
|---|---|---|
| Хто бачить код | усі | лише запрошені |
| AGPL (розділ 13) | вимога «надати вихідний код користувачам мережі» виконується самим репозиторієм | виконується архівом `/source/` на сайтах (`server/source.sh`), який працює незалежно від GitHub |
| GitHub Actions | безкоштовно без ліміту хвилин (стандартні раннери) | обмежена безкоштовна квота хвилин на місяць; актуальні ліміти дивіться в тарифі |
| Secret scanning, push protection | безкоштовно | частина функцій платна |
| Ризик | помилково закомічений секрет видно всім (боти сканують GitHub за хвилини) | менший, але не нульовий |

Репозиторій dCentralize публічний. Копію для іншої організації зручно спершу створити приватною, перевірити
(розділ 4) і лише потім відкрити (Settings → General → Danger Zone → Change visibility).

Перед відкриттям імена посадових осіб та інших приватних осіб прибрано з коду, а публічну історію почато з одного
коміту. У коді лишилися вигадані приклади, справжні імена вписують у SPILKA («Налаштування ППОС → Посадові особи»). У репозиторії лишилися
публічні дані організації: ЄДРПОУ, IBAN рахунків ППОС (для сплати внесків), адреси службових скриньок і підписані
офіційні документи (PDF), які вже оприлюднено.

## 3. Підготовка: акаунт, 2FA, Git

1. Акаунт GitHub (<https://github.com/signup>). Для організації краще створити Organization (безкоштовно):
   аватар → «Your organizations» → «New organization» → Free → назва, напр. `pposoneu`. Тоді репозиторій не залежить
   від особистого акаунта однієї людини, а доступ можна передавати.
2. Двофакторна автентифікація (Settings → Password and authentication → 2FA): GitHub вимагає її від тих, хто
   надсилає код. Збережіть коди відновлення.
3. Git for Windows: <https://git-scm.com/download/win> (крок «line endings»: «Checkout as-is, commit as-is»).
4. Одноразові налаштування:
   ```powershell
   git config --global user.name  "Ім'я Прізвище"
   git config --global user.email "ваша@пошта"          # або noreply-адреса GitHub (Settings → Emails)
   git config --global core.longpaths true
   git config --global core.quotepath false
   git config --global init.defaultBranch main
   ```
5. Необов'язково: GitHub CLI (`winget install GitHub.cli`), спрощує створення репозиторію й вхід: `gh auth login`.

## 4. Перевірка локального репозиторію перед першим надсиланням

Спершу перейменуйте теку (якщо ще ні): `D:\CyberPPOS` → `D:\dcentralized` (теку `.git` усередині не чіпайте,
вона переїде разом із текою; порядок описано в [run-local.md, розділ 13](run-local.md#13-перейменування-наявної-теки-dcyberppos--ddcentralized)).

```powershell
cd D:\dcentralized
git status                    # «nothing to commit, working tree clean» (або перелік ваших нових змін)
git log --oneline             # перший коміт
git config user.name; git config user.email     # автор комітів у цьому репозиторії
```

Коміти підписує автор проєкту (`user.name` і `user.email` задано лише для цього репозиторію; e-mail є noreply-адресою
GitHub, Settings → Emails). Інший учасник налаштовує себе так само:
`git config user.name "Ім'я Прізвище"; git config user.email "ваша@пошта"`.

### 4.1. Тека `.github`

Шаблони issue й PR, GitHub Actions (тести всіх модулів) і Dependabot лежать у `.github/` і вже є в репозиторії.

### 4.2. Перевірка на секрети й дані

Обов'язково перед першим `push`:

```powershell
git ls-files | Select-String -Pattern '\.env$|\.db\.env$|secrets/|\.key$|\.pem$|\.db$|/import/|vault/'   # порожньо
git grep -nE "BOT_TOKEN=[0-9]{6,}:|MONO_TOKEN=[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY" -- . ":!docs/*"  # порожньо
git count-objects -vH         # size-pack: розмір, що піде на GitHub (≈ 20 МБ)
```

Додатково можна запустити сканер секретів gitleaks (Docker): `docker run --rm -v "${PWD}:/repo" zricethezav/gitleaks:latest detect --source /repo -v`.

## 5. Створення репозиторію на GitHub і перше надсилання

### 5.1. Створити порожній репозиторій

Вебінтерфейс: «+» → New repository → власник (ваша організація) → назва `dCentralize` → опис
«Цифрова інфраструктура ППОС ОНЕУ: діловодство, фінанси, вікі, Strike, бот, локальний ШІ» → Public →
не ставте галочки «Add a README», «.gitignore», «license» (усе вже є локально, інакше буде конфлікт історій) →
Create repository.

Або в терміналі: `gh repo create pposoneu/dCentralize --public --source . --remote origin`.

### 5.2. Надіслати код

```powershell
cd D:\dcentralized
git remote add origin https://github.com/pposoneu/dCentralize.git     # ваша адреса з GitHub
git push -u origin main
```

Під час першого `push` відкриється вікно Git Credential Manager → «Sign in with your browser» → підтвердіть у
браузері (з 2FA). Пароль від акаунта GitHub у терміналі не приймається з 2021 року; працюють лише вхід через браузер,
токен або SSH-ключ.

Інший варіант: SSH-ключ.
```powershell
ssh-keygen -t ed25519 -C "ваша@пошта"
Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub | Set-Clipboard     # GitHub → Settings → SSH and GPG keys → New SSH key → вставити
ssh -T git@github.com                                               # «Hi …! You've successfully authenticated»
git remote set-url origin git@github.com:pposoneu/dCentralize.git
git push -u origin main
```

### 5.3. Перевірка

Оновіть сторінку репозиторію: файли, README з таблицею модулів; вкладка Actions → запуск «Тести» (8–15 хв;
зелена галочка = усі тести модулів пройшли).

## 6. Налаштування репозиторію після надсилання

| Де | Що зробити |
|---|---|
| Settings → General | Features: Issues увімкнути, Discussions за бажанням, Wiki вимкнути (вікі веде PPOSwiki); Pull Requests: «Allow squash merging», «Automatically delete head branches» |
| Settings → Branches → Add rule (або Rulesets) для `main` | «Require a pull request before merging», «Require status checks to pass» → обрати перевірки з workflow «Тести», «Block force pushes» (у приватному репозиторії на безкоштовному тарифі це недоступне) |
| Settings → Advanced Security | увімкнути Dependabot alerts, Dependabot security updates, Secret scanning, Push protection і Private vulnerability reporting (на нього посилається `SECURITY.md`). У приватному репозиторії на безкоштовному тарифі останні три недоступні, тоді вразливості надсилають на e-mail із `SECURITY.md` |
| Settings → Actions → General | Workflow permissions: «Read repository contents» (типово) |
| Settings → Collaborators and teams | запросити членів команди з потрібними правами (Write / Maintain); в організації можна запрошувати команди |
| About (шестерня на головній) | опис, сайт `https://wiki.pposoneu.org`, теми: `paperless-ngx`, `firefly-iii`, `matrix`, `telegram-bot`, `trade-union`, `ukraine` |
| Releases | «Create a new release» → тег `v1.0.0` → опис із `CHANGELOG.md` |

## 7. Щоденна робота з git

```powershell
git switch main; git pull                         # свіжа версія
git switch -c fix/kosht-zalyshok                 # гілка для зміни
# … зміни, тести модуля …
git add -A; git status                           # перевірте, що додаються лише потрібні файли
git commit -m "VNESOK: виправити залишок на початок Кошторису"
git push -u origin fix/kosht-zalyshok            # → GitHub запропонує «Compare & pull request»
```

Після злиття PR: на сервері `bash server/dcentralized.sh update` (див. [run-vps.md, розділ 13](run-vps.md#13-оновлення-з-github)).
Правила внесків описано в [CONTRIBUTING.md](../CONTRIBUTING.md).

## 8. Труднощі й рішення

### 8.1. «detected dubious ownership in repository»
Перший коміт створено інструментом, що працював із теки через віртуальну машину, тож власник файлів `.git` може
відрізнятися від вашого користувача Windows. Git тоді відмовляється працювати з репозиторієм.
Рішення: `git config --global --add safe.directory D:/dcentralized` (або, від адміністратора:
`takeown /f D:\dcentralized\.git /r /d y`).

### 8.2. Автентифікація: «Support for password authentication was removed», 403, «Permission denied (publickey)»
* пароль акаунта для git не діє: використовуйте Git Credential Manager (вхід через браузер), токен або SSH-ключ;
* токен (Settings → Developer settings → Personal access tokens): для fine-grained потрібен доступ до репозиторію з
  правами Contents: Read and write і Workflows: Read and write (без останнього GitHub відхилить надсилання
  файлів `.github/workflows/*.yml`: «refusing to allow a Personal Access Token to create or update workflow»);
  для класичного токена потрібні scopes `repo` і `workflow`;
* 403 у репозиторії організації: у організації може бути заборонено доступ класичних токенів чи OAuth-застосунків:
  Organization → Settings → Third-party access / Personal access tokens;
* `Permission denied (publickey)`: ключ не додано в GitHub або SSH-агент не бачить ключ: `ssh -vT git@github.com`.

### 8.3. «rejected — fetch first» / «non-fast-forward» під час першого push
Репозиторій на GitHub створено з README чи ліцензією. Рішення: видалити й створити порожній, або
`git pull --rebase origin main` (розв'язати конфлікти, `git rebase --continue`) і знову `git push`.

### 8.4. Великі файли
* GitHub блокує файли понад 100 МБ і попереджає про файли понад 50 МБ; один push може мати до 2 ГБ.
* Найбільші файли проєкту в репозиторії < 10 МБ (Статут і Положення в `profBOT/documents`, Інструкція в SPILKA).
  Великі (вбудований Python 137 МБ) лежать поза git; внутрішні матеріали (брендбук `.pptx`, 24 МБ) лежать поза git і поза вікі.
* Для великих двійкових файлів є Git LFS: `git lfs install`,
  `git lfs track "*.pptx"`, коміт `.gitattributes`. Квота LFS на безкоштовному тарифі обмежена (сховище й трафік),
  актуальні ліміти є в документації GitHub. Інший варіант: окремий приватний репозиторій для `vault/`.
* Перше надсилання обривається (`RPC failed; HTTP 400/500`, `the remote end hung up unexpectedly`) через повільний
  інтернет: `git config http.postBuffer 524288000` і повторіть, або надсилайте через SSH.

### 8.5. Кінці рядків (CRLF / LF)
* Повідомлення `warning: in the working copy of '…', LF will be replaced by CRLF` лише інформує.
* `.gitattributes` фіксує: у репозиторії LF; `*.sh` завжди LF (інакше на сервері `/bin/bash^M: bad interpreter`),
  `*.ps1`/`*.cmd` CRLF. Не змінюйте `core.autocrlf` у цьому репозиторії (стоїть `false`).
* Якщо після клонування `git status` показує «змінені» файли, хоча ви нічого не міняли, переіндексуйте:
  `git add --renormalize .` і закомітьте (або `git restore .`, якщо змін справді немає).

### 8.6. Кириличні назви файлів і довгі шляхи
* `git status` показує `"\320\227\320\262\321\226\321\202"` замість назв: допоможе `git config --global core.quotepath false`.
* `Filename too long` на Windows: `git config --global core.longpaths true` (і за потреби увімкнути довгі шляхи
  Windows: `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 1`).
* На macOS назви з «й», «ї» можуть мати іншу нормалізацію Unicode: `git config --global core.precomposeunicode true`.
* GitHub показує кириличні назви коректно; у посиланнях вони кодуються (`%D0%…`), і це нормально.

### 8.7. Права на виконання скриптів
Windows не зберігає біт виконання. У репозиторії він уже встановлений для `server/*.sh`, `Strike/strike.sh`,
`SPILKA/paperless/init/*.sh` (`core.fileMode=false`, щоб Windows його не «губила»). Новий скрипт:
`git update-index --chmod=+x шлях/до/скрипта.sh`. Скрипти dCentralize і так запускаються через `bash скрипт.sh`.

### 8.8. GitHub Actions червоні
* Відкрийте Actions → запуск → червоний крок → журнал.
* «LibreOffice … Unable to locate package» означає тимчасовий збій дзеркала Ubuntu: «Re-run jobs».
* Тести VNESOK зі справжньою випискою банку в CI пропускаються (`skipped`), так і має бути.
* Крок «Жодних секретів і даних у репозиторії» червоний: у git потрапив файл, якого там бути не повинно:
  `git rm --cached <файл>`, коміт, і див. розділ 9, якщо це секрет.
* Хвилини Actions для приватного репозиторію закінчилися: тести можна запускати локально або зробити репозиторій
  публічним.

### 8.9. Dependabot засипає запитами на злиття
Він налаштований на щотижневі оновлення з лімітом (`.github/dependabot.yml`). Версії в dCentralize закріплені свідомо:
зливайте оновлення лише після зелених тестів і пробного запуску; основні оновлення (Paperless-ngx, Firefly III,
Synapse, PostgreSQL) зливайте окремо, з резервною копією. Зайве можна закрити з коментарем `@dependabot ignore this major version`.

### 8.10. Ліцензія та чужі компоненти
* Проєкт: AGPL-3.0-or-later (`LICENSE`), сторонні компоненти й шрифти описано в `NOTICE.md`. Не видаляйте файли ліцензій
  шрифтів (`OFL-*.txt`) і бібліотек.
* GitHub автоматично визначить ліцензію з `LICENSE` і покаже її на головній сторінці.
* Вихідний код запущеної версії для користувачів мережі надає `/source/` на сайтах; оновлюйте його
  `bash server/source.sh` після кожного оновлення (незалежно від GitHub).

### 8.11. Кодування й «кракозябри»
Усі файли в UTF-8. PowerShell 5.1 може показувати кирилицю з git неправильно: `chcp 65001` або Windows Terminal +
PowerShell 7. У VS Code обирайте кодування «UTF-8» (не «UTF-8 with BOM») для `.env`, `.py`, `.md`.

### 8.12. Антивірус і синхронізація хмарою
Windows Defender сповільнює git на тисячах файлів; додайте `D:\dcentralized` у винятки (Settings → Virus & threat
protection → Exclusions), якщо це дозволено політикою. Не тримайте репозиторій у OneDrive/Dropbox: синхронізація
псує `.git`.

## 9. Якщо секрет або персональні дані потрапили на GitHub

Видалення файлу новим комітом не прибирає його з історії, а публічний репозиторій сканують боти, тож вважайте секрет
скомпрометованим з моменту надсилання.

1. Негайно змініть секрет: перевипустіть токен бота (@BotFather → `/revoke`), токен monobank, паролі; для секретів
   каналів (`*_SECRET`, `*_TOKEN`) задайте нові значення в обох модулях пари й перезапустіть їх. Секрети, які не можна змінювати
   (`APP_KEY`, `PAPERLESS_SECRET_KEY`): оцініть ризик і за потреби мігруйте.
2. Персональні дані: повідомте Голову, бо можливий витік персональних даних має наслідки за законом «Про захист
   персональних даних»; зробіть репозиторій приватним, доки не очищено історію.
3. Очистіть історію інструментом `git filter-repo` (`pip install git-filter-repo`):
   ```bash
   git filter-repo --invert-paths --path VNESOK/import --path SPILKA/.env
   git push origin --force --all && git push origin --force --tags
   ```
   Усі, хто клонував репозиторій, мають клонувати його заново.
4. Кеші GitHub (сторінки комітів, PR, форки) можуть зберігати старі дані; зверніться в GitHub Support із проханням
   прибрати кешовані подання; форки інших людей очищаються лише ними.
5. Додайте шлях у `.gitignore`, щоб це не повторилося, і увімкніть Push protection (розділ 6).
