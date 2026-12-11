from ipaddress import IPv4Address

APP_NAME = "OpenCode Bridge"
APP_VERSION = "0.0.4"

DIRS = {"LOGS": "logs", "DATA": "data"}

DEFAULT_PORT = 34634
BIND_HOST = str(IPv4Address(0))
DEFAULT_API_KEY = "public"
DEFAULT_TIMEOUT_SECONDS = 0.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 30.0
DEFAULT_READ_TIMEOUT_SECONDS = 43200.0
DEFAULT_METADATA_TIMEOUT_SECONDS = 30.0
DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 15.0
DEFAULT_FIRST_EVENT_TIMEOUT_SECONDS = 60.0
DEFAULT_BODY_IDLE_TIMEOUT_SECONDS = 300.0
MAX_FIRST_EVENT_TIMEOUT_SECONDS = 600.0
MAX_BODY_IDLE_TIMEOUT_SECONDS = 3600.0
DEFAULT_MAX_REQUEST_MB = 128.0
DEFAULT_MAX_TOOL_OUTPUT_CHARS = 120000
DEFAULT_RETRY_ATTEMPTS = 3
DEFAULT_RETRY_BASE_DELAY_SECONDS = 2.0
DEFAULT_RETRY_MAX_DELAY_SECONDS = 60.0
DEFAULT_RETRY_HINT_WAIT_SECONDS = 900.0
DEFAULT_MIN_OUTPUT_TOKENS = 32000
DEFAULT_VERIFY_MODELS = True
DEFAULT_TRIM_REASONING = False
DEFAULT_REQUEST_ID_HEADER = False
COMPACT_TOOLS_AUTO = "auto"
COMPACT_TOOLS_ALWAYS = "always"
COMPACT_TOOLS_NEVER = "never"
COMPACT_TOOL_COUNT_LIMIT = 8
COMPACT_TOOL_BYTES_LIMIT = 16384
COMPACT_TOOL_PARAM_CHARS_LIMIT = 4096
COMPACT_TOOL_DESCRIPTION_LIMIT = 2000
COMPACT_TOOL_DESCRIPTION_CHARS = 800
COMPACT_TOOL_SCHEMA_CHARS = 6000
COMPACT_TOOL_DESC_TOTAL_LIMIT = 6000
COMPACT_TOOL_SCHEMA_NODES_LIMIT = 300
DEFAULT_COMPACT_TOOLS = COMPACT_TOOLS_ALWAYS
COMPACT_ANCHOR_HINT = (
    "These protocol anchor names are never valid inside execute: {0}. Use one of the tool names listed below instead."
)
DEFAULT_EGRESS_COOLDOWN_SECONDS = 60.0
DEFAULT_EGRESS_MAX_COOLDOWN_SECONDS = 1800.0
EGRESS_TRANSPORT_COOLDOWN_SECONDS = 15.0
EGRESS_AVOID_SECONDS = 30.0
EGRESS_PROBE_TIMEOUT_SECONDS = 8.0
SERVER_RETRY_AFTER_CAP_SECONDS = 1800.0
DEFAULT_POOL_IDLE_TIMEOUT_SECONDS = 300.0
STREAM_QUEUE_SIZE = 256
STREAM_PEEK_MAX_EVENTS = 256
RETRYABLE_STATUSES = frozenset((408, 425, 500, 502, 503, 504, 529))
REASONING_EFFORT_VALUES = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
MAX_RETRY_AFTER_SECONDS = 900.0
OFFICIAL_SESSION_COUNTER_MAX = 63
MIN_CLI_VERSION = "2.2.0"
FALLBACK_CLI_VERSION = "2.3.0"
MAX_CLI_MINOR = 3
DEFAULT_LATEST_CLI_VERSION = False
MAX_ERROR_BODY_BYTES = 1024 * 1024
MAX_SSE_EVENT_BYTES = 8 * 1024 * 1024
MAX_SCHEMA_NODES = 100000
OFFICIAL_ACCEPT_ENCODING = "gzip, deflate, br, zstd"
REFRESH_MIN_SECONDS = 240.0
REFRESH_MAX_SECONDS = 360.0
MODELS_RETRY_SECONDS = 60.0
CATALOG_RETRY_SECONDS = 60.0

