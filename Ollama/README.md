# Ollama · локальний ШІ dCentralize

П'ятий модуль поруч із SPILKA, VNESOK, PPOSwiki і Strike. Замінює LM Studio: на сервері модель працює
в контейнері [Ollama](https://github.com/ollama/ollama) 0.40.17, дані не залишають сервер. Модулі звертаються до нього всередині Docker через мережу
`dcentralized-link` за адресою `http://ollama:11434/v1` (сумісний з OpenAI API). Порт назовні не відкривається.

## Модель `gemma4:e2b-it-qat`

Gemma 4 E2B (2,3 млрд ефективних параметрів, квантування QAT від Google), ліцензія Apache-2.0.
Обрано під сервер ППОС (Xeon E5, 6 ядер, 10 ГБ пам'яті, 100 ГБ диска, без відеокарти):

| | |
|---|---|
| Розмір на диску | ≈ 4,3 ГБ |
| Пам'ять під час роботи | ≈ 5 ГБ разом із контекстом 8K, ліміт контейнера 6 ГБ; після простою (`OLLAMA_KEEP_ALIVE`) модель вивантажується |
| Мови | 140+, зокрема українська |
| Режим роздумів | є, модулі його вимикають (`AI_REASONING_EFFORT=none`), щоб відповідь приходила одразу |
| Обчислення | на кожен токен працює ≈ 2 млрд параметрів, тож на процесорі вона не повільніша за Gemma 3 4B |

Інші варіанти (змінити `OLLAMA_MODEL` і `AI_MODEL` у модулях):
* `gemma4:e4b-it-qat` (≈ 6,1 ГБ на диску) сильніша, але потребує ≈ 7 ГБ пам'яті й на сервері з 10 ГБ разом з усіма модулями не поміщається.
* Моделі 7–12 млрд на 10 ГБ разом з усіма модулями не поміщаються.

## Запуск

```
docker network create dcentralized-link     # один раз на машину (якщо вже є — помилку можна ігнорувати)
docker compose up -d                     # перший раз — завантаження моделі ≈ 4,3 ГБ
docker compose logs -f model-pull        # «success» — модель готова
```

Модулі підключаються до Ollama через свої `.env`:

| Модуль | Змінні |
|---|---|
| SPILKA, VNESOK | `AI_PROVIDER=openai`, `AI_BASE_URL=http://ollama:11434/v1`, `AI_MODEL=gemma4:e2b-it-qat` |
| Strike | `AI_PROVIDER=openai`, `AI_BASE_URL=http://ollama:11434/v1`, `AI_MODEL=gemma4:e2b-it-qat` |

На процесорі довгий запит обробляється хвилинами: у SPILKA варто зменшити `ASSISTANT_CONTEXT_CHARS`
до 6000. Розшифровку записів засідань Strike робить окремо (Whisper), не через Ollama.

## Обслуговування

```
docker compose exec ollama ollama list            # які моделі завантажено
docker compose exec ollama ollama ps              # що зараз у пам'яті
docker compose run --rm model-pull                # завантажити модель з OLLAMA_MODEL
docker compose exec ollama ollama rm <модель>     # видалити непотрібну модель (звільнити диск)
```

Swap сервера (`server/swap.sh`) Ollama не використовує: `memswap_limit` = `mem_limit`.

Модель зберігається в томі Docker `ollama_models`; до резервних копій його включати не потрібно,
бо модель завжди можна завантажити знову.

## Довідник налаштувань (.env)

`.env` необов'язковий: без нього діють типові значення з [.env.example](.env.example).

| Змінна | Типово | Що означає |
|---|---|---|
| `OLLAMA_MODEL` | `gemma4:e2b-it-qat` | модель; той самий рядок вписують в `AI_MODEL` у SPILKA, VNESOK, Strike, profBOT |
| `OLLAMA_CONTEXT_LENGTH` | `8192` | контекст у токенах |
| `OLLAMA_KEEP_ALIVE` | `10m` | скільки модель лишається в пам'яті після запиту |
| `OLLAMA_CPUS`, `OLLAMA_MEM_LIMIT` | `4`, `6g` | обмеження ресурсів контейнера |

## Склад

| Сервіс | Що робить |
|---|---|
| `ollama` (контейнер `dcentralized_ollama`, образ `ollama/ollama:0.40.17`) | сервер моделей; мережа `dcentralized-link` (псевдонім `ollama`), порт 11434 лише всередині Docker |
| `model-pull` | одноразово завантажує `OLLAMA_MODEL` у том `ollama_models` |

## Перевірка

```
docker compose exec ollama ollama run gemma4:e2b-it-qat "Привіт! Відповідай одним реченням українською."
docker run --rm --network dcentralized-link alpine:3.24.4 wget -qO- http://ollama:11434/v1/models
```

## Типові проблеми

| Симптом | Що робити |
|---|---|
| `model-pull` завершився з помилкою | немає інтернету; повторіть `docker compose run --rm model-pull` пізніше |
| Модулі пишуть «ШІ недоступний» | Ollama не в мережі `dcentralized-link` або модель ще не завантажена (`ollama list`) |
| Відповіді обриваються за часом | збільште `AI_TIMEOUT` у модулі; зменште `ASSISTANT_CONTEXT_CHARS` у SPILKA |
| Контейнер перезапускається (OOM) | мало пам'яті: перевірте `OLLAMA_MEM_LIMIT`, вільну пам'ять сервера, `OLLAMA_KEEP_ALIVE` |

## Ліцензія

Конфігурація модуля поширюється під GNU AGPL-3.0-or-later (див. `../LICENSE`, `../NOTICE.md`). Ollama має ліцензію MIT, модель Gemma 4 має ліцензію Apache-2.0.
