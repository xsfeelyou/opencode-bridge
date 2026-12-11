# OpenCode Bridge

[![README in English](https://img.shields.io/badge/README-EN-blue)](README.md)

**OpenCode Bridge** — OpenAI-совместимый мост к бесплатным моделям OpenCode для любых IDE, CLI и SDK. Запускается локально или в локальной сети, отдаёт стандартный `/v1/chat/completions` и не требует сторонних сервисов.

---

## 💡 Идея

OpenCode предлагает бесплатные модели, но у каждой IDE, CLI и SDK свой формат провайдера. Мост решает это один раз: он запускается рядом с вами, переводит стандартный OpenAI API в запросы OpenCode и даёт всем инструментам один и тот же адрес, ключ и список моделей.

Настройте мост один раз — и подключайте Cursor, Zed, Continue, Cline, Aider, OpenClaw или собственный код через OpenAI SDK. Ключ моста проверяется локально и не уходит в OpenCode, личный ключ OpenCode определяет квоту, а между вами и OpenCode нет сторонних сервисов.

---

## ✨ Возможности

### 🔌 OpenAI-совместимый API

- `/v1/chat/completions`, `/v1/completions` и `/v1/models`
- работает с любыми IDE, CLI и SDK, где можно указать свой OpenAI base URL
- локальный и сетевой доступ; `/health` доступен без ключа

### 🔑 Ключи и квота

- отдельный ключ моста и личный ключ OpenCode
- ключ моста проверяется локально и не уходит в OpenCode; личный ключ определяет квоту
- ключ OpenCode проверяется при запуске, подключённый аккаунт печатается в лог

### 🚀 Стриминг и надёжность

- текст и рассуждения приходят по мере генерации, без ожидания всего ответа
- keepalive каждые 15 секунд не даёт прокси и IDE оборвать долгий ответ
- временные сбои сети и ответы 5xx повторяются автоматически, ошибки квоты уходят клиенту сразу

### 🌍 Пул выходов

- запасные маршруты через HTTP(S)- и SOCKS-прокси, если прямой доступ к OpenCode не работает
- при сбое маршрут временно исключается, а запрос идёт через следующий
- лимиты и квоты не обходятся: квотная ошибка не переключает маршрут

### 🧰 Компактные инструменты

- обход серверной проверки OpenCode, которая может отклонять слишком подробные описания и сложные схемы инструментов
- в компактном режиме описания инструментов передаются модели в системном промпте, а не в запросе
- режимы `always` (по умолчанию), `auto` и `never`

### 🧹 Очистка reasoning

- убирает рассуждения из завершённых ходов, чтобы экономить контекст в длинных диалогах
- по умолчанию выключена, потому что может снижать связность истории

### 🖥️ Кроссплатформенность

- Windows, Linux, macOS и FreeBSD
- автозапуск через Startup/Run, systemd/XDG/cron и LaunchAgent
- single-instance lock и файловые логи

---

## 📋 Требования

- Python 3.10 или новее с модулем `venv`; в Debian/Ubuntu установите `python3-venv`.
- Доступ к `opencode.ai`.
- Личный ключ OpenCode опционален; без него используется общий ключ `public`.
- Windows, Linux, macOS или FreeBSD.
- Свободный порт, по умолчанию `34634`.

---

## 🔑 Ключи и лимиты

- `OPENCODE_BRIDGE_API_KEY` — ключ доступа к мосту. Придумайте свой, особенно если мост доступен по сети.
- `OPENCODE_PERSONAL_API_KEY` — ваш личный ключ OpenCode. Определяет квоту.

Это два разных ключа: первый проверяет сам мост и никогда не уходит в OpenCode, второй уходит в OpenCode. Ключ моста не влияет на квоту; его формат не важен, подойдёт любая строка. Если личный ключ не задан, используется общий ключ `public`. На нём free-лимиты заканчиваются быстрее, чем на личном ключе.

Создайте `.env` в корне проекта:

```sh
OPENCODE_BRIDGE_PORT=34634
OPENCODE_BRIDGE_API_KEY=oc_sk_bridge_key
OPENCODE_PERSONAL_API_KEY=oc_sk_personal_key
OPENCODE_BRIDGE_LATEST_CLI_VERSION=0
```

`OPENCODE_BRIDGE_LATEST_CLI_VERSION=1` включает использование последней версии CLI из npm; по умолчанию `0` — проверенная версия.

Замените `OPENCODE_PERSONAL_API_KEY` на свой личный ключ OpenCode, чтобы использовать личную квоту.

При запуске мост проверяет ключ OpenCode и печатает подключённый аккаунт:

```text
Account: user@example.com
```

Если личный ключ не задан, выводится `Account: public key (no personal API key configured)`. Неверный ключ приводит к ошибке `Invalid OpenCode API key: ...` (HTTP 401 при проверке списка моделей); мост завершается до загрузки и проверки моделей и не откатывается на `public`. Ответ HTTP 403 при проверке не трактуется как неверный ключ: мост продолжает запуск, помечает ключ как непроверенный, а запросы затем идут как обычно. Для ключей с ограниченными правами (только inference) данные Console могут быть недоступны — тогда выводится `Account: personal API key (account details unavailable)`.

Если проверка моделей (`--verify-models`, включена по умолчанию) получает HTTP 429, остальные модели всё равно проверяются. В список `/v1/models` попадают только модели, ответившие HTTP 200. Модели с ограничением по региону (HTTP 403 `region_blocked`) выводятся отдельной строкой `...: region blocked (another IP may work)` — их можно включить сменой IP. Модели с HTTP 429 выводятся строкой `...: rate limited (...)`; лимит временный и снимается после сброса. Остальные недоступные модели не выводятся и в список не попадают. Отказ free-канала не доказывает исчерпание квоты: переключитесь на другую free-модель, попробуйте другой ключ или дождитесь сброса.

В примерах ниже используется ключ моста `oc_sk_bridge_key`.

---

## 🌐 Локальное и удалённое подключение

- Локальный адрес: `http://127.0.0.1:34634/v1`.
- Удалённый адрес: `http://<LAN-IP>:34634/v1`.
- Мост слушает все интерфейсы (`0.0.0.0`); подключайтесь по `127.0.0.1` или LAN-IP.
- `/` и `/health` открыты без ключа, остальные эндпоинты требуют `Authorization: Bearer <ключ>`, `X-Api-Key` или `Api-Key`.
- При первом удалённом подключении Windows может запросить разрешение в брандмауэре.

Порт `34634` используется по умолчанию. Адреса и ключ печатаются в логе при старте как есть:

```text
Base URL (Local): http://127.0.0.1:34634/v1
Base URL (Remote): http://192.168.1.10:34634/v1
API key: oc_sk_bridge_key
```

Проверка:

```sh
curl http://127.0.0.1:34634/health
curl -H "Authorization: Bearer oc_sk_bridge_key" http://127.0.0.1:34634/v1/models
```

Запрос чата:

```sh
curl http://127.0.0.1:34634/v1/chat/completions \
  -H "Authorization: Bearer oc_sk_bridge_key" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4.1-flash-free","messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

В PowerShell используйте `curl.exe` и одну строку вместо `\`.

---

## 🔌 Подключение в IDE и CLI

Универсальные параметры:

- Base URL: `http://127.0.0.1:34634/v1` локально или `http://<LAN-IP>:34634/v1` удалённо.
- API Key: `oc_sk_bridge_key`.
- Модель: любое имя из `GET /v1/models`, например `deepseek-v4.1-flash-free`.

> OpenCode CLI здесь нет: он уже работает с OpenCode напрямую и не нуждается в мосте. Мост нужен сторонним IDE, CLI и SDK, которым требуется OpenAI-совместимый endpoint.

<details>
<summary>🖱️ <b>Cursor</b></summary>

1. Settings → Models → OpenAI API Key.
2. Включите Override OpenAI Base URL и укажите `http://127.0.0.1:34634/v1`.
3. В API Key укажите `oc_sk_bridge_key`.
4. Добавьте модель вручную, например `deepseek-v4.1-flash-free`.

</details>

<details>
<summary>⚡ <b>Zed</b></summary>

`settings.json` (`%APPDATA%\Zed\settings.json` в Windows, `~/.config/zed/settings.json` в Linux и macOS; открыть можно командой `zed: open settings file`):

```json
{
  "language_models": {
    "openai_compatible": {
      "OpenCode Bridge": {
        "api_url": "http://127.0.0.1:34634/v1",
        "available_models": [
          {
            "name": "deepseek-v4.1-flash-free",
            "display_name": "DeepSeek V4.1 Flash Free",
            "max_tokens": 300000,
            "max_output_tokens": 64000,
            "reasoning_effort": "max",
            "capabilities": {
              "tools": true,
              "images": true,
              "parallel_tool_calls": true,
              "prompt_cache_key": false,
              "chat_completions": true,
              "interleaved_reasoning": true,
              "max_tokens_parameter": true
            }
          }
        ]
      }
    }
  }
}
```

Не прописывайте API-ключ в `settings.json`. Откройте настройки агента командой `agent: open settings`, перейдите в LLM Providers, выберите `OpenCode Bridge` и введите ключ моста (`oc_sk_bridge_key` или `public`, если ключ моста не задан). Провайдера можно также добавить на этой же странице кнопкой **Add Provider** → OpenAI-compatible вместо ручного редактирования файла. Дополнительно можно экспортировать `OPENCODE_BRIDGE_API_KEY` до запуска Zed. После этого выберите модель в панели агента.

</details>

<details>
<summary>🧩 <b>Continue (VS Code, JetBrains)</b></summary>

`~/.continue/config.yaml`:

```yaml
name: OpenCode Bridge
version: 1.0.0
schema: v1
models:
  - name: OpenCode Free
    provider: openai
    model: deepseek-v4.1-flash-free
    apiBase: http://127.0.0.1:34634/v1
    apiKey: oc_sk_bridge_key
```

</details>

<details>
<summary>🤖 <b>Cline, Roo Code, Kilo Code</b></summary>

- API Provider: `OpenAI Compatible`
- Base URL: `http://127.0.0.1:34634/v1`
- API Key: `oc_sk_bridge_key`
- Model ID: имя из `/v1/models`

</details>

<details>
<summary>🦞 <b>OpenClaw</b></summary>

OpenClaw читает `~/.openclaw/openclaw.json` (JSON5). Добавьте провайдера и модель в существующий конфиг; если файла ещё нет, создайте его с этим содержимым:

```json5
{
  agents: {
    defaults: {
      model: { primary: "opencode-bridge/deepseek-v4.1-flash-free" },
    },
  },
  models: {
    providers: {
      "opencode-bridge": {
        baseUrl: "http://127.0.0.1:34634/v1",
        apiKey: "oc_sk_bridge_key",
        api: "openai-completions",
        models: [
          {
            id: "deepseek-v4.1-flash-free",
            name: "DeepSeek V4.1 Flash Free",
          },
        ],
      },
    },
  },
}
```

Gateway применит изменения автоматически; если он не подхватил новый файл, перезапустите его. Выбрать модель можно также командой `openclaw models set opencode-bridge/deepseek-v4.1-flash-free`.

</details>

<details>
<summary>🛠️ <b>Aider</b></summary>

```sh
aider --openai-api-base http://127.0.0.1:34634/v1 --openai-api-key oc_sk_bridge_key --model openai/deepseek-v4.1-flash-free
```

</details>

<details>
<summary>🐍 <b>OpenAI Python SDK</b></summary>

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:34634/v1", api_key="oc_sk_bridge_key")
response = client.chat.completions.create(
    model="deepseek-v4.1-flash-free",
    messages=[{"role": "user", "content": "Hello"}],
)
print(response.choices[0].message.content)
```

</details>

<details>
<summary>🟩 <b>OpenAI Node SDK</b></summary>

```js
import OpenAI from "openai";

const client = new OpenAI({ baseURL: "http://127.0.0.1:34634/v1", apiKey: "oc_sk_bridge_key" });
const response = await client.chat.completions.create({
  model: "deepseek-v4.1-flash-free",
  messages: [{ role: "user", content: "Hello" }],
});
console.log(response.choices[0].message.content);
```

</details>

---

## ⚙️ Настройки

Значения по умолчанию заданы константами в `core/constants.py`, флаги CLI переопределяют их.

| Параметр | Где задаётся | По умолчанию |
| --- | --- | --- |
| Порт | `--port`, `OPENCODE_BRIDGE_PORT` | `34634` |
| Ключ моста | `--api-key`, `OPENCODE_BRIDGE_API_KEY` | `public` |
| Ключ OpenCode | `--upstream-key`, `OPENCODE_PERSONAL_API_KEY` | `public` |
| Таймаут запроса | `--timeout` | `0` (без общего лимита) |
| Таймаут соединения | `--connect-timeout` | `30` секунд |
| Таймаут простоя чтения | `--read-timeout` | `43200` секунд |
| Таймаут метаданных | `--metadata-timeout` | `30` секунд |
| Интервал heartbeat | `--heartbeat-interval` | `15` секунд (`0` отключает) |
| First-event timeout | `--first-event-timeout`, `OPENCODE_BRIDGE_FIRST_EVENT_TIMEOUT` | `60` секунд (`0` отключает) |
| Body-idle timeout | `--body-idle-timeout`, `OPENCODE_BRIDGE_BODY_IDLE_TIMEOUT` | `300` секунд (`0` отключает) |
| Максимальный размер тела запроса | `--max-request-mb` | `128` МБ |
| HTTP-клиент | `--http-client` | `auto` |
| Версия CLI в `User-Agent` | `--latest-cli-version`, `OPENCODE_BRIDGE_LATEST_CLI_VERSION` | проверенная (`2.2.x`/`2.3.x`); при включении — последняя из npm |
| Попыток на запрос | `--retry-attempts` | `3` |
| Минимальный лимит вывода | `--min-output-tokens`, `OPENCODE_BRIDGE_MIN_OUTPUT_TOKENS` | `32000` |
| Очистка reasoning завершённых ходов | `--trim-reasoning`, `OPENCODE_BRIDGE_TRIM_REASONING` | выключена |
| Проверка моделей при старте | `--verify-models` / `--no-verify-models` | включена |
| Все модели | `--all-models` | только бесплатные |
| Кэш списка моделей | `--models-ttl` | `300` секунд |
| Параллельных проверок | `--verify-concurrency` | `1` |
| Таймаут проверки одной модели | `--verify-timeout` | `30` секунд |
| Reasoning effort | `--reasoning-effort` | `auto` |
| Компактные инструменты | `--compact-tools`, `OPENCODE_BRIDGE_COMPACT_TOOLS` | `always` |
| Повторы исправления вызова инструмента | `--tool-repair-attempts`, `OPENCODE_BRIDGE_TOOL_REPAIR_ATTEMPTS` | `1` |
| Заголовок `x-opencode-request` | `--request-id-header`, `OPENCODE_BRIDGE_REQUEST_ID_HEADER` | выключен |
| Пул выходов | `--egress`, `OPENCODE_BRIDGE_EGRESS` | только `direct` |
| Пауза выхода после сбоя | `--egress-cooldown` | база `60` секунд, максимум `1800` секунд |

По умолчанию мост отправляет в `User-Agent` проверенную версию CLI (`2.2.x`/`2.3.x`), потому что free-tier гейт OpenCode сравнивает клиентскую строку. Флаг `--latest-cli-version` (или `OPENCODE_BRIDGE_LATEST_CLI_VERSION=1`) заставляет брать последнюю версию из npm; включайте его только после проверки, что новая версия проходит гейт. В логе всегда печатается выбранная версия: `OpenCode CLI version: 2.5.1` или `OpenCode CLI version: 2.3.0`.

### 🚀 Стриминг и надёжность

С `stream: true` мост отдаёт ответ по мере генерации: текст и reasoning приходят клиенту чанками, как от обычного OpenAI-совместимого сервера. Аргументы вызовов инструментов собираются целиком и отправляются только после того, как OpenCode подтвердил завершение вызова; если поток оборвался или завершился без вызова, неполные вызовы не отправляются, а клиент получает ошибку. Пока OpenCode молчит, мост раз в 15 секунд отправляет служебный комментарий `: keepalive` в поток, чтобы соединение не закрыли промежуточные прокси и IDE. Успешный поток всегда заканчивается `data: [DONE]`.

#### Таймауты

Общий таймаут запроса по умолчанию отключён (`--timeout 0`), поэтому длинные сессии не обрываются. Отдельно ограничены подключение (30 секунд) и простой чтения (43200 секунд). Для потоковых ответов работают два сторожа: `--first-event-timeout` (60 секунд) ждёт первое событие, `--body-idle-timeout` (300 секунд) — данные между событиями. Значение `0` отключает соответствующий сторож.

#### Повторы при ошибках

При обрыве соединения, ошибке сервера 5xx или обычном 429 (слишком много запросов, но квота не исчерпана) до начала ответа мост повторяет запрос до трёх раз с нарастающей паузой. Если сервер прислал `Retry-After` до 15 минут, мост ждёт указанное время; при наличии другого готового выхода запрос сразу переключается на него. Если ждать нужно дольше 15 минут, ожидание возвращается клиенту. Ошибка квоты `FreeUsageLimitError` не повторяется: сразу уходит клиенту, как у официального клиента. Поток, оборвавшийся до первого контента, повторяется скрыто; после первого контента повтор отключается, и клиент получает ошибку вместо молча обрезанного ответа.

#### Совместимость с OpenAI-клиентами

- В запрос к OpenCode уходят только поля официального клиента: `model`, `messages`, `tools`, `stream`, `stream_options`, `max_completion_tokens`, `temperature`, `stop` и `reasoning_effort`.
- Остальные OpenAI-параметры (`tool_choice`, `response_format`, `top_p`, `n`, `logprobs` и т.п.) игнорируются.
- Сессия OpenCode стабильна в рамках диалога и определяется по первому сообщению пользователя, поэтому модель видит непрерывную историю.
- Запросы OpenCode CLI, пропущенные через мост, сохраняют свои заголовки сессии.

#### Reasoning effort

`reasoning_effort` по умолчанию работает в режиме `auto`: корректное значение из запроса сохраняется, а незаданное не отправляется — как у официального клиента. Принудительный уровень задаётся флагом `--reasoning-effort low|medium|high`; для моделей без поддержки уровней значение не отправляется.

#### Список моделей

Список моделей берётся только из `/inference/v1/models`. Каталог `models.opencode.ai` больше не используется для добавления моделей: он читается только для того, чтобы исключить модели провайдера `opencode-go`. Проверка моделей при старте включена по умолчанию: каждая модель из `/inference/v1/models` проверяется реальным запросом. Проверка при старте выполняется в фоне: мост начинает принимать запросы, не дожидаясь её завершения, а каждая проверенная модель выводится в лог сразу по мере готовности с паузой 5 секунд между проверками. Бесплатные модели, у которых в каталоге только `api.responses`, тоже проверяются через chat-completions и попадают в список при ответе `200`. В список попадают только ответившие `200`; модели с региональным ограничением и `429` показываются отдельными строками и в список не попадают. Отключить проверку можно флагом `--no-verify-models`; тогда в список попадают все модели из `/inference/v1/models` без пробных запросов. `/inference/v1/models` используется также для проверки ключа и как источник списка. Кэш списка обновляется каждые 5 минут; после ошибки следующий цикл запускается через 60 секунд. `--verify-concurrency` и `--verify-timeout` действуют только при включённой проверке.

### 🌍 Пул выходов

Пул нужен, когда прямое подключение к OpenCode не работает или нестабильно: трафик можно пустить через один или несколько прокси. Если в пуле есть маршруты, кроме `direct`, при старте печатается строка `Egress pool: ...` — по ней видно, что настройка применилась.

- `--egress` можно указывать несколько раз; порядок задаёт приоритет: `direct`, HTTP(S)-прокси, SOCKS4/4a/5/5h. Тот же список принимается в `OPENCODE_BRIDGE_EGRESS` через запятую.
- При ошибке соединения, таймауте или недоступности прокси маршрут временно исключается на `--egress-cooldown` секунд (по умолчанию 60), а запрос повторяется через следующий доступный выход. Если временно недоступны все, клиент получает `503` (сервис недоступен) с указанием, когда повторить.
- Пул не обходит лимиты: `FreeUsageLimitError` завершает запрос без смены выхода. Обычный 429 (слишком много запросов) временно отключает выход; если в пуле есть другой готовый маршрут, запрос сразу переключается на него. Если готовых маршрутов нет, клиент получает `429`/`503` с `Retry-After`.
- SOCKS через `wreq` работает без дополнительных пакетов; при `--http-client aiohttp` установите `aiohttp-socks`.

### 🧰 Компактные инструменты

OpenCode может отклонять «богатые» объявления инструментов — длинные описания и сложные JSON-схемы, — причём с той же ошибкой, что и исчерпанную квоту. Компактный режим обходит это ограничение: в запросе остаётся несколько простых инструментов, а полный каталог с описаниями и схемами передаётся модели в системном промпте. Когда модель вызывает инструмент, мост переводит вызов в исходный инструмент клиента, поэтому для IDE всё выглядит как обычно.

`--compact-tools` принимает три значения:

- `always` — компактный режим включён всегда. Значение по умолчанию: лучше всего проходит серверную проверку и подходит большинству клиентов.
- `auto` — режим включается только при большом наборе инструментов (больше восьми) или когда суммарная длина описаний или сложность схем превышает пороги. Подходит, если хочется сохранить прямые объявления в простых случаях.
- `never` — режим выключен, все инструменты объявляются напрямую. Используйте, если серверная проверка не мешает или нужна максимальная точность следования схемам.

Инструменты `skill` и `subagent` объявляются напрямую, как у официального клиента. Реальные инструменты клиента с теми же именами не подменяются.

Если модель сослалась на неизвестный инструмент, передала неверные аргументы или вызвала реальный инструмент напрямую вместо `execute`, мост не обрывает ответ: он повторяет запрос к OpenCode и передаёт модели ошибку как результат инструмента, чтобы она исправила вызов. Число повторов задаёт `--tool-repair-attempts` (по умолчанию `1`, максимум `3`). Если исправить вызов не удалось, он отбрасывается с предупреждением в логе, а остальные вызовы и текст ответа всё равно отдаются клиенту.

### 🧹 Очистка reasoning

`--trim-reasoning` удаляет reasoning из прошлых ходов — тех, что идут до последнего сообщения пользователя. Текущий ход, незавершённые вызовы инструментов и последний ответ не затрагиваются; если модель требует поле при воспроизведении истории, оно остаётся пустым. Это экономит контекст в длинных диалогах, но может снизить связность истории, поэтому по умолчанию выключено.

По умолчанию мост принимает запросы размером до 128 МБ, поэтому большие контексты с файлами не отбиваются ошибкой 413.

---

## 🖥️ Установка и обслуживание по системам

Выберите свою систему и выполните шаги подготовки, затем настройте автозапуск и обслуживание по инструкции для вашей ОС. Требования перечислены в разделе [Требования](#-требования). Команды выполняются из папки проекта.

`start.py` создаёт `.venv` и устанавливает зависимости при первом запуске, поэтому один раз запустите его до настройки автозапуска. Остановка процесса не отключает автозапуск: если автозапуск включён, мост снова стартует после следующего входа в систему или перезагрузки. Менеджер приложения использует single-instance lock в `data/.app.lock`, поэтому на одну папку проекта работает только один экземпляр моста. Вывод приложения, запущенного менеджером, пишется в `logs/manager/application.log`.

### 🧭 Подготовка

**Клонируйте репозиторий**

Команды одинаковы во всех системах; выполните их в терминале вашей ОС:

```sh
git clone https://github.com/xsfeelyou/opencode-bridge.git
cd opencode-bridge
```

**Создайте файл окружения**

| Система | Команда |
| --- | --- |
| Windows | `copy .env-example .env` |
| Linux, macOS, FreeBSD | `cp .env-example .env` |

Задайте `OPENCODE_BRIDGE_PORT`, `OPENCODE_BRIDGE_API_KEY` и при необходимости `OPENCODE_PERSONAL_API_KEY`, как описано в разделе [Ключи и лимиты](#-ключи-и-лимиты).

**Запустите мост**

| Система | Подготовка Python | Запуск |
| --- | --- | --- |
| Windows | Установите Python 3.10+ с [python.org](https://www.python.org/downloads/) и включите «Add python.exe to PATH» | `python start.py` |
| Linux | В Debian/Ubuntu: `sudo apt install python3-venv` (и более новый пакет `python3`, если системный старше 3.10) | `python3 start.py` |
| macOS | Установите Python 3.10+ с [python.org](https://www.python.org/downloads/) или через Homebrew: `brew install python` | `python3 start.py` |
| FreeBSD | `pkg install python3` | `python3 start.py` |

При первом запуске:

- Виртуальное окружение `.venv` создаётся автоматически.
- Необходимые зависимости устанавливаются автоматически.
- Загружается список моделей из OpenCode и печатаются локальный и удалённый базовые адреса.

**Управляйте приложением через `app_manager.py`**

`start.py` не включает и не отключает автозапуск. `app_manager.py` без аргументов открывает интерактивное меню, в котором отображаются локальная версия и версия на GitHub, можно включить или отключить автозапуск, открыть экран состояния приложения с командами запуска, остановки и перезапуска, а также проверить и установить обновления. Обновления ставятся через `git pull`; если локальные правки мешают обычному `git pull`, менеджер сохраняет их в `git stash` и принудительно приводит рабочую копию к удалённой ветке.

| Действие | Windows | Linux, macOS, FreeBSD |
| --- | --- | --- |
| Включить | `.venv\Scripts\python.exe app_manager.py --enable-autostart` | `.venv/bin/python3 app_manager.py --enable-autostart` |
| Отключить | `.venv\Scripts\python.exe app_manager.py --disable-autostart` | `.venv/bin/python3 app_manager.py --disable-autostart` |
| Состояние | `.venv\Scripts\python.exe app_manager.py --status` | `.venv/bin/python3 app_manager.py --status` |
| Запустить | `.venv\Scripts\python.exe app_manager.py --start` | `.venv/bin/python3 app_manager.py --start` |
| Остановить | `.venv\Scripts\python.exe app_manager.py --stop` | `.venv/bin/python3 app_manager.py --stop` |
| Перезапустить | `.venv\Scripts\python.exe app_manager.py --restart` | `.venv/bin/python3 app_manager.py --restart` |
| Проверить обновления | `.venv\Scripts\python.exe app_manager.py --check-updates` | `.venv/bin/python3 app_manager.py --check-updates` |
| Обновить | `.venv\Scripts\python.exe app_manager.py --update` | `.venv/bin/python3 app_manager.py --update` |

<details>
<summary>🪟 <b>Windows</b></summary>

**Запуск**

Кроме запуска из консоли, `start.py` можно открыть двойным щелчком или через контекстное меню «Open with Python».

**Автозапуск**

Менеджер по умолчанию использует ярлык в автозагрузке и при неудаче — значение `Run` в реестре.

*Проверить, включён ли автозапуск*

Диспетчер задач → Приложения автозапуска → `OpenCode Bridge`, или в командной строке:

```bat
dir "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "OpenCode Bridge"
```

Автозапуск отключён, если нет ни ярлыка, ни значения в реестре, либо ярлык отключён в Диспетчере задач → Приложения автозапуска.

*Включить вручную*

Выполните в командной строке из папки проекта:

```bat
copy /y ".venv\Scripts\pythonw.exe" ".venv\Scripts\OpenCode Bridge.exe" >nul
powershell -NoProfile -Command "$startup=[Environment]::GetFolderPath('Startup'); $shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut((Join-Path $startup 'OpenCode Bridge.lnk')); $link.TargetPath=(Resolve-Path '.venv\Scripts\OpenCode Bridge.exe').Path; $link.Arguments=[char]34+(Resolve-Path 'start.py').Path+[char]34; $link.WorkingDirectory=(Get-Location).Path; $link.Save()"
```

Если `OpenCode Bridge` отключён в Диспетчере задач → Приложения автозапуска, включите его там после создания ярлыка.

*Отключить вручную*

```bat
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "OpenCode Bridge" /f 2>nul
```

**Проверка состояния**

```powershell
$root = (Get-Location).Path
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\start.py*" -or $_.CommandLine -like "*$root\core\opencode_bridge.py*" } |
  Select-Object ProcessId, Name, CommandLine
```

Запустите в PowerShell из папки проекта. Если вывода нет, мост не запущен.

**Логи**

```bat
type logs\user.log
type logs\dev.log
type logs\supervisor\user.log
type logs\supervisor\dev.log
type logs\manager\application.log
```

Следить за логом в реальном времени (PowerShell):

```powershell
Get-Content logs\user.log -Tail 50 -Wait
```

**Остановка**

Если мост запущен в консоли, нажмите `Ctrl+C`. Для фонового запуска или автозапуска выполните в PowerShell из папки проекта:

```powershell
$root = (Get-Location).Path
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\start.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\core\opencode_bridge.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

Не используйте `taskkill /IM python.exe`: это может завершить другие программы Python. `start.py` запускает `core/opencode_bridge.py` как дочерний процесс, поэтому нужно остановить оба; первая команда останавливает супервизор до того, как он перезапустит дочерний процесс.

**Перезапуск**

После остановки выполните одну из команд в командной строке:

```bat
.venv\Scripts\python.exe start.py
```

для запуска в консоли или:

```bat
start "" ".venv\Scripts\pythonw.exe" "start.py"
```

для фонового запуска. Если автозапуск использует ярлык в автозагрузке, можно также выполнить:

```bat
start "" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
```

</details>

<details>
<summary>🐧 <b>Linux</b></summary>

**Автозапуск**

`--enable-autostart` использует systemd user service, когда доступна пользовательская сессия systemd. Иначе он откатывается на XDG autostart или cron.

*Проверить, включён ли автозапуск*

systemd user service:

```bash
systemctl --user is-enabled opencode-bridge.service
loginctl show-user "$(id -u)" -p Linger
```

`enabled` означает, что автозапуск включён; `Linger=yes` означает, что пользовательская служба может стартовать до входа в систему.

XDG autostart или cron fallback:

```bash
ls ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep "OpenCode Bridge"
```

Если существует хотя бы desktop-файл или cron-запись, автозапуск включён. Desktop-файл с `Hidden=true` или `X-GNOME-Autostart-enabled=false` считается отключённым.

*Включить вручную*

Выполните из папки проекта:

```bash
PROJECT_DIR="$(pwd)"
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/opencode-bridge.desktop <<EOF
[Desktop Entry]
Type=Application
Name=OpenCode Bridge
Exec="$PROJECT_DIR/.venv/bin/python3" "$PROJECT_DIR/start.py"
Path=$PROJECT_DIR
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
```

Для headless-сервера добавьте запись в `crontab`:

```bash
PROJECT_DIR="$(pwd)"
(crontab -l 2>/dev/null; echo "@reboot \"$PROJECT_DIR/.venv/bin/python3\" \"$PROJECT_DIR/start.py\" # OpenCode Bridge") | crontab -
```

*Отключить вручную*

```bash
rm -f ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep -v "OpenCode Bridge" | crontab -
```

Если автозапуск был включён через systemd:

```bash
systemctl --user disable --now opencode-bridge.service
rm -f ~/.config/systemd/user/opencode-bridge.service
systemctl --user daemon-reload
```

**Проверка состояния**

systemd user service:

```bash
systemctl --user status opencode-bridge.service
```

Команда status также показывает последние строки лога.

Для ручного запуска, XDG или cron:

```bash
ps aux | grep '[s]tart.py'
ps aux | grep '[c]ore/opencode_bridge.py'
```

**Логи**

Журнал systemd:

```bash
journalctl --user -u opencode-bridge.service -n 100 --no-pager
journalctl --user -u opencode-bridge.service -f
```

Файловые логи:

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
```

**Остановка**

systemd user service:

```bash
systemctl --user stop opencode-bridge.service
```

Ручной запуск, XDG или cron (из папки проекта):

```bash
PROJECT_DIR="$(pwd)"
pkill -f "$PROJECT_DIR/[s]tart.py"
pkill -f "$PROJECT_DIR/[c]ore/opencode_bridge.py"
```

В `tmux` или `screen` можно также нажать `Ctrl+C` в сессии; для tmux: `tmux kill-session -t opencode-bridge`.

**Перезапуск**

systemd user service:

```bash
systemctl --user restart opencode-bridge.service
```

Ручной запуск, XDG или cron:

```bash
nohup .venv/bin/python3 start.py >/dev/null 2>&1 &
```

</details>

<details>
<summary>🍎 <b>macOS</b></summary>

**Автозапуск**

`--enable-autostart` устанавливает LaunchAgent в `~/Library/LaunchAgents`.

*Проверить, включён ли автозапуск*

```bash
ls ~/Library/LaunchAgents/com.opencode.bridge.plist
launchctl print gui/$(id -u)/com.opencode.bridge
```

LaunchAgent загружен, если `launchctl print` показывает его конфигурацию. Также можно проверить Системные настройки → Элементы входа.

*Включить вручную*

Выполните из папки проекта:

```bash
PROJECT_DIR="$(pwd)"
LAUNCHER="$HOME/Library/Application Support/OpenCode Bridge/OpenCode Bridge"
mkdir -p "$(dirname "$LAUNCHER")" "$HOME/Library/LaunchAgents"
printf '#!/bin/sh\nexec "%s" "%s"\n' "$PROJECT_DIR/.venv/bin/python3" "$PROJECT_DIR/start.py" > "$LAUNCHER"
chmod +x "$LAUNCHER"
cat > "$HOME/Library/LaunchAgents/com.opencode.bridge.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.opencode.bridge</string>
  <key>ProgramArguments</key><array>
    <string>$LAUNCHER</string>
  </array>
  <key>WorkingDirectory</key><string>$PROJECT_DIR</string>
  <key>EnvironmentVariables</key><dict>
    <key>OPENCODE_BRIDGE_SUPERVISED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>StandardOutPath</key><string>$PROJECT_DIR/logs/autostart.log</string>
  <key>StandardErrorPath</key><string>$PROJECT_DIR/logs/autostart.error.log</string>
</dict></plist>
EOF
launchctl bootstrap gui/$(id -u) "$HOME/Library/LaunchAgents/com.opencode.bridge.plist"
```

*Отключить вручную*

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge 2>/dev/null || true
rm -f ~/Library/LaunchAgents/com.opencode.bridge.plist
rm -f "$HOME/Library/Application Support/OpenCode Bridge/OpenCode Bridge"
```

**Проверка состояния**

```bash
launchctl print gui/$(id -u)/com.opencode.bridge | grep -E 'state|pid'
pgrep -fl 'start.py'
pgrep -fl 'opencode_bridge.py'
```

**Логи**

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
tail -F logs/autostart.log
tail -F logs/autostart.error.log
```

**Остановка**

LaunchAgent:

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge
```

Ручной запуск: нажмите `Ctrl+C` в консоли.

`bootout` останавливает агент для текущей сессии, но не отключает автозапуск: plist остаётся, и мост снова стартует после следующего входа или перезагрузки. Чтобы отключить автозапуск, выполните `.venv/bin/python3 app_manager.py --disable-autostart`.

**Перезапуск**

LaunchAgent:

```bash
launchctl kickstart -k gui/$(id -u)/com.opencode.bridge
```

или:

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.opencode.bridge.plist
```

Ручной запуск:

```bash
.venv/bin/python3 start.py
```

</details>

<details>
<summary>😈 <b>FreeBSD</b></summary>

**Автозапуск**

`--enable-autostart` использует XDG autostart при наличии графической сессии и cron на headless-сервере.

*Проверить, включён ли автозапуск*

```bash
ls ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep "OpenCode Bridge"
```

Если существует хотя бы desktop-файл или cron-запись, автозапуск включён. Desktop-файл с `Hidden=true` или `X-GNOME-Autostart-enabled=false` считается отключённым.

*Включить вручную*

Выполните из папки проекта:

```bash
PROJECT_DIR="$(pwd)"
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/opencode-bridge.desktop <<EOF
[Desktop Entry]
Type=Application
Name=OpenCode Bridge
Exec="$PROJECT_DIR/.venv/bin/python3" "$PROJECT_DIR/start.py"
Path=$PROJECT_DIR
Terminal=false
X-GNOME-Autostart-enabled=true
EOF
```

Для headless-сервера добавьте запись в `crontab`:

```bash
PROJECT_DIR="$(pwd)"
(crontab -l 2>/dev/null; echo "@reboot \"$PROJECT_DIR/.venv/bin/python3\" \"$PROJECT_DIR/start.py\" # OpenCode Bridge") | crontab -
```

*Отключить вручную*

```bash
rm -f ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep -v "OpenCode Bridge" | crontab -
```

**Проверка состояния**

```bash
ps aux | grep '[s]tart.py'
ps aux | grep '[c]ore/opencode_bridge.py'
```

**Логи**

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
```

**Остановка**

Выполните из папки проекта:

```bash
PROJECT_DIR="$(pwd)"
pkill -f "$PROJECT_DIR/[s]tart.py"
pkill -f "$PROJECT_DIR/[c]ore/opencode_bridge.py"
```

В `tmux` или `screen` можно также нажать `Ctrl+C` в сессии; для tmux: `tmux kill-session -t opencode-bridge`.

**Перезапуск**

```bash
nohup .venv/bin/python3 start.py >/dev/null 2>&1 &
```

</details>

### 🧭 Общее для всех систем

**После остановки или сбоя**

Single-instance lock в `data/.app.lock` освобождается при завершении процесса, поэтому мост можно запустить снова сразу. Если вы переместите папку проекта, включите автозапуск заново: запись хранит путь к `start.py`.

### 🕒 Работа 24/7

Мост работает, только пока запущен его процесс. Есть два способа держать его доступным круглосуточно:

- **Домашний ПК или ноутбук** — компьютер должен быть включён и не уходить в сон. Включите автозапуск, чтобы мост поднимался после перезагрузки. Клиенты в той же сети подключаются по LAN-адресу.
- **Свой сервер** — установите мост на VPS или выделенный сервер и включите автозапуск для сеанса сервера: ярлык в Startup или значение в реестре Run в Windows, пользовательский systemd-сервис (с lingering) или cron в Linux, LaunchAgent в macOS, cron в FreeBSD. Для удалённых клиентов откройте порт в файрволе и используйте адрес сервера; задайте надёжный `OPENCODE_BRIDGE_API_KEY`, потому что мост слушает все интерфейсы.

Для временного SSH-сеанса `screen` или `tmux` сохраняют процесс после отключения, но не заменяют автозапуск: после перезагрузки сеанс исчезнет. При необходимости установите их заранее: `pkg install screen` или `pkg install tmux` в FreeBSD.

```bash
# Использование screen
screen -S opencode-bridge
python3 start.py
# Нажмите Ctrl+A, затем D, чтобы отключиться
# Для повторного подключения: screen -r opencode-bridge

# Использование tmux
tmux new -s opencode-bridge
python3 start.py
# Нажмите Ctrl+B, затем D, чтобы отключиться
# Для повторного подключения: tmux attach -t opencode-bridge
```

---

## 🔄 Как это работает

1. **Запуск:** `start.py` создаёт виртуальное окружение, устанавливает зависимости и запускает `core/opencode_bridge.py` под супервизором.
2. **Проверка ключа:** мост проверяет личный ключ OpenCode, печатает подключённый аккаунт, загружает каталог бесплатных моделей и проверяет доступность каждой модели реальным запросом.
3. **Запрос клиента:** IDE, CLI или SDK отправляет OpenAI-совместимый запрос на `/v1/chat/completions` или `/v1/completions`.
4. **Подготовка:** мост оставляет только официальные поля клиента, добавляет служебные заголовки и отправляет запрос в OpenCode через выбранный выход.
5. **Ответ:** текст и reasoning возвращаются потоком; вызовы инструментов отправляются, когда собраны полностью.
6. **Восстановление:** транспортные сбои повторяются, обычные `429` могут сменить выход, квотные ошибки сразу уходят клиенту.
7. **Логирование:** сообщения о запуске и запросы пишутся в `logs/user.log`, ошибки — в `logs/dev.log`.

---

## 📝 Логи

| Файл | Содержимое |
| --- | --- |
| `logs/user.log` | запуск и запросы |
| `logs/dev.log` | ошибки |
| `logs/supervisor/user.log` | запуск и сообщения супервизора |
| `logs/manager/application.log` | вывод приложения, запущенного через `app_manager.py` |
| `logs/autostart.log`, `logs/autostart.error.log` | stdout и stderr LaunchAgent на macOS |

В systemd-режиме на Linux те же сообщения дополнительно попадают в журнал `journalctl --user`. Команды просмотра логов для каждой системы приведены в разделе установки.

---

## ⚠️ Ограничения

- Мост не увеличивает квоту free-моделей.
- Поддерживаются только OpenAI-совместимые `/v1/chat/completions` и `/v1/completions`. `/v1/responses` и Anthropic `/v1/messages` не поддерживаются.
- `stream: true` в `/v1/chat/completions` и `/v1/completions` передаётся потоком; без `stream` ответ по определению приходит целиком.
- Первый видимый текст может появиться не сразу: reasoning-модели сначала генерируют скрытые reasoning-токены, а инструменты вызываются после получения полных аргументов. Heartbeat удерживает соединение, но не ускоряет генерацию.
- Устаревший `role: "function"` отклоняется; используйте `role: "tool"`.
- В компактном режиме модель вызывает инструменты через `execute`, а мост переводит вызов в исходный инструмент. Слабые модели могут чуть хуже следовать схемам.
- Пул выходов переключает маршрут при транспортных ошибках и обычных 429 (не связанных с квотой); `FreeUsageLimitError` не приводит к смене выхода.
- Состав и имена бесплатных моделей меняются на стороне OpenCode.

---

## 🩺 Диагностика

- `invalid api key` — неверный ключ моста.
- `Invalid OpenCode API key: ...` — OpenCode отклонил личный ключ из `OPENCODE_PERSONAL_API_KEY`; исправьте ключ. Мост завершается, модели не загружаются и не проверяются.
- `Cannot verify OpenCode API key, continuing: ...` — не удалось получить данные аккаунта (сеть или ошибка OpenCode); запуск продолжается.
- `Upstream HTTP 429: ...` — лимит free-моделей при запросе. Отказ free-канала не доказывает исчерпание квоты: переключитесь на другую free-модель, попробуйте другой ключ или дождитесь сброса. После такой строки выводится та же подсказка.
- `...: region blocked (another IP may work)` — модель недоступна из текущего региона; её можно включить сменой IP. В `/v1/models` такая модель не попадает.
- `...: rate limited (...)` — модель сейчас отдаёт HTTP 429; лимит временный, мост перепроверяет такие модели при каждом обновлении каталога и возвращает их в список после сброса.
- `Upstream stream error: ...` — OpenCode вернул ошибку внутри потока с HTTP 200; мост записывает её в лог, завершает поток и пишет итоговый статус в строке `chat ... upstream=...`.
- `Egress ... failed (...); cooling down for ...` — выход временно исключён из пула после ошибки соединения; запрос повторён через следующий доступный выход.
- `All egresses are cooling down; next available in ...` — все выходы временно недоступны; клиент получает `503` с `Retry-After`.
- `Compact tool mode enabled: ...` — включён компактный режим работы с инструментами (один раз за запуск).
- `Repairing tool call: ...` — модель сослалась на неизвестный инструмент, передала неверные аргументы или вызвала реальный инструмент напрямую; мост повторяет запрос с ошибкой инструмента, чтобы модель исправила вызов.
- `Tool call repair failed: ...` — исправить вызов не удалось за отведённое число повторов; проблемный вызов отброшен, ответ не прерывается.
- `Dropped tool call: ...` — вызов отброшен из-за неизвестного имени, неверных аргументов или неверного маршрута после исчерпания повторов.
- `Request shape (status ...): ...` — форма отклонённого upstream запроса (число инструментов, их суммарные описания/схемы, наличие `<env>`, размер тела) без содержимого; помогает отличить квоту от отклонения формы. Строка пишется для любого ответа `4xx`/`5xx`.
- Каждая строка лога внутри запроса содержит суффикс `request=msg_...`; идентификатор берётся из входящего `x-opencode-request`, если он валиден, иначе генерируется. При `--request-id-header` тот же идентификатор отправляется upstream в заголовке `x-opencode-request`.
- `Loaded cached model catalog: ...` — список моделей взят с диска, потому что upstream при старте был недоступен.
- `Models verified: 0 available` — все модели недоступны, обычно из-за лимита или региональных ограничений.
- `Cannot load the OpenCode model catalog: ...` — не удалось прочитать каталог для фильтра Go-моделей; список из `/inference/v1/models` продолжает работать.
- `Cannot load models from upstream: ...` — нет доступа к `opencode.ai`; пока список моделей пуст, мост повторяет загрузку каждые 60 секунд.
- `Unexpected error: ... Address already in use` — порт занят, укажите другой через `--port`.
- `request body exceeds ...` / HTTP 413 — увеличьте `--max-request-mb`, если контекст больше 128 МБ.
- `Upstream stream interrupted: ...` — upstream оборвал уже начатый поток; мост завершает ответ корректно, но повторять запрос нужно клиенту.
- `Upstream attempt ... failed ...; retry in ...` — временная ошибка соединения, мост повторяет запрос автоматически.
- Подробные логи: `logs/user.log` и `logs/dev.log`.

---

## 📞 Поддержка

Если возникли проблемы или есть вопросы, откройте [issue](https://github.com/xsfeelyou/opencode-bridge/issues).