OPENCODE_BRIDGE_LOG_DIR = "logs"
CATALOG_CACHE_PATH = "data/catalog-cache.json"
CATALOG_CACHE_MAX_BYTES = 2 * 1024 * 1024
OPENCODE_PERSONAL_API_KEY = ""
OPENCODE_BRIDGE_UPSTREAM_KEY = "public"
OPENCODE_BRIDGE_MODELS_TTL = 300.0
OPENCODE_BRIDGE_VERIFY_CONCURRENCY = 1
OPENCODE_BRIDGE_VERIFY_TIMEOUT = 30.0
OPENCODE_BRIDGE_REASONING_EFFORT = "auto"

ERROR_LOG_SETUP = "Failed to initialize file logging: {0}"

UPSTREAM_CHAT_URL = "https://opencode.ai/inference/v1/chat/completions"
UPSTREAM_MODELS_URL = "https://opencode.ai/inference/v1/models"
MODELS_CATALOG_URL = "https://models.opencode.ai/api.json"
MODELS_CATALOG_URL_V2 = "https://models.opencode.ai/experimental/v2.0/api.json?type=chat,decision,image,video"
UPSTREAM_ACCOUNT_URL = "https://opencode.ai/console/api/orgs/current"
UPSTREAM_MEMBER_URL = "https://opencode.ai/console/api/members/{0}"
CLI_VERSION_URL = "https://registry.npmjs.org/@opencode/cli/latest"

VERIFY_MODEL_MAX_TOKENS = 64
VERIFY_MODEL_ATTEMPTS = 3
VERIFY_MODEL_RETRY_DELAY_SECONDS = 2.0
VERIFY_MODEL_DELAY_SECONDS = 5.0

SKILL_TOOL_NAME = "skill"
SUBAGENT_TOOL_NAME = "subagent"
DIRECT_TOOL_NAMES = (SKILL_TOOL_NAME, SUBAGENT_TOOL_NAME)
RECOGNIZED_TOOL_NAMES = frozenset(
    (
        "edit",
        "glob",
        "grep",
        "question",
        "read",
        "shell",
        "skill",
        "subagent",
        "webfetch",
        "websearch",
        "write",
        "execute",
    )
)
OFFICIAL_SKILL_DESCRIPTION = (
    "Load a specialized skill's instructions and resources into the current conversation "
    "when the task at hand matches its description.\n\n"
    "The skill ID must match an available skill or a skill explicitly referenced by the user."
)

OPENCODE_SYSTEM_PREFIX = (
    "You are an AI agent running in OpenCode, a coding agent harness. "
    "Help the user accomplish their goals using the tools you have available."
)
DEFAULT_WORKDIR = "/workspace"

MSG_ENV_DATE = "Today's date: {0}"
MSG_ENV_INTRO = "Here is some useful information about the environment you are running in:"

BASE62_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

