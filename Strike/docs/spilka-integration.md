# Strike ↔ SPILKA: контракт інтеграції (v1)

Strike бере все про людей і підрозділи з SPILKA і повертає туди записи засідань і підписи документів.
Обмін іде по HTTP усередині мережі Docker `dcentralized-link` (Strike → `http://spilka-engine:8000`,
SPILKA → `http://strike-core:8000`) з підписом HMAC-SHA256 спільним секретом `STRIKE_SHARED_SECRET`
(однаковий у `.env` обох систем). У SPILKA контракт реалізує `engine/corp/strike.py`; проксі Paperless
маршрути `/api/strike-link/*` назовні не пропускає.

## Підпис запитів (обидва напрямки)

```
X-Strike-Timestamp: <unix-секунди>
X-Strike-Nonce:     <випадковий hex, 16 символів>
X-Strike-Signature: hex(HMAC-SHA256(secret, "<ts>.<nonce>.<METHOD>.<path>." + body))
```

- `path`: шлях без хоста й query (`/strike/api/sync`, `/api/strike-link/directory`).
- `body`: сирі байти тіла (для GET порожнє; для multipart лише частина `meta`, а `meta.files`
  містить `sha256` кожного файлу, який отримувач перевіряє).
- Вікно ±300 с, повтор того самого підпису відхиляється.

## SPILKA віддає (`engine/corp/strike.py`)

### `GET /api/strike-link/directory`: довідник посадових осіб і підрозділів

```json
{
  "version": 1,
  "organization": {"name": "Первинна профспілкова організація студентів ОНЕУ", "short": "ППОС ОНЕУ"},
  "head": {"email": "comitee@pposoneu.org"},
  "credentials_to": ["comitee@pposoneu.org"],
  "officials": [
    {"email": "comitee@pposoneu.org", "name": "Прізвище Ім'я По батькові", "positions": ["Голова ППОС ОНЕУ"]}
  ],
  "units": [
    {"id": "02", "kind": "profkom", "name": "Профспілковий комітет", "short": "Профком",
     "members": [{"email": "comitee@pposoneu.org", "role": "chair", "title": "Голова профкому"}]}
  ]
}
```

| Поле | Значення |
|---|---|
| `officials[]` | чинні посадові особи; один e-mail = один акаунт Strike; `name` стає іменем у Strike без змін |
| `positions[]` | посади, що не прив'язані до підрозділу; посади з `units[].members[].title` додаються автоматично |
| `units[].kind` | `profkom`, `profburo`, `commission` (постійна), `temp_commission` (тимчасова), `working_group` |
| `units[].id` | індекс підрозділу в SPILKA (`02`, `06`, `11-feup`, `13-rg1`); зміна id = новий підрозділ |
| `members[].role` | `chair` (голова), `secretary` (секретар), `member`; голова й секретар керують засіданнями |
| `credentials_to` | куди слати архіви з паролями (Голова, згодом секретар); якщо порожньо, береться з `.env` Strike |
| `valid_until` | для тимчасових комісій і робочих груп (довідково) |
| `spilka` | службове: попередження (спільна пошта), пропущені посади, підрозділи без людей; Strike це поле ігнорує |

Як SPILKA складає довідник: першим іде Голова (спільні скриньки належать йому), далі сталі й власні посади
(крім ректора), голови й секретарі підрозділів, члени підрозділів (вкладки «Посадових осіб»). Особа без імені
чи e-mail акаунта не отримує; якщо дві різні особи мають одну пошту, акаунт отримує лише перша, і з'являється попередження. Профком:
Голова (chair), Головний секретар (secretary), керівництво, голови постійних комісій і профбюро, додаткові
члени. Підрозділи 01 (збори), 03 (Голова) і 12 (профгрупа) кімнат не мають, як і підрозділ без жодної особи.

Strike не видаляє підрозділи, яких немає в довіднику, а лише позначає їх «осиротілими» у звіті. Видаляють їх окремим викликом (нижче). Якщо довідник раптом прибирає понад половину акаунтів, синхронізація зупиняється (захист від помилки).

### `POST /api/strike-link/agenda`: проєкт порядку денного (ШІ SPILKA)

Запит: `{unit_id, unit_name, unit_kind, unit_kind_label, date, time, hint, current:[{title,speaker}], previous:[{date, agenda}], chairs:[ПІБ], secretaries:[ПІБ], requested_by:{name,email}}`
Відповідь: `{"items": [{"title": "Про …", "speaker": "ПІБ або порожньо"}]}`

Якщо SPILKA не відповів, Strike пробує запасний ШІ з тими самими змінними `AI_PROVIDER / AI_MODEL / AI_API_KEY`.

### `POST /api/strike-link/meetings`: запис засідання для протоколу

`multipart/form-data`:
- `meta`: JSON (підпис рахується саме від цих байтів):
  `meeting_id, unit{unit_id,kind,name,short}, title, date, time, place, agenda[], held_on, started_at, ended_at, duration_sec, convened_by{}, started_by{}, members[{name,email,user_id,role,title}], chair[], secretary[], attendance[{name,email,user_id,first_seen,last_seen}], transcript{language,engine,segments[{start,end,text}]} | null, recording{download_path, audio_download_path}, files{audio|transcript:{name,size,sha256}}`
- `audio`: OGG/Opus, моно 32 кбіт/с (~14 МБ/год);
- `transcript`: TXT зі стенограмою (якщо розпізнавання увімкнено).

Відповідь: `{"id": 42, "url": "<SPILKA>/corp/blanky?doc=42"}`, тобто чернетка протоколу (бланк 16 для профкому, 17
для інших) від імені секретаря: дата, присутні, головуючий, питання порядку денного з доповідачами, реєстр
присутніх (бланк 18, додаток), аудіо й стенограма у «Файлах»; якщо налаштовано ШІ, «слухали/ухвалили» заповнюються зі
стенограми у фоні. Strike перешле посилання секретарю.
Повну відеоверсію віддає `GET <Strike>/strike/api/meetings/<id>/recording` (підписаний запит).

