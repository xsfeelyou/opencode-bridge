# OpenCode Bridge

[![README in Russian](https://img.shields.io/badge/README-RU-blue)](README_RU.md)

**OpenCode Bridge** is an OpenAI-compatible bridge to free OpenCode models for any IDE, CLI, or SDK. It runs locally or on your local network, exposes the standard `/v1/chat/completions` endpoint, and requires no third-party services.

---

## 💡 Idea

OpenCode offers free models, but every IDE, CLI, and SDK expects its own provider format. The bridge solves this once: it runs next to you, translates the standard OpenAI API into OpenCode requests, and gives every tool the same endpoint, key, and model list.

Configure the bridge once and connect Cursor, Zed, Continue, Cline, Aider, OpenClaw, or your own code through the OpenAI SDK. The bridge key is checked locally and never sent to OpenCode, your personal OpenCode key determines the quota, and no third-party service sits in between.

---

## ✨ Features

### 🔌 OpenAI-compatible API

- `/v1/chat/completions`, `/v1/completions`, and `/v1/models`
- works with any IDE, CLI, or SDK that supports a custom OpenAI base URL
- local and LAN access; `/health` is available without a key

### 🔑 Keys and quota

- separate bridge key and personal OpenCode key
- the bridge key is checked locally and never sent to OpenCode; the personal key determines the quota
- the OpenCode key is checked at startup and the connected account is printed

### 🚀 Streaming and reliability

- text and reasoning arrive as they are generated, without waiting for the full response
- a keepalive every 15 seconds stops proxies and IDEs from dropping long responses
- temporary network failures and 5xx responses are retried automatically; quota errors go straight to the client

### 🌍 Egress pool

- fallback routes through HTTP(S) and SOCKS proxies when direct access to OpenCode does not work
- on failure, a route is temporarily excluded and the request goes through the next one
- limits and quota are not bypassed: a quota error never switches the route

### 🧰 Compact tools

- works around the OpenCode server check that may reject overly detailed tool descriptions and complex schemas
- in compact mode, tool descriptions are passed to the model in the system prompt instead of the request
- `always` (default), `auto`, and `never` modes

### 🧹 Reasoning trimming

- removes reasoning from completed turns to save context in long dialogues
- disabled by default because it can reduce history coherence

### 🖥️ Cross-platform

- Windows, Linux, macOS, and FreeBSD
- autostart via Startup/Run, systemd/XDG/cron, and LaunchAgent
- single-instance lock and file logs

---

## 📋 Requirements

- Python 3.10 or newer with the `venv` module; on Debian/Ubuntu install `python3-venv`.
- Network access to `opencode.ai`.
- A personal OpenCode API key is optional; without it the shared `public` key is used.
- Windows, Linux, macOS, or FreeBSD.
- A free port, `34634` by default.

---

## 🔑 Keys and limits

- `OPENCODE_BRIDGE_API_KEY` — the access key for the bridge. Pick your own, especially if the bridge is reachable over the network.
- `OPENCODE_PERSONAL_API_KEY` — your personal OpenCode key. It determines your quota.

These are two different keys: the first one is checked by the bridge itself and never leaves for OpenCode, the second one is sent to OpenCode. The bridge key does not affect quota; its format does not matter, any string works. If no personal key is set, the shared `public` key is used. Free limits run out faster on it than on a personal key.

Create a `.env` file in the project root:

```sh
OPENCODE_BRIDGE_PORT=34634
OPENCODE_BRIDGE_API_KEY=oc_sk_bridge_key
OPENCODE_PERSONAL_API_KEY=oc_sk_personal_key
OPENCODE_BRIDGE_LATEST_CLI_VERSION=0
```

`OPENCODE_BRIDGE_LATEST_CLI_VERSION=1` enables the latest CLI version from npm; the default `0` keeps the verified version.

Replace `OPENCODE_PERSONAL_API_KEY` with your personal OpenCode key to use your personal quota.

On startup the bridge checks the OpenCode key and prints the connected account:

```text
Account: user@example.com
```

If no personal key is set, it prints `Account: public key (no personal API key configured)`. An invalid key produces `Invalid OpenCode API key: ...` (HTTP 401 while checking the model list); the bridge exits before loading and verifying models and does not fall back to `public`. An HTTP 403 during the check is not treated as an invalid key: the bridge keeps starting, marks the key as unverified, and requests proceed normally. Keys with restricted permissions (inference only) may not have access to Console data — in that case the bridge prints `Account: personal API key (account details unavailable)`.

If model verification (`--verify-models`, enabled by default) receives HTTP 429, the remaining models are still checked. Only models that answer HTTP 200 are added to `/v1/models`. Models blocked by region (HTTP 403 `region_blocked`) are printed as a separate `...: region blocked (another IP may work)` line and can be enabled by changing IP. Models with HTTP 429 are printed as `...: rate limited (...)`; the limit is temporary and is lifted after the reset. Other unavailable models are not printed and do not enter the list. A free-channel refusal does not prove the quota is exhausted: switch to another free model, try another key, or wait for the reset.

The examples below use the bridge key `oc_sk_bridge_key`.

---

## 🌐 Local and remote connection

- Local address: `http://127.0.0.1:34634/v1`.
- Remote address: `http://<LAN-IP>:34634/v1`.
- The bridge listens on all interfaces (`0.0.0.0`); connect via `127.0.0.1` or the LAN IP.
- `/` and `/health` are open without a key; all other endpoints require `Authorization: Bearer <key>`, `X-Api-Key`, or `Api-Key`.
- On the first remote connection Windows may ask for firewall permission.

Port `34634` is used by default. Addresses and the key are printed to the log on startup as is:

```text
Base URL (Local): http://127.0.0.1:34634/v1
Base URL (Remote): http://192.168.1.10:34634/v1
API key: oc_sk_bridge_key
```

Check it:

```sh
curl http://127.0.0.1:34634/health
curl -H "Authorization: Bearer oc_sk_bridge_key" http://127.0.0.1:34634/v1/models
```

Send a chat request:

```sh
curl http://127.0.0.1:34634/v1/chat/completions \
  -H "Authorization: Bearer oc_sk_bridge_key" \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-v4.1-flash-free","messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

In PowerShell use `curl.exe` and a single line instead of `\`.

---

## 🔌 Connecting from IDEs and CLIs

Common parameters:

- Base URL: `http://127.0.0.1:34634/v1` locally or `http://<LAN-IP>:34634/v1` remotely.
- API Key: `oc_sk_bridge_key`.
- Model: any name from `GET /v1/models`, for example `deepseek-v4.1-flash-free`.

> OpenCode CLI is not listed here: it already works with OpenCode directly and does not need the bridge. The bridge is for third-party IDEs, CLIs, and SDKs that require an OpenAI-compatible endpoint.

<details>
<summary>🖱️ <b>Cursor</b></summary>

1. Settings → Models → OpenAI API Key.
2. Enable Override OpenAI Base URL and set `http://127.0.0.1:34634/v1`.
3. Set the API Key to `oc_sk_bridge_key`.
4. Add a model manually, for example `deepseek-v4.1-flash-free`.

</details>

<details>
<summary>⚡ <b>Zed</b></summary>

`settings.json` (`%APPDATA%\Zed\settings.json` on Windows, `~/.config/zed/settings.json` on Linux and macOS; open it with `zed: open settings file`):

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

Do not put the API key in `settings.json`. Open Agent Settings with `agent: open settings`, go to LLM Providers, select `OpenCode Bridge`, and enter the bridge key (`oc_sk_bridge_key`, or `public` if the bridge key is not set). You can also add the provider from the same page with **Add Provider** → OpenAI-compatible instead of editing the file. Alternatively, export `OPENCODE_BRIDGE_API_KEY` before starting Zed. Then pick the model in the Agent Panel.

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
- Model ID: a name from `/v1/models`

</details>

<details>
<summary>🦞 <b>OpenClaw</b></summary>

OpenClaw reads `~/.openclaw/openclaw.json` (JSON5). Merge the provider and model into the existing config; if the file does not exist yet, create it with this content:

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

The Gateway applies the change automatically; if it does not pick up the new file, restart it. You can also select the model with `openclaw models set opencode-bridge/deepseek-v4.1-flash-free`.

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

## ⚙️ Settings

Defaults are defined in `core/constants.py`; CLI flags override them.

| Setting | Where to set it | Default |
| --- | --- | --- |
| Port | `--port`, `OPENCODE_BRIDGE_PORT` | `34634` |
| Bridge key | `--api-key`, `OPENCODE_BRIDGE_API_KEY` | `public` |
| OpenCode key | `--upstream-key`, `OPENCODE_PERSONAL_API_KEY` | `public` |
| Request timeout | `--timeout` | `0` (no overall limit) |
| Connect timeout | `--connect-timeout` | `30` seconds |
| Read idle timeout | `--read-timeout` | `43200` seconds |
| Metadata timeout | `--metadata-timeout` | `30` seconds |
| Heartbeat interval | `--heartbeat-interval` | `15` seconds (`0` disables) |
| First-event timeout | `--first-event-timeout`, `OPENCODE_BRIDGE_FIRST_EVENT_TIMEOUT` | `60` seconds (`0` disables) |
| Body-idle timeout | `--body-idle-timeout`, `OPENCODE_BRIDGE_BODY_IDLE_TIMEOUT` | `300` seconds (`0` disables) |
| Maximum request body size | `--max-request-mb` | `128` MB |
| HTTP client | `--http-client` | `auto` |
| CLI version in `User-Agent` | `--latest-cli-version`, `OPENCODE_BRIDGE_LATEST_CLI_VERSION` | verified (`2.2.x`/`2.3.x`); when enabled — latest from npm |
| Attempts per request | `--retry-attempts` | `3` |
| Minimum output limit | `--min-output-tokens`, `OPENCODE_BRIDGE_MIN_OUTPUT_TOKENS` | `32000` |
| Trim reasoning from completed turns | `--trim-reasoning`, `OPENCODE_BRIDGE_TRIM_REASONING` | disabled |
| Verify models on startup | `--verify-models` / `--no-verify-models` | enabled |
| All models | `--all-models` | free models only |
| Model list cache | `--models-ttl` | `300` seconds |
| Parallel verification checks | `--verify-concurrency` | `1` |
| Per-model verification timeout | `--verify-timeout` | `30` seconds |
| Reasoning effort | `--reasoning-effort` | `auto` |
| Compact tools | `--compact-tools`, `OPENCODE_BRIDGE_COMPACT_TOOLS` | `always` |
| Tool call repair attempts | `--tool-repair-attempts`, `OPENCODE_BRIDGE_TOOL_REPAIR_ATTEMPTS` | `1` |
| `x-opencode-request` header | `--request-id-header`, `OPENCODE_BRIDGE_REQUEST_ID_HEADER` | disabled |
| Egress pool | `--egress`, `OPENCODE_BRIDGE_EGRESS` | `direct` only |
| Pause for a failed egress | `--egress-cooldown` | base `60` seconds, maximum `1800` seconds |

By default the bridge sends the verified CLI version (`2.2.x`/`2.3.x`) in `User-Agent`, because the OpenCode free-tier gate compares the client string. The `--latest-cli-version` flag (or `OPENCODE_BRIDGE_LATEST_CLI_VERSION=1`) makes it use the latest version from npm; enable it only after confirming that the new version passes the gate. The log always prints the selected version: `OpenCode CLI version: 2.5.1` or `OpenCode CLI version: 2.3.0`.

### 🚀 Streaming and reliability

With `stream: true` the bridge returns the response as it is generated: text and reasoning arrive as chunks, as from a regular OpenAI-compatible server. Tool call arguments are collected and sent only after OpenCode confirms the call is complete; if the stream breaks or ends without a call, incomplete calls are not sent and the client receives an error. While OpenCode is silent, the bridge sends a service `: keepalive` comment in the stream every 15 seconds so intermediate proxies and IDEs do not close the connection. A successful stream always ends with `data: [DONE]`.

#### Timeouts

The overall request timeout is disabled by default (`--timeout 0`), so long sessions are not cut off. Connection establishment (30 seconds) and read idle (43200 seconds) are limited separately. Streaming responses are protected by two timeouts: `--first-event-timeout` (60 seconds) waits for the first event, and `--body-idle-timeout` (300 seconds) waits for data between events. A value of `0` disables the corresponding timeout.

#### Retries on errors

On a connection reset, a server 5xx error, or a regular 429 (too many requests, but quota is not exhausted) before the response starts, the bridge retries the request up to three times with increasing pauses. If the server sends a `Retry-After` of up to 15 minutes, the bridge waits that long; when another ready egress exists, the request switches to it immediately. If the wait is longer than 15 minutes, it is returned to the client. A quota `FreeUsageLimitError` is never retried: it goes straight to the client, as with the official client. A stream that breaks before the first content is retried silently; after the first content, replay is disabled, and the client receives an error instead of a silently truncated response.

#### Compatibility with OpenAI clients

- Only official client fields are sent to OpenCode: `model`, `messages`, `tools`, `stream`, `stream_options`, `max_completion_tokens`, `temperature`, `stop`, and `reasoning_effort`.
- Other OpenAI parameters (`tool_choice`, `response_format`, `top_p`, `n`, `logprobs`, etc.) are ignored.
- The OpenCode session is stable within a dialogue and is determined by the first user message, so the model sees a continuous history.
- OpenCode CLI requests routed through the bridge keep their session headers.

#### Reasoning effort

By default `reasoning_effort` works in `auto` mode: a valid value from the request is preserved, and an unset one is not sent — like the official client. To force a level, use `--reasoning-effort low|medium|high`; for models without level support the value is not sent.

#### Model list

The model list comes only from `/inference/v1/models`. The `models.opencode.ai` catalog is no longer used to add models: it is read only to exclude models from the `opencode-go` provider. Model verification at startup is enabled by default: every model from `/inference/v1/models` is probed with a real request. Startup verification runs in the background: the bridge starts accepting requests without waiting for it, and each verified model is logged as soon as it is checked, with a 5-second pause between checks. Free models that only expose `api.responses` in the catalog are also probed through chat-completions and enter the list when they answer `200`. Only models that answer `200` enter the list; models restricted by region and `429` responses are printed as separate lines and do not enter the list. Disable verification with `--no-verify-models`; then every model from `/inference/v1/models` is listed without probe requests. `/inference/v1/models` is also used for key validation and as the model list source. The list cache is refreshed every 5 minutes; after an error the next cycle starts in 60 seconds. `--verify-concurrency` and `--verify-timeout` apply only when verification is enabled.

### 🌍 Egress pool

The pool is useful when direct access to OpenCode does not work or is unstable: traffic can be routed through one or more proxies. If the pool contains routes other than `direct`, an `Egress pool: ...` line is printed at startup so you can confirm the setting was applied.

- `--egress` can be specified multiple times; order sets priority: `direct`, HTTP(S) proxies, SOCKS4/4a/5/5h. The same list is accepted in `OPENCODE_BRIDGE_EGRESS` as comma-separated values.
- On a connection error, timeout, or unavailable proxy, the route is temporarily excluded for `--egress-cooldown` seconds (60 by default), and the request is retried through the next available egress. If all egresses are temporarily unavailable, the client receives `503` (service unavailable) with a hint on when to retry.
- The pool does not bypass limits: `FreeUsageLimitError` ends the request without switching egress. A regular 429 (too many requests) temporarily disables the egress; if another ready route exists in the pool, the request switches to it immediately. If no ready route exists, the client receives `429`/`503` with `Retry-After`.
- SOCKS through `wreq` works without extra packages; `--http-client aiohttp` requires `aiohttp-socks`.

### 🧰 Compact tools

OpenCode may reject "rich" tool declarations — long descriptions and complex JSON schemas — with the same error as exhausted quota. Compact mode works around this: a few simple tools stay in the request, while the full catalog with descriptions and schemas is passed to the model in the system prompt. When the model calls a tool, the bridge translates the call into the client's original tool, so everything looks normal to the IDE.

`--compact-tools` accepts three values:

- `always` — compact mode is always on. The default: has the best chance of passing the server check and suits most clients.
- `auto` — the mode is enabled only for a large tool set (more than eight) or when the total description length or schema complexity exceeds the thresholds. Use it if you want to keep direct declarations in simple cases.
- `never` — the mode is off and all tools are declared directly. Use it if the server check is not a problem or you need maximum schema adherence.

The `skill` and `subagent` tools are declared directly, like with the official client. Real client tools with the same names are not replaced.

If the model references an unknown tool, sends invalid arguments, or calls a real tool directly instead of through `execute`, the bridge does not fail the response: it repeats the upstream request and passes the error back to the model as a tool result so it can fix the call. `--tool-repair-attempts` sets the number of retries (default `1`, maximum `3`). If the call cannot be repaired, it is dropped with a warning in the log, while the remaining calls and the response text are still delivered to the client.

### 🧹 Reasoning trimming

`--trim-reasoning` removes reasoning from past turns — those before the last user message. The current turn, unfinished tool calls, and the last response are not affected; if the model requires the field when replaying history, it stays as an empty string. This saves context in long dialogues but can reduce history coherence, so it is disabled by default.

The bridge accepts requests up to 128 MB by default, so large contexts with files are not rejected with a 413 error.

---

## 🖥️ Setup and maintenance by system

Pick your system and follow the preparation steps, then configure autostart and maintenance for your OS. Requirements are listed in [Requirements](#-requirements). Run the commands from the project folder.

`start.py` creates `.venv` and installs dependencies on the first run, so run it once before using autostart. Stopping the process does not disable autostart: if autostart is enabled, the bridge starts again after the next sign-in or reboot. The application manager uses a single-instance lock at `data/.app.lock`, so only one bridge instance runs per project directory. Application output started by the manager is written to `logs/manager/application.log`.

### 🧭 Preparation

**Clone the repository**

The commands are the same on every system; run them in your OS terminal:

```sh
git clone https://github.com/xsfeelyou/opencode-bridge.git
cd opencode-bridge
```

**Create the environment file**

| System | Command |
| --- | --- |
| Windows | `copy .env-example .env` |
| Linux, macOS, FreeBSD | `cp .env-example .env` |

Set `OPENCODE_BRIDGE_PORT`, `OPENCODE_BRIDGE_API_KEY`, and optionally `OPENCODE_PERSONAL_API_KEY` as described in [Keys and limits](#-keys-and-limits).

**Run the bridge**

| System | Python preparation | Run |
| --- | --- | --- |
| Windows | Install Python 3.10+ from [python.org](https://www.python.org/downloads/) and enable "Add python.exe to PATH" | `python start.py` |
| Linux | On Debian/Ubuntu: `sudo apt install python3-venv` (and a newer `python3` package if the system one is older than 3.10) | `python3 start.py` |
| macOS | Install Python 3.10+ from [python.org](https://www.python.org/downloads/) or with Homebrew: `brew install python` | `python3 start.py` |
| FreeBSD | `pkg install python3` | `python3 start.py` |

On first run:

- A virtual environment `.venv` is created automatically.
- Required dependencies are installed automatically.
- The model list is loaded from OpenCode and the local and remote base URLs are printed.

**Manage the application with `app_manager.py`**

`start.py` does not enable or disable autostart. `app_manager.py` without arguments opens an interactive menu that shows the local and GitHub versions, enables or disables autostart, opens the application status screen with start, stop, and restart controls, and checks for or installs updates. Updates are applied with `git pull`; when local edits block a regular pull, the manager saves them to `git stash` and forces the working tree to match the remote branch.

| Action | Windows | Linux, macOS, FreeBSD |
| --- | --- | --- |
| Enable | `.venv\Scripts\python.exe app_manager.py --enable-autostart` | `.venv/bin/python3 app_manager.py --enable-autostart` |
| Disable | `.venv\Scripts\python.exe app_manager.py --disable-autostart` | `.venv/bin/python3 app_manager.py --disable-autostart` |
| Status | `.venv\Scripts\python.exe app_manager.py --status` | `.venv/bin/python3 app_manager.py --status` |
| Start | `.venv\Scripts\python.exe app_manager.py --start` | `.venv/bin/python3 app_manager.py --start` |
| Stop | `.venv\Scripts\python.exe app_manager.py --stop` | `.venv/bin/python3 app_manager.py --stop` |
| Restart | `.venv\Scripts\python.exe app_manager.py --restart` | `.venv/bin/python3 app_manager.py --restart` |
| Check updates | `.venv\Scripts\python.exe app_manager.py --check-updates` | `.venv/bin/python3 app_manager.py --check-updates` |
| Update | `.venv\Scripts\python.exe app_manager.py --update` | `.venv/bin/python3 app_manager.py --update` |

<details>
<summary>🪟 <b>Windows</b></summary>

**Launch**

Besides running from the console, `start.py` can be opened by double-clicking it or via the context menu "Open with Python".

**Autostart**

The manager uses a Startup shortcut by default and falls back to the `Run` registry value.

*Check whether autostart is enabled*

Task Manager → Startup apps → `OpenCode Bridge`, or in Command Prompt:

```bat
dir "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
reg query "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "OpenCode Bridge"
```

Autostart is disabled if both the shortcut and the registry value are missing, or if the shortcut is turned off in Task Manager → Startup apps.

*Enable manually*

Run from the project folder in Command Prompt:

```bat
copy /y ".venv\Scripts\pythonw.exe" ".venv\Scripts\OpenCode Bridge.exe" >nul
powershell -NoProfile -Command "$startup=[Environment]::GetFolderPath('Startup'); $shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut((Join-Path $startup 'OpenCode Bridge.lnk')); $link.TargetPath=(Resolve-Path '.venv\Scripts\OpenCode Bridge.exe').Path; $link.Arguments=[char]34+(Resolve-Path 'start.py').Path+[char]34; $link.WorkingDirectory=(Get-Location).Path; $link.Save()"
```

If `OpenCode Bridge` is disabled in Task Manager → Startup apps, enable it there after creating the shortcut.

*Disable manually*

```bat
del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "OpenCode Bridge" /f 2>nul
```

**Running status**

```powershell
$root = (Get-Location).Path
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\start.py*" -or $_.CommandLine -like "*$root\core\opencode_bridge.py*" } |
  Select-Object ProcessId, Name, CommandLine
```

Run this in PowerShell from the project folder. No output means the bridge is not running.

**Logs**

```bat
type logs\user.log
type logs\dev.log
type logs\supervisor\user.log
type logs\supervisor\dev.log
type logs\manager\application.log
```

Follow the log in real time (PowerShell):

```powershell
Get-Content logs\user.log -Tail 50 -Wait
```

**Stop**

If the bridge is running in the console, press `Ctrl+C`. For a background or autostart launch, run this in PowerShell from the project folder:

```powershell
$root = (Get-Location).Path
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\start.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -like "*$root\core\opencode_bridge.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

Do not use `taskkill /IM python.exe`: it may terminate other Python programs. `start.py` launches `core/opencode_bridge.py` as a child process, so both must be stopped; the first command stops the supervisor before it can restart the child.

**Restart**

After stopping, run one of these commands in Command Prompt:

```bat
.venv\Scripts\python.exe start.py
```

for a console start, or:

```bat
start "" ".venv\Scripts\pythonw.exe" "start.py"
```

for a background start. If autostart uses the Startup shortcut, you can also run:

```bat
start "" "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\OpenCode Bridge.lnk"
```

</details>

<details>
<summary>🐧 <b>Linux</b></summary>

**Autostart**

`--enable-autostart` uses a systemd user service when the systemd user session is available. Otherwise it falls back to XDG autostart or cron.

*Check whether autostart is enabled*

systemd user service:

```bash
systemctl --user is-enabled opencode-bridge.service
loginctl show-user "$(id -u)" -p Linger
```

`enabled` means autostart is on; `Linger=yes` means the user service can start before login.

XDG autostart or cron fallback:

```bash
ls ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep "OpenCode Bridge"
```

If either the desktop file or the cron entry exists, autostart is enabled. A desktop file with `Hidden=true` or `X-GNOME-Autostart-enabled=false` counts as disabled.

*Enable manually*

Run from the project folder:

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

For a headless server, add an entry to `crontab`:

```bash
PROJECT_DIR="$(pwd)"
(crontab -l 2>/dev/null; echo "@reboot \"$PROJECT_DIR/.venv/bin/python3\" \"$PROJECT_DIR/start.py\" # OpenCode Bridge") | crontab -
```

*Disable manually*

```bash
rm -f ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep -v "OpenCode Bridge" | crontab -
```

If autostart was enabled through systemd:

```bash
systemctl --user disable --now opencode-bridge.service
rm -f ~/.config/systemd/user/opencode-bridge.service
systemctl --user daemon-reload
```

**Running status**

systemd user service:

```bash
systemctl --user status opencode-bridge.service
```

The status command also shows the last log lines.

For a manual, XDG, or cron launch:

```bash
ps aux | grep '[s]tart.py'
ps aux | grep '[c]ore/opencode_bridge.py'
```

**Logs**

systemd journal:

```bash
journalctl --user -u opencode-bridge.service -n 100 --no-pager
journalctl --user -u opencode-bridge.service -f
```

File logs:

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
```

**Stop**

systemd user service:

```bash
systemctl --user stop opencode-bridge.service
```

Manual, XDG, or cron launch (run from the project folder):

```bash
PROJECT_DIR="$(pwd)"
pkill -f "$PROJECT_DIR/[s]tart.py"
pkill -f "$PROJECT_DIR/[c]ore/opencode_bridge.py"
```

In `tmux` or `screen`, you can also press `Ctrl+C` in the session; for tmux: `tmux kill-session -t opencode-bridge`.

**Restart**

systemd user service:

```bash
systemctl --user restart opencode-bridge.service
```

Manual, XDG, or cron launch:

```bash
nohup .venv/bin/python3 start.py >/dev/null 2>&1 &
```

</details>

<details>
<summary>🍎 <b>macOS</b></summary>

**Autostart**

`--enable-autostart` installs a LaunchAgent in `~/Library/LaunchAgents`.

*Check whether autostart is enabled*

```bash
ls ~/Library/LaunchAgents/com.opencode.bridge.plist
launchctl print gui/$(id -u)/com.opencode.bridge
```

The LaunchAgent is loaded if `launchctl print` shows its configuration. You can also check System Settings → Login Items.

*Enable manually*

Run from the project folder:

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

*Disable manually*

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge 2>/dev/null || true
rm -f ~/Library/LaunchAgents/com.opencode.bridge.plist
rm -f "$HOME/Library/Application Support/OpenCode Bridge/OpenCode Bridge"
```

**Running status**

```bash
launchctl print gui/$(id -u)/com.opencode.bridge | grep -E 'state|pid'
pgrep -fl 'start.py'
pgrep -fl 'opencode_bridge.py'
```

**Logs**

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
tail -F logs/autostart.log
tail -F logs/autostart.error.log
```

**Stop**

LaunchAgent:

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge
```

Manual launch: press `Ctrl+C` in the console.

`bootout` stops the agent for the current session but does not disable autostart: the plist remains and the bridge starts again after the next sign-in or reboot. To disable autostart, run `.venv/bin/python3 app_manager.py --disable-autostart`.

**Restart**

LaunchAgent:

```bash
launchctl kickstart -k gui/$(id -u)/com.opencode.bridge
```

or:

```bash
launchctl bootout gui/$(id -u)/com.opencode.bridge
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.opencode.bridge.plist
```

Manual launch:

```bash
.venv/bin/python3 start.py
```

</details>

<details>
<summary>😈 <b>FreeBSD</b></summary>

**Autostart**

`--enable-autostart` uses XDG autostart when a GUI session is available and cron on a headless server.

*Check whether autostart is enabled*

```bash
ls ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep "OpenCode Bridge"
```

If either the desktop file or the cron entry exists, autostart is enabled. A desktop file with `Hidden=true` or `X-GNOME-Autostart-enabled=false` counts as disabled.

*Enable manually*

Run from the project folder:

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

For a headless server, add an entry to `crontab`:

```bash
PROJECT_DIR="$(pwd)"
(crontab -l 2>/dev/null; echo "@reboot \"$PROJECT_DIR/.venv/bin/python3\" \"$PROJECT_DIR/start.py\" # OpenCode Bridge") | crontab -
```

*Disable manually*

```bash
rm -f ~/.config/autostart/opencode-bridge.desktop
crontab -l 2>/dev/null | grep -v "OpenCode Bridge" | crontab -
```

**Running status**

```bash
ps aux | grep '[s]tart.py'
ps aux | grep '[c]ore/opencode_bridge.py'
```

**Logs**

```bash
tail -F logs/user.log
tail -n 100 logs/dev.log
tail -n 100 logs/supervisor/dev.log
tail -n 100 logs/manager/application.log
```

**Stop**

Run from the project folder:

```bash
PROJECT_DIR="$(pwd)"
pkill -f "$PROJECT_DIR/[s]tart.py"
pkill -f "$PROJECT_DIR/[c]ore/opencode_bridge.py"
```

In `tmux` or `screen`, you can also press `Ctrl+C` in the session; for tmux: `tmux kill-session -t opencode-bridge`.

**Restart**

```bash
nohup .venv/bin/python3 start.py >/dev/null 2>&1 &
```

</details>

### 🧭 Common for all systems

**After a stop or crash**

The single-instance lock at `data/.app.lock` is released when the process exits, so the bridge can be started again immediately. If you move the project folder, enable autostart again — the entry stores the path to `start.py`.

### 🕒 24/7 operation

The bridge only works while its process is running. There are two ways to keep it available around the clock:

- **Home PC or laptop** — the computer must stay on and must not go to sleep. Enable autostart so the bridge comes back after a reboot. Clients on the same network connect via the LAN IP.
- **Your own server** — install the bridge on a VPS or dedicated server and enable autostart for the server session: the Startup shortcut or the Run registry value on Windows, a systemd user service (with lingering) or cron on Linux, a LaunchAgent on macOS, or cron on FreeBSD. For remote clients, open the port in the firewall and use the server address; set a strong `OPENCODE_BRIDGE_API_KEY`, because the bridge listens on all interfaces.

For a temporary SSH session, `screen` or `tmux` keeps the process alive after you disconnect, but it is not a substitute for autostart: after a reboot the session is gone. Install them beforehand if needed: `pkg install screen` or `pkg install tmux` on FreeBSD.

```bash
# Using screen
screen -S opencode-bridge
python3 start.py
# Press Ctrl+A, then D to detach
# To reconnect: screen -r opencode-bridge

# Using tmux
tmux new -s opencode-bridge
python3 start.py
# Press Ctrl+B, then D to detach
# To reconnect: tmux attach -t opencode-bridge
```

---

## 🔄 How It Works

1. **Startup:** `start.py` creates the virtual environment, installs dependencies, and launches `core/opencode_bridge.py` under a supervisor.
2. **Key check:** the bridge validates the personal OpenCode key, prints the connected account, loads the free model catalog, and probes every model with a real request.
3. **Client request:** an IDE, CLI, or SDK sends an OpenAI-compatible request to `/v1/chat/completions` or `/v1/completions`.
4. **Translation:** the bridge keeps only official client fields, adds service headers, and forwards the request to OpenCode through the selected egress.
5. **Response:** text and reasoning are streamed back; tool calls are sent once they are fully collected.
6. **Recovery:** transport failures are retried, regular `429` responses may switch the egress, and quota errors go straight to the client.
7. **Logging:** startup and request messages go to `logs/user.log`; errors go to `logs/dev.log`.

---

## 📝 Logs

| File | Contents |
| --- | --- |
| `logs/user.log` | startup and requests |
| `logs/dev.log` | errors |
| `logs/supervisor/user.log` | startup and supervisor messages |
| `logs/manager/application.log` | output of an application started by `app_manager.py` |
| `logs/autostart.log`, `logs/autostart.error.log` | stdout and stderr of the macOS LaunchAgent |

In systemd mode on Linux the same messages also go to the `journalctl --user` journal. Log viewing commands for each system are listed in the installation section.

---

## ⚠️ Limitations

- The bridge does not increase free model quota.
- Only OpenAI-compatible `/v1/chat/completions` and `/v1/completions` are supported. `/v1/responses` and Anthropic `/v1/messages` are not supported.
- `stream: true` in `/v1/chat/completions` and `/v1/completions` is streamed; without `stream` the response is complete by definition.
- The first visible text may not appear immediately: reasoning models generate hidden reasoning tokens first, and tools are called after full arguments arrive. Heartbeats keep the connection alive but do not speed up generation.
- The legacy `role: "function"` is rejected; use `role: "tool"`.
- In compact mode tools are called through `execute`, and the bridge translates the call into the original tool. Weaker models may follow schemas slightly worse.
- The egress pool switches routes on transport errors and regular 429 responses (not related to quota); `FreeUsageLimitError` does not cause an egress switch.
- The set and names of free models change on the OpenCode side.

---

## 🩺 Diagnostics

- `invalid api key` — wrong bridge key.
- `Invalid OpenCode API key: ...` — OpenCode rejected the personal key from `OPENCODE_PERSONAL_API_KEY`; fix the key. The bridge exits, and models are not loaded or verified.
- `Cannot verify OpenCode API key, continuing: ...` — failed to fetch account data (network or OpenCode error); startup continues.
- `Upstream HTTP 429: ...` — free model limit on a request. A free-channel refusal does not prove the quota is exhausted: switch to another free model, try another key, or wait for the reset. The same hint is printed after this line.
- `...: region blocked (another IP may work)` — the model is unavailable from the current region; changing the IP may enable it. It does not enter `/v1/models`.
- `...: rate limited (...)` — the model currently returns HTTP 429; the limit is temporary, and the bridge re-checks such models on every catalog refresh and returns them to the list after the reset.
- `Upstream stream error: ...` — OpenCode returned an error inside a stream with HTTP 200; the bridge logs it, ends the stream, and writes the final status in the `chat ... upstream=...` line.
- `Egress ... failed (...); cooling down for ...` — the egress was temporarily excluded from the pool after a connection error; the request was retried through the next available egress.
- `All egresses are cooling down; next available in ...` — all egresses are temporarily unavailable; the client receives `503` with `Retry-After`.
- `Compact tool mode enabled: ...` — compact tool mode is enabled (once per run).
- `Repairing tool call: ...` — the model referenced an unknown tool, sent invalid arguments, or called a real tool directly; the bridge repeats the request with the tool error so the model can fix the call.
- `Tool call repair failed: ...` — the call could not be fixed within the retry budget; the bad call is dropped and the response is not interrupted.
- `Dropped tool call: ...` — the call was dropped because of an unknown name, invalid arguments, or a wrong route after the retry budget was exhausted.
- `Request shape (status ...): ...` — the shape of a rejected upstream request (number of tools, their total descriptions/schemas, presence of `<env>`, body size) without content; it helps distinguish quota from a shape rejection. The line is written for any `4xx`/`5xx` response.
- Every log line inside a request has a `request=msg_...` suffix; the identifier is taken from the incoming `x-opencode-request` if it is valid, otherwise it is generated. With `--request-id-header` the same identifier is sent upstream in the `x-opencode-request` header.
- `Loaded cached model catalog: ...` — the model list was loaded from disk because upstream was unavailable at startup.
- `Models verified: 0 available` — all models are unavailable, usually due to a limit or regional restrictions.
- `Cannot load the OpenCode model catalog: ...` — failed to read the catalog used only for the Go-model filter; the list from `/inference/v1/models` keeps working.
- `Cannot load models from upstream: ...` — no access to `opencode.ai`; while the model list is empty, the bridge retries loading every 60 seconds.
- `Unexpected error: ... Address already in use` — the port is busy; choose another one with `--port`.
- `request body exceeds ...` / HTTP 413 — increase `--max-request-mb` if the context is larger than 128 MB.
- `Upstream stream interrupted: ...` — upstream broke an already started stream; the bridge finishes the response correctly, but the client needs to repeat the request.
- `Upstream attempt ... failed ...; retry in ...` — a temporary connection error; the bridge retries the request automatically.
- Detailed logs: `logs/user.log` and `logs/dev.log`.

---

## 📞 Support

If you encounter any issues or have questions, please open an [issue](https://github.com/xsfeelyou/opencode-bridge/issues).