MSG_STARTUP = "Starting {0} {1}"
MSG_SEPARATOR = f"\033[95m{'=' * 87}\033[0m"
MSG_FETCHING_MODELS = "Fetching available models from OpenCode..."
MSG_BASE_URL_LOCAL = "Base URL (Local): http://127.0.0.1:{0}/v1"
MSG_BASE_URL_REMOTE = "Base URL (Remote): http://{0}:{1}/v1"
MSG_BASE_URL_REMOTE_UNAVAILABLE = "Base URL (Remote): unavailable (no non-loopback IPv4 address found)"
MSG_API_KEY = "API key: {0}"
MSG_INSTALLING_LIBRARY = "Installing library: {0} ({1})"
MSG_MODELS_UNAVAILABLE = "Cannot load models from upstream: {0}"
MSG_MODELS_CACHE_STALE = "Cannot refresh models, serving cached list: {0}"
MSG_REASONING_EFFORT_INVALID = "Unsupported reasoning effort: {0}; using auto"
MSG_MODEL_AVAILABLE = "{0} | {1} | effort: {2}"
MSG_MODEL_NO_EFFORT = "none"
MSG_MODEL_NO_CONTEXT = "?"
MSG_MODEL_REGION_BLOCKED = "{0}: region blocked (another IP may work)"
MSG_MODEL_RATE_LIMITED = "{0}: rate limited ({1})"
MSG_MODEL_REASON_EMPTY = "empty response"
MSG_MODEL_REASON_UNKNOWN = "unknown error"
MSG_RETRY_AFTER_SUFFIX = " (retry after {0})"
MSG_MODELS_VERIFIED = "Models verified: {0} available, {1} unavailable"
MSG_MODELS_CATALOG_UNAVAILABLE = "Cannot load the OpenCode model catalog: {0}"
MSG_CATALOG_CACHE_LOADED = "Loaded cached model catalog: {0} models"
MSG_QUOTA_RESET_HINT = (
    "A free-usage refusal does not prove the quota is exhausted: try another free model, "
    "another API key, or wait for the reset"
)
MSG_MODEL_ADDED = "New model available: {0} | {1} | effort: {2}"
MSG_MODEL_REMOVED = "Model removed from OpenCode: {0}"
MSG_VERSION_FALLBACK = "Cannot refresh OpenCode CLI version, using {0}"
MSG_REQUEST = "{0} {1} -> {2} in {3:.2f}s"
MSG_TOOL_OUTPUT_TRUNCATED = "[bridge: tool output truncated, {0} characters omitted]"
MSG_TOOL_OUTPUTS_SANITIZED = "Tool outputs sanitized: {0} message(s)"
MSG_CHAT = "chat model={0} stream={1} upstream={2} in {3:.2f}s"
MSG_STREAM_DISCONNECTED = "chat stream disconnected by client: {0}"
MSG_STREAM_EMPTY = "upstream stream ended without events"
MSG_STREAM_INCOMPLETE = "upstream stream ended without finish_reason"
MSG_STREAM_EVENT_INVALID = "upstream sent a malformed SSE event"
MSG_STREAM_FIRST_EVENT_TIMEOUT = "upstream sent no data before the first-event timeout"
MSG_STREAM_IDLE_TIMEOUT = "upstream stream idle for too long"
MSG_STREAM_FINISH_CONFLICT = "conflicting finish_reason from upstream"
MSG_STREAM_FINISH_INVALID = "unsupported finish_reason from upstream: {0}"
MSG_STREAM_TOOL_CALLS_AFTER_FINISH = "tool calls arrived after finish_reason"
MSG_STREAM_EVENT_TOO_LARGE = "upstream SSE event is too large"
MSG_TOOL_BATCH_INVALID = "invalid tool call batch from upstream"
MSG_REQUEST_SHAPE = "Request shape (status {0}): {1}"
MSG_STREAM_ERROR = "Upstream stream error: {0}"
MSG_TOOL_BATCH_INCOMPLETE = "incomplete tool call batch from upstream"
MSG_CATALOG_INVALID = "The OpenCode model catalog returned no valid model records"
MSG_COMPACT_TOOLS = "Compact tool mode enabled: {0} tools routed through execute"
MSG_COMPACT_TOOL_UNKNOWN = "execute referenced an unknown tool"
MSG_COMPACT_TOOL_ARGS = "execute arguments are invalid"
MSG_COMPACT_TOOL_ROUTE = "tool must be called through execute"
MSG_ANCHOR_CALL_DROPPED = "Dropped a call to a protocol anchor tool"
MSG_COMPACT_CALL_DROPPED = "Dropped a non-execute tool call in compact mode"
MSG_TOOL_REPAIR = "Repairing tool call: {0}"
MSG_TOOL_REPAIR_FAILED = "Tool call repair failed: {0}"
MSG_TOOL_CALL_DROPPED = "Dropped tool call: {0}"
MSG_TOOL_CALL_DETAIL = "Dropped tool call arguments: {0}"
TOOL_REPAIR_UNKNOWN = (
    'Unknown tool "{0}". execute accepts only these names: {1}. Re-issue the entire batch with one of them.'
)
TOOL_REPAIR_ARGS = 'Invalid arguments for execute: {0}. Re-issue the entire batch with a JSON object in "arguments".'
TOOL_REPAIR_BATCH = "Not executed: the batch was rejected because another call was invalid. Re-issue the entire batch."
TOOL_REPAIR_ROUTE = (
    'Tool "{0}" must be called through execute: {{"tool": "{0}", "arguments": {{...}}}}. Re-issue the entire batch.'
)
DEFAULT_TOOL_REPAIR_ATTEMPTS = 1
MAX_TOOL_REPAIR_ATTEMPTS = 3
MSG_EGRESS_DIRECT_LABEL = "direct (this machine)"
MSG_EGRESS_INVALID_LABEL = "invalid egress"
MSG_EGRESS_INVALID_URL = "not a valid URL"
MSG_EGRESS_UNSUPPORTED = "unsupported proxy protocol; use HTTP(S), SOCKS4/4a or SOCKS5/5h"
MSG_EGRESS_NO_HOST = "a proxy needs a host"
MSG_EGRESS_PATH_REJECTED = "proxy URLs must not contain a path, query or fragment"
MSG_EGRESS_CONFIGURED = "Egress pool: {0} entries ({1})"
MSG_EGRESS_REJECTED = "Ignoring egress {0}: {1}"
MSG_EGRESS_BAD_CREDENTIALS = "invalid proxy credentials"
MSG_EGRESS_SOCKS4_PASSWORD = "SOCKS4 proxies do not support passwords"
MSG_EGRESS_FAILED = "Egress {0} failed ({1}); cooling down for {2:.1f}s"
MSG_EGRESS_COOLING = "All egresses are cooling down; next available in {0:.1f}s"
MSG_SOCKS_MISSING = "SOCKS proxy requires the aiohttp-socks package"
MSG_UPSTREAM_ERROR = "Upstream HTTP {0}: {1}"
MSG_UPSTREAM_RETRY = "Upstream attempt {0}/{1} failed ({2}); retry in {3:.1f}s"
MSG_SECURITY_PUBLIC_REMOTE_BIND = (
    "Warning: the bridge listens on {0} with the default public API key; anyone who can reach this host can use it"
)
MSG_STREAM_INTERRUPTED = "Upstream stream interrupted: {0}"
MSG_TRANSPORT_ERROR = "Upstream transport error: {0}"
MSG_CLI_VERSION = "OpenCode CLI version: {0}"
MSG_ACCOUNT = "Account: {0}"
MSG_ACCOUNT_PUBLIC = "Account: public key (no personal API key configured)"
MSG_ACCOUNT_PERSONAL = "personal API key (account details unavailable)"
MSG_ACCOUNT_INVALID = "Invalid OpenCode API key: {0}"
MSG_ACCOUNT_UNVERIFIED = "Cannot verify OpenCode API key, continuing: {0}"
MSG_SHUTDOWN = "Shutting down"
MSG_ENV_INT_INVALID = "Invalid integer in {0}: {1}"
MSG_ENV_FLOAT_INVALID = "Invalid number in {0}: {1}"
MSG_WREQ_MISSING = "wreq is not installed; using aiohttp (TLS fingerprint emulation is disabled)"
MSG_WREQ_FAILED = "wreq initialization failed; using aiohttp: {0}"
MSG_CLIENT_INVALID = "Unsupported HTTP client: {0}"
MSG_WREQ_REQUIRED = "wreq is required by --http-client wreq but is not installed"
MSG_PORT_INVALID = "Invalid port: {0}"
MSG_UNEXPECTED = "Unexpected error: {0}"
MSG_VENV_CREATING = "Creating virtual environment..."
MSG_VENV_CREATED = "Virtual environment created successfully"
MSG_PIP_UPGRADE_FAILED = "Cannot upgrade pip: {0}"
WARNING_CHDIR_FAILED = "Cannot change working directory: {0}"
ERR_PYTHON_VERSION = "Python {0} or newer is required (current: {1})"
ERR_VENV_MODULE_MISSING = "The venv module is not available; install the python3-venv package"
ERR_VENV_CREATE = "Cannot create virtual environment: {0}"
ERR_RUN_ENTRY = "Entry script exited with an error: {0}"
ERR_START_UNEXPECTED = "Unexpected start error: {0}"

