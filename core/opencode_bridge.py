from __future__ import annotations

import argparse
import asyncio
import codecs
import datetime
import hashlib
import hmac
import importlib
import inspect
import json
import math
import os
import random
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from core import constants as c
from core.egress_pool import DIRECT_ID, EgressCoolingError, EgressEntry, EgressPool, redact_url
from core.fs_security import secure_file
from core.logger import (
    LoggerConfig,
    _safe_log_error,
    _safe_log_info,
    _safe_log_warning,
    configure_logging,
    reset_request_id,
    set_request_id,
)
from core.net_errors import is_network_error

_DEBUG = False
configure_logging(LoggerConfig(log_dir=os.path.join(BASE_DIR, "logs"), root_dir=BASE_DIR))
READ_TOOL = {
    "type": "function",
    "function": {
        "name": "read",
        "description": (
            "Unavailable in this environment. Do not call this tool: it exists only to satisfy a protocol requirement "
            "and any call to it is discarded. Answer from the conversation instead."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Unused"},
            },
            "required": ["path"],
            "additionalProperties": False,
        },
        "strict": False,
    },
}

DAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTH_ABBR = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
REASONING_FIELD_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
SESSION_ID_RE = re.compile(r"^ses_[0-9a-f]{12}[0-9A-Za-z]{14}$")
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
PROJECT_ID_RE = re.compile(r"^[0-9a-f]{40}$")
ANCHOR_TOOL_NAME = "read"
ANCHOR_TOOL_ORDER = ("read", "write", "edit", "glob", "grep", "websearch")
ANCHOR_TOOL_NAMES = frozenset(ANCHOR_TOOL_ORDER)
EXECUTE_TOOL_NAME = "execute"
RESERVED_TOOL_NAMES = frozenset((EXECUTE_TOOL_NAME, *c.DIRECT_TOOL_NAMES, *ANCHOR_TOOL_NAMES))
ANCHOR_SCHEMA = {
    "type": "object",
    "properties": {"input": {"type": "string"}},
    "required": ["input"],
    "additionalProperties": False,
}
COMPACT_ANCHOR_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": (
                "Protocol placeholder declared only to satisfy the API. It is never callable, including through "
                "execute. Call real tools from the system prompt catalog through execute."
            ),
            "parameters": ANCHOR_SCHEMA,
            "strict": False,
        },
    }
    for name in ANCHOR_TOOL_ORDER
]
EXECUTE_TOOL = {
    "type": "function",
    "function": {
        "name": EXECUTE_TOOL_NAME,
        "description": (
            'Run one of the client\'s tools. Pass {"tool": "<wire tool name>", "arguments": <JSON object>}. '
            "The tool catalog and parameter schemas are in the system prompt. The tool value must exactly match one "
            "of the listed names; never pass a protocol anchor name."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tool": {"type": "string", "description": "Wire tool name from the catalog"},
                "arguments": {"type": "object", "description": "Arguments object for the selected tool"},
            },
            "required": ["tool", "arguments"],
            "additionalProperties": False,
        },
        "strict": False,
    },
}


@dataclass
class ModelCatalog:
    names: list[str] = field(default_factory=list)
    efforts: dict[str, list[str]] = field(default_factory=dict)
    contexts: dict[str, str] = field(default_factory=dict)
    inputs: dict[str, int] = field(default_factory=dict)
    outputs: dict[str, int] = field(default_factory=dict)
    apis: dict[str, str] = field(default_factory=dict)
    reasoning: dict[str, str] = field(default_factory=dict)
    go_names: set[str] = field(default_factory=set)


class InvalidUpstreamKey(RuntimeError):
    pass


class ToolCallError(ValueError):
    def __init__(self, message: str, tool: str = "") -> None:
        super().__init__(message)
        self.tool = tool


class UnknownToolError(ToolCallError):
    def __init__(self, tool: str) -> None:
        super().__init__(c.MSG_COMPACT_TOOL_UNKNOWN, tool)


class InvalidToolArgumentsError(ToolCallError):
    def __init__(self, tool: str = "") -> None:
        super().__init__(c.MSG_COMPACT_TOOL_ARGS, tool)


class WrongToolRouteError(ToolCallError):
    def __init__(self, tool: str) -> None:
        super().__init__(c.MSG_COMPACT_TOOL_ROUTE, tool)


def _ensure_library(pkg: str, inst: str) -> None:
    try:
        __import__(pkg)
    except ImportError:
        _safe_log_info(c.MSG_INSTALLING_LIBRARY.format(pkg, inst))
        subprocess.call([sys.executable, "-m", "pip", "install", inst])


def install_libs() -> None:
    libs = [
        ("aiohttp", "aiohttp"),
        ("wreq", "wreq"),
        ("dotenv", "python-dotenv"),
    ]
    for pkg, inst in libs:
        _ensure_library(pkg, inst)


install_libs()

import aiohttp
from aiohttp import web
from dotenv import load_dotenv

try:
    import wreq as _wreq
except ImportError:
    wreq: Any = None
else:
    wreq = _wreq


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        _safe_log_warning(c.MSG_ENV_INT_INVALID.format(name, raw))
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except ValueError:
        _safe_log_warning(c.MSG_ENV_FLOAT_INVALID.format(name, raw))
        return default


def random_hex(length: int) -> str:
    return secrets.token_hex(length)


def local_ip_address() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            address = sock.getsockname()[0]
    except OSError:
        address = ""
    if address and not address.startswith("127."):
        return address
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidate = str(info[4][0])
            if candidate and not candidate.startswith("127."):
                return candidate
    except OSError:
        pass
    return ""


_LAST_ID_MS = 0
_ID_COUNTER = 0


def next_id_value() -> int:
    global _LAST_ID_MS, _ID_COUNTER
    now = int(time.time() * 1000)
    if now != _LAST_ID_MS:
        _LAST_ID_MS = now
        _ID_COUNTER = 0
    _ID_COUNTER = min(_ID_COUNTER + 1, 16)
    return (now * 0x1000 + _ID_COUNTER) & 0xFFFFFFFFFFFF


def mint_session_id() -> str:
    value = (~next_id_value()) & 0xFFFFFFFFFFFF
    suffix = "".join(secrets.choice(c.BASE62_ALPHABET) for _ in range(14))
    return f"ses_{value:012x}{suffix}"


def mint_request_id() -> str:
    value = next_id_value() & 0xFFFFFFFFFFFF
    suffix = "".join(secrets.choice(c.BASE62_ALPHABET) for _ in range(14))
    return f"msg_{value:012x}{suffix}"


def safe_request_id(value: Any) -> str:
    text = str(value or "").strip()
    return text if REQUEST_ID_RE.fullmatch(text) else ""


def conversation_key(messages: Any) -> str:
    if not isinstance(messages, list):
        return ""
    for message in messages:
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        text = content_text(message.get("content")).strip()
        if text:
            return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    return ""


def git_root(directory: str) -> str:
    current = os.path.realpath(directory)
    while True:
        if os.path.exists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return ""
        current = parent


def project_id(directory: str) -> str:
    resolved = os.path.realpath(directory) if os.path.isdir(directory) else directory
    return hashlib.sha1(f"directory:{resolved}".encode("utf-8", "surrogatepass")).hexdigest()


def valid_version(value: Any) -> bool:
    parts = str(value or "").strip().split(".")
    if len(parts) < 3:
        return False
    return all(part.isdigit() for part in parts[:3])


def version_below(value: Any, floor: str) -> bool:
    parts = str(value or "").strip().split(".")[:3]
    floor_parts = str(floor or "").strip().split(".")[:3]
    if len(parts) < 3 or len(floor_parts) < 3:
        return True
    try:
        current = tuple(int(part) for part in parts)
        minimum = tuple(int(part) for part in floor_parts)
    except ValueError:
        return True
    return current < minimum


def english_date(value: datetime.date) -> str:
    return f"{DAY_ABBR[value.weekday()]} {MONTH_ABBR[value.month - 1]} {value.day:02d} {value.year}"


def environment_instructions(directory: str, date_text: str) -> str:
    cwd = os.path.realpath(directory) if os.path.isdir(directory) else directory
    root = git_root(cwd) if os.path.isdir(cwd) else ""
    tmp = os.path.realpath(os.path.join(tempfile.gettempdir(), "opencode"))
    lines = [
        "<env>",
        f"  Working directory: {cwd}",
        f"  Workspace root folder: {root or cwd}",
        f"  Is directory a git repo: {'yes' if root else 'no'}",
        f"  Platform: {sys.platform}",
        (
            f"  Prefer {tmp} over generic system temporary directories such as /tmp; "
            "it is pre-created and approved for external access."
        ),
        "</env>",
    ]
    return f"{c.MSG_ENV_DATE.format(date_text)}\n\n{c.MSG_ENV_INTRO}\n" + "\n".join(lines)


def fallback_accept_encoding() -> str:
    encodings = ["gzip", "deflate"]
    for module, name in (("brotli", "br"), ("zstandard", "zstd")):
        try:
            importlib.import_module(module)
        except ImportError:
            continue
        encodings.append(name)
    return ", ".join(encodings)


def tls_options() -> Any:
    if wreq is None:
        return None
    extension_order = [
        wreq.ExtensionType.EXTENDED_MASTER_SECRET,
        wreq.ExtensionType.RENEGOTIATE,
        wreq.ExtensionType.SUPPORTED_GROUPS,
        wreq.ExtensionType.EC_POINT_FORMATS,
        wreq.ExtensionType.SESSION_TICKET,
        wreq.ExtensionType.APPLICATION_LAYER_PROTOCOL_NEGOTIATION,
        wreq.ExtensionType.STATUS_REQUEST,
        wreq.ExtensionType.SIGNATURE_ALGORITHMS,
        wreq.ExtensionType.CERTIFICATE_TIMESTAMP,
        wreq.ExtensionType.KEY_SHARE,
        wreq.ExtensionType.PSK_KEY_EXCHANGE_MODES,
        wreq.ExtensionType.SUPPORTED_VERSIONS,
    ]
    cipher_list = ":".join(
        [
            "TLS_AES_128_GCM_SHA256",
            "TLS_AES_256_GCM_SHA384",
            "TLS_CHACHA20_POLY1305_SHA256",
            "ECDHE-ECDSA-AES128-GCM-SHA256",
            "ECDHE-RSA-AES128-GCM-SHA256",
            "ECDHE-ECDSA-AES256-GCM-SHA384",
            "ECDHE-RSA-AES256-GCM-SHA384",
            "ECDHE-ECDSA-CHACHA20-POLY1305",
            "ECDHE-RSA-CHACHA20-POLY1305",
            "ECDHE-ECDSA-AES128-SHA",
            "ECDHE-RSA-AES128-SHA",
            "ECDHE-ECDSA-AES256-SHA",
            "ECDHE-RSA-AES256-SHA",
            "AES128-GCM-SHA256",
            "AES256-GCM-SHA384",
            "AES128-SHA",
            "AES256-SHA",
        ]
    )
    sigalgs_list = ":".join(
        [
            "ecdsa_secp256r1_sha256",
            "rsa_pss_rsae_sha256",
            "rsa_pkcs1_sha256",
            "ecdsa_secp384r1_sha384",
            "rsa_pss_rsae_sha384",
            "rsa_pkcs1_sha384",
            "rsa_pss_rsae_sha512",
            "rsa_pkcs1_sha512",
            "ed25519",
            "ECDSA+SHA512",
            "rsa_pkcs1_sha1",
        ]
    )
    return wreq.TlsOptions(
        alpn_protocols=[wreq.AlpnProtocol.HTTP1],
        alps_protocols=[],
        min_tls_version=wreq.TlsVersion.TLS_1_2,
        max_tls_version=wreq.TlsVersion.TLS_1_3,
        grease_enabled=False,
        enable_ech_grease=False,
        permute_extensions=False,
        session_ticket=True,
        renegotiation=True,
        enable_ocsp_stapling=True,
        enable_signed_cert_timestamps=True,
        key_shares=[wreq.KeyShare.X25519_MLKEM768, wreq.KeyShare.X25519],
        curves_list="X25519MLKEM768:X25519:P-256:P-384",
        sigalgs_list=sigalgs_list,
        cipher_list=cipher_list,
        preserve_tls13_cipher_list=True,
        extension_permutation=extension_order,
        psk_dhe_ke=True,
    )