### `POST /api/strike-link/signatures/<sig_id>`: підпис з особистих повідомлень

`multipart/form-data`: `meta` = `{request_id, doc_id, sig_id, email, user_id, event_id, room_id, sent_at, filename, files}`,
`file`: файл КЕП або підписаний PDF. SPILKA перевіряє, що запит на підпис існує, належить цьому документу й
цьому e-mail, ще не підписаний і документ на підписі; далі `signing.upload_signature` (файл у `doc_files`,
а коли підписали всі, документ реєструється в архіві). Відповідь: `{doc_id, doc_status, reg_number, archived, waiting[], url}`.
Відмова по суті повертається як 400 з `detail` (Strike показує її підписанту й не повторює запит); при 5xx чи недоступності Strike
тримає файл у черзі.

### `POST /api/strike-link/signatures/<sig_id>/paper` і `/reject`

JSON `{doc_id, sig_id, email, note}` / `{doc_id, sig_id, email, comment}` для «власноруч» і «повернути: …».
Відповідь така сама, як вище.

## Strike приймає (виклики з SPILKA)

База: `https://<домен Strike>/strike/api` (або всередині Docker `http://strike-core:8000/strike/api`). Усі запити підписуються.

| Метод і шлях | Що робить |
|---|---|
| `POST /strike/api/sync` `{}` або `{"directory": {...}, "force": false}` | синхронізувати зараз (SPILKA викликає після будь-якої зміни посад/підрозділів); відповідь містить звіт: `created`, `deactivated`, `handed_over[{email, user_id, old_name, new_name, positions}]` (та сама пошта, нова особа: новий пароль, сеанси попередника завершено), `replaced[{position, old_email, old_name, new_email, new_name}]` (посада перейшла до іншої пошти: новий акаунт, старий деактивовано), `units_created`, `orphaned_units`, `credentials{archive, emailed_to, count}`, `warnings` |
| `POST /strike/api/accounts/regenerate` `{"emails": ["a@b"], "recipients": ["…"]}` | новий акаунт або новий пароль (старі сеанси завершуються); архів іде на `recipients` або `credentials_to` |
| `POST /strike/api/accounts/regenerate` `{"all": true, "confirm": "ТАК"}` | нові паролі всім |
| `DELETE /strike/api/units/<id>` | видалити кімнати підрозділу (спершу видаліть його в SPILKA, інакше 409); історія чатів зберігається в `export\archive\<id>_<дата>.json` |
| `GET /strike/api/status` | акаунти, підрозділи з посиланнями на кімнати, остання синхронізація, черга доставки |
| `GET /strike/api/meetings?unit_id=` | засідання підрозділу (статус, дата, посилання на протокол) |
| `GET /strike/api/meetings/<id>/recording`, `/audio` | файли запису |
| `POST /strike/api/sign/requests` multipart `meta{doc_id, sig_id, email, name, position, title, number, doc_date, summary, link, reminder}` + `file` (PDF) | документ на підпис → особисті повідомлення (текст + PDF); `reminder: true` означає нагадування до наявного запиту; 404, якщо в особи немає акаунта |
| `POST /strike/api/sign/close` `{doc_id, sig_ids?, reason: signed\|paper\|canceled\|rejected, note}` | запит більше не актуальний, бот повідомляє про це в розмові |
| `GET /strike/api/sign/requests?doc_id=` | запити на підпис і їхній стан |
| `GET /strike/api/broadcast/targets` | групи для розсилки (`unit_id, kind, name, short, room_id`) |
| `POST /strike/api/broadcast` multipart `meta{doc_id, title, number, doc_date, summary, note, units: [...] \| "all", mention_all, actor{name,email}}` + файли | розсилка документа в кімнати «Засідання» груп; відповідь `{sent, total, results[]}` |
| `POST /strike/api/notify` JSON `{source, to[], text, html?, ref?}` або multipart `meta` + файли | сповіщення в особисті повідомлення від бота Strike (службова розмова), з підписом модуля; `to` містить e-mail або Matrix ID; підписується секретом модуля `secrets/notify_<модуль>_secret` (VNESOK) або спільним секретом (SPILKA: «повернуто із зауваженнями», нові звернення, ЄДР; через чергу `strike_outbox`, з 25.11.2026 замість пошти); 404, якщо жоден адресат не має акаунта |

Паролі у відповідях API не повертаються, вони є лише в зашифрованому архіві (ZIP AES-256) на пошту і в `export\credentials`.

## Що в SPILKA

1. Налаштування ППОС → Посадові особи: картка Strike (стан, синхронізація, «паролі також Головному
   секретарю»), вкладки «Керівництво й профком», кожне профбюро, кожна комісія/робоча група (голова, секретар,
   члени), «Нова комісія» (постійна / тимчасова / робоча група) і «Видалити». Збереження → фонова
   `POST /strike/api/sync` (за 3 с), видалення → `DELETE /strike/api/units/<id>`.
2. Біля кожної особи показано стан акаунта Strike і кнопку «Згенерувати акаунт Strike» →
   `POST /strike/api/accounts/regenerate`.
3. На підпис → лист і `POST /strike/api/sign/requests`; підписали на сайті, власноруч, скасували чи
   повернули → `POST /strike/api/sign/close`; «Нагадати» → запит із `reminder: true`.
4. Розіслати в Strike біля підписаного документа → `POST /strike/api/broadcast`.
5. Службові маршрути `/api/strike-link/directory|agenda|meetings|signatures/…` (див. вище).