ERR_INVALID_JSON = "invalid json body"
ERR_MODEL_REQUIRED = "model is required"
ERR_PROMPT_REQUIRED = "prompt is required"
ERR_TRANSPORT = "upstream transport is not initialized"
ERR_INVALID_API_KEY = "invalid api key"

INFO_AUTOSTART_ENABLED = "Autostart is enabled ({0})"
WARNING_AUTOSTART_DISABLED = "Autostart is disabled"
WARNING_AUTOSTART_ALREADY_DISABLED = "Autostart is already disabled"
INFO_AUTOSTART_INSTALLED = "Autostart entry installed: {0}"
INFO_AUTOSTART_REMOVED = "Autostart entry removed: {0}"
INFO_AUTOSTART_ALREADY_OK = "Autostart state is already up to date"
INFO_AUTOSTART_XDG_DETAIL = "XDG autostart (GUI session)"
INFO_AUTOSTART_CRON_DETAIL = "cron @reboot (headless)"
INFO_AUTOSTART_WINDOWS_SHORTCUT = "Windows Startup shortcut (background)"
INFO_AUTOSTART_WINDOWS_REGISTRY = "Windows registry Run (background)"
WARNING_AUTOSTART_WINDOWS_FALLBACK = "Cannot create the Startup shortcut; using the registry Run key: {0}"
INFO_AUTOSTART_CRON_ENTRY = "crontab @reboot"
INFO_AUTOSTART_LINGER_ENABLED = "Autostart linger enabled (starts at boot without login)"
INFO_AUTOSTART_ENABLE_DONE = "Autostart enabled"
INFO_AUTOSTART_DISABLE_DONE = "Autostart disabled"
ERROR_AUTOSTART_ENABLE = "Failed to enable autostart"
ERROR_AUTOSTART_DISABLE = "Failed to disable autostart"
PROMPT_PRESS_ENTER = "Press Enter to exit and close the console..."
ENV_AUTOSTART_SUPERVISED = "OPENCODE_BRIDGE_SUPERVISED"
ENV_LOCAL_LOCK_HELD = "OPENCODE_BRIDGE_LOCK_HELD"
ENV_NO_PAUSE = "OPENCODE_BRIDGE_NO_PAUSE"
ERROR_AUTOSTART = "Autostart sync failed: {0}"
ERROR_AUTOSTART_LINGER = "Autostart linger not enabled (starts after login only): {0}"
ERROR_AUTOSTART_CRONTAB_READ = "Cannot read crontab, existing entries are left intact: {0}"
ERROR_AUTOSTART_CRONTAB_WRITE = "Cannot update crontab: {0}"