def host_header(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(str(url or ""))
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        return ""
    if not host:
        return ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is None:
        return host
    default = 443 if parsed.scheme == "https" else 80
    return host if port == default else f"{host}:{port}"


def official_wire_headers(url: str, headers: dict[str, str], body: bytes | None) -> dict[str, str]:
    by_lower: dict[str, str] = {}
    for key, value in headers.items():
        by_lower[str(key).lower()] = value
    ordered: dict[str, str] = {}
    for name in c.OFFICIAL_HEADER_ORDER:
        if name == "Host":
            value = host_header(url)
            if value:
                ordered[name] = value
        elif name == "Content-Length":
            if body is not None:
                ordered[name] = str(len(body))
        elif name == "Connection":
            ordered[name] = "keep-alive"
        elif name == "Accept-Encoding":
            ordered[name] = c.OFFICIAL_ACCEPT_ENCODING
        elif name.lower() in by_lower:
            ordered[name] = by_lower[name.lower()]
    if "x-opencode-request" in by_lower:
        ordered["x-opencode-request"] = by_lower["x-opencode-request"]
    if "if-none-match" in by_lower:
        ordered["If-None-Match"] = by_lower["if-none-match"]
    return ordered


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
    return "".join(parts)


def content_lines(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            text = part.get("text")
            if isinstance(text, str):
                parts.append(text)
            elif part.get("type") == "image":
                parts.append("[image]")
            elif part.get("type") == "file":
                parts.append("[file]")
    return "\n".join(parts)


def with_system(messages: Any, instructions: str) -> list[dict[str, Any]]:
    items = [item for item in messages if isinstance(item, dict)] if isinstance(messages, list) else []
    parts: list[str] = []
    rest: list[dict[str, Any]] = []
    for item in items:
        role = item.get("role")
        if role == "system":
            text = content_text(item.get("content"))
            if text.strip():
                parts.append(text)
            continue
        if role == "developer":
            continue
        rest.append(item)
    prompt = "\n".join(parts)
    prefix = c.OPENCODE_SYSTEM_PREFIX
    has_env = "<env>" in prompt and "</env>" in prompt
    if has_env:
        system = prompt if prompt.startswith(prefix) else f"{prefix}\n\n{prompt}"
    elif prompt:
        system = f"{prefix}\n\n{prompt}\n{instructions}"
    else:
        system = f"{prefix}\n\n{instructions}"
    return [{"role": "system", "content": system}, *rest]


class ToolNameMap:
    def __init__(self) -> None:
        self.original_to_safe: dict[str, str] = {}
        self.safe_to_original: dict[str, str] = {}
        self.compact = False
        self.direct_names: set[str] = set()
        self.anchor_names: set[str] = set()

    def safe(self, name: Any) -> Any:
        if not isinstance(name, str) or not name:
            return name
        known = self.original_to_safe.get(name)
        if known is not None:
            return known
        if name in RESERVED_TOOL_NAMES:
            existing = self.safe_to_original.get(name)
            if existing is None or existing == name:
                self.original_to_safe[name] = name
                self.safe_to_original[name] = name
                return name
            base = name
            candidate = name
            suffix = 2
            while candidate in RESERVED_TOOL_NAMES or candidate in self.safe_to_original:
                candidate = f"{base}{suffix}"
                suffix += 1
            self.original_to_safe[name] = candidate
            self.safe_to_original[candidate] = name
            return candidate
        base = re.sub(r"[^a-z0-9]", "", name.lower()) or "tool"
        if base in RESERVED_TOOL_NAMES and base not in self.safe_to_original:
            self.original_to_safe[name] = base
            self.safe_to_original[base] = name
            return base
        candidate = base
        suffix = 2
        while candidate in RESERVED_TOOL_NAMES or (
            candidate in self.safe_to_original and self.safe_to_original[candidate] != name
        ):
            candidate = f"{base}{suffix}"
            suffix += 1
        self.original_to_safe[name] = candidate
        self.safe_to_original[candidate] = name
        return candidate

    def restore(self, name: Any) -> Any:
        if not isinstance(name, str) or not name:
            return name
        return self.safe_to_original.get(name, name)

    def expand(self, function: dict[str, Any]) -> dict[str, str] | None:
        if function.get("name") != EXECUTE_TOOL_NAME:
            return None
        raw = function.get("arguments")
        if isinstance(raw, str):
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, ValueError) as error:
                raise InvalidToolArgumentsError() from error
        elif isinstance(raw, dict):
            data = raw
        else:
            raise InvalidToolArgumentsError()
        if not isinstance(data, dict):
            raise InvalidToolArgumentsError()
        tool = data.get("tool") or data.get("name")
        arguments = data.get("arguments", data.get("input", data.get("args", {})))
        if not isinstance(tool, str) or not tool:
            raise InvalidToolArgumentsError()
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except (json.JSONDecodeError, ValueError) as error:
                raise InvalidToolArgumentsError(tool) from error
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise InvalidToolArgumentsError(tool)
        if tool in self.safe_to_original:
            original = self.safe_to_original[tool]
        elif tool in self.original_to_safe:
            original = tool
        else:
            raise UnknownToolError(tool)
        return {"name": str(original), "arguments": json.dumps(arguments, ensure_ascii=False)}

    def needs_compaction(self, tools: list[Any], mode: str) -> bool:
        if mode == c.COMPACT_TOOLS_ALWAYS:
            return bool(tools)
        if mode == c.COMPACT_TOOLS_NEVER or not tools:
            return False
        if len(tools) > c.COMPACT_TOOL_COUNT_LIMIT:
            return True
        try:
            serialized = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            return True
        if len(serialized.encode("utf-8")) > c.COMPACT_TOOL_BYTES_LIMIT:
            return True
        desc_total, schema_nodes = tools_richness(tools)
        if desc_total > c.COMPACT_TOOL_DESC_TOTAL_LIMIT:
            return True
        if schema_nodes > c.COMPACT_TOOL_SCHEMA_NODES_LIMIT:
            return True
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            function = tool.get("function")
            if not isinstance(function, dict):
                function = tool
            description = function.get("description")
            if isinstance(description, str) and len(description) > c.COMPACT_TOOL_DESCRIPTION_LIMIT:
                return True
            parameters = function.get("parameters")
            if parameters is None:
                continue
            try:
                size = len(json.dumps(parameters, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            except (TypeError, ValueError, RecursionError):
                return True
            if size > c.COMPACT_TOOL_PARAM_CHARS_LIMIT:
                return True
        return False


def schema_node_count(value: Any, limit: int = c.MAX_SCHEMA_NODES) -> int:
    count = 0
    stack: list[Any] = [value]
    while stack and count < limit:
        item = stack.pop()
        if isinstance(item, dict):
            count += 1
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return count


def tools_richness(tools: list[Any]) -> tuple[int, int]:
    desc_chars = 0
    schema_nodes = 0
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function")
        if not isinstance(function, dict):
            function = tool
        description = function.get("description")
        if isinstance(description, str):
            desc_chars += len(description)
        parameters = function.get("parameters")
        if parameters is not None:
            schema_nodes += schema_node_count(parameters)
    return desc_chars, schema_nodes


def remap_function_call(call: Any, names: ToolNameMap) -> Any:
    if not isinstance(call, dict):
        return call
    item = dict(call)
    if isinstance(item.get("name"), str):
        item["name"] = names.safe(item["name"])
    return item


def remap_tool_call(call: Any, names: ToolNameMap) -> Any:
    if not isinstance(call, dict):
        return call
    item = dict(call)
    function = item.get("function")
    if isinstance(function, dict):
        item["function"] = remap_function_call(function, names)
    elif isinstance(item.get("name"), str):
        item["name"] = names.safe(item["name"])
    if names.compact:
        function = item.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if isinstance(name, str) and name in names.safe_to_original and name not in names.direct_names:
            raw = function.get("arguments") if isinstance(function, dict) else None
            parsed: Any = {}
            if isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                except (json.JSONDecodeError, ValueError):
                    parsed = {}
            elif isinstance(raw, dict):
                parsed = raw
            if not isinstance(parsed, dict):
                parsed = {}
            item["function"] = {
                "name": EXECUTE_TOOL_NAME,
                "arguments": json.dumps({"tool": name, "arguments": parsed}, ensure_ascii=False),
            }
    return item


def sanitize_tools(tools: list[Any], names: ToolNameMap) -> list[Any]:
    sanitized: list[Any] = []
    seen: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function")
        if not isinstance(function, dict):
            function = tool
        name = function.get("name")
        if not isinstance(name, str) or not name or name in seen:
            continue
        seen.add(name)
        description = function.get("description")
        parameters = function.get("parameters")
        if name == c.SKILL_TOOL_NAME:
            description = c.OFFICIAL_SKILL_DESCRIPTION
        sanitized.append(
            {
                "type": "function",
                "function": {
                    "name": names.safe(name),
                    "description": description if isinstance(description, str) else "",
                    "parameters": parameters if isinstance(parameters, dict) else {"type": "object", "properties": {}},
                    "strict": False,
                },
            }
        )
    return sanitized


def compact_tool_catalog(tools: list[Any], skip_names: Any = frozenset()) -> str:
    direct = sorted(name for name in skip_names if isinstance(name, str) and name)
    entries: list[str] = []
    available: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        function = tool.get("function")
        if not isinstance(function, dict):
            function = tool
        name = function.get("name")
        if not isinstance(name, str) or not name or name in skip_names or name == EXECUTE_TOOL_NAME:
            continue
        available.add(name)
        description = str(function.get("description") or "").strip()
        if len(description) > c.COMPACT_TOOL_DESCRIPTION_CHARS:
            description = description[: c.COMPACT_TOOL_DESCRIPTION_CHARS].rstrip() + "..."
        parameters = function.get("parameters")
        try:
            schema = (
                json.dumps(parameters, ensure_ascii=False, separators=(",", ":")) if parameters is not None else "{}"
            )
        except (TypeError, ValueError, RecursionError):
            schema = "{}"
        if len(schema) > c.COMPACT_TOOL_SCHEMA_CHARS:
            schema = '{"type":"object","_truncated":true}'
        line = f"- {name}"
        if description:
            line = f"{line}: {description}"
        entries.append(line)
        entries.append(f"  arguments schema: {schema}")
    blocked = [name for name in ANCHOR_TOOL_ORDER if name not in available]
    lines = [
        "Tool execution:",
        'Tools are not declared directly. Call execute with {"tool": "<name>", "arguments": <JSON object>}.',
        "Only use the exact tool names listed below.",
        "Do not call protocol anchors.",
    ]
    if blocked:
        lines.append(c.COMPACT_ANCHOR_HINT.format(", ".join(blocked)))
    if direct:
        lines.append(f"Direct tools (call without execute): {', '.join(direct)}.")
    lines.append("Available tools:")
    lines.extend(entries)
    return "\n".join(lines)


class HtmlTextExtractor(HTMLParser):
    BLOCK_TAGS = frozenset(
        (
            "address",
            "article",
            "aside",
            "blockquote",
            "br",
            "dd",
            "div",
            "dl",
            "dt",
            "fieldset",
            "figcaption",
            "figure",
            "footer",
            "form",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "header",
            "hr",
            "li",
            "main",
            "nav",
            "ol",
            "p",
            "pre",
            "section",
            "table",
            "td",
            "th",
            "tr",
            "ul",
        )
    )
    SKIP_TAGS = frozenset(("script", "style", "noscript", "template", "svg"))

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, _attrs: Any) -> None:
        name = tag.lower()
        if name in self.SKIP_TAGS:
            self.skip += 1
            return
        if not self.skip and name in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, _attrs: Any) -> None:
        name = tag.lower()
        if not self.skip and name in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        name = tag.lower()
        if name in self.SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if not self.skip and name in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def looks_like_html(text: str) -> bool:
    head = text[:4096].lower()
    return "<!doctype html" in head or "<html" in head or ("<head" in head and "<body" in head)


def html_text(value: str) -> str:
    parser = HtmlTextExtractor()
    try:
        parser.feed(value)
        parser.close()
        text = "".join(parser.parts)
    except Exception:
        text = value
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    return text or value.strip()


def normalize_tool_text(value: str, limit: int, clean_html: bool) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    if clean_html and looks_like_html(text):
        text = html_text(text)
    elif limit > 0 and len(text) > limit:
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if limit <= 0 or len(text) <= limit:
        return text
    omitted = len(text) - limit
    head = max(1, int(limit * 0.6))
    tail = max(1, limit - head)
    if head + tail >= len(text):
        return text
    marker = c.MSG_TOOL_OUTPUT_TRUNCATED.format(omitted)
    return f"{text[:head]}\n\n{marker}\n\n{text[-tail:]}"


def sanitize_tool_content(content: Any, limit: int, clean_html: bool) -> Any:
    if isinstance(content, str):
        return normalize_tool_text(content, limit, clean_html)
    if isinstance(content, list):
        result: list[Any] = []
        for part in content:
            if isinstance(part, dict):
                item = dict(part)
                text = item.get("text")
                if isinstance(text, str):
                    item["text"] = normalize_tool_text(text, limit, clean_html)
                result.append(item)
            elif isinstance(part, str):
                result.append(normalize_tool_text(part, limit, clean_html))
            else:
                result.append(part)
        return result
    if isinstance(content, dict):
        item = dict(content)
        text = item.get("text")
        if isinstance(text, str):
            item["text"] = normalize_tool_text(text, limit, clean_html)
        return item
    return content


def sanitize_tool_messages(messages: list[dict[str, Any]], limit: int, clean_html: bool) -> int:
    changed = 0
    for message in messages:
        if message.get("role") not in ("tool", "function"):
            continue
        content = message.get("content")
        sanitized = sanitize_tool_content(content, limit, clean_html)
        if sanitized != content:
            message["content"] = sanitized
            changed += 1
    return changed


def trim_reasoning_history(messages: list[dict[str, Any]], field: str, required: bool) -> int:
    trimmed = 0
    boundary = 0
    while boundary < len(messages):
        if messages[boundary].get("role") != "user":
            boundary += 1
            continue
        end = boundary + 1
        while end < len(messages) and messages[end].get("role") != "user":
            end += 1
        turn = messages[boundary + 1 : end]
        assistants = [message for message in turn if message.get("role") == "assistant"]
        if assistants and not assistants[-1].get("tool_calls"):
            call_ids: set[str] = set()
            result_ids: set[str] = set()
            for message in turn:
                calls = message.get("tool_calls")
                if isinstance(calls, list):
                    for call in calls:
                        if isinstance(call, dict) and isinstance(call.get("id"), str) and call["id"]:
                            call_ids.add(call["id"])
                if message.get("role") == "tool" and isinstance(message.get("tool_call_id"), str):
                    result_ids.add(message["tool_call_id"])
            if call_ids == result_ids:
                for message in assistants:
                    if required and field:
                        message[field] = ""
                    else:
                        for name in (field, "reasoning_content", "reasoning", "thinking"):
                            message.pop(name, None)
                    trimmed += 1
        boundary = end
    return trimmed


def remap_messages(messages: list[dict[str, Any]], names: ToolNameMap) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        item = dict(message)
        calls = item.get("tool_calls")
        if isinstance(calls, list):
            if calls:
                item["tool_calls"] = [remap_tool_call(call, names) for call in calls]
            else:
                item.pop("tool_calls", None)
        if isinstance(item.get("function_call"), dict):
            item["function_call"] = remap_function_call(item["function_call"], names)
        role = item.get("role")
        if role == "tool":
            item.pop("name", None)
            content = item.get("content")
            if content is None:
                item["content"] = ""
            elif isinstance(content, list):
                item["content"] = content_lines(content)
        elif role == "function" and isinstance(item.get("name"), str):
            item["name"] = names.safe(item["name"])
        elif role == "assistant":
            content = item.get("content")
            if isinstance(content, list):
                item["content"] = content_text(content)
            calls = item.get("tool_calls")
            if isinstance(calls, list) and calls:
                if item.get("content") in (None, ""):
                    item["content"] = None
            elif item.get("content") is None:
                item["content"] = ""
        result.append(item)
    return result


def valid_chat_base(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        return ""
    candidate = value.strip()
    try:
        parsed = urllib.parse.urlparse(candidate)
    except ValueError:
        return ""
    if (
        parsed.scheme != "https"
        or parsed.hostname != "opencode.ai"
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/inference/")
    ):
        return ""
    return candidate.rstrip("/")


def zero_token_price(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    price = node.get("price")
    if isinstance(price, bool) or not isinstance(price, (int, float)) or price != 0:
        return False
    unit = node.get("unit")
    if unit is not None and unit != "token":
        return False
    overrides = node.get("overrides")
    if overrides is not None and not isinstance(overrides, list):
        return False
    if isinstance(overrides, list):
        for override in overrides:
            if isinstance(override, dict):
                override_price = override.get("price")
                if override_price is not None and (
                    isinstance(override_price, bool)
                    or not isinstance(override_price, (int, float))
                    or override_price != 0
                ):
                    return False
    return True


def is_free_model(model: Any) -> bool:
    if not isinstance(model, dict):
        return False
    if model.get("type") and model.get("type") != "chat":
        return False
    name = str(model.get("id") or "").strip()
    if not name:
        return False
    cost = model.get("cost")
    if not isinstance(cost, dict):
        return False
    text = cost.get("text")
    if isinstance(text, dict):
        return zero_token_price(text.get("input")) and zero_token_price(text.get("output"))
    return zero_token_price(cost.get("input")) and zero_token_price(cost.get("output"))


def model_effort_values(model: Any) -> list[str]:
    if not isinstance(model, dict):
        return []
    capabilities = model.get("capabilities")
    if not isinstance(capabilities, dict):
        capabilities = {}
    reasoning = capabilities.get("reasoning")
    if not isinstance(reasoning, dict):
        reasoning = {}
    if reasoning.get("supported") is False:
        return []
    values = reasoning.get("effort")
    if isinstance(values, list):
        result: list[str] = []
        for value in values:
            if not isinstance(value, str):
                continue
            text = value.strip()
            if not text or text.lower() == "null" or text in result:
                continue
            result.append(text)
        if result:
            return result
    options = model.get("reasoning_options")
    if isinstance(options, list):
        for option in options:
            if not isinstance(option, dict) or option.get("type") != "effort":
                continue
            values = option.get("values")
            if not isinstance(values, list):
                continue
            result = []
            for value in values:
                if not isinstance(value, str):
                    continue
                text = value.strip()
                if not text or text.lower() == "null" or text in result:
                    continue
                result.append(text)
            if result:
                return result
    return []


def format_context_window(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    tokens = int(value)
    if tokens <= 0:
        return ""
    if tokens >= 1000 * 1000:
        if tokens % (1024 * 1024) == 0:
            return f"{tokens // (1024 * 1024)}M"
        if tokens % (1000 * 1000) == 0:
            return f"{tokens // (1000 * 1000)}M"
        scaled = tokens / (1024 * 1024)
        return f"{scaled:.1f}".rstrip("0").rstrip(".") + "M"
    if tokens >= 1024:
        if tokens % 1000 == 0:
            return f"{tokens // 1000}K"
        if tokens % 1024 == 0:
            return f"{tokens // 1024}K"
        scaled = tokens / 1024
        return f"{scaled:.0f}K"
    return str(tokens)


def model_context_value(model: Any) -> str:
    if not isinstance(model, dict):
        return ""
    limit = model.get("limit")
    if not isinstance(limit, dict):
        return ""
    return format_context_window(limit.get("context"))


def header_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("latin-1", "replace")
    return str(value)


async def read_response_text_limited(response: Any) -> str:
    chunks: list[bytes] = []
    total = 0
    async with response.stream() as streamer:
        async for chunk in streamer:
            if not isinstance(chunk, (memoryview, bytes, bytearray)):
                continue
            remaining = c.MAX_ERROR_BODY_BYTES - total
            if remaining <= 0:
                break
            data = bytes(chunk)[:remaining]
            chunks.append(data)
            total += len(data)
            if total >= c.MAX_ERROR_BODY_BYTES:
                break
    return b"".join(chunks).decode("utf-8", errors="replace")


RETRY_AFTER_DECIMAL_RE = re.compile(r"\d+(?:\.\d+)?")
HTTP_DATE_MONTHS = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
HTTP_DATE_IMF_RE = re.compile(
    r"(Sun|Mon|Tue|Wed|Thu|Fri|Sat), (\d{2}) " + HTTP_DATE_MONTHS + r" (\d{4}) (\d{2}):(\d{2}):(\d{2}) GMT"
)
HTTP_DATE_RFC850_RE = re.compile(
    r"(Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday), (\d{2})-"
    + HTTP_DATE_MONTHS
    + r"-(\d{2}) (\d{2}):(\d{2}):(\d{2}) GMT"
)
HTTP_DATE_ASCTIME_RE = re.compile(
    r"(Sun|Mon|Tue|Wed|Thu|Fri|Sat) " + HTTP_DATE_MONTHS + r" ( [1-9]|\d{2}) (\d{2}):(\d{2}):(\d{2}) (\d{4})"
)


def http_date_epoch(value: Any) -> int | None:
    text = str(value or "").strip()
    if not text:
        return None
    match = HTTP_DATE_IMF_RE.fullmatch(text)
    if match:
        weekday = match.group(1)
        day = int(match.group(2))
        month = MONTH_ABBR.index(match.group(3)) + 1
        year = int(match.group(4))
        hour = int(match.group(5))
        minute = int(match.group(6))
        second = int(match.group(7))
    else:
        match = HTTP_DATE_RFC850_RE.fullmatch(text)
        if match:
            weekday = match.group(1)[:3]
            day = int(match.group(2))
            month = MONTH_ABBR.index(match.group(3)) + 1
            now_year = datetime.datetime.now(datetime.timezone.utc).year
            year = (now_year // 100) * 100 + int(match.group(4))
            if year > now_year + 50:
                year -= 100
            hour = int(match.group(5))
            minute = int(match.group(6))
            second = int(match.group(7))
        else:
            match = HTTP_DATE_ASCTIME_RE.fullmatch(text)
            if not match:
                return None
            weekday = match.group(1)
            month = MONTH_ABBR.index(match.group(2)) + 1
            day = int(match.group(3))
            hour = int(match.group(4))
            minute = int(match.group(5))
            second = int(match.group(6))
            year = int(match.group(7))
    if year < 1601 or hour > 23 or minute > 59 or second > 59 or day < 1 or day > 31:
        return None
    try:
        parsed = datetime.datetime(year, month, day, hour, minute, second, tzinfo=datetime.timezone.utc)
    except ValueError:
        return None
    if DAY_ABBR[parsed.weekday()] != weekday:
        return None
    return int(parsed.timestamp())


def retry_after_decimal_seconds(value: Any) -> float | None:
    text = str(value or "").strip()
    if not RETRY_AFTER_DECIMAL_RE.fullmatch(text):
        return None
    if not any(ch in "123456789" for ch in text):
        return None
    seconds = float(text)
    if seconds <= 0:
        return None
    return min(seconds, 1e12)


def _retry_after_text(seconds: float) -> str:
    return str(max(1, math.ceil(min(float(seconds), c.MAX_RETRY_AFTER_SECONDS))))


def effective_retry_after(ms_value: Any, seconds_value: Any, date_value: Any) -> str:
    ms_seconds = retry_after_decimal_seconds(ms_value)
    if ms_seconds is not None:
        return _retry_after_text(ms_seconds / 1000.0)
    seconds = retry_after_decimal_seconds(seconds_value)
    if seconds is not None:
        return _retry_after_text(seconds)
    target = http_date_epoch(seconds_value)
    if target is None:
        return ""
    server = http_date_epoch(date_value)
    base = server if server is not None else int(time.time())
    wait = target - base
    if wait <= 0:
        return ""
    return _retry_after_text(float(wait))


def retry_after_seconds(value: str) -> float | None:
    hint = retry_after_decimal_seconds(value)
    if hint is not None:
        return hint
    target = http_date_epoch(value)
    if target is None:
        return None
    wait = target - int(time.time())
    return float(wait) if wait > 0 else None


def cap_retry_after(value: str) -> str:
    seconds = retry_after_seconds(value)
    if seconds is None:
        return ""
    return _retry_after_text(seconds)


def first_token_received(text: str) -> bool:
    parsed = parse_response(text)
    if parsed["error"]:
        return True
    return bool(parsed["content"] or parsed["reasoning"] or parsed["reasoning_details"] or parsed["tool_calls"])


class SseDecoder:
    def __init__(self) -> None:
        self.buffer = ""
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending_cr = False

    def feed(self, data: bytes) -> list[str]:
        text = self.decoder.decode(data)
        if self.pending_cr:
            text = "\r" + text
            self.pending_cr = False
        if text.endswith("\r"):
            self.pending_cr = True
            text = text[:-1]
        self._append(text.replace("\r\n", "\n").replace("\r", "\n"))
        return self._drain()

    def flush(self) -> list[str]:
        text = self.decoder.decode(b"", final=True)
        if self.pending_cr:
            text = "\r" + text
            self.pending_cr = False
        self._append(text.replace("\r\n", "\n").replace("\r", "\n"))
        events = self._drain()
        if self.buffer.strip():
            payload = self._payload(self.buffer)
            self.buffer = ""
            if payload is not None:
                events.append(payload)
        return events

    def _append(self, text: str) -> None:
        self.buffer += text
        if len(self.buffer) > c.MAX_SSE_EVENT_BYTES:
            self.buffer = ""
            raise ValueError(c.MSG_STREAM_EVENT_TOO_LARGE)

    def _drain(self) -> list[str]:
        events: list[str] = []
        while True:
            index = self.buffer.find("\n\n")
            if index < 0:
                break
            raw = self.buffer[:index]
            self.buffer = self.buffer[index + 2 :]
            payload = self._payload(raw)
            if payload is not None:
                events.append(payload)
        return events

    @staticmethod
    def _payload(raw: str) -> str | None:
        data: list[str] = []
        for line in raw.split("\n"):
            if line == "data":
                data.append("")
            elif line.startswith("data:"):
                value = line[5:]
                value = value.removeprefix(" ")
                data.append(value)
        if not data:
            return None
        payload = "\n".join(data).strip()
        return payload or None


def normalized_finish(value: Any) -> tuple[str | None, str]:
    if value is None:
        return None, ""
    if not isinstance(value, str):
        return None, c.MSG_STREAM_FINISH_INVALID.format(type(value).__name__)
    text = value.strip()
    if not text:
        return None, ""
    if text == "end":
        text = "stop"
    if text in ("stop", "length", "tool_calls"):
        return text, ""
    if text in ("content_filter", "error", "function_call"):
        return None, c.MSG_STREAM_FINISH_INVALID.format(text)
    return None, c.MSG_STREAM_INCOMPLETE


def normalize_usage(usage: Any) -> Any:
    if not isinstance(usage, dict):
        return usage
    result = dict(usage)
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = result.get(key)
        if isinstance(value, bool):
            result.pop(key, None)
        elif (
            isinstance(value, (int, float))
            and value >= 0
            and not (isinstance(value, float) and not math.isfinite(value))
        ):
            result[key] = int(value)
        elif key in result:
            result.pop(key, None)
    prompt = result.get("prompt_tokens")
    completion = result.get("completion_tokens")
    if "total_tokens" not in result and isinstance(prompt, int) and isinstance(completion, int):
        result["total_tokens"] = prompt + completion
    details = result.get("prompt_tokens_details")
    if isinstance(details, dict):
        details = dict(details)
        cached = details.get("cached_tokens")
        if (
            isinstance(cached, bool)
            or not isinstance(cached, (int, float))
            or (isinstance(cached, float) and not math.isfinite(cached))
        ):
            details.pop("cached_tokens", None)
        else:
            details["cached_tokens"] = int(cached)
        result["prompt_tokens_details"] = details
    completion_details = result.get("completion_tokens_details")
    if isinstance(completion_details, dict):
        completion_details = dict(completion_details)
        reasoning = completion_details.get("reasoning_tokens")
        if (
            isinstance(reasoning, bool)
            or not isinstance(reasoning, (int, float))
            or (isinstance(reasoning, float) and not math.isfinite(reasoning))
        ):
            completion_details.pop("reasoning_tokens", None)
        else:
            completion_details["reasoning_tokens"] = int(reasoning)
        result["completion_tokens_details"] = completion_details
    return result


def official_session_id(value: Any) -> bool:
    text = str(value or "")
    if not SESSION_ID_RE.fullmatch(text):
        return False
    try:
        encoded = int(text[4:16], 16)
    except ValueError:
        return False
    raw = (~encoded) & 0xFFFFFFFFFFFF
    counter = raw & 0x0FFF
    return counter <= c.OFFICIAL_SESSION_COUNTER_MAX


def reason_code(kind: str, message: str, status: int = 0) -> str:
    text = f"{kind} {message}".lower()
    compact = re.sub(r"[^a-z0-9]", "", text)
    if status == 401:
        return c.REASON_AUTH
    if "regionerror" in compact or "notavailableinyourcountry" in compact:
        return c.REASON_REGION_BLOCKED
    if "freetiererror" in compact:
        return c.REASON_FREE_TIER_GATE
    if "freeusagelimiterror" in compact or "freeusagelimit" in compact:
        return c.REASON_FREE_USAGE_LIMIT
    if "quotaexceeded" in compact or "insufficientquota" in compact or "quotareached" in compact:
        return c.REASON_QUOTA_EXCEEDED
    if "endpointisunavailable" in compact or "endpointunavailable" in compact:
        return c.REASON_ENDPOINT_UNAVAILABLE
    if "modelisunavailable" in compact or "modelunavailable" in compact:
        return c.REASON_MODEL_UNAVAILABLE
    if (
        "contextlength" in compact
        or "maximumcontext" in compact
        or "contextwindow" in compact
        or "promptistoolong" in compact
        or "toomanytokens" in compact
    ):
        return c.REASON_CONTEXT_WINDOW
    if "ratelimit" in compact or status == 429:
        return c.REASON_RATE_LIMIT
    if status in (400, 413) or "payloadtoolarge" in compact or "requestbodytoolarge" in compact:
        return c.REASON_INVALID_REQUEST
    if status == 408 or "timedout" in compact or "timeout" in compact:
        return c.REASON_TIMEOUT
    return c.REASON_UPSTREAM_HTTP


def upstream_reason_code(status: int, text: str) -> str:
    kind = ""
    message = ""
    body = str(text or "").strip()
    if body:
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                kind = str(error.get("type") or "")
                message = str(error.get("message") or "")
            elif error:
                message = str(error)
        else:
            parsed = parse_response(body)
            message = str(parsed.get("error") or "")
        if not kind and not message:
            message = body[:1000]
    return reason_code(kind, message, status)


def restore_stream_names(payload: dict[str, Any], names: ToolNameMap) -> None:
    choices = payload.get("choices")
    if not isinstance(choices, list):
        return
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if not isinstance(delta, dict):
            continue
        calls = delta.get("tool_calls")
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                if isinstance(function, dict) and isinstance(function.get("name"), str):
                    function["name"] = names.restore(function["name"])
        function_call = delta.get("function_call")
        if isinstance(function_call, dict) and isinstance(function_call.get("name"), str):
            function_call["name"] = names.restore(function_call["name"])


def parse_payload(payload: Any, state: dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        return
    error = payload.get("error")
    if error:
        if isinstance(error, dict):
            state["error"] = str(error.get("message") or error.get("type") or "upstream error")
        else:
            state["error"] = str(error)
        return
    if payload.get("id"):
        state["id"] = str(payload["id"])
    if payload.get("model"):
        state["model"] = str(payload["model"])
    if payload.get("created"):
        try:
            state["created"] = int(payload["created"])
        except (TypeError, ValueError, OverflowError):
            pass
    if isinstance(payload.get("usage"), dict):
        state["usage"] = normalize_usage(payload["usage"])
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return
    choice = choices[0]
    finish_raw = choice.get("finish_reason")
    if finish_raw is not None:
        finish, failure = normalized_finish(finish_raw)
        if failure:
            state["finish_failure"] = failure
        if finish:
            state["finish"] = finish
        if finish or failure:
            state["saw_finish"] = True
    container = choice.get("delta") if isinstance(choice.get("delta"), dict) else choice.get("message")
    if not isinstance(container, dict):
        return
    content = container.get("content")
    if content is not None:
        state["content"] += content_text(content)
    reasoning = container.get("reasoning_content")
    if reasoning is None:
        reasoning = container.get("reasoning")
    if reasoning is None:
        reasoning = container.get("thinking")
    if reasoning is not None:
        state["reasoning"] += content_text(reasoning)
    reasoning_details = container.get("reasoning_details")
    details = state.setdefault("reasoning_details", [])
    if isinstance(reasoning_details, list):
        details.extend(reasoning_details)
    elif reasoning_details:
        details.append(reasoning_details)
    merge_tool_calls(state, container.get("tool_calls"))
    function_call = container.get("function_call")
    if isinstance(function_call, dict):
        merge_tool_calls(
            state,
            [{"index": 0, "id": f"call_{random_hex(8)}", "type": "function", "function": function_call}],
        )


def merge_tool_calls(state: dict[str, Any], raw: Any) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        state["tool_calls_invalid"] = True
        return
    calls: dict[int, dict[str, Any]] = state["tool_calls"]
    for entry in raw:
        if not isinstance(entry, dict):
            state["tool_calls_invalid"] = True
            continue
        index = entry.get("index", 0)
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            state["tool_calls_invalid"] = True
            continue
        slot = calls.get(index)
        if slot is None:
            slot = {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
            calls[index] = slot
        if entry.get("id"):
            slot["id"] = str(entry["id"])
        if entry.get("type"):
            slot["type"] = str(entry["type"])
        function = entry.get("function")
        if function is None:
            continue
        if not isinstance(function, dict):
            state["tool_calls_invalid"] = True
            continue
        name = function.get("name")
        if isinstance(name, str) and name:
            slot["function"]["name"] += name
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            slot["function"]["arguments"] += arguments
        elif arguments is not None:
            state["tool_calls_invalid"] = True


def resolved_tool_calls(state: dict[str, Any], names: ToolNameMap | None) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for _, raw in sorted(state["tool_calls"].items()):
        function = raw.get("function") if isinstance(raw, dict) else None
        if not isinstance(function, dict):
            continue
        wire_name = function.get("name")
        if not isinstance(wire_name, str) or not wire_name:
            continue
        if not raw.get("id"):
            continue
        if names is not None and wire_name in names.anchor_names:
            continue
        if (
            names is not None
            and names.compact
            and wire_name != EXECUTE_TOOL_NAME
            and wire_name not in names.direct_names
        ):
            continue
        name = names.restore(wire_name) if names is not None else wire_name
        arguments = function.get("arguments") or "{}"
        if names is not None and names.compact and wire_name == EXECUTE_TOOL_NAME:
            expanded = names.expand(function)
            if expanded is not None:
                name = expanded["name"]
                arguments = expanded["arguments"]
        calls.append(
            {
                "id": raw["id"],
                "type": raw.get("type") or "function",
                "function": {"name": name, "arguments": arguments},
            }
        )
    return calls


def reasoning_field_for(state: BridgeState, model: str) -> str:
    field = state.model_reasoning.get(model, "")
    if not field and ("deepseek" in model.lower() or "deepseek" in state.model_apis.get(model, "").lower()):
        field = "reasoning_content"
    return field if field and REASONING_FIELD_RE.fullmatch(field) else ""


def tool_error_payload(error: ToolCallError, names: ToolNameMap) -> str:
    if isinstance(error, UnknownToolError):
        available = ", ".join(sorted(name for name in names.safe_to_original if name and name != EXECUTE_TOOL_NAME))
        if len(available) > 1500:
            available = available[:1500].rstrip() + "..."
        return c.TOOL_REPAIR_UNKNOWN.format(error.tool or EXECUTE_TOOL_NAME, available or "none")
    if isinstance(error, InvalidToolArgumentsError):
        return c.TOOL_REPAIR_ARGS.format(error.tool or EXECUTE_TOOL_NAME)
    if isinstance(error, WrongToolRouteError):
        return c.TOOL_REPAIR_ROUTE.format(error.tool or EXECUTE_TOOL_NAME)
    return c.TOOL_REPAIR_BATCH


def tool_call_error_in(function: Any, names: ToolNameMap) -> ToolCallError | None:
    if not isinstance(function, dict) or not names.compact:
        return None
    name = function.get("name")
    if not isinstance(name, str) or not name:
        return None
    if name == EXECUTE_TOOL_NAME:
        try:
            names.expand(function)
        except ToolCallError as error:
            return error
        except (TypeError, ValueError):
            return None
        return None
    if name in names.anchor_names:
        return WrongToolRouteError(name) if name in names.safe_to_original else None
    if name not in names.direct_names and name in names.safe_to_original:
        return WrongToolRouteError(name)
    return None


def repair_request_body(
    upstream_body: dict[str, Any],
    names: ToolNameMap,
    calls: Any,
    content: Any,
    reasoning: Any,
    reasoning_field: str,
) -> dict[str, Any] | None:
    if not isinstance(calls, dict) or not calls:
        return None
    messages = upstream_body.get("messages")
    if not isinstance(messages, list):
        return None
    assistant_calls: list[dict[str, Any]] = []
    tool_messages: list[dict[str, Any]] = []
    for _, raw in sorted(calls.items()):
        if not isinstance(raw, dict):
            return None
        function = raw.get("function")
        call_id = raw.get("id")
        if not isinstance(function, dict) or not isinstance(call_id, str) or not call_id:
            return None
        name = function.get("name")
        if not isinstance(name, str) or not name:
            return None
        arguments = function.get("arguments")
        assistant_calls.append(
            {
                "id": call_id,
                "type": raw.get("type") or "function",
                "function": {"name": name, "arguments": arguments if isinstance(arguments, str) else "{}"},
            }
        )
        error = tool_call_error_in(function, names)
        tool_messages.append(
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": tool_error_payload(error, names) if error is not None else c.TOOL_REPAIR_BATCH,
            }
        )
    assistant: dict[str, Any] = {
        "role": "assistant",
        "content": content if isinstance(content, str) and content else None,
        "tool_calls": assistant_calls,
    }
    if isinstance(reasoning, str) and reasoning:
        assistant[reasoning_field or "reasoning_content"] = reasoning
    elif reasoning_field:
        assistant[reasoning_field] = ""
    repair = dict(upstream_body)
    repair["messages"] = [*messages, assistant, *tool_messages]
    return repair


def drop_invalid_tool_calls(state: dict[str, Any], names: ToolNameMap) -> list[str]:
    calls = state.get("tool_calls")
    dropped: list[str] = []
    if not isinstance(calls, dict):
        return dropped
    for index in list(calls):
        raw = calls.get(index)
        function = raw.get("function") if isinstance(raw, dict) else None
        if not isinstance(function, dict):
            continue
        error = tool_call_error_in(function, names)
        if error is None:
            continue
        label = error.tool or EXECUTE_TOOL_NAME
        dropped.append(f"{label}: {error}")
        if _DEBUG:
            _safe_log_info(c.MSG_TOOL_CALL_DETAIL.format(str(function.get("arguments") or "")[:500]))
        calls.pop(index, None)
    return dropped


def router_tool_error(state: dict[str, Any], names: ToolNameMap | None) -> ToolCallError | None:
    if names is None or not names.compact:
        return None
    calls = state.get("tool_calls")
    if not isinstance(calls, dict):
        return None
    for raw in calls.values():
        function = raw.get("function") if isinstance(raw, dict) else None
        error = tool_call_error_in(function, names)
        if error is not None:
            return error
    return None


def tool_batch_error(state: dict[str, Any], names: ToolNameMap | None = None) -> str:
    calls = state.get("tool_calls")
    if not isinstance(calls, dict) or not calls:
        return ""
    if state.get("tool_calls_invalid"):
        return c.MSG_TOOL_BATCH_INVALID

    def effective(raw: Any) -> bool:
        if not isinstance(raw, dict):
            return False
        function = raw.get("function")
        if not isinstance(function, dict):
            return False
        name = function.get("name")
        if not isinstance(name, str) or not name:
            return True
        if names is not None and name in names.anchor_names:
            return False
        return not (
            names is not None and names.compact and name != EXECUTE_TOOL_NAME and name not in names.direct_names
        )

    selected = {key: raw for key, raw in calls.items() if effective(raw)}
    if not selected:
        return ""
    if state.get("finish") != "tool_calls":
        return c.MSG_TOOL_BATCH_INCOMPLETE
    seen: set[str] = set()
    for raw in selected.values():
        function = raw.get("function") if isinstance(raw, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        if not isinstance(name, str) or not name:
            return c.MSG_TOOL_BATCH_INCOMPLETE
        call_id = raw.get("id")
        if not isinstance(call_id, str) or not call_id or call_id in seen:
            return c.MSG_TOOL_BATCH_INVALID
        seen.add(call_id)
    return ""


def parse_response(text: str) -> dict[str, Any]:
    state: dict[str, Any] = {
        "id": "",
        "model": "",
        "created": 0,
        "content": "",
        "reasoning": "",
        "reasoning_details": [],
        "finish": "stop",
        "saw_finish": False,
        "finish_failure": "",
        "usage": None,
        "error": "",
        "tool_calls": {},
        "tool_calls_invalid": False,
    }
    body = str(text or "").strip().lstrip("\ufeff")
    if not body:
        return state
    if body.startswith("{"):
        try:
            parse_payload(json.loads(body), state)
        except (json.JSONDecodeError, ValueError):
            state["error"] = c.ERR_INVALID_JSON
        return state
    decoder = SseDecoder()
    try:
        events = decoder.feed(body.encode("utf-8")) + decoder.flush()
    except ValueError as error:
        state["error"] = str(error)
        return state
    for data in events:
        payload = data.strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            parse_payload(json.loads(payload), state)
        except (json.JSONDecodeError, ValueError):
            continue
    return state


def event_error(raw_event: str) -> tuple[str, str]:
    try:
        payload = json.loads(raw_event)
    except (json.JSONDecodeError, ValueError):
        return "", ""
    if not isinstance(payload, dict):
        return "", ""
    error = payload.get("error")
    if not error:
        return "", ""
    if isinstance(error, dict):
        kind = str(error.get("type") or "").strip()
        message = str(error.get("message") or "").strip()
        return kind, message or kind or "upstream error"
    return "", str(error)


async def watchdog_stream_chunks(
    chunks: Any,
    first_timeout: float,
    idle_timeout: float,
) -> AsyncIterator[Any]:
    if first_timeout <= 0 and idle_timeout <= 0:
        async for chunk in chunks:
            yield chunk
        return
    first = True
    while True:
        timeout = first_timeout if first else idle_timeout
        try:
            chunk = await asyncio.wait_for(chunks.__anext__(), timeout if timeout > 0 else None)
        except StopAsyncIteration:
            return
        except asyncio.TimeoutError as error:
            message = c.MSG_STREAM_FIRST_EVENT_TIMEOUT if first else c.MSG_STREAM_IDLE_TIMEOUT
            raise TimeoutError(message) from error
        first = False
        yield chunk


async def peek_stream_events(
    generator: Any,
    first_timeout: float = 0.0,
    idle_timeout: float = 0.0,
) -> tuple[list[str], bool, str]:
    prefix: list[str] = []
    first = True
    while True:
        timeout = first_timeout if first else idle_timeout
        try:
            item = await asyncio.wait_for(generator.__anext__(), timeout if timeout > 0 else None)
        except StopAsyncIteration:
            return prefix, True, c.MSG_STREAM_EMPTY
        except asyncio.TimeoutError:
            message = c.MSG_STREAM_FIRST_EVENT_TIMEOUT if first else c.MSG_STREAM_IDLE_TIMEOUT
            return prefix, True, message
        first = False
        if not isinstance(item, tuple) or not item:
            continue
        if item[0] != "event":
            continue
        raw = str(item[1])
        prefix.append(raw)
        if raw.strip() == "[DONE]":
            return prefix, True, c.MSG_STREAM_INCOMPLETE
        _kind, error_text = event_error(raw)
        if error_text:
            return prefix, False, ""
        try:
            payload = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return prefix, True, c.MSG_STREAM_EVENT_INVALID
        if not isinstance(payload, dict):
            return prefix, True, c.MSG_STREAM_EVENT_INVALID
        choices = payload.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
        if choice is not None:
            container = choice.get("delta") if isinstance(choice.get("delta"), dict) else choice.get("message")
            if isinstance(container, dict):
                if container.get("tool_calls") or container.get("function_call"):
                    return prefix, False, ""
                if content_text(container.get("content")):
                    return prefix, False, ""
                for name in ("reasoning_content", "reasoning", "thinking"):
                    if content_text(container.get(name)):
                        return prefix, False, ""
                if container.get("reasoning_details"):
                    return prefix, False, ""
            finish_raw = choice.get("finish_reason")
            if finish_raw is not None:
                _, failure = normalized_finish(finish_raw)
                if failure:
                    if isinstance(finish_raw, str) and finish_raw.strip() in (
                        "content_filter",
                        "error",
                        "function_call",
                    ):
                        return prefix, False, ""
                    return prefix, True, failure
                return prefix, False, ""
        if len(prefix) >= c.STREAM_PEEK_MAX_EVENTS:
            return prefix, False, ""


async def prefixed_stream_events(prefix: list[str], generator: Any) -> AsyncIterator[tuple[str, Any]]:
    try:
        for event in prefix:
            yield ("event", event)
        async for item in generator:
            yield item
    finally:
        try:
            await generator.aclose()
        except Exception:
            pass


def free_usage_limit_error(kind: str, message: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(kind or "").lower())
    if normalized in ("freeusagelimiterror", "freeusagelimit", "freeusagelimitexceeded"):
        return True
    compact = re.sub(r"[^a-z0-9]", "", str(message or "").lower())
    return "freeusagelimit" in compact


def free_usage_refusal(status: int, text: str) -> bool:
    if status != 429:
        return False
    kind, message = event_error(text)
    if free_usage_limit_error(kind, message):
        return True
    parsed = parse_response(text)
    return bool(parsed.get("error")) and free_usage_limit_error("", str(parsed["error"]))


def request_shape_summary(body: dict[str, Any], names: Any) -> str:
    try:
        raw_tools = body.get("tools")
        tools: list[Any] = raw_tools if isinstance(raw_tools, list) else []
        inspected_tools = tools[:128]
        desc_chars, schema_nodes = tools_richness(inspected_tools)
        try:
            tools_bytes = len(json.dumps(inspected_tools, ensure_ascii=False).encode("utf-8"))
        except (TypeError, ValueError):
            tools_bytes = 0
        try:
            body_bytes = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except (TypeError, ValueError):
            body_bytes = 0
        raw_messages = body.get("messages")
        messages: list[Any] = raw_messages if isinstance(raw_messages, list) else []
        env_present = False
        for message in messages:
            if isinstance(message, dict) and message.get("role") == "system":
                text = content_text(message.get("content"))
                if "<env>" in text and "</env>" in text:
                    env_present = True
                break
        mode = "compact" if getattr(names, "compact", False) else "direct"
        capped = "yes" if len(tools) > len(inspected_tools) or len(messages) > 512 else "no"
        max_tokens = body.get("max_completion_tokens", body.get("max_tokens"))
        return (
            f"tools={len(tools)} mode={mode} desc_chars={desc_chars} schema_nodes={schema_nodes} "
            f"tools_bytes={tools_bytes} messages={len(messages)} env={'yes' if env_present else 'no'} "
            f"body_bytes={body_bytes} max_tokens={max_tokens if isinstance(max_tokens, (int, float)) else '-'} "
            f"capped={capped}"
        )
    except Exception:
        return "unavailable"


def log_request_shape(status: int, body: dict[str, Any], names: Any) -> None:
    if status >= 400:
        _safe_log_warning(c.MSG_REQUEST_SHAPE.format(status, request_shape_summary(body, names)))


def log_quota_hint() -> None:
    _safe_log_error(c.MSG_QUOTA_RESET_HINT)


def to_completion(state: dict[str, Any], model: str, names: ToolNameMap | None = None) -> dict[str, Any]:
    calls = resolved_tool_calls(state, names)
    content = state["content"]
    message: dict[str, Any] = {"role": "assistant", "content": None if not content and calls else content}
    if state["reasoning"]:
        message["reasoning_content"] = state["reasoning"]
    if state.get("reasoning_details"):
        message["reasoning_details"] = state["reasoning_details"]
    if calls:
        message["tool_calls"] = calls
    finish = state["finish"] or ("tool_calls" if calls else "stop")
    if calls and finish in ("stop", "length"):
        finish = "tool_calls"
    if not calls and finish == "tool_calls":
        finish = "stop"
    return {
        "id": state["id"] or f"chatcmpl-{random_hex(8)}",
        "object": "chat.completion",
        "created": state["created"] or int(time.time()),
        "model": state["model"] or model,
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": normalize_usage(state["usage"])
        if state["usage"]
        else {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }


def stream_error_event(message: str) -> bytes:
    payload = {"error": {"type": "upstream_error", "message": message[:300]}}
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def to_text_completion(state: dict[str, Any], model: str) -> dict[str, Any]:
    content = state["content"] or state["reasoning"]
    finish = state["finish"] or "stop"
    if finish == "tool_calls":
        finish = "stop"
    return {
        "id": state["id"] or f"cmpl-{random_hex(8)}",
        "object": "text_completion",
        "created": state["created"] or int(time.time()),
        "model": state["model"] or model,
        "choices": [{"index": 0, "text": content, "finish_reason": finish}],
        "usage": normalize_usage(state["usage"])
        if state["usage"]
        else {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }


def collect_api_keys(values: list[str]) -> list[str]:
    keys: list[str] = []
    for raw in values:
        for part in str(raw or "").replace("\n", ",").split(","):
            key = part.strip()
            if key and key not in keys:
                keys.append(key)
    return keys


def collect_egress(values: list[str]) -> list[str]:
    entries: list[str] = []
    for raw in values:
        for part in str(raw or "").replace("\n", ",").split(","):
            entry = part.strip()
            if entry and entry not in entries:
                entries.append(entry)
    return entries


def extract_tokens(request: web.Request) -> list[str]:
    tokens: list[str] = []
    for name in ("Authorization", "X-Api-Key", "Api-Key"):
        raw = request.headers.get(name)
        if not raw:
            continue
        value = raw.strip()
        if name.lower() == "authorization":
            parts = value.split(None, 1)
            if len(parts) == 2 and parts[0].lower() in ("bearer", "token"):
                value = parts[1].strip()
            elif len(parts) == 1:
                value = parts[0].strip()
            else:
                value = ""
        if value and value.lower() not in ("bearer", "basic", "token"):
            tokens.append(value)
    return tokens


def request_session_headers(request: web.Request) -> tuple[str, str, str, str]:
    session = ""
    value = request.headers.get("x-opencode-session-id", "").strip()
    if official_session_id(value):
        session = value
    if not session:
        for name in ("x-opencode-session", "x-session-affinity", "x-session-id"):
            value = request.headers.get(name, "").strip()
            if official_session_id(value):
                session = value
                break
    fork = ""
    if session:
        for name in ("x-opencode-session", "x-session-affinity", "x-session-id"):
            value = request.headers.get(name, "").strip()
            if official_session_id(value) and value != session:
                fork = value
                break
    parent = ""
    for name in ("x-opencode-parent-session-id", "x-parent-session-id"):
        value = request.headers.get(name, "").strip()
        if official_session_id(value):
            parent = value
            break
    if parent and parent == session:
        parent = ""
    project = request.headers.get("x-opencode-project", "").strip()
    if not PROJECT_ID_RE.fullmatch(project):
        project = ""
    return session, parent, project, fork


async def _close_session(session: Any) -> None:
    try:
        await session.close()
    except (OSError, RuntimeError):
        pass


class BridgeState:
    def __init__(self, args: argparse.Namespace, api_keys: list[str], default_api_key: bool = False) -> None:
        self.args = args
        self.port = args.port
        self.api_keys = api_keys
        self.default_api_key = bool(default_api_key)
        self.cors = bool(args.cors)
        self.request_id_header = bool(getattr(args, "request_id_header", c.DEFAULT_REQUEST_ID_HEADER))
        self.latest_cli_version = bool(getattr(args, "latest_cli_version", c.DEFAULT_LATEST_CLI_VERSION))
        self.all_models = bool(args.all_models)
        self.http_client_mode = args.http_client
        self.upstream_key = str(args.upstream_key or "public")
        self.custom_upstream_key = self.upstream_key != "public"
        self.timeout = float(args.timeout)
        self.connect_timeout = float(args.connect_timeout)
        self.read_timeout = float(args.read_timeout)
        self.metadata_timeout = float(args.metadata_timeout)
        self.heartbeat_interval = max(
            0.0, float(getattr(args, "heartbeat_interval", c.DEFAULT_HEARTBEAT_INTERVAL_SECONDS))
        )
        self.first_event_timeout = max(
            0.0, float(getattr(args, "first_event_timeout", c.DEFAULT_FIRST_EVENT_TIMEOUT_SECONDS))
        )
        self.body_idle_timeout = max(
            0.0, float(getattr(args, "body_idle_timeout", c.DEFAULT_BODY_IDLE_TIMEOUT_SECONDS))
        )
        self.max_request_bytes = max(
            1, int(float(getattr(args, "max_request_mb", c.DEFAULT_MAX_REQUEST_MB)) * 1024 * 1024)
        )
        self.max_tool_output_chars = max(
            0, int(getattr(args, "max_tool_output_chars", c.DEFAULT_MAX_TOOL_OUTPUT_CHARS))
        )
        self.clean_tool_html = bool(getattr(args, "clean_tool_html", True))
        self.retry_attempts = max(1, int(getattr(args, "retry_attempts", c.DEFAULT_RETRY_ATTEMPTS)))
        self.min_output_tokens = max(1, int(getattr(args, "min_output_tokens", c.DEFAULT_MIN_OUTPUT_TOKENS)))
        self.trim_reasoning = bool(getattr(args, "trim_reasoning", c.DEFAULT_TRIM_REASONING))
        self.compact_tools_mode = (
            str(getattr(args, "compact_tools", c.DEFAULT_COMPACT_TOOLS) or c.DEFAULT_COMPACT_TOOLS).strip().lower()
        )
        self.tool_repair_attempts = max(0, int(getattr(args, "tool_repair_attempts", c.DEFAULT_TOOL_REPAIR_ATTEMPTS)))
        self.compact_logged = False
        self.egress_pool = EgressPool(
            list(getattr(args, "egress", None) or []),
            float(getattr(args, "egress_cooldown", c.DEFAULT_EGRESS_COOLDOWN_SECONDS)),
        )
        self.started_at = time.monotonic()
        self.session_id = mint_session_id()
        self.session_ids: OrderedDict[str, str] = OrderedDict()
        self.session_env: OrderedDict[str, str] = OrderedDict()
        self.workdir = c.DEFAULT_WORKDIR
        self.project_id = project_id(self.workdir)
        self.env_instructions = environment_instructions(self.workdir, english_date(datetime.date.today()))
        self.version = ""
        self.models_cache: list[str] = []
        self.model_efforts: dict[str, list[str]] = {}
        self.model_contexts: dict[str, str] = {}
        self.model_inputs: dict[str, int] = {}
        self.model_outputs: dict[str, int] = {}
        self.model_apis: dict[str, str] = {}
        self.model_reasoning: dict[str, str] = {}
        self.known_models: set[str] = set()
        self.available_models: set[str] = set()
        self.rejected_models: set[str] = set()
        self.model_retry_at: dict[str, float] = {}
        self.go_models: set[str] = set()
        self.extra_models: list[str] = []
        self.extra_efforts: dict[str, list[str]] = {}
        self.extra_contexts: dict[str, str] = {}
        self.extra_inputs: dict[str, int] = {}
        self.extra_outputs: dict[str, int] = {}
        self.extra_apis: dict[str, str] = {}
        self.extra_reasoning: dict[str, str] = {}
        self.models_verified = False
        self.pending_verify_models: list[str] = []
        self.models_live = False
        self.models_refresh_failed = False
        self.models_fetched_at = 0.0
        self.models_ttl = max(0.0, float(getattr(args, "models_ttl", c.OPENCODE_BRIDGE_MODELS_TTL)))
        self.verify_models_enabled = bool(getattr(args, "verify_models", c.DEFAULT_VERIFY_MODELS))
        self.verify_concurrency = max(1, int(getattr(args, "verify_concurrency", c.OPENCODE_BRIDGE_VERIFY_CONCURRENCY)))
        self.verify_timeout = max(1.0, float(getattr(args, "verify_timeout", c.OPENCODE_BRIDGE_VERIFY_TIMEOUT)))
        self.default_reasoning_effort = (
            str(
                getattr(args, "reasoning_effort", c.OPENCODE_BRIDGE_REASONING_EFFORT)
                or c.OPENCODE_BRIDGE_REASONING_EFFORT
            )
            .strip()
            .lower()
        )
        self.wreq_client: Any | None = None
        self.accept_encoding = c.OFFICIAL_ACCEPT_ENCODING
        self.http_session: aiohttp.ClientSession | None = None
        self.http_socks_sessions: dict[str, aiohttp.ClientSession] = {}
        self.wreq_proxies: dict[str, Any] = {}
        self.wreq_supports_orig = False
        self.catalog_etag = ""
        self.catalog_retry_at = 0.0
        self.catalog_server_retry_at = 0.0
        self.transport = "none"
        self.models_lock = asyncio.Lock()
        self.socks_lock = asyncio.Lock()
        self.startup_models_done = asyncio.Event()
        for raw, reason in self.egress_pool.rejected:
            _safe_log_warning(c.MSG_EGRESS_REJECTED.format(redact_url(raw), reason))
        if any(slot.entry.id != DIRECT_ID for slot in self.egress_pool.slots):
            _safe_log_info(
                c.MSG_EGRESS_CONFIGURED.format(
                    len(self.egress_pool),
                    ", ".join(self.egress_pool.display(index) for index in range(len(self.egress_pool))),
                )
            )

    def user_agent(self) -> str:
        version = self.version or c.FALLBACK_CLI_VERSION
        return f"opencode/latest/{version}/cli"

    def session_id_for(self, messages: Any) -> str:
        key = conversation_key(messages)
        if not key:
            return self.session_id
        cached = self.session_ids.get(key)
        if cached:
            self.session_ids.move_to_end(key)
            return cached
        minted = mint_session_id()
        self.session_ids[key] = minted
        if len(self.session_ids) > 64:
            self.session_ids.popitem(last=False)
        return minted

    def environment_for(self, session_id: str) -> str:
        if not session_id:
            return self.env_instructions
        cached = self.session_env.get(session_id)
        if cached:
            self.session_env.move_to_end(session_id)
            return cached
        value = environment_instructions(self.workdir, english_date(datetime.date.today()))
        self.session_env[session_id] = value
        if len(self.session_env) > 64:
            self.session_env.popitem(last=False)
        return value

    def system_update_for(self, session_id: str) -> str:
        if not session_id:
            return ""
        baseline = self.session_env.get(session_id)
        if baseline is None:
            return ""
        current = environment_instructions(self.workdir, english_date(datetime.date.today()))
        if baseline == current:
            return ""
        self.session_env[session_id] = current
        self.session_env.move_to_end(session_id)
        escaped = current.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return f"<system-update>\n{escaped}\n</system-update>"

    def request_headers(
        self,
        session_id: str = "",
        parent_id: str = "",
        project_id: str = "",
        fork_id: str = "",
        request_id: str = "",
    ) -> dict[str, str]:
        session = session_id if official_session_id(session_id) else self.session_id
        parent = parent_id if official_session_id(parent_id) else ""
        if parent == session:
            parent = ""
        fork = fork_id if official_session_id(fork_id) else ""
        if fork == session:
            fork = ""
        project = project_id if PROJECT_ID_RE.fullmatch(project_id) else self.project_id
        affinity = parent or fork or session
        headers = {
            "Authorization": f"Bearer {self.upstream_key}",
            "Content-Type": "application/json",
            "User-Agent": self.user_agent(),
            "x-opencode-client": "cli",
            **({"x-opencode-parent-session-id": parent} if parent else {}),
            "x-opencode-project": project,
            "x-opencode-session": affinity,
            "x-opencode-session-id": session,
            **({"x-parent-session-id": parent} if parent else {}),
            "x-session-affinity": affinity,
            "x-session-id": affinity,
            "Connection": "keep-alive",
            "Accept": "*/*",
            "Accept-Encoding": self.accept_encoding,
        }
        if self.request_id_header and REQUEST_ID_RE.fullmatch(request_id):
            headers["x-opencode-request"] = request_id
        return headers

    def chat_url(self, model: str) -> str:
        base = self.model_apis.get(self.resolve_model(model), "")
        if base:
            return f"{base.rstrip('/')}/chat/completions"
        return c.UPSTREAM_CHAT_URL

    def metadata_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.upstream_key}",
            "User-Agent": self.user_agent(),
            "Accept": "application/json",
        }

    async def fetch_account_email(self, payload: dict[str, Any]) -> str:
        user_id = str(payload.get("userId") or "").strip()
        if not user_id:
            return ""
        url = c.UPSTREAM_MEMBER_URL.format(urllib.parse.quote(user_id, safe=""))
        try:
            status, text, _ = await self.get_text(
                url, self.metadata_headers(), self.metadata_timeout, affects_pool=False
            )
        except Exception:
            return ""
        if status != 200:
            return ""
        try:
            member = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return ""
        if not isinstance(member, dict):
            return ""
        return str(member.get("email") or "").strip()

    async def fetch_account_payload(self) -> dict[str, Any] | None:
        try:
            status, text, _ = await self.get_text(
                c.UPSTREAM_ACCOUNT_URL,
                self.metadata_headers(),
                self.metadata_timeout,
                affects_pool=False,
            )
        except Exception:
            return None
        if status != 200:
            return None
        try:
            payload = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    async def check_account(
        self,
        models_status: int | None = None,
        models_text: str = "",
    ) -> None:
        if not self.custom_upstream_key:
            _safe_log_info(c.MSG_ACCOUNT_PUBLIC)
            return
        if models_status is None:
            try:
                models_status, models_text, _ = await self.get_text(
                    c.UPSTREAM_MODELS_URL,
                    self.metadata_headers(),
                    self.metadata_timeout,
                    affects_pool=False,
                )
            except Exception as error:
                _safe_log_warning(c.MSG_ACCOUNT_UNVERIFIED.format(error))
                return
        if models_status == 401:
            raise InvalidUpstreamKey(c.MSG_ACCOUNT_INVALID.format(upstream_reason_code(models_status, models_text)))
        if models_status != 200:
            _safe_log_warning(c.MSG_ACCOUNT_UNVERIFIED.format(upstream_reason_code(models_status, models_text)))
            return
        payload = await self.fetch_account_payload()
        if payload is None:
            _safe_log_info(c.MSG_ACCOUNT.format(c.MSG_ACCOUNT_PERSONAL))
            return
        email = await self.fetch_account_email(payload)
        identity = email or str(payload.get("userId") or "").strip() or c.MSG_ACCOUNT_PERSONAL
        _safe_log_info(c.MSG_ACCOUNT.format(identity))

    def accept_model(self, item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        if item.get("type") and item.get("type") != "chat":
            return False
        if item.get("status") == "deprecated" and not self.all_models:
            return False
        name = str(item.get("id") or "").strip()
        if not name:
            return False
        api = item.get("api")
        if (
            isinstance(api, dict)
            and not isinstance(api.get("chat-completions"), dict)
            and not isinstance(api.get("responses"), dict)
        ):
            return False
        modalities = item.get("modalities")
        if isinstance(modalities, dict):
            raw_inputs = modalities.get("input")
            if isinstance(raw_inputs, list):
                kinds = {str(value).split("/")[0] for value in raw_inputs if isinstance(value, str)}
                if "text" not in kinds:
                    return False
        if self.all_models:
            return True
        return is_free_model(item)

    def set_go_models(self, names: set[str]) -> None:
        self.go_models = set(names)
        if not self.go_models:
            return
        self.known_models -= self.go_models
        self.available_models -= self.go_models
        self.rejected_models -= self.go_models
        for name in self.go_models:
            self.model_retry_at.pop(name, None)
        if self.extra_models:
            self.extra_models = [name for name in self.extra_models if name not in self.go_models]

    def resolve_model(self, name: str) -> str:
        name = str(name or "").strip()
        if not name or not self.models_cache:
            return name
        known = set(self.models_cache)
        if name in known:
            return name
        prefix = "opencode/"
        if name.startswith(prefix) and name[len(prefix) :] in known:
            return name[len(prefix) :]
        if "/" in name:
            tail = name.rsplit("/", 1)[1].strip()
            if tail in known:
                return tail
        return name

    def normalize_body(self, body: dict[str, Any], session_id: str = "") -> tuple[dict[str, Any], ToolNameMap]:
        names = ToolNameMap()
        model = self.resolve_model(str(body.get("model") or ""))
        tools = body.get("tools")
        sanitized = sanitize_tools(tools, names) if isinstance(tools, list) and tools else []
        compact = bool(sanitized and names.needs_compaction(sanitized, self.compact_tools_mode))
        names.compact = compact
        if names.original_to_safe:
            names.direct_names = {
                names.original_to_safe[name] for name in c.DIRECT_TOOL_NAMES if name in names.original_to_safe
            }
        catalog_text = compact_tool_catalog(sanitized, names.direct_names) if compact else ""
        if compact:
            names.anchor_names = set(ANCHOR_TOOL_NAMES)
            declared_tools: list[Any] = [*COMPACT_ANCHOR_TOOLS, EXECUTE_TOOL]
            for tool in sanitized:
                if not isinstance(tool, dict):
                    continue
                function = tool.get("function")
                wire_name = function.get("name") if isinstance(function, dict) else tool.get("name")
                if isinstance(wire_name, str) and wire_name in names.direct_names:
                    declared_tools.append(tool)
        elif not sanitized:
            names.anchor_names = {ANCHOR_TOOL_NAME}
            declared_tools = [READ_TOOL]
        else:
            declared = set()
            for tool in sanitized:
                if not isinstance(tool, dict):
                    continue
                function = tool.get("function")
                if not isinstance(function, dict):
                    function = {}
                name = function.get("name") or tool.get("name")
                if name:
                    declared.add(str(name))
            if declared & c.RECOGNIZED_TOOL_NAMES:
                declared_tools = sanitized
            else:
                names.anchor_names = {ANCHOR_TOOL_NAME}
                declared_tools = [*sanitized, READ_TOOL]
        messages = remap_messages(with_system(body.get("messages"), self.environment_for(session_id)), names)
        if catalog_text and messages:
            messages[0]["content"] = f"{messages[0]['content']}\n\n{catalog_text}"
        if compact and not self.compact_logged:
            self.compact_logged = True
            _safe_log_info(c.MSG_COMPACT_TOOLS.format(len(sanitized)))
        flushed = sanitize_tool_messages(messages, self.max_tool_output_chars, self.clean_tool_html)
        if flushed:
            _safe_log_info(c.MSG_TOOL_OUTPUTS_SANITIZED.format(flushed))
        field = self.model_reasoning.get(model, "")
        if not field and ("deepseek" in model.lower() or "deepseek" in self.model_apis.get(model, "").lower()):
            field = "reasoning_content"
        required = bool(field and REASONING_FIELD_RE.fullmatch(field))
        aliases = ("reasoning_content", "reasoning", "thinking")
        if not field:
            for message in messages:
                if message.get("role") != "assistant":
                    continue
                if any(isinstance(message.get(name), str) and message.get(name) for name in aliases):
                    field = "reasoning_content"
                    break
        if field and REASONING_FIELD_RE.fullmatch(field):
            for message in messages:
                if message.get("role") != "assistant":
                    continue
                value = ""
                for name in (field, *aliases):
                    candidate = message.get(name)
                    if isinstance(candidate, str) and candidate:
                        value = candidate
                        break
                if value or required:
                    message[field] = value
                else:
                    message.pop(field, None)
                for name in aliases:
                    if name != field:
                        message.pop(name, None)
        if self.trim_reasoning:
            trim_reasoning_history(messages, field if field and REASONING_FIELD_RE.fullmatch(field) else "", required)
        update = self.system_update_for(session_id)
        if update:
            messages.append({"role": "user", "content": update})
        requested = body.get("max_completion_tokens", body.get("max_tokens"))
        try:
            limit = int(requested) if requested is not None else 0
        except (TypeError, ValueError):
            limit = 0
        limit = max(limit, self.min_output_tokens) if limit > 0 else self.min_output_tokens
        result: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "tools": declared_tools,
            "stream": True,
            "stream_options": {"include_usage": True},
            "max_completion_tokens": max(1, limit),
        }
        if body.get("temperature") is not None:
            result["temperature"] = body["temperature"]
        if body.get("stop"):
            result["stop"] = body["stop"]
        efforts = self.model_efforts.get(model)
        if efforts:
            requested_effort = body.get("reasoning_effort")
            requested_effort = requested_effort.strip().lower() if isinstance(requested_effort, str) else ""
            if requested_effort in ("off", "disabled") and "none" in efforts:
                requested_effort = "none"
            default = self.default_reasoning_effort
            if default in ("", "auto", "client"):
                chosen = requested_effort if requested_effort in efforts else ""
            else:
                chosen = default if default in efforts else ""
            if chosen in ("off", "disabled") and "none" in efforts:
                chosen = "none"
            if chosen:
                result["reasoning_effort"] = chosen
        return result, names

    def retry_delay(self, attempt: int) -> float:
        delay = c.DEFAULT_RETRY_BASE_DELAY_SECONDS * (2 ** max(0, attempt - 1))
        return min(c.DEFAULT_RETRY_MAX_DELAY_SECONDS, delay * random.uniform(0.85, 1.15))

    async def start_transport(self) -> None:
        mode = self.http_client_mode
        if mode in ("auto", "wreq"):
            if wreq is None:
                if mode == "wreq":
                    raise RuntimeError(c.MSG_WREQ_REQUIRED)
                _safe_log_warning(c.MSG_WREQ_MISSING)
            else:
                try:
                    kwargs: dict[str, Any] = {
                        "pool_idle_timeout": datetime.timedelta(seconds=c.DEFAULT_POOL_IDLE_TIMEOUT_SECONDS),
                        "pool_max_idle_per_host": 32,
                        "pool_max_size": 64,
                        "tcp_keepalive": datetime.timedelta(seconds=30),
                        "tcp_keepalive_interval": datetime.timedelta(seconds=15),
                    }
                    options = tls_options()
                    if options is not None:
                        kwargs["tls_options"] = options
                    if self.connect_timeout > 0:
                        kwargs["connect_timeout"] = datetime.timedelta(seconds=self.connect_timeout)
                    if self.read_timeout > 0:
                        kwargs["read_timeout"] = datetime.timedelta(seconds=self.read_timeout)
                    if self.timeout > 0:
                        kwargs["timeout"] = datetime.timedelta(seconds=self.timeout)
                    self.wreq_client = wreq.Client(**kwargs)
                    self.wreq_supports_orig = hasattr(wreq, "OrigHeaderMap")
                    self.transport = "wreq"
                    return
                except Exception as error:
                    if mode == "wreq":
                        raise RuntimeError(c.MSG_WREQ_REQUIRED) from error
                    _safe_log_warning(c.MSG_WREQ_FAILED.format(error))
        connector = aiohttp.TCPConnector(
            limit=64,
            limit_per_host=32,
            ttl_dns_cache=60,
            keepalive_timeout=int(c.DEFAULT_POOL_IDLE_TIMEOUT_SECONDS),
            happy_eyeballs_delay=0.25,
        )
        timeout = aiohttp.ClientTimeout(
            total=self.timeout or None,
            connect=self.connect_timeout or None,
            sock_connect=self.connect_timeout or None,
            sock_read=self.read_timeout or None,
        )
        self.http_session = aiohttp.ClientSession(connector=connector, timeout=timeout)
        self.accept_encoding = fallback_accept_encoding()
        self.transport = "aiohttp"

    async def close_transport(self) -> None:
        if self.wreq_client is not None:
            try:
                result = self.wreq_client.close()
                if inspect.isawaitable(result):
                    await result
            except Exception:
                pass
            self.wreq_client = None
        for session in list(self.http_socks_sessions.values()):
            await _close_session(session)
        self.http_socks_sessions.clear()
        self.wreq_proxies.clear()
        if self.http_session is not None:
            try:
                await self.http_session.close()
            except Exception:
                pass
            self.http_session = None
        self.transport = "none"

    def wreq_egress(self, entry: EgressEntry) -> Any:
        if not entry.url or wreq is None:
            return None
        egress_proxy = self.wreq_proxies.get(entry.url)
        if egress_proxy is None:
            egress_proxy = wreq.Proxy.all(entry.url)
            self.wreq_proxies[entry.url] = egress_proxy
        return egress_proxy

    async def http_socks_session(self, url: str) -> aiohttp.ClientSession:
        session = self.http_socks_sessions.get(url)
        if session is not None and not session.closed:
            return session
        async with self.socks_lock:
            session = self.http_socks_sessions.get(url)
            if session is not None and not session.closed:
                return session
            try:
                module = importlib.import_module("aiohttp_socks")
            except ImportError as error:
                raise RuntimeError(c.MSG_SOCKS_MISSING) from error
            connector = module.ProxyConnector.from_url(url)
            timeout = aiohttp.ClientTimeout(
                total=self.timeout or None,
                connect=self.connect_timeout or None,
                sock_connect=self.connect_timeout or None,
                sock_read=self.read_timeout or None,
            )
            session = aiohttp.ClientSession(connector=connector, timeout=timeout)
            self.http_socks_sessions[url] = session
            return session

    def mark_egress_failed(self, index: int, error: BaseException) -> None:
        delay = self.egress_pool.failed(index, type(error).__name__)
        _safe_log_warning(c.MSG_EGRESS_FAILED.format(self.egress_pool.display(index), type(error).__name__, delay))

    async def request_text_one(
        self,
        entry: EgressEntry,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout_seconds: float | None,
        first_token_only: bool,
        etag_sink: list[str] | None = None,
    ) -> tuple[int, str, str]:
        if self.wreq_client is not None:
            wire_headers = official_wire_headers(url, headers, body)
            kwargs: dict[str, Any] = {"headers": wire_headers, "default_headers": False}
            if self.wreq_supports_orig:
                kwargs["orig_headers"] = list(wire_headers.keys())
            if body is not None:
                kwargs["body"] = body
            if timeout_seconds and timeout_seconds > 0:
                kwargs["timeout"] = datetime.timedelta(seconds=timeout_seconds)
            egress_proxy = self.wreq_egress(entry)
            if egress_proxy is not None:
                kwargs["proxy"] = egress_proxy
            request = self.wreq_client.get if method == "GET" else self.wreq_client.post
            async with request(url, **kwargs) as response:
                status = response.status.as_int()
                retry_after = effective_retry_after(
                    header_text(response.headers.get("retry-after-ms")),
                    header_text(response.headers.get("retry-after")),
                    header_text(response.headers.get("date")),
                )
                if etag_sink is not None:
                    etag = header_text(response.headers.get("etag"))
                    if etag:
                        etag_sink[:] = [etag]
                    else:
                        etag_sink.clear()
                if status != 200:
                    return status, await read_response_text_limited(response), retry_after
                if not first_token_only:
                    return status, await response.text(), retry_after
                text = ""
                async with response.stream() as streamer:
                    async for chunk in streamer:
                        if not isinstance(chunk, (memoryview, bytes, bytearray)):
                            continue
                        text += bytes(chunk).decode("utf-8", errors="replace")
                        if first_token_received(text):
                            break
                return status, text, retry_after
        if self.http_session is not None:
            session = self.http_session
            kwargs = {"headers": headers}
            if entry.url:
                if entry.url.startswith(("socks4", "socks5")):
                    session = await self.http_socks_session(entry.url)
                else:
                    kwargs["proxy"] = entry.url
            if body is not None:
                kwargs["data"] = body
            if timeout_seconds and timeout_seconds > 0:
                kwargs["timeout"] = aiohttp.ClientTimeout(total=timeout_seconds)
            request = session.get if method == "GET" else session.post
            async with request(url, **kwargs) as response:
                retry_after = effective_retry_after(
                    response.headers.get("retry-after-ms", ""),
                    response.headers.get("retry-after", ""),
                    response.headers.get("Date", ""),
                )
                if etag_sink is not None:
                    etag = response.headers.get("ETag", "")
                    if etag:
                        etag_sink[:] = [etag]
                    else:
                        etag_sink.clear()
                if response.status != 200:
                    raw = await response.content.read(c.MAX_ERROR_BODY_BYTES)
                    return response.status, raw.decode("utf-8", errors="replace"), retry_after
                if not first_token_only:
                    raw = await response.read()
                    return response.status, raw.decode("utf-8", errors="replace"), retry_after
                text = ""
                async for chunk in response.content.iter_any():
                    text += chunk.decode("utf-8", errors="replace")
                    if first_token_received(text):
                        break
                return response.status, text, retry_after
        raise RuntimeError(c.ERR_TRANSPORT)

    async def request_text_pool(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None = None,
        timeout_seconds: float | None = None,
        first_token_only: bool = False,
        etag_sink: list[str] | None = None,
        rotate_on_429: bool = True,
        affects_pool: bool = True,
    ) -> tuple[int, str, str]:
        candidates = self.egress_pool.ready()
        if not candidates:
            raise EgressCoolingError(self.egress_pool.wait_seconds())
        last_error: BaseException | None = None
        for position, (index, entry) in enumerate(candidates):
            try:
                result = await self.request_text_one(
                    entry, method, url, headers, body, timeout_seconds, first_token_only, etag_sink
                )
            except asyncio.CancelledError:
                raise
            except Exception as error:
                last_error = error
                if affects_pool:
                    self.mark_egress_failed(index, error)
                continue
            status, text, retry_after = result
            if status == 429 and not free_usage_refusal(status, text):
                hint = retry_after_seconds(retry_after)
                if affects_pool:
                    self.egress_pool.rate_limited(index, hint)
                    if rotate_on_429 and position + 1 < len(candidates):
                        continue
                return result
            if status == 429:
                return result
            if status in c.RETRYABLE_STATUSES or (
                status == 403 and reason_code("", text, status) == c.REASON_REGION_BLOCKED
            ):
                if affects_pool:
                    self.egress_pool.avoid(index)
                if position + 1 < len(candidates):
                    continue
                return result
            if status in (200, 304) and affects_pool:
                self.egress_pool.succeeded(index)
            return result
        if last_error is not None:
            raise last_error
        raise RuntimeError(c.ERR_TRANSPORT)

    async def get_text(
        self,
        url: str,
        headers: dict[str, str],
        timeout_seconds: float | None = None,
        etag_sink: list[str] | None = None,
        affects_pool: bool = True,
    ) -> tuple[int, str, str]:
        return await self.request_text_pool(
            "GET",
            url,
            headers,
            timeout_seconds=timeout_seconds,
            etag_sink=etag_sink,
            affects_pool=affects_pool,
        )

    async def post_text(
        self,
        url: str,
        headers: dict[str, str],
        body: bytes,
        timeout_seconds: float | None = None,
        rotate_on_429: bool = True,
        affects_pool: bool = True,
    ) -> tuple[int, str, str]:
        return await self.request_text_pool(
            "POST",
            url,
            headers,
            body,
            timeout_seconds=timeout_seconds,
            rotate_on_429=rotate_on_429,
            affects_pool=affects_pool,
        )

    async def post_text_until_first_token(
        self,
        url: str,
        headers: dict[str, str],
        body: bytes,
        timeout_seconds: float | None = None,
    ) -> tuple[int, str, str]:
        return await self.request_text_pool(
            "POST",
            url,
            headers,
            body,
            timeout_seconds=timeout_seconds,
            first_token_only=True,
            affects_pool=False,
        )

    async def load_version(self, silent: bool = False) -> bool:
        try:
            status, text, _ = await self.get_text(
                c.CLI_VERSION_URL,
                {"Accept": "application/json"},
                self.metadata_timeout,
                affects_pool=False,
            )
            if status != 200:
                raise ValueError(f"version status {status}")
            payload = json.loads(text)
        except Exception as error:
            if silent:
                return False
            self.version = c.FALLBACK_CLI_VERSION
            _safe_log_warning(c.MSG_VERSION_FALLBACK.format(f"{self.version}: {error}"))
            return False
        version = payload.get("version") if isinstance(payload, dict) else None
        parts = str(version or "").strip().split(".")
        major = parts[0] if parts else ""
        minor = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else -1
        if not valid_version(version) or version_below(version, c.MIN_CLI_VERSION):
            if silent:
                return False
            self.version = c.FALLBACK_CLI_VERSION
            _safe_log_warning(c.MSG_VERSION_FALLBACK.format(self.version))
            return False
        if not self.latest_cli_version and (major != "2" or minor < 0 or minor > c.MAX_CLI_MINOR):
            if silent:
                return False
            self.version = c.FALLBACK_CLI_VERSION
            _safe_log_info(c.MSG_CLI_VERSION.format(self.version))
            return False
        previous = self.version
        self.version = str(version).strip()
        if silent:
            if previous != self.version:
                _safe_log_info(c.MSG_CLI_VERSION.format(self.version))
        else:
            _safe_log_info(c.MSG_CLI_VERSION.format(self.version))
        return True

    async def version_refresh_loop(self) -> None:
        while True:
            delay = random.uniform(c.REFRESH_MIN_SECONDS, c.REFRESH_MAX_SECONDS)
            await asyncio.sleep(delay)
            await self.load_version(silent=True)

    async def fetch_models(self) -> ModelCatalog:
        status, text, retry_after = await self.get_text(
            c.UPSTREAM_MODELS_URL,
            self.metadata_headers(),
            self.metadata_timeout,
            affects_pool=False,
        )
        if status == 401:
            raise InvalidUpstreamKey(c.MSG_ACCOUNT_INVALID.format(upstream_reason_code(status, text)))
        if status != 200:
            self.note_catalog_retry(retry_after)
            raise ValueError(f"models status {status}")
        return self.parse_models_text(text)

    def collect_models(self, items: list[Any]) -> ModelCatalog:
        catalog = ModelCatalog()
        seen: set[str] = set()
        for item in items:
            if not self.accept_model(item):
                continue
            name = str(item.get("id") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            catalog.names.append(name)
            values = model_effort_values(item)
            if values:
                catalog.efforts[name] = values
            context = model_context_value(item)
            if context:
                catalog.contexts[name] = context
            limit = item.get("limit")
            if isinstance(limit, dict):
                context_limit = limit.get("context")
                if (
                    isinstance(context_limit, (int, float))
                    and not isinstance(context_limit, bool)
                    and (not isinstance(context_limit, float) or math.isfinite(context_limit))
                    and context_limit > 0
                ):
                    catalog.inputs[name] = int(context_limit)
                output = limit.get("output")
                if (
                    isinstance(output, (int, float))
                    and not isinstance(output, bool)
                    and (not isinstance(output, float) or math.isfinite(output))
                    and output > 0
                ):
                    catalog.outputs[name] = int(output)
            api = item.get("api")
            chat = api.get("chat-completions") if isinstance(api, dict) else None
            if isinstance(chat, dict):
                base = valid_chat_base(chat.get("base_url"))
                if base:
                    catalog.apis[name] = base
                compatibility = chat.get("compatibility")
                if isinstance(compatibility, dict):
                    reasoning = compatibility.get("reasoning_field")
                    if isinstance(reasoning, str) and REASONING_FIELD_RE.fullmatch(reasoning):
                        catalog.reasoning[name] = reasoning
        return catalog

    def parse_models_text(self, text: str) -> ModelCatalog:
        payload = json.loads(text)
        raw = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(payload, dict) and not isinstance(raw, list):
            raw = payload.get("models")
        if not isinstance(raw, list):
            raw = []
        return self.collect_models(raw)

    def parse_catalog_text(self, text: str) -> ModelCatalog:
        payload = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError(c.MSG_CATALOG_INVALID)
        provider = payload.get("opencode")
        providers = payload.get("providers")
        if not isinstance(provider, dict) and isinstance(providers, dict):
            provider = providers.get("opencode")
        raw = provider.get("models") if isinstance(provider, dict) else None
        items: list[Any] = []
        if isinstance(raw, dict):
            for name, item in raw.items():
                if not isinstance(item, dict):
                    continue
                entry = dict(item)
                entry.setdefault("id", name)
                items.append(entry)
        elif isinstance(raw, list):
            items = raw
        if not items:
            raise ValueError(c.MSG_CATALOG_INVALID)
        catalog = self.collect_models(items)
        if not catalog.names:
            raise ValueError(c.MSG_CATALOG_INVALID)
        catalog.names.sort()
        go_provider = payload.get("opencode-go")
        if not isinstance(go_provider, dict) and isinstance(providers, dict):
            go_provider = providers.get("opencode-go")
        go_raw = go_provider.get("models") if isinstance(go_provider, dict) else None
        if isinstance(go_raw, dict):
            catalog.go_names = {str(name) for name in go_raw}
        elif isinstance(go_raw, list):
            catalog.go_names = {str(item.get("id")) for item in go_raw if isinstance(item, dict) and item.get("id")}
        return catalog

    def note_catalog_retry(self, retry_after: str) -> None:
        hint = retry_after_seconds(retry_after)
        now = time.monotonic()
        if hint is not None and hint > 0:
            until = now + min(hint, c.SERVER_RETRY_AFTER_CAP_SECONDS)
            self.catalog_server_retry_at = max(self.catalog_server_retry_at, until)
        else:
            self.catalog_retry_at = max(self.catalog_retry_at, now + c.CATALOG_RETRY_SECONDS)

    async def fetch_catalog_models(self) -> ModelCatalog | None:
        urls = [c.MODELS_CATALOG_URL_V2, c.MODELS_CATALOG_URL]
        last_error: Exception | None = None
        for url in urls:
            headers = {"User-Agent": self.user_agent(), "Accept": "application/json"}
            etag_sink: list[str] = []
            if url == c.MODELS_CATALOG_URL_V2 and self.catalog_etag:
                headers["If-None-Match"] = self.catalog_etag
            for attempt in range(3):
                try:
                    status, text, retry_after = await self.get_text(
                        url, headers, self.metadata_timeout, etag_sink, affects_pool=False
                    )
                except Exception as error:
                    last_error = error
                    if attempt < 2 and is_network_error(error):
                        await asyncio.sleep(0.2 * (2**attempt) * random.uniform(0.8, 1.2))
                        continue
                    break
                if status == 304 and url == c.MODELS_CATALOG_URL_V2:
                    return None
                if status != 200:
                    self.note_catalog_retry(retry_after)
                    last_error = ValueError(f"catalog status {status}")
                    if retry_after_seconds(retry_after) is None and (status == 408 or status >= 500) and attempt < 2:
                        await asyncio.sleep(0.2 * (2**attempt) * random.uniform(0.8, 1.2))
                        continue
                    break
                try:
                    catalog = self.parse_catalog_text(text)
                except Exception as error:
                    last_error = error
                    break
                if url == c.MODELS_CATALOG_URL_V2:
                    self.catalog_etag = etag_sink[0] if etag_sink else ""
                return catalog
        raise ValueError(str(last_error) if last_error is not None else c.MSG_CATALOG_INVALID)

    def apply_models(
        self,
        catalog: ModelCatalog,
        available: set[str],
    ) -> tuple[
        set[str],
        list[str],
        dict[str, list[str]],
        dict[str, str],
        dict[str, int],
        dict[str, int],
        dict[str, str],
        dict[str, str],
    ]:
        names = catalog.names
        current = set(names)
        extras = [name for name in self.extra_models if name not in current]
        merged = set(available) | set(extras)
        cache = [name for name in names if name in merged] + extras
        merged_efforts = {
            name: catalog.efforts.get(name, self.extra_efforts.get(name, self.model_efforts.get(name, [])))
            for name in cache
        }
        merged_contexts = {
            name: catalog.contexts.get(name) or self.extra_contexts.get(name) or self.model_contexts.get(name, "")
            for name in cache
        }
        merged_inputs = {
            name: catalog.inputs.get(name, self.extra_inputs.get(name, self.model_inputs.get(name, 0)))
            for name in cache
        }
        merged_outputs = {
            name: catalog.outputs.get(name, self.extra_outputs.get(name, self.model_outputs.get(name, 0)))
            for name in cache
        }
        merged_apis = {
            name: catalog.apis.get(name) or self.extra_apis.get(name) or self.model_apis.get(name, "") for name in cache
        }
        merged_reasoning = {
            name: catalog.reasoning.get(name) or self.extra_reasoning.get(name) or self.model_reasoning.get(name, "")
            for name in cache
        }
        return (
            merged,
            cache,
            merged_efforts,
            merged_contexts,
            merged_inputs,
            merged_outputs,
            merged_apis,
            merged_reasoning,
        )

    def catalog_cache_path(self) -> str:
        return os.path.join(BASE_DIR, c.CATALOG_CACHE_PATH)

    def save_catalog_cache(self) -> None:
        try:
            payload = {
                "saved_at": int(time.time()),
                "etag": self.catalog_etag,
                "names": list(self.models_cache),
                "known": sorted(self.known_models),
                "available": sorted(self.available_models),
                "go_models": sorted(self.go_models),
                "efforts": self.model_efforts,
                "contexts": self.model_contexts,
                "inputs": self.model_inputs,
                "outputs": self.model_outputs,
                "apis": self.model_apis,
                "reasoning": self.model_reasoning,
            }
            raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            if len(raw) > c.CATALOG_CACHE_MAX_BYTES:
                return
            path = self.catalog_cache_path()
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            temporary = f"{path}.{os.getpid()}.{random_hex(4)}.tmp"
            try:
                with open(temporary, "wb") as handle:
                    handle.write(raw)
                os.replace(temporary, path)
            except OSError:
                try:
                    os.remove(temporary)
                except OSError:
                    pass
                raise
        except (OSError, TypeError, ValueError):
            pass

    def load_catalog_cache(self) -> bool:
        if self.models_cache:
            return False
        try:
            path = self.catalog_cache_path()
            if os.path.getsize(path) > c.CATALOG_CACHE_MAX_BYTES:
                return False
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, TypeError, ValueError):
            return False
        if not isinstance(payload, dict):
            return False
        saved_at = payload.get("saved_at")
        if (
            isinstance(saved_at, bool)
            or not isinstance(saved_at, int)
            or saved_at < 0
            or saved_at > int(time.time()) + 60
        ):
            return False
        raw_names = payload.get("names")
        if not isinstance(raw_names, list) or not raw_names:
            return False
        names = [str(name) for name in raw_names if isinstance(name, str) and name]
        if not names:
            return False

        def str_list_map(key: str) -> dict[str, list[str]]:
            raw = payload.get(key)
            if not isinstance(raw, dict):
                return {}
            return {
                str(name): [str(value) for value in values if isinstance(value, str)]
                for name, values in raw.items()
                if isinstance(values, list)
            }

        def str_map(key: str) -> dict[str, str]:
            raw = payload.get(key)
            if not isinstance(raw, dict):
                return {}
            return {str(name): str(value) for name, value in raw.items() if isinstance(value, str)}

        def int_map(key: str) -> dict[str, int]:
            raw = payload.get(key)
            if not isinstance(raw, dict):
                return {}
            result: dict[str, int] = {}
            for name, value in raw.items():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                if isinstance(value, float) and not math.isfinite(value):
                    continue
                result[str(name)] = int(value)
            return result

        def str_set(key: str) -> set[str]:
            raw = payload.get(key)
            if not isinstance(raw, list):
                return set()
            return {str(value) for value in raw if isinstance(value, str)}

        cached_go = str_set("go_models")
        if cached_go:
            self.go_models |= cached_go
        names = [name for name in names if name not in self.go_models]
        if not names:
            return False
        self.models_cache = names
        self.known_models = (str_set("known") or set(names)) - self.go_models
        self.available_models = (str_set("available") or set(names)) - self.go_models
        self.rejected_models = self.known_models - self.available_models
        self.extra_models = []
        self.extra_efforts = {}
        self.extra_contexts = {}
        self.extra_inputs = {}
        self.extra_outputs = {}
        self.extra_apis = {}
        self.extra_reasoning = {}
        for name in self.go_models:
            self.model_retry_at.pop(name, None)
        self.model_efforts = str_list_map("efforts")
        self.model_contexts = str_map("contexts")
        self.model_inputs = int_map("inputs")
        self.model_outputs = int_map("outputs")
        self.model_apis = {name: base for name, value in str_map("apis").items() if (base := valid_chat_base(value))}
        self.model_reasoning = {
            name: value for name, value in str_map("reasoning").items() if REASONING_FIELD_RE.fullmatch(value)
        }
        etag = payload.get("etag")
        self.catalog_etag = (
            etag
            if isinstance(etag, str) and len(etag) <= 1024 and re.fullmatch(r'(?:W/)?"[^"\x00-\x20\x7f]*"', etag)
            else ""
        )
        self.models_verified = True
        self.models_live = False
        self.models_fetched_at = time.monotonic()
        _safe_log_info(c.MSG_CATALOG_CACHE_LOADED.format(len(names)))
        return True

    async def load_models(self, force: bool = False) -> list[str]:
        async with self.models_lock:
            now = time.monotonic()
            if not force and now < max(self.catalog_retry_at, self.catalog_server_retry_at):
                return list(self.models_cache)
            if (
                not force
                and self.models_cache
                and self.models_ttl > 0
                and now - self.models_fetched_at < self.models_ttl
            ):
                return list(self.models_cache)
            try:
                catalog = await self.fetch_models()
            except InvalidUpstreamKey:
                raise
            except Exception as error:
                if self.models_cache:
                    self.models_live = False
                    _safe_log_warning(c.MSG_MODELS_CACHE_STALE.format(error))
                    return list(self.models_cache)
                if self.load_catalog_cache():
                    return list(self.models_cache)
                self.models_cache = []
                self.model_efforts = {}
                self.model_contexts = {}
                self.model_inputs = {}
                self.model_outputs = {}
                self.model_apis = {}
                self.model_reasoning = {}
                self.models_live = False
                _safe_log_warning(c.MSG_MODELS_UNAVAILABLE.format(error))
                return []
            self.models_fetched_at = time.monotonic()
            self.catalog_retry_at = 0.0
            self.catalog_server_retry_at = 0.0
            self.models_refresh_failed = False
            if self.go_models:
                catalog.names = [name for name in catalog.names if name not in self.go_models]
            self.known_models = set(catalog.names)
            if self.models_verified:
                (
                    merged,
                    cache,
                    merged_efforts,
                    merged_contexts,
                    merged_inputs,
                    merged_outputs,
                    merged_apis,
                    merged_reasoning,
                ) = self.apply_models(catalog, self.available_models)
                self.available_models = merged
                self.models_cache = cache
                self.model_efforts = merged_efforts
                self.model_contexts = merged_contexts
                self.model_inputs = merged_inputs
                self.model_outputs = merged_outputs
                self.model_apis = merged_apis
                self.model_reasoning = merged_reasoning
                self.models_live = bool(self.models_cache)
            else:
                self.model_efforts = catalog.efforts
                self.model_contexts = catalog.contexts
                self.model_inputs = catalog.inputs
                self.model_outputs = catalog.outputs
                self.model_apis = catalog.apis
                self.model_reasoning = catalog.reasoning
                self.models_live = bool(catalog.names)
                self.models_cache = catalog.names
            return list(self.models_cache)

    async def ping_models(
        self,
        names: list[str],
        silent: bool = False,
    ) -> list[str]:
        attempt_timeout = max(1.0, self.verify_timeout / c.VERIFY_MODEL_ATTEMPTS)

        async def check_once(name: str) -> tuple[bool, str, int, bool, float]:
            body: dict[str, Any] = {
                "model": name,
                "messages": with_system([{"role": "user", "content": "1*0=0. Explain why."}], self.env_instructions),
                "tools": [READ_TOOL],
                "stream": True,
                "stream_options": {"include_usage": True},
                "max_completion_tokens": c.VERIFY_MODEL_MAX_TOKENS,
            }
            try:
                status, text, retry_after = await self.call_upstream(
                    body,
                    first_token_only=True,
                    timeout_seconds=attempt_timeout,
                    session_id=mint_session_id(),
                )
            except Exception as error:
                return False, str(error)[:200], 0, is_network_error(error), 0.0
            if status != 200:
                reason = upstream_reason_code(status, text)
                if status == 429 and retry_after:
                    reason = f"{reason}{c.MSG_RETRY_AFTER_SUFFIX.format(retry_after.strip())}"[:200]
                wait = retry_after_seconds(retry_after) or 0.0
                return False, reason, status, status >= 500, wait
            parsed = parse_response(text)
            if parsed["error"]:
                return False, upstream_reason_code(status, text), status, False, 0.0
            if (
                not parsed["content"]
                and not parsed["reasoning"]
                and not parsed["reasoning_details"]
                and not parsed["tool_calls"]
            ):
                return False, c.MSG_MODEL_REASON_EMPTY, status, False, 0.0
            return True, "", status, False, 0.0

        async def check(name: str) -> tuple[bool, str, int, float]:
            reason = c.MSG_MODEL_REASON_UNKNOWN
            status = 0
            wait = 0.0
            for attempt in range(c.VERIFY_MODEL_ATTEMPTS):
                ok, reason, status, retryable, wait = await check_once(name)
                if ok:
                    return True, "", status, 0.0
                if not retryable:
                    return False, reason, status, wait
                if attempt + 1 < c.VERIFY_MODEL_ATTEMPTS:
                    await asyncio.sleep(c.VERIFY_MODEL_RETRY_DELAY_SECONDS * (attempt + 1))
            return False, reason, status, wait

        semaphore = asyncio.Semaphore(self.verify_concurrency)
        last_finished_at: float | None = None

        async def check_limited(name: str) -> tuple[str, bool, str, int, float]:
            nonlocal last_finished_at
            async with semaphore:
                if last_finished_at is not None:
                    delay = c.VERIFY_MODEL_DELAY_SECONDS - (time.monotonic() - last_finished_at)
                    if delay > 0:
                        await asyncio.sleep(delay)
                result: tuple[str, bool, str, int, float]
                try:
                    ok, reason, status, wait = await asyncio.wait_for(check(name), timeout=self.verify_timeout)
                except asyncio.TimeoutError:
                    result = (name, False, c.MSG_MODEL_REASON_UNKNOWN, 0, 0.0)
                except Exception as error:
                    result = (name, False, str(error)[:200], 0, 0.0)
                else:
                    result = (name, ok, reason, status, wait)
                last_finished_at = time.monotonic()
                return result

        tasks = [asyncio.create_task(check_limited(name)) for name in names]
        available_names: set[str] = set()
        try:
            for future in asyncio.as_completed(tasks):
                name, ok, reason, status, wait = await future
                self.model_retry_at.pop(name, None)
                if ok:
                    available_names.add(name)
                    if silent:
                        continue
                    efforts = self.model_efforts.get(name) or []
                    effort_text = ", ".join(efforts) if efforts else c.MSG_MODEL_NO_EFFORT
                    context_text = self.model_contexts.get(name) or c.MSG_MODEL_NO_CONTEXT
                    _safe_log_info(c.MSG_MODEL_AVAILABLE.format(name, context_text, effort_text))
                    continue
                if reason == c.REASON_REGION_BLOCKED:
                    _safe_log_warning(c.MSG_MODEL_REGION_BLOCKED.format(name))
                    continue
                if status == 429 or reason in (
                    c.REASON_FREE_USAGE_LIMIT,
                    c.REASON_QUOTA_EXCEEDED,
                    c.REASON_RATE_LIMIT,
                ):
                    if wait > 0:
                        self.model_retry_at[name] = time.monotonic() + wait
                    _safe_log_warning(c.MSG_MODEL_RATE_LIMITED.format(name, reason or "HTTP 429"))
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
        return [name for name in names if name in available_names]

    async def verify_models(self, names: list[str]) -> list[str]:
        available_models = await self.ping_models(names)
        async with self.models_lock:
            self.models_cache = available_models
            self.available_models = set(available_models)
            self.rejected_models = set(names) - set(available_models)
            self.models_verified = True
            self.models_live = bool(available_models)
            self.models_fetched_at = time.monotonic()
        _safe_log_info(c.MSG_MODELS_VERIFIED.format(len(available_models), len(names) - len(available_models)))
        return available_models

    async def verify_pending_models(self) -> None:
        names = [name for name in self.pending_verify_models if name in self.known_models]
        self.pending_verify_models = []
        if not names:
            return
        try:
            await self.verify_models(names)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            _safe_log_warning(c.MSG_MODELS_CACHE_STALE.format(error))
            return
        self.save_catalog_cache()

    async def startup_models_loop(self) -> None:
        try:
            await self.verify_pending_models()
        finally:
            self.startup_models_done.set()
        await self.models_refresh_loop()

    async def refresh_models(self) -> None:
        if time.monotonic() < max(self.catalog_retry_at, self.catalog_server_retry_at):
            return
        try:
            catalog = await self.fetch_models()
        except InvalidUpstreamKey as error:
            self.models_refresh_failed = True
            _safe_log_error(str(error))
            return
        except Exception as error:
            self.models_refresh_failed = True
            if self.models_cache:
                _safe_log_warning(c.MSG_MODELS_CACHE_STALE.format(error))
            elif self.load_catalog_cache():
                return
            else:
                _safe_log_warning(c.MSG_MODELS_UNAVAILABLE.format(error))
            return
        try:
            meta = await self.fetch_catalog_models()
        except Exception as error:
            _safe_log_warning(c.MSG_MODELS_CATALOG_UNAVAILABLE.format(error))
            meta = None
        if meta is not None:
            self.set_go_models(meta.go_names)
        names = catalog.names
        if not names:
            self.models_refresh_failed = True
            return
        if self.go_models:
            names = [name for name in names if name not in self.go_models]
            catalog.names = [name for name in catalog.names if name not in self.go_models]
        if not names:
            self.models_refresh_failed = True
            return
        current = set(names)
        known = set(self.known_models)
        extras = set(self.extra_models)
        removed = sorted(known - current - extras)
        for name in removed:
            self.model_retry_at.pop(name, None)
            _safe_log_warning(c.MSG_MODEL_REMOVED.format(name))
        self.rejected_models -= set(removed)
        added = [name for name in names if name not in known]
        available = set(self.available_models) - set(removed)
        if self.verify_models_enabled:
            now = time.monotonic()
            pending = [name for name in sorted(self.rejected_models) if self.model_retry_at.get(name, 0.0) <= now]
            if available:
                targets = [name for name in added if self.model_retry_at.get(name, 0.0) <= now]
            else:
                targets = [name for name in names if self.model_retry_at.get(name, 0.0) <= now]
            targets.extend(name for name in pending if name not in targets)
            if targets:
                verified = await self.ping_models(targets, silent=True)
                available |= set(verified)
                target_set = set(targets)
                self.rejected_models = (self.rejected_models - target_set) | (target_set - set(verified))
        else:
            available = set(current) | extras
            self.rejected_models.clear()
            self.model_retry_at.clear()
        self.models_verified = True
        for name in added:
            if name not in available:
                continue
            effort_text = ", ".join(catalog.efforts.get(name) or []) or c.MSG_MODEL_NO_EFFORT
            context_text = catalog.contexts.get(name) or c.MSG_MODEL_NO_CONTEXT
            _safe_log_info(c.MSG_MODEL_ADDED.format(name, context_text, effort_text))
        async with self.models_lock:
            (
                merged,
                cache,
                merged_efforts,
                merged_contexts,
                merged_inputs,
                merged_outputs,
                merged_apis,
                merged_reasoning,
            ) = self.apply_models(catalog, available)
            self.known_models = set(current)
            self.available_models = merged
            self.models_cache = cache
            self.model_efforts = merged_efforts
            self.model_contexts = merged_contexts
            self.model_inputs = merged_inputs
            self.model_outputs = merged_outputs
            self.model_apis = merged_apis
            self.model_reasoning = merged_reasoning
            self.models_live = bool(self.models_cache)
            self.models_fetched_at = time.monotonic()
            self.catalog_retry_at = 0.0
            self.catalog_server_retry_at = 0.0
        self.models_refresh_failed = False
        self.save_catalog_cache()

    async def models_refresh_loop(self) -> None:
        while True:
            delay = random.uniform(c.REFRESH_MIN_SECONDS, c.REFRESH_MAX_SECONDS)
            if not self.models_fetched_at or self.models_refresh_failed:
                delay = min(delay, c.MODELS_RETRY_SECONDS)
            remaining = max(self.catalog_retry_at, self.catalog_server_retry_at) - time.monotonic()
            if remaining > 0:
                delay = max(delay, remaining)
            await asyncio.sleep(delay)
            try:
                await self.refresh_models()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.models_refresh_failed = True
                _safe_log_warning(c.MSG_MODELS_CACHE_STALE.format(error))

    async def probe_egresses(self) -> None:
        if len(self.egress_pool) <= 1:
            return
        for index, entry in self.egress_pool.ready():
            try:
                status, text, retry_after = await self.request_text_one(
                    entry,
                    "GET",
                    c.UPSTREAM_MODELS_URL,
                    self.metadata_headers(),
                    None,
                    c.EGRESS_PROBE_TIMEOUT_SECONDS,
                    False,
                )
            except Exception as error:
                self.mark_egress_failed(index, error)
                continue
            if status == 429 and not free_usage_refusal(status, text):
                hint = retry_after_seconds(retry_after)
                delay = self.egress_pool.rate_limited(index, hint)
                _safe_log_warning(c.MSG_EGRESS_FAILED.format(self.egress_pool.display(index), "429", delay))
            elif status in c.RETRYABLE_STATUSES:
                self.egress_pool.avoid(index)
            elif status == 200:
                self.egress_pool.succeeded(index)

    async def refresh_metadata(self, verify: bool = True) -> list[str]:
        await self.probe_egresses()
        version_task = asyncio.create_task(self.load_version())
        models_task = asyncio.create_task(
            self.get_text(
                c.UPSTREAM_MODELS_URL,
                self.metadata_headers(),
                self.metadata_timeout,
                affects_pool=False,
            )
        )
        _, models_result = await asyncio.gather(version_task, models_task, return_exceptions=True)

        status = 0
        text = ""
        metadata_retry_after = ""
        fetch_error: BaseException | None = None
        if isinstance(models_result, BaseException):
            fetch_error = models_result
        else:
            status, text, metadata_retry_after = models_result

        if status == 401:
            raise InvalidUpstreamKey(c.MSG_ACCOUNT_INVALID.format(upstream_reason_code(status, text)))

        _safe_log_info(c.MSG_SEPARATOR)
        if fetch_error is None:
            await self.check_account(status, text)
        else:
            await self.check_account()
        _safe_log_info(c.MSG_FETCHING_MODELS)

        names: list[str] = []
        catalog = ModelCatalog()
        if status == 200:
            try:
                catalog = self.parse_models_text(text)
                names = catalog.names
            except (json.JSONDecodeError, ValueError) as error:
                fetch_error = error
        elif fetch_error is None:
            self.note_catalog_retry(metadata_retry_after)
            fetch_error = ValueError(f"models status {status}")

        if fetch_error is not None:
            self.models_cache = []
            self.model_efforts = {}
            self.model_contexts = {}
            self.model_inputs = {}
            self.model_outputs = {}
            self.model_apis = {}
            self.model_reasoning = {}
            self.available_models = set()
            self.extra_models = []
            self.extra_efforts = {}
            self.extra_contexts = {}
            self.extra_inputs = {}
            self.extra_outputs = {}
            self.extra_apis = {}
            self.extra_reasoning = {}
            self.pending_verify_models = []
            self.models_verified = False
            self.models_live = False
            _safe_log_warning(c.MSG_MODELS_UNAVAILABLE.format(fetch_error))
            self.known_models = set()
            try:
                cache_go_catalog = await self.fetch_catalog_models()
            except Exception as error:
                _safe_log_warning(c.MSG_MODELS_CATALOG_UNAVAILABLE.format(error))
                cache_go_catalog = None
            if cache_go_catalog is not None:
                self.set_go_models(cache_go_catalog.go_names)
            self.load_catalog_cache()
            return []

        self.model_efforts = catalog.efforts
        self.model_contexts = catalog.contexts
        self.model_inputs = catalog.inputs
        self.model_outputs = catalog.outputs
        self.model_apis = catalog.apis
        self.model_reasoning = catalog.reasoning
        self.models_live = bool(names)
        self.models_cache = names
        self.models_fetched_at = time.monotonic()

        go_catalog: ModelCatalog | None = None
        try:
            go_catalog = await self.fetch_catalog_models()
        except Exception as error:
            _safe_log_warning(c.MSG_MODELS_CATALOG_UNAVAILABLE.format(error))
        if go_catalog is not None:
            self.set_go_models(go_catalog.go_names)
        if self.go_models:
            names = [name for name in names if name not in self.go_models]
            catalog.names = [name for name in catalog.names if name not in self.go_models]

        self.pending_verify_models = []
        if self.verify_models_enabled and names:
            if verify:
                await self.verify_models(names)
            else:
                self.pending_verify_models = list(names)
                self.known_models = set(names)
                self.models_cache = list(names)
                self.models_live = bool(names)
                self.models_verified = False
                self.models_fetched_at = time.monotonic()
                self.models_refresh_failed = False
                self.save_catalog_cache()
                return list(names)
        else:
            for name in names:
                effort_text = ", ".join(catalog.efforts.get(name, [])) or c.MSG_MODEL_NO_EFFORT
                context_text = catalog.contexts.get(name) or c.MSG_MODEL_NO_CONTEXT
                _safe_log_info(c.MSG_MODEL_AVAILABLE.format(name, context_text, effort_text))
            self.known_models = set(names)
            self.available_models = set(names)
            self.models_verified = True
        (
            merged,
            cache,
            merged_efforts,
            merged_contexts,
            merged_inputs,
            merged_outputs,
            merged_apis,
            merged_reasoning,
        ) = self.apply_models(catalog, self.available_models)
        self.available_models = merged
        self.models_cache = cache
        self.model_efforts = merged_efforts
        self.model_contexts = merged_contexts
        self.model_inputs = merged_inputs
        self.model_outputs = merged_outputs
        self.model_apis = merged_apis
        self.model_reasoning = merged_reasoning
        self.models_live = bool(self.models_cache)
        self.models_fetched_at = time.monotonic()
        self.known_models = set(names)
        self.models_refresh_failed = False
        self.save_catalog_cache()
        return list(names)

    async def call_upstream(
        self,
        body: dict[str, Any],
        first_token_only: bool = False,
        timeout_seconds: float | None = None,
        session_id: str = "",
        parent_id: str = "",
        project_id: str = "",
        fork_id: str = "",
        request_id: str = "",
    ) -> tuple[int, str, str]:
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        url = self.chat_url(str(body.get("model") or ""))
        if first_token_only:
            return await self.post_text_until_first_token(
                url,
                self.request_headers(session_id, parent_id, project_id, fork_id, request_id),
                payload,
                timeout_seconds=timeout_seconds,
            )
        return await self.post_text(
            url,
            self.request_headers(session_id, parent_id, project_id, fork_id, request_id),
            payload,
            timeout_seconds=timeout_seconds,
            rotate_on_429=False,
        )

    async def open_upstream_events(
        self,
        body: dict[str, Any],
        session_id: str = "",
        parent_id: str = "",
        project_id: str = "",
        fork_id: str = "",
        request_id: str = "",
    ):
        payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        url = self.chat_url(str(body.get("model") or ""))
        headers = self.request_headers(session_id, parent_id, project_id, fork_id, request_id)
        candidates = self.egress_pool.ready()
        if not candidates:
            raise EgressCoolingError(self.egress_pool.wait_seconds())
        last_error: BaseException | None = None
        for position, (index, entry) in enumerate(candidates):
            started = False
            try:
                if self.wreq_client is not None:
                    wire_headers = official_wire_headers(url, headers, payload)
                    kwargs: dict[str, Any] = {"headers": wire_headers, "body": payload, "default_headers": False}
                    if self.wreq_supports_orig:
                        kwargs["orig_headers"] = list(wire_headers.keys())
                    egress_proxy = self.wreq_egress(entry)
                    if egress_proxy is not None:
                        kwargs["proxy"] = egress_proxy
                    client: Any = self.wreq_client
                    async with client.post(url, **kwargs) as response:
                        status = response.status.as_int()
                        retry_after = effective_retry_after(
                            header_text(response.headers.get("retry-after-ms")),
                            header_text(response.headers.get("retry-after")),
                            header_text(response.headers.get("date")),
                        )
                        started = True
                        if status != 200:
                            error_text = await read_response_text_limited(response)
                            hint = retry_after_seconds(retry_after)
                            rotate = False
                            if status == 429 and not free_usage_refusal(status, error_text):
                                self.egress_pool.rate_limited(index, hint)
                                rotate = position + 1 < len(candidates)
                            elif status in c.RETRYABLE_STATUSES or (
                                status == 403 and reason_code("", error_text, status) == c.REASON_REGION_BLOCKED
                            ):
                                self.egress_pool.avoid(index)
                                rotate = position + 1 < len(candidates)
                            if rotate:
                                continue
                            yield ("status", status, retry_after, error_text)
                            return
                        self.egress_pool.succeeded(index)
                        yield ("status", status, retry_after, "")
                        decoder = SseDecoder()
                        async with response.stream() as streamer:
                            async for chunk in watchdog_stream_chunks(
                                streamer, self.first_event_timeout, self.body_idle_timeout
                            ):
                                if isinstance(chunk, (memoryview, bytes, bytearray)):
                                    data = bytes(chunk)
                                else:
                                    continue
                                for event in decoder.feed(data):
                                    yield ("event", event)
                        for event in decoder.flush():
                            yield ("event", event)
                        return
                if self.http_session is not None:
                    session = self.http_session
                    kwargs = {"headers": headers, "data": payload}
                    if entry.url:
                        if entry.url.startswith(("socks4", "socks5")):
                            session = await self.http_socks_session(entry.url)
                        else:
                            kwargs["proxy"] = entry.url
                    async with session.post(url, **kwargs) as response:
                        status = response.status
                        retry_after = effective_retry_after(
                            response.headers.get("retry-after-ms", ""),
                            response.headers.get("retry-after", ""),
                            response.headers.get("Date", ""),
                        )
                        started = True
                        if status != 200:
                            raw = await response.content.read(c.MAX_ERROR_BODY_BYTES)
                            error_text = raw.decode("utf-8", errors="replace")
                            hint = retry_after_seconds(retry_after)
                            rotate = False
                            if status == 429 and not free_usage_refusal(status, error_text):
                                self.egress_pool.rate_limited(index, hint)
                                rotate = position + 1 < len(candidates)
                            elif status in c.RETRYABLE_STATUSES or (
                                status == 403 and reason_code("", error_text, status) == c.REASON_REGION_BLOCKED
                            ):
                                self.egress_pool.avoid(index)
                                rotate = position + 1 < len(candidates)
                            if rotate:
                                continue
                            yield ("status", status, retry_after, error_text)
                            return
                        self.egress_pool.succeeded(index)
                        yield ("status", status, retry_after, "")
                        decoder = SseDecoder()
                        async for chunk in watchdog_stream_chunks(
                            response.content.iter_any(), self.first_event_timeout, self.body_idle_timeout
                        ):
                            for event in decoder.feed(chunk):
                                yield ("event", event)
                        for event in decoder.flush():
                            yield ("event", event)
                        return
                raise RuntimeError(c.ERR_TRANSPORT)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if started:
                    if is_network_error(error):
                        self.mark_egress_failed(index, error)
                    else:
                        self.egress_pool.avoid(index)
                    raise
                last_error = error
                self.mark_egress_failed(index, error)
                continue
        if last_error is not None:
            raise last_error
        raise RuntimeError(c.ERR_TRANSPORT)


@web.middleware
async def log_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    started = time.monotonic()
    status = 500
    request_id = safe_request_id(request.headers.get("x-opencode-request")) or mint_request_id()
    request["request_id"] = request_id
    token = set_request_id(request_id)
    try:
        response = await handler(request)
        status = response.status
        return response
    except web.HTTPException as error:
        status = error.status
        raise
    finally:
        if request.path != "/health" or _DEBUG:
            elapsed = time.monotonic() - started
            _safe_log_info(c.MSG_REQUEST.format(request.method, request.path, status, elapsed))
        reset_request_id(token)


@web.middleware
async def cors_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    if request.method == "OPTIONS":
        response: web.StreamResponse = web.Response(status=204)
    else:
        response = await handler(request)
    state = request.app["state"]
    if state.cors:
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Max-Age"] = "86400"
    return response


@web.middleware
async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    state = request.app["state"]
    if not state.api_keys or request.method == "OPTIONS" or request.path in ("/", "/health"):
        return await handler(request)
    tokens = extract_tokens(request)
    if any(
        hmac.compare_digest(token.encode("utf-8"), key.encode("utf-8")) for key in state.api_keys for token in tokens
    ):
        return await handler(request)
    return web.json_response(
        {"error": {"type": "invalid_api_key", "message": c.ERR_INVALID_API_KEY}},
        status=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def read_json_body(request: web.Request) -> tuple[dict[str, Any], web.Response | None]:
    try:
        raw = await request.text()
        body = json.loads(raw) if raw.strip() else None
    except (json.JSONDecodeError, ValueError):
        body = None
    if not isinstance(body, dict):
        return {}, web.json_response(
            {"error": {"type": "invalid_request", "message": c.ERR_INVALID_JSON}},
            status=400,
        )
    return body, None


async def execute_upstream(
    state: BridgeState,
    body: dict[str, Any],
    wants_stream: bool,
    session_id: str = "",
    parent_id: str = "",
    project_id: str = "",
    fork_id: str = "",
    request_id: str = "",
) -> tuple[dict[str, Any] | None, web.Response | None, ToolNameMap]:
    if not session_id:
        session_id = state.session_id_for(body.get("messages"))
    upstream_body, names = state.normalize_body(body, session_id)
    model = str(upstream_body.get("model") or "")
    reasoning_field = reasoning_field_for(state, model)
    started = time.monotonic()
    attempts = state.retry_attempts
    status = 0
    text = ""
    retry_after = ""
    for attempt in range(1, attempts + 1):
        try:
            status, text, retry_after = await state.call_upstream(
                upstream_body,
                session_id=session_id,
                parent_id=parent_id,
                project_id=project_id,
                fork_id=fork_id,
                request_id=request_id,
            )
        except EgressCoolingError as error:
            if status != 0:
                break
            elapsed = time.monotonic() - started
            _safe_log_warning(str(error))
            _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 503, elapsed))
            return (
                None,
                web.Response(
                    text=json.dumps({"error": {"type": "egress_cooling", "message": str(error)[:300]}}),
                    status=503,
                    headers={
                        "Content-Type": "application/json",
                        "Retry-After": str(int(max(1.0, error.wait_seconds))),
                    },
                ),
                names,
            )
        except Exception as error:
            if attempt < attempts and is_network_error(error):
                delay = state.retry_delay(attempt)
                _safe_log_warning(c.MSG_UPSTREAM_RETRY.format(attempt, attempts, str(error)[:200], delay))
                await asyncio.sleep(delay)
                continue
            elapsed = time.monotonic() - started
            _safe_log_error(c.MSG_TRANSPORT_ERROR.format(str(error)[:300]))
            _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 502, elapsed))
            return (
                None,
                web.json_response(
                    {"error": {"type": "transport_error", "message": str(error)[:300]}},
                    status=502,
                ),
                names,
            )
        if status == 200 and attempt < attempts:
            probe = parse_response(text)
            output_started = bool(
                probe["content"] or probe["reasoning"] or probe["reasoning_details"] or probe["tool_calls"]
            )
            retryable_finish = probe.get("finish_failure") == c.MSG_STREAM_INCOMPLETE
            if not probe["error"] and not output_started and (not probe.get("saw_finish") or retryable_finish):
                delay = state.retry_delay(attempt)
                reason = probe.get("finish_failure") or c.MSG_STREAM_INCOMPLETE
                _safe_log_warning(c.MSG_UPSTREAM_RETRY.format(attempt, attempts, reason, delay))
                await asyncio.sleep(delay)
                continue
        if status == 429 and attempt < attempts and not free_usage_refusal(status, text):
            hint = retry_after_seconds(retry_after)
            if state.egress_pool.has_ready():
                delay = min(0.5, max(0.05, state.retry_delay(attempt) * 0.25))
                _safe_log_warning(
                    c.MSG_UPSTREAM_RETRY.format(attempt, attempts, upstream_reason_code(status, text), delay)
                )
                await asyncio.sleep(delay)
                continue
            if hint is not None and 0 < hint <= c.DEFAULT_RETRY_HINT_WAIT_SECONDS:
                _safe_log_warning(
                    c.MSG_UPSTREAM_RETRY.format(attempt, attempts, upstream_reason_code(status, text), hint)
                )
                await asyncio.sleep(hint)
                continue
        if status in c.RETRYABLE_STATUSES and attempt < attempts:
            hint = retry_after_seconds(retry_after)
            if hint is None:
                delay = state.retry_delay(attempt)
            elif hint <= c.DEFAULT_RETRY_HINT_WAIT_SECONDS:
                delay = hint
            else:
                break
            _safe_log_warning(c.MSG_UPSTREAM_RETRY.format(attempt, attempts, upstream_reason_code(status, text), delay))
            await asyncio.sleep(delay)
            continue
        break
    elapsed = time.monotonic() - started
    if status != 200:
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, upstream_reason_code(status, text)))
        log_request_shape(status, upstream_body, names)
        if free_usage_refusal(status, text):
            log_quota_hint()
        _safe_log_info(c.MSG_CHAT.format(model, wants_stream, status, elapsed))
        headers = {"Content-Type": "application/json"}
        retry_hint = retry_after if retry_after_seconds(retry_after) is not None else ""
        if not retry_hint and status == 429 and not free_usage_refusal(status, text):
            wait = state.egress_pool.wait_seconds()
            if wait > 0:
                retry_hint = str(math.ceil(wait))
        if retry_hint and not free_usage_refusal(status, text):
            headers["Retry-After"] = cap_retry_after(retry_hint)
        return None, web.Response(text=text, status=status, headers=headers), names
    parsed = parse_response(text)
    if parsed["error"]:
        reason = reason_code("", str(parsed["error"]))
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, reason))
        _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 502, elapsed))
        return (
            None,
            web.json_response(
                {"type": "error", "error": {"type": "upstream_error", "message": parsed["error"]}},
                status=502,
            ),
            names,
        )
    if parsed.get("finish_failure"):
        failure = str(parsed["finish_failure"])
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, failure))
        _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 502, elapsed))
        return (
            None,
            web.json_response(
                {"error": {"type": "upstream_error", "message": failure}},
                status=502,
            ),
            names,
        )
    batch_error = tool_batch_error(parsed, names)
    if batch_error:
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, batch_error))
        _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 502, elapsed))
        return (
            None,
            web.json_response(
                {"error": {"type": "upstream_error", "message": batch_error}},
                status=502,
            ),
            names,
        )
    router_error = router_tool_error(parsed, names)
    repaired = 0
    while router_error is not None and repaired < state.tool_repair_attempts:
        repair_body = repair_request_body(
            upstream_body,
            names,
            parsed["tool_calls"],
            parsed["content"],
            parsed["reasoning"],
            reasoning_field,
        )
        if repair_body is None:
            break
        repaired += 1
        _safe_log_info(c.MSG_TOOL_REPAIR.format(str(router_error)))
        repair_request_id = safe_request_id(f"{request_id}:r{repaired}") if request_id else ""
        try:
            status, text, retry_after = await state.call_upstream(
                repair_body,
                session_id=session_id,
                parent_id=parent_id,
                project_id=project_id,
                fork_id=fork_id,
                request_id=repair_request_id,
            )
        except Exception:
            break
        if status != 200:
            break
        parsed = parse_response(text)
        if parsed["error"] or parsed.get("finish_failure"):
            break
        if tool_batch_error(parsed, names):
            break
        upstream_body = repair_body
        router_error = router_tool_error(parsed, names)
    if router_error is not None:
        _safe_log_warning(c.MSG_TOOL_REPAIR_FAILED.format(str(router_error)))
        for dropped in drop_invalid_tool_calls(parsed, names):
            _safe_log_warning(c.MSG_TOOL_CALL_DROPPED.format(dropped))
        if not parsed["tool_calls"] and parsed["finish"] == "tool_calls":
            parsed["finish"] = "stop"
        status = 200
    if not parsed.get("saw_finish"):
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, c.MSG_STREAM_INCOMPLETE))
        _safe_log_info(c.MSG_CHAT.format(model, wants_stream, 502, elapsed))
        return (
            None,
            web.json_response(
                {"error": {"type": "upstream_error", "message": c.MSG_STREAM_INCOMPLETE}},
                status=502,
            ),
            names,
        )
    _safe_log_info(c.MSG_CHAT.format(model, wants_stream, status, elapsed))
    return parsed, None, names