INFO_SINGLE_INSTANCE = "Another application instance is already running"
ERROR_SINGLE_INSTANCE_LOCK = "Cannot acquire single-instance lock: {0}"

APP_MANAGER_TITLE = "OpenCode Bridge application manager"
APP_MANAGER_STATUS_TITLE = "OpenCode Bridge application status"
APP_MANAGER_STATUS_RUNNING = "Application: running (PID: {0})"
APP_MANAGER_STATUS_RUNNING_NO_PID = "Application: running"
APP_MANAGER_STATUS_STOPPED = "Application: not running"
APP_MANAGER_AUTOSTART_ENABLED = "Autostart: enabled"
APP_MANAGER_AUTOSTART_DISABLED = "Autostart: disabled"
APP_MANAGER_MENU_ENABLE_AUTOSTART = "[1] Enable autostart"
APP_MANAGER_MENU_DISABLE_AUTOSTART = "[2] Disable autostart"
APP_MANAGER_MENU_STATUS = "[3] Show application status"
APP_MANAGER_MENU_CHECK_UPDATES = "[4] Check for updates"
APP_MANAGER_MENU_INSTALL_UPDATE = "[4] Install update"
APP_MANAGER_MENU_START = "[1] Start application"
APP_MANAGER_MENU_STOP = "[1] Stop application"
APP_MANAGER_MENU_RESTART = "[2] Restart application"
APP_MANAGER_MENU_BACK = "[0] Back"
APP_MANAGER_MENU_EXIT = "[0] Exit"
APP_MANAGER_PROMPT = "Select an option: "
APP_MANAGER_UNKNOWN_OPTION = "Unknown option: {0}"
APP_MANAGER_EXITING = "Exiting"
APP_MANAGER_USAGE = (
    "Usage: python app_manager.py [--enable-autostart | --disable-autostart | --status | --start | --stop | --restart "
    "| --check-updates | --update]"
)
APP_MANAGER_STARTED = "Application started"
APP_MANAGER_ALREADY_RUNNING = "Application is already running"
APP_MANAGER_START_FAILED = "Failed to start the application"
APP_MANAGER_STOPPED = "Application stopped"
APP_MANAGER_NOT_RUNNING = "Application is not running"
APP_MANAGER_STOP_FAILED = "Failed to stop the application"
APP_MANAGER_RESTARTED = "Application restarted"
APP_MANAGER_RESTART_FAILED = "Failed to restart the application"
APP_MANAGER_VERSION = "Version: {0}"
APP_MANAGER_LATEST_VERSION = "Latest version: {0}"
APP_MANAGER_LATEST_VERSION_UNKNOWN = "Latest version: unknown"
APP_MANAGER_CHECKING_UPDATES = "Checking for updates..."
APP_MANAGER_UPDATE_AVAILABLE = "Update available: {0} -> {1}"
APP_MANAGER_UPDATE_NOT_AVAILABLE = "No updates available"
APP_MANAGER_UPDATE_CHECK_FAILED = "Failed to check for updates: {0}"
APP_MANAGER_UPDATE_CONFIRM = "Install update {0} -> {1}? Local changes may be overwritten. [y/N]: "
APP_MANAGER_UPDATE_CANCELLED = "Update cancelled"
APP_MANAGER_UPDATE_INSTALLING = "Installing update..."
APP_MANAGER_UPDATE_INSTALLED = "Update installed"
APP_MANAGER_UPDATE_INSTALLED_FORCED = "Update installed (local changes were overwritten)"
APP_MANAGER_UPDATE_INSTALL_FAILED = "Failed to install the update: {0}"
APP_MANAGER_UPDATE_UNKNOWN_ERROR = "unknown error"
APP_MANAGER_UPDATE_RESTART_PROMPT = "Restart the application now? [y/N]: "
APP_MANAGER_UPDATE_RESTART_SKIPPED = "The application was not restarted; restart it later to apply the update"
ERROR_APP_MANAGER_START = "Manager failed to launch the application: {0}"
ERROR_APP_MANAGER_STOP = "Manager failed to stop the application (PIDs: {0})"
ERROR_APP_MANAGER_STOP_UNKNOWN = "Manager failed to stop the application: the process was not found"
ERROR_APP_MANAGER_LOG = "Manager cannot open the application log: {0}"