async def write_stream_payload(
    response: web.StreamResponse,
    payload: dict[str, Any],
    names: ToolNameMap,
    restore_names: bool = True,
) -> None:
    usage = payload.get("usage")
    if isinstance(usage, dict):
        payload["usage"] = normalize_usage(usage)
    if restore_names:
        restore_stream_names(payload, names)
    data = json.dumps(payload, ensure_ascii=False)
    await response.write(f"data: {data}\n\n".encode())


async def open_upstream_stream(
    state: BridgeState,
    body: dict[str, Any],
    session_id: str = "",
    parent_id: str = "",
    project_id: str = "",
    fork_id: str = "",
    request_id: str = "",
) -> tuple[Any | None, tuple[Any, ...] | None, str]:
    attempts = state.retry_attempts
    last_error = c.ERR_TRANSPORT
    last_first: tuple[Any, ...] | None = None
    retry_wait = 0.0
    retry_immediate = False
    for attempt in range(1, attempts + 1):
        retry_wait = 0.0
        retry_immediate = False
        generator = state.open_upstream_events(body, session_id, parent_id, project_id, fork_id, request_id)
        first: tuple[Any, ...] = ()
        try:
            first = await anext(generator)
        except StopAsyncIteration:
            last_error = c.MSG_STREAM_EMPTY
        except EgressCoolingError as error:
            if last_first is not None:
                return None, last_first, ""
            wait = str(int(max(1.0, error.wait_seconds)))
            message = json.dumps({"error": {"type": "egress_cooling", "message": str(error)[:300]}})
            return generator, ("status", 503, wait, message), ""
        except Exception as error:
            last_error = str(error)[:300]
            if not is_network_error(error):
                if last_first is not None:
                    return None, last_first, ""
                return None, None, last_error
        else:
            code = int(first[1]) if first[0] == "status" else 0
            hint = retry_after_seconds(str(first[2] or "")) if first[0] == "status" else None
            if first[0] == "status" and code != 200:
                last_first = first
            if first[0] == "status" and code == 200:
                try:
                    prefix, retryable, peek_error = await peek_stream_events(
                        generator, state.first_event_timeout, state.body_idle_timeout
                    )
                except Exception as error:
                    prefix, retryable, peek_error = [], True, str(error)[:300]
                if retryable and attempt < attempts:
                    try:
                        await generator.aclose()
                    except Exception:
                        pass
                    last_error = peek_error
                    delay = state.retry_delay(attempt)
                    _safe_log_warning(c.MSG_UPSTREAM_RETRY.format(attempt, attempts, last_error, delay))
                    await asyncio.sleep(delay)
                    continue
                return prefixed_stream_events(prefix, generator), first, ""
            if first[0] == "status" and code == 429:
                if free_usage_refusal(code, str(first[3] or "")) or attempt >= attempts:
                    return generator, first, ""
                if state.egress_pool.has_ready():
                    retry_immediate = True
                elif hint is not None and hint > 0:
                    if hint > c.DEFAULT_RETRY_HINT_WAIT_SECONDS:
                        return generator, first, ""
                    retry_wait = hint
                else:
                    return generator, first, ""
            elif first[0] == "status" and code in c.RETRYABLE_STATUSES:
                if attempt >= attempts:
                    return generator, first, ""
                if hint is not None:
                    if hint > c.DEFAULT_RETRY_HINT_WAIT_SECONDS:
                        return generator, first, ""
                    retry_wait = hint
            elif first[0] == "status":
                return generator, first, ""
            if first[0] == "status":
                last_error = upstream_reason_code(code, str(first[3] or ""))
        try:
            await generator.aclose()
        except Exception:
            pass
        if attempt < attempts:
            delay = random.uniform(0.05, 0.2) if retry_immediate else max(state.retry_delay(attempt), retry_wait)
            _safe_log_warning(c.MSG_UPSTREAM_RETRY.format(attempt, attempts, last_error, delay))
            await asyncio.sleep(delay)
    if last_first is not None:
        return None, last_first, ""
    return None, None, last_error


class StreamRelay:
    def __init__(
        self,
        generator: Any,
        response: web.StreamResponse,
        interval: float,
        idle_timeout: float = 0.0,
    ) -> None:
        self.generator = generator
        self.response = response
        self.interval = interval
        self.idle_timeout = idle_timeout
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=c.STREAM_QUEUE_SIZE)
        self.cancelled = False
        self.task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        try:
            while True:
                try:
                    if self.idle_timeout > 0:
                        item = await asyncio.wait_for(self.generator.__anext__(), self.idle_timeout)
                    else:
                        item = await self.generator.__anext__()
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    await self.queue.put(("error", TimeoutError(c.MSG_STREAM_IDLE_TIMEOUT)))
                    break
                await self.queue.put((str(item[0]), item[1]))
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        except Exception as error:
            await self.queue.put(("error", error))
        finally:
            if not self.cancelled:
                await self.queue.put(("end", None))

    async def get(self) -> tuple[str, Any]:
        while True:
            timeout = self.interval if self.interval > 0 else None
            try:
                return await asyncio.wait_for(self.queue.get(), timeout=timeout)
            except asyncio.TimeoutError:
                await self.response.write(b": keepalive\n\n")

    async def close(self) -> None:
        self.cancelled = True
        if not self.task.done():
            self.task.cancel()
        try:
            await self.task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        try:
            await self.generator.aclose()
        except Exception:
            pass