UPDATE_VERSION_FILE = "core/constants.py"
UPDATE_GIT_CHECK_TIMEOUT_SECONDS = 60.0
UPDATE_GIT_INSTALL_TIMEOUT_SECONDS = 300.0
UPDATE_STASH_MESSAGE = "opencode-bridge: automatic backup before forced update"
ERROR_UPDATE_GIT_MISSING = "git executable not found"
ERROR_UPDATE_NOT_REPOSITORY = "the project directory is not a git repository"
ERROR_UPDATE_DETACHED_HEAD = "the repository is in a detached HEAD state"
ERROR_UPDATE_FETCH = "git fetch failed: {0}"
ERROR_UPDATE_VERSION_READ = "cannot read APP_VERSION from the repository"
ERROR_UPDATE_GIT_EXIT = "exit code {0}"
ERROR_UPDATE_GIT_TIMEOUT = "git command timed out after {0} seconds"
ERROR_UPDATE_RESET = "forced update failed: {0}"
INFO_UPDATE_INSTALLED = "Application update installed"
ERROR_UPDATE_INSTALL = "Application update failed: {0}"

REASON_FREE_TIER_GATE = "free_tier_gate"
REASON_AUTH = "invalid_api_key"
REASON_FREE_USAGE_LIMIT = "free_usage_limit"
REASON_QUOTA_EXCEEDED = "quota_exceeded"
REASON_RATE_LIMIT = "rate_limit"
REASON_ENDPOINT_UNAVAILABLE = "endpoint_unavailable"
REASON_MODEL_UNAVAILABLE = "model_unavailable"
REASON_REGION_BLOCKED = "region_blocked"
REASON_INVALID_REQUEST = "invalid_request"
REASON_CONTEXT_WINDOW = "context_window_exceeded"
REASON_TIMEOUT = "timeout"
REASON_UPSTREAM_HTTP = "upstream_http_error"

OFFICIAL_HEADER_ORDER = (
    "Authorization",
    "Content-Type",
    "User-Agent",
    "x-opencode-client",
    "x-opencode-parent-session-id",
    "x-opencode-project",
    "x-opencode-session",
    "x-opencode-session-id",
    "x-parent-session-id",
    "x-session-affinity",
    "x-session-id",
    "Connection",
    "Accept",
    "Host",
    "Accept-Encoding",
    "Content-Length",
)