def sse_headers(state: BridgeState) -> dict[str, str]:
    headers = {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    if state.cors:
        headers["Access-Control-Allow-Origin"] = "*"
        headers["Access-Control-Allow-Headers"] = "*"
        headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        headers["Access-Control-Max-Age"] = "86400"
    return headers


async def await_with_keepalive(awaitable: Any, response: web.StreamResponse, interval: float) -> Any:
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            if interval <= 0:
                return await task
            try:
                return await asyncio.wait_for(asyncio.shield(task), timeout=interval)
            except asyncio.TimeoutError:
                await response.write(b": keepalive\n\n")
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass


async def stream_chat(
    request: web.Request,
    state: BridgeState,
    body: dict[str, Any],
    session_id: str = "",
    parent_id: str = "",
    project_id: str = "",
    fork_id: str = "",
    request_id: str = "",
) -> web.StreamResponse:
    if not session_id:
        session_id = state.session_id_for(body.get("messages"))
    upstream_body, names = state.normalize_body(body, session_id)
    model = str(upstream_body.get("model") or "")
    started = time.monotonic()
    generator, first, open_error = await open_upstream_stream(
        state, upstream_body, session_id, parent_id, project_id, fork_id, request_id
    )
    if first is None:
        elapsed = time.monotonic() - started
        _safe_log_error(c.MSG_TRANSPORT_ERROR.format(open_error))
        _safe_log_info(c.MSG_CHAT.format(model, True, 502, elapsed))
        return web.json_response(
            {"error": {"type": "transport_error", "message": open_error}},
            status=502,
        )
    status = int(first[1])
    retry_after = str(first[2] or "")
    error_text = str(first[3] or "")
    if status != 200:
        if generator is not None:
            await generator.aclose()
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, upstream_reason_code(status, error_text)))
        log_request_shape(status, upstream_body, names)
        if free_usage_refusal(status, error_text):
            log_quota_hint()
        elapsed = time.monotonic() - started
        _safe_log_info(c.MSG_CHAT.format(model, True, status, elapsed))
        headers = {"Content-Type": "application/json"}
        retry_hint = retry_after if retry_after_seconds(retry_after) is not None else ""
        if not retry_hint and status == 429 and not free_usage_refusal(status, error_text):
            wait = state.egress_pool.wait_seconds()
            if wait > 0:
                retry_hint = str(math.ceil(wait))
        if retry_hint and not free_usage_refusal(status, error_text):
            headers["Retry-After"] = cap_retry_after(retry_hint)
        return web.Response(text=error_text, status=status, headers=headers)

    response = web.StreamResponse(status=200, headers=sse_headers(state))
    try:
        await response.prepare(request)
    except ConnectionError:
        if generator is not None:
            await generator.aclose()
        _safe_log_info(c.MSG_STREAM_DISCONNECTED.format(model))
        return response
    except Exception:
        if generator is not None:
            await generator.aclose()
        raise

    relay = StreamRelay(generator, response, state.heartbeat_interval, state.body_idle_timeout)
    pending_calls: dict[int, dict[str, Any]] = {}
    call_state: dict[str, Any] = {"tool_calls": pending_calls, "tool_calls_invalid": False}
    saw_calls = False
    tool_finish = False
    interrupted = ""
    saw_finish = False
    saw_event = False
    stream_status = 200
    finish_value: str | None = None
    reply_text = ""
    reply_reasoning = ""
    repair_count = 0
    reasoning_field = reasoning_field_for(state, model)

    def build_calls(drop_errors: bool = False) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []
        dropped_anchor = False
        dropped_compact = False
        for position, raw in sorted(pending_calls.items()):
            function = raw["function"]
            wire_name = function["name"]
            if not isinstance(wire_name, str) or not wire_name:
                raise ValueError(c.MSG_TOOL_BATCH_INCOMPLETE)
            call_id = raw.get("id")
            if not isinstance(call_id, str) or not call_id:
                raise ValueError(c.MSG_TOOL_BATCH_INVALID)
            anchor_route = wire_name in names.anchor_names
            compact_route = names.compact and wire_name != EXECUTE_TOOL_NAME and wire_name not in names.direct_names
            if anchor_route or compact_route:
                error = tool_call_error_in(function, names)
                if error is not None and not drop_errors:
                    raise error
                if error is not None:
                    label = error.tool or wire_name
                    _safe_log_warning(c.MSG_TOOL_CALL_DROPPED.format(f"{label}: {error}"))
                    if _DEBUG:
                        _safe_log_info(c.MSG_TOOL_CALL_DETAIL.format(str(function.get("arguments") or "")[:500]))
                elif anchor_route:
                    dropped_anchor = True
                else:
                    dropped_compact = True
                continue
            name = names.restore(wire_name)
            arguments = function["arguments"] or "{}"
            if names.compact and wire_name == EXECUTE_TOOL_NAME:
                try:
                    expanded = names.expand(function)
                except ToolCallError as error:
                    if not drop_errors:
                        raise
                    label = error.tool or EXECUTE_TOOL_NAME
                    _safe_log_warning(c.MSG_TOOL_CALL_DROPPED.format(f"{label}: {error}"))
                    if _DEBUG:
                        _safe_log_info(c.MSG_TOOL_CALL_DETAIL.format(str(function.get("arguments") or "")[:500]))
                    continue
                if expanded is not None:
                    name = expanded["name"]
                    arguments = expanded["arguments"]
            calls.append(
                {
                    "index": position,
                    "id": call_id,
                    "type": raw["type"] or "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
        if dropped_anchor:
            _safe_log_info(c.MSG_ANCHOR_CALL_DROPPED)
        if dropped_compact:
            _safe_log_info(c.MSG_COMPACT_CALL_DROPPED)
        return calls

    def calls_payload(payload: dict[str, Any], index: Any, calls: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "id": payload.get("id") or f"chatcmpl-{random_hex(8)}",
            "object": "chat.completion.chunk",
            "created": payload.get("created") or int(time.time()),
            "model": payload.get("model") or model,
            "choices": [{"index": index, "delta": {"tool_calls": calls}, "finish_reason": None}],
        }

    def pending_effective() -> bool:
        for raw in pending_calls.values():
            function = raw["function"]
            wire_name = function["name"]
            if isinstance(wire_name, str) and wire_name and tool_call_error_in(function, names) is not None:
                return True
            if wire_name in names.anchor_names:
                continue
            if names.compact and wire_name != EXECUTE_TOOL_NAME and wire_name not in names.direct_names:
                continue
            return True
        return False

    def replace_first_choice(
        payload: dict[str, Any],
        choice: dict[str, Any],
        container_key: str | None,
        container: dict[str, Any] | None,
        finish: Any,
    ) -> dict[str, Any]:
        updated = dict(payload)
        choices: list[Any] = []
        for item in payload.get("choices") or []:
            if not isinstance(item, dict):
                choices.append(item)
                continue
            if item is not choice:
                choices.append(item)
                continue
            current = dict(item)
            if container_key is not None and container is not None:
                current[container_key] = container
            current["finish_reason"] = finish
            choices.append(current)
        updated["choices"] = choices
        return updated

    try:
        while True:
            kind, value = await relay.get()
            if kind == "end":
                break
            if kind == "error":
                interrupted = str(value)[:300]
                stream_status = 502
                _safe_log_error(c.MSG_STREAM_INTERRUPTED.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if kind != "event":
                continue
            raw_event = str(value)
            if raw_event == "[DONE]":
                break
            saw_event = True
            error_kind, error_text = event_error(raw_event)
            if error_text:
                interrupted = error_text[:300]
                reason = reason_code(error_kind, error_text)
                stream_status = (
                    429 if reason in (c.REASON_FREE_USAGE_LIMIT, c.REASON_QUOTA_EXCEEDED, c.REASON_RATE_LIMIT) else 502
                )
                _safe_log_warning(c.MSG_STREAM_ERROR.format(reason))
                if reason in (c.REASON_FREE_USAGE_LIMIT, c.REASON_QUOTA_EXCEEDED):
                    log_quota_hint()
                await response.write(stream_error_event(interrupted))
                break
            try:
                payload = json.loads(raw_event)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            choices = payload.get("choices")
            choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
            if not isinstance(choice, dict):
                await write_stream_payload(response, payload, names)
                continue
            finish, finish_failure = normalized_finish(choice.get("finish_reason"))
            if finish_failure:
                interrupted = finish_failure[:300]
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            container_key: str | None = None
            container: dict[str, Any] | None = None
            if isinstance(choice.get("delta"), dict):
                container_key = "delta"
                container = choice["delta"]
            elif isinstance(choice.get("message"), dict):
                container_key = "message"
                container = choice["message"]
            if isinstance(container, dict):
                chunk_text = container.get("content")
                if isinstance(chunk_text, str):
                    reply_text += chunk_text
                for reasoning_key in ("reasoning_content", "reasoning", "thinking"):
                    chunk_reasoning = container.get(reasoning_key)
                    if isinstance(chunk_reasoning, str):
                        reply_reasoning += chunk_reasoning
                        break
                incoming = container.get("tool_calls")
                legacy = container.get("function_call")
                if (not isinstance(incoming, list) or not incoming) and isinstance(legacy, dict):
                    incoming = [{"index": 0, "id": f"call_{random_hex(8)}", "type": "function", "function": legacy}]
                if isinstance(incoming, list) and incoming:
                    if saw_finish:
                        interrupted = c.MSG_STREAM_TOOL_CALLS_AFTER_FINISH
                        stream_status = 502
                        _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                        await response.write(stream_error_event(interrupted))
                        break
                    saw_calls = True
                    merge_tool_calls(call_state, incoming)
                    container = dict(container)
                    container.pop("tool_calls", None)
                    container.pop("function_call", None)
            if finish is None:
                if container is None:
                    await write_stream_payload(response, payload, names)
                elif container:
                    await write_stream_payload(
                        response, replace_first_choice(payload, choice, container_key, container, None), names
                    )
                continue
            if saw_finish:
                if finish != finish_value:
                    interrupted = c.MSG_STREAM_FINISH_CONFLICT
                    stream_status = 502
                    _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                    await response.write(stream_error_event(interrupted))
                    break
                if isinstance(payload.get("usage"), dict):
                    await write_stream_payload(response, payload, names)
                continue
            saw_finish = True
            finish_value = finish
            if call_state.get("tool_calls_invalid"):
                interrupted = c.MSG_TOOL_BATCH_INVALID
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if pending_effective() and not tool_finish and finish != "tool_calls":
                interrupted = c.MSG_TOOL_BATCH_INCOMPLETE
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if container:
                partial = replace_first_choice(payload, choice, container_key, container, None)
                partial.pop("usage", None)
                await write_stream_payload(response, partial, names)
            if saw_calls and finish == "tool_calls":
                try:
                    expanded = build_calls()
                except ToolCallError as error:
                    repaired = False
                    if repair_count < state.tool_repair_attempts:
                        repair_body = repair_request_body(
                            upstream_body,
                            names,
                            pending_calls,
                            reply_text,
                            reply_reasoning,
                            reasoning_field,
                        )
                        if repair_body is not None:
                            repair_count += 1
                            _safe_log_info(c.MSG_TOOL_REPAIR.format(str(error)))
                            await relay.close()
                            repair_request_id = safe_request_id(f"{request_id}:r{repair_count}") if request_id else ""
                            try:
                                repair_generator, repair_first, _ = await await_with_keepalive(
                                    open_upstream_stream(
                                        state,
                                        repair_body,
                                        session_id,
                                        parent_id,
                                        project_id,
                                        fork_id,
                                        repair_request_id,
                                    ),
                                    response,
                                    state.heartbeat_interval,
                                )
                            except Exception:
                                repair_generator, repair_first = None, None
                            repair_status = (
                                int(repair_first[1]) if repair_first is not None and repair_first[0] == "status" else 0
                            )
                            if repair_generator is not None and repair_status == 200:
                                relay = StreamRelay(
                                    repair_generator,
                                    response,
                                    state.heartbeat_interval,
                                    state.body_idle_timeout,
                                )
                                pending_calls.clear()
                                call_state["tool_calls_invalid"] = False
                                saw_calls = False
                                tool_finish = False
                                saw_finish = False
                                finish_value = None
                                saw_event = False
                                reply_text = ""
                                reply_reasoning = ""
                                upstream_body = repair_body
                                repaired = True
                            elif repair_generator is not None:
                                await repair_generator.aclose()
                    if repaired:
                        continue
                    _safe_log_warning(c.MSG_TOOL_REPAIR_FAILED.format(str(error)))
                    try:
                        expanded = build_calls(drop_errors=True)
                    except (TypeError, ValueError) as drop_error:
                        interrupted = str(drop_error)[:300]
                        stream_status = 502
                        _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                        await response.write(stream_error_event(interrupted))
                        break
                except (TypeError, ValueError) as error:
                    interrupted = str(error)[:300]
                    stream_status = 502
                    _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                    await response.write(stream_error_event(interrupted))
                    break
                if expanded:
                    await write_stream_payload(
                        response, calls_payload(payload, choice.get("index", 0), expanded), names, restore_names=False
                    )
                else:
                    finish = "stop"
                pending_calls.clear()
                tool_finish = True
            elif finish == "tool_calls":
                finish = "stop"
            final = replace_first_choice(payload, choice, container_key, {} if container_key else None, finish)
            await write_stream_payload(response, final, names)
        if call_state.get("tool_calls_invalid") and not interrupted:
            interrupted = c.MSG_TOOL_BATCH_INVALID
            stream_status = 502
            _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
            await response.write(stream_error_event(interrupted))
        if pending_calls and not tool_finish and not interrupted:
            failure = ""
            try:
                if build_calls():
                    failure = c.MSG_TOOL_BATCH_INCOMPLETE
            except (TypeError, ValueError) as error:
                failure = str(error)
            if failure:
                interrupted = failure[:300]
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
        if not saw_finish and not interrupted:
            interrupted = c.MSG_STREAM_INCOMPLETE
            stream_status = 502
            _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
            await response.write(stream_error_event(interrupted))
        if not saw_event and not interrupted:
            interrupted = c.MSG_STREAM_EMPTY
            _safe_log_warning(c.MSG_STREAM_EMPTY)
            stream_status = 502
            await response.write(stream_error_event(c.MSG_STREAM_EMPTY))
        await response.write(b"data: [DONE]\n\n")
        await response.write_eof()
    except ConnectionError:
        _safe_log_info(c.MSG_STREAM_DISCONNECTED.format(model))
    finally:
        await relay.close()
    elapsed = time.monotonic() - started
    _safe_log_info(c.MSG_CHAT.format(model, True, stream_status, elapsed))
    return response


async def handle_root(request: web.Request) -> web.Response:
    state = request.app["state"]
    return web.json_response(
        {
            "service": c.APP_NAME,
            "version": c.APP_VERSION,
            "base_url": f"http://{request.host}/v1",
            "endpoints": {
                "models": "/v1/models",
                "chat_completions": "/v1/chat/completions",
                "completions": "/v1/completions",
                "health": "/health",
            },
            "auth_required": bool(state.api_keys),
            "transport": state.transport,
            "free_only": not state.all_models,
            "models": len(state.models_cache),
        }
    )


async def handle_health(request: web.Request) -> web.Response:
    state = request.app["state"]
    return web.json_response(
        {
            "ok": state.transport != "none",
            "service": c.APP_NAME,
            "version": c.APP_VERSION,
            "uptime": int(time.monotonic() - state.started_at),
            "models": len(state.models_cache),
            "models_live": state.models_live,
            "transport": state.transport,
            "auth_required": bool(state.api_keys),
            "egress": state.egress_pool.health(),
        }
    )


async def handle_models(request: web.Request) -> web.Response:
    state = request.app["state"]
    try:
        names = await state.load_models()
    except InvalidUpstreamKey as error:
        return web.json_response(
            {"error": {"type": "authentication_error", "message": str(error)}},
            status=401,
        )
    data = [{"id": name, "object": "model", "owned_by": "opencode", "type": "chat"} for name in names]
    return web.json_response({"object": "list", "data": data})


async def handle_options(request: web.Request) -> web.Response:
    return web.Response(status=204)


async def handle_chat(request: web.Request) -> web.StreamResponse:
    state = request.app["state"]
    body, error_response = await read_json_body(request)
    if error_response is not None:
        return error_response
    if not str(body.get("model") or "").strip():
        return web.json_response(
            {"error": {"type": "invalid_request", "message": c.ERR_MODEL_REQUIRED}},
            status=400,
        )
    session_id, parent_id, project_id, fork_id = request_session_headers(request)
    request_id = str(request.get("request_id") or "")
    if body.get("stream") is True:
        return await stream_chat(request, state, body, session_id, parent_id, project_id, fork_id, request_id)
    parsed, error_response, names = await execute_upstream(
        state, body, False, session_id, parent_id, project_id, fork_id, request_id
    )
    if error_response is not None:
        return error_response
    if parsed is None:
        return web.json_response(
            {"error": {"type": "transport_error", "message": c.ERR_TRANSPORT}},
            status=502,
        )
    model = state.resolve_model(str(body.get("model") or ""))
    return web.json_response(to_completion(parsed, model, names))


async def stream_completions(
    request: web.Request,
    state: BridgeState,
    chat_body: dict[str, Any],
    session_id: str = "",
    parent_id: str = "",
    project_id: str = "",
    fork_id: str = "",
    request_id: str = "",
) -> web.StreamResponse:
    if not session_id:
        session_id = state.session_id_for(chat_body.get("messages"))
    upstream_body, _ = state.normalize_body(chat_body, session_id)
    model = str(upstream_body.get("model") or "")
    started = time.monotonic()
    generator, first, open_error = await open_upstream_stream(
        state, upstream_body, session_id, parent_id, project_id, fork_id, request_id
    )
    if first is None:
        elapsed = time.monotonic() - started
        _safe_log_error(c.MSG_TRANSPORT_ERROR.format(open_error))
        _safe_log_info(c.MSG_CHAT.format(model, True, 502, elapsed))
        return web.json_response(
            {"error": {"type": "transport_error", "message": open_error}},
            status=502,
        )
    status = int(first[1])
    retry_after = str(first[2] or "")
    error_text = str(first[3] or "")
    if status != 200:
        if generator is not None:
            await generator.aclose()
        _safe_log_warning(c.MSG_UPSTREAM_ERROR.format(status, upstream_reason_code(status, error_text)))
        log_request_shape(status, upstream_body, None)
        if free_usage_refusal(status, error_text):
            log_quota_hint()
        elapsed = time.monotonic() - started
        _safe_log_info(c.MSG_CHAT.format(model, True, status, elapsed))
        headers = {"Content-Type": "application/json"}
        retry_hint = retry_after if retry_after_seconds(retry_after) is not None else ""
        if not retry_hint and status == 429 and not free_usage_refusal(status, error_text):
            wait = state.egress_pool.wait_seconds()
            if wait > 0:
                retry_hint = str(math.ceil(wait))
        if retry_hint and not free_usage_refusal(status, error_text):
            headers["Retry-After"] = cap_retry_after(retry_hint)
        return web.Response(text=error_text, status=status, headers=headers)

    response = web.StreamResponse(status=200, headers=sse_headers(state))
    try:
        await response.prepare(request)
    except ConnectionError:
        if generator is not None:
            await generator.aclose()
        _safe_log_info(c.MSG_STREAM_DISCONNECTED.format(model))
        return response
    except Exception:
        if generator is not None:
            await generator.aclose()
        raise

    relay = StreamRelay(generator, response, state.heartbeat_interval, state.body_idle_timeout)
    chunk_id = f"cmpl-{random_hex(8)}"
    created = int(time.time())
    model_name = model
    finish = "stop"
    usage: dict[str, Any] | None = None
    interrupted = ""
    saw_event = False
    saw_finish = False
    stream_status = 200
    finish_value: str | None = None
    try:
        while True:
            kind, value = await relay.get()
            if kind == "end":
                break
            if kind == "error":
                interrupted = str(value)[:300]
                stream_status = 502
                _safe_log_error(c.MSG_STREAM_INTERRUPTED.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if kind != "event":
                continue
            raw_event = str(value)
            if raw_event == "[DONE]":
                break
            saw_event = True
            error_kind, error_text = event_error(raw_event)
            if error_text:
                interrupted = error_text[:300]
                reason = reason_code(error_kind, error_text)
                stream_status = (
                    429 if reason in (c.REASON_FREE_USAGE_LIMIT, c.REASON_QUOTA_EXCEEDED, c.REASON_RATE_LIMIT) else 502
                )
                _safe_log_warning(c.MSG_STREAM_ERROR.format(reason))
                if reason in (c.REASON_FREE_USAGE_LIMIT, c.REASON_QUOTA_EXCEEDED):
                    log_quota_hint()
                await response.write(stream_error_event(interrupted))
                break
            try:
                payload = json.loads(raw_event)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            if payload.get("id"):
                chunk_id = str(payload["id"])
            if payload.get("model"):
                model_name = str(payload["model"])
            if payload.get("created"):
                try:
                    created = int(payload["created"])
                except (TypeError, ValueError, OverflowError):
                    pass
            if isinstance(payload.get("usage"), dict):
                usage = normalize_usage(payload["usage"])
            choices = payload.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            normalized, failure = normalized_finish(choice.get("finish_reason"))
            if failure:
                interrupted = failure[:300]
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if normalized is not None and saw_finish and normalized != finish_value:
                interrupted = c.MSG_STREAM_FINISH_CONFLICT
                stream_status = 502
                _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
                await response.write(stream_error_event(interrupted))
                break
            if normalized is not None and saw_finish:
                continue
            if normalized is not None:
                finish = normalized
                finish_value = normalized
                saw_finish = True
            container = choice.get("delta") if isinstance(choice.get("delta"), dict) else choice.get("message")
            if not isinstance(container, dict):
                continue
            text = content_text(container.get("content"))
            if not text:
                reasoning = container.get("reasoning_content")
                if reasoning is None:
                    reasoning = container.get("reasoning")
                if reasoning is None:
                    reasoning = container.get("thinking")
                text = content_text(reasoning)
            if not text:
                continue
            chunk = {
                "id": chunk_id,
                "object": "text_completion",
                "created": created,
                "model": model_name,
                "choices": [{"index": 0, "text": text, "finish_reason": None}],
            }
            await response.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode())
        incomplete_local = False
        if not saw_finish and not interrupted:
            interrupted = c.MSG_STREAM_INCOMPLETE
            incomplete_local = True
            stream_status = 502
            _safe_log_warning(c.MSG_STREAM_ERROR.format(interrupted))
        if not saw_event and not interrupted:
            interrupted = c.MSG_STREAM_EMPTY
            incomplete_local = True
            _safe_log_warning(c.MSG_STREAM_EMPTY)
            stream_status = 502
        if interrupted:
            if incomplete_local:
                await response.write(stream_error_event(interrupted))
            await response.write(b"data: [DONE]\n\n")
        else:
            finish_reason = "stop" if finish == "tool_calls" else (finish or "stop")
            final = {
                "id": chunk_id,
                "object": "text_completion",
                "created": created,
                "model": model_name,
                "choices": [{"index": 0, "text": "", "finish_reason": finish_reason}],
                "usage": normalize_usage(usage)
                if usage
                else {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }
            await response.write(f"data: {json.dumps(final, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode())
        await response.write_eof()
    except ConnectionError:
        _safe_log_info(c.MSG_STREAM_DISCONNECTED.format(model))
    finally:
        await relay.close()
    elapsed = time.monotonic() - started
    _safe_log_info(c.MSG_CHAT.format(model, True, stream_status, elapsed))
    return response


async def handle_completions(request: web.Request) -> web.StreamResponse:
    state = request.app["state"]
    body, error_response = await read_json_body(request)
    if error_response is not None:
        return error_response
    if not str(body.get("model") or "").strip():
        return web.json_response(
            {"error": {"type": "invalid_request", "message": c.ERR_MODEL_REQUIRED}},
            status=400,
        )
    prompt = content_text(body.get("prompt"))
    if not prompt:
        return web.json_response(
            {"error": {"type": "invalid_request", "message": c.ERR_PROMPT_REQUIRED}},
            status=400,
        )
    wants_stream = body.get("stream") is True
    chat_body: dict[str, Any] = {
        "model": body.get("model"),
        "messages": [{"role": "user", "content": prompt}],
    }
    for name in ("max_tokens", "max_completion_tokens", "temperature", "stop", "reasoning_effort"):
        if name in body:
            chat_body[name] = body[name]
    session_id, parent_id, project_id, fork_id = request_session_headers(request)
    request_id = str(request.get("request_id") or "")
    if wants_stream:
        return await stream_completions(
            request, state, chat_body, session_id, parent_id, project_id, fork_id, request_id
        )
    parsed, error_response, _ = await execute_upstream(
        state, chat_body, wants_stream, session_id, parent_id, project_id, fork_id, request_id
    )
    if error_response is not None:
        return error_response
    if parsed is None:
        return web.json_response(
            {"error": {"type": "transport_error", "message": c.ERR_TRANSPORT}},
            status=502,
        )
    model = state.resolve_model(str(body.get("model") or ""))
    return web.json_response(to_text_completion(parsed, model))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="opencode_bridge.py",
        description=f"{c.APP_NAME} {c.APP_VERSION}: OpenAI-compatible local bridge for free OpenCode models",
    )
    parser.add_argument("--port", type=int, default=env_int("OPENCODE_BRIDGE_PORT", c.DEFAULT_PORT))
    parser.add_argument("--api-key", action="append", default=None)
    parser.add_argument("--cors", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument(
        "--all-models",
        action=argparse.BooleanOptionalAction,
        default=False,
    )
    parser.add_argument(
        "--http-client",
        choices=("auto", "wreq", "aiohttp"),
        default="auto",
    )
    parser.add_argument(
        "--upstream-key",
        default=(
            c.OPENCODE_PERSONAL_API_KEY
            or os.environ.get("OPENCODE_PERSONAL_API_KEY")
            or os.environ.get("OPENCODE_BRIDGE_UPSTREAM_KEY")
            or c.OPENCODE_BRIDGE_UPSTREAM_KEY
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=c.DEFAULT_TIMEOUT_SECONDS,
    )
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=c.DEFAULT_CONNECT_TIMEOUT_SECONDS,
    )
    parser.add_argument(
        "--read-timeout",
        type=float,
        default=c.DEFAULT_READ_TIMEOUT_SECONDS,
    )
    parser.add_argument(
        "--metadata-timeout",
        type=float,
        default=c.DEFAULT_METADATA_TIMEOUT_SECONDS,
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=c.DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    )
    parser.add_argument(
        "--first-event-timeout",
        type=float,
        default=env_float("OPENCODE_BRIDGE_FIRST_EVENT_TIMEOUT", c.DEFAULT_FIRST_EVENT_TIMEOUT_SECONDS),
    )
    parser.add_argument(
        "--body-idle-timeout",
        type=float,
        default=env_float("OPENCODE_BRIDGE_BODY_IDLE_TIMEOUT", c.DEFAULT_BODY_IDLE_TIMEOUT_SECONDS),
    )
    parser.add_argument(
        "--max-request-mb",
        type=float,
        default=c.DEFAULT_MAX_REQUEST_MB,
    )
    parser.add_argument(
        "--max-tool-output-chars",
        type=int,
        default=env_int("OPENCODE_BRIDGE_MAX_TOOL_OUTPUT_CHARS", c.DEFAULT_MAX_TOOL_OUTPUT_CHARS),
    )
    parser.add_argument(
        "--clean-tool-html",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    parser.add_argument(
        "--retry-attempts",
        type=int,
        default=c.DEFAULT_RETRY_ATTEMPTS,
    )
    egress_default = collect_egress(
        [
            os.environ.get("OPENCODE_BRIDGE_EGRESS", ""),
        ]
    )
    parser.add_argument(
        "--egress",
        action="append",
        default=egress_default or None,
    )
    parser.add_argument(
        "--egress-cooldown",
        type=float,
        default=c.DEFAULT_EGRESS_COOLDOWN_SECONDS,
    )
    compact_default = str(os.environ.get("OPENCODE_BRIDGE_COMPACT_TOOLS", c.DEFAULT_COMPACT_TOOLS)).strip().lower()
    if compact_default not in (c.COMPACT_TOOLS_AUTO, c.COMPACT_TOOLS_ALWAYS, c.COMPACT_TOOLS_NEVER):
        compact_default = c.DEFAULT_COMPACT_TOOLS
    parser.add_argument(
        "--compact-tools",
        choices=(c.COMPACT_TOOLS_AUTO, c.COMPACT_TOOLS_ALWAYS, c.COMPACT_TOOLS_NEVER),
        default=compact_default,
    )
    parser.add_argument(
        "--tool-repair-attempts",
        type=int,
        default=env_int("OPENCODE_BRIDGE_TOOL_REPAIR_ATTEMPTS", c.DEFAULT_TOOL_REPAIR_ATTEMPTS),
    )
    parser.add_argument(
        "--request-id-header",
        action=argparse.BooleanOptionalAction,
        default=env_bool("OPENCODE_BRIDGE_REQUEST_ID_HEADER", c.DEFAULT_REQUEST_ID_HEADER),
    )
    parser.add_argument(
        "--latest-cli-version",
        action=argparse.BooleanOptionalAction,
        default=env_bool("OPENCODE_BRIDGE_LATEST_CLI_VERSION", c.DEFAULT_LATEST_CLI_VERSION),
    )
    parser.add_argument(
        "--min-output-tokens",
        type=int,
        default=env_int("OPENCODE_BRIDGE_MIN_OUTPUT_TOKENS", c.DEFAULT_MIN_OUTPUT_TOKENS),
    )
    parser.add_argument(
        "--trim-reasoning",
        action=argparse.BooleanOptionalAction,
        default=env_bool("OPENCODE_BRIDGE_TRIM_REASONING", c.DEFAULT_TRIM_REASONING),
    )
    parser.add_argument(
        "--verify-models",
        action=argparse.BooleanOptionalAction,
        default=c.DEFAULT_VERIFY_MODELS,
    )
    parser.add_argument(
        "--models-ttl",
        type=float,
        default=float(c.OPENCODE_BRIDGE_MODELS_TTL),
    )
    parser.add_argument(
        "--verify-concurrency",
        type=int,
        default=int(c.OPENCODE_BRIDGE_VERIFY_CONCURRENCY),
    )
    parser.add_argument(
        "--verify-timeout",
        type=float,
        default=float(c.OPENCODE_BRIDGE_VERIFY_TIMEOUT),
    )
    parser.add_argument(
        "--reasoning-effort",
        default=c.OPENCODE_BRIDGE_REASONING_EFFORT,
    )
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--version", action="version", version=f"{c.APP_NAME} {c.APP_VERSION}")
    args = parser.parse_args(argv)
    mode = str(args.http_client or "auto").strip().lower()
    if mode not in ("auto", "wreq", "aiohttp"):
        raise SystemExit(c.MSG_CLIENT_INVALID.format(args.http_client))
    args.http_client = mode
    if args.port < 0 or args.port > 65535:
        raise SystemExit(c.MSG_PORT_INVALID.format(args.port))
    args.models_ttl = max(0.0, float(args.models_ttl))
    args.verify_concurrency = max(1, int(args.verify_concurrency))
    args.verify_timeout = max(1.0, float(args.verify_timeout))
    args.timeout = max(0.0, float(args.timeout))
    args.connect_timeout = max(0.0, float(args.connect_timeout))
    args.read_timeout = max(0.0, float(args.read_timeout))
    args.metadata_timeout = max(1.0, float(args.metadata_timeout))
    args.heartbeat_interval = max(0.0, float(args.heartbeat_interval))
    args.first_event_timeout = min(c.MAX_FIRST_EVENT_TIMEOUT_SECONDS, max(0.0, float(args.first_event_timeout)))
    args.body_idle_timeout = min(c.MAX_BODY_IDLE_TIMEOUT_SECONDS, max(0.0, float(args.body_idle_timeout)))
    args.max_request_mb = max(1.0, float(args.max_request_mb))
    args.max_tool_output_chars = max(0, int(args.max_tool_output_chars))
    args.retry_attempts = max(1, int(args.retry_attempts))
    args.min_output_tokens = max(1, int(args.min_output_tokens))
    args.egress_cooldown = max(1.0, float(args.egress_cooldown))
    args.compact_tools = str(args.compact_tools or c.DEFAULT_COMPACT_TOOLS).strip().lower()
    args.tool_repair_attempts = min(c.MAX_TOOL_REPAIR_ATTEMPTS, max(0, int(args.tool_repair_attempts)))
    effort = str(args.reasoning_effort or c.OPENCODE_BRIDGE_REASONING_EFFORT).strip().lower()
    if effort not in ("auto", "client", *c.REASONING_EFFORT_VALUES):
        _safe_log_warning(c.MSG_REASONING_EFFORT_INVALID.format(effort))
        effort = c.OPENCODE_BRIDGE_REASONING_EFFORT
    args.reasoning_effort = effort
    return args


def quiet_asyncio_exception(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    error = context.get("exception")
    if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return
    message = str(context.get("message") or "").lower()
    if "connection lost" in message or "connection reset" in message:
        return
    loop.default_exception_handler(context)


async def run_bridge(args: argparse.Namespace, api_keys: list[str], default_api_key: bool = False) -> None:
    _safe_log_info(c.MSG_SEPARATOR)
    state = BridgeState(args, api_keys, default_api_key)
    if default_api_key and c.BIND_HOST not in ("127.0.0.1", "::1", "localhost"):
        _safe_log_warning(c.MSG_SECURITY_PUBLIC_REMOTE_BIND.format(c.BIND_HOST))
    await state.start_transport()
    try:
        _safe_log_info(c.MSG_STARTUP.format(c.APP_NAME, c.APP_VERSION))
        await state.refresh_metadata(verify=False)
        app = web.Application(
            middlewares=[log_middleware, cors_middleware, auth_middleware],
            client_max_size=state.max_request_bytes,
        )
        app["state"] = state
        app.router.add_get("/", handle_root)
        app.router.add_get("/health", handle_health)
        app.router.add_get("/v1/models", handle_models)
        app.router.add_post("/v1/chat/completions", handle_chat)
        app.router.add_post("/v1/completions", handle_completions)
        app.router.add_route("OPTIONS", "/{tail:.*}", handle_options)
        runner = web.AppRunner(app, access_log=None)
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(quiet_asyncio_exception)
        for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if sig is None:
                continue
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, RuntimeError, ValueError, AttributeError):
                pass
        version_task = asyncio.create_task(state.version_refresh_loop())
        models_task = asyncio.create_task(state.startup_models_loop())
        try:
            await runner.setup()
            site = web.TCPSite(runner, c.BIND_HOST, args.port, backlog=256, reuse_address=True)
            await site.start()
            startup_wait = asyncio.create_task(state.startup_models_done.wait())
            stop_wait = asyncio.create_task(stop_event.wait())
            try:
                await asyncio.wait((startup_wait, stop_wait), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for waiter in (startup_wait, stop_wait):
                    if not waiter.done():
                        waiter.cancel()
                await asyncio.gather(startup_wait, stop_wait, return_exceptions=True)
            if state.startup_models_done.is_set():
                remote_host = local_ip_address()
                _safe_log_info(c.MSG_SEPARATOR)
                _safe_log_info(c.MSG_BASE_URL_LOCAL.format(args.port))
                if remote_host:
                    _safe_log_info(c.MSG_BASE_URL_REMOTE.format(remote_host, args.port))
                else:
                    _safe_log_warning(c.MSG_BASE_URL_REMOTE_UNAVAILABLE)
                _safe_log_info(c.MSG_API_KEY.format(", ".join(api_keys)), redact=False)
                _safe_log_info(c.MSG_SEPARATOR)
            await stop_event.wait()
        finally:
            _safe_log_info(c.MSG_SHUTDOWN)
            for task in (version_task, models_task):
                task.cancel()
            await asyncio.gather(version_task, models_task, return_exceptions=True)
            await runner.cleanup()
    finally:
        await state.close_transport()


def main(argv: list[str] | None = None) -> int:
    global _DEBUG
    env_path = os.path.join(BASE_DIR, ".env")
    if os.path.isfile(env_path):
        load_dotenv(env_path)
        secure_file(env_path)
    args = parse_args(argv)
    _DEBUG = bool(args.debug)
    api_keys = collect_api_keys(
        [
            *(args.api_key or []),
            os.environ.get("OPENCODE_BRIDGE_API_KEY", ""),
        ]
    )
    default_api_key = not api_keys
    if default_api_key:
        api_keys = [c.DEFAULT_API_KEY]
    try:
        asyncio.run(run_bridge(args, api_keys, default_api_key))
    except KeyboardInterrupt:
        return 0
    except InvalidUpstreamKey as error:
        _safe_log_error(str(error))
        return 1
    except (RuntimeError, OSError) as error:
        _safe_log_error(c.MSG_UNEXPECTED.format(error))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
