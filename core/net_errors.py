from __future__ import annotations

import errno
import importlib
import socket
from typing import Any

_aiohttp_module_cache: Any = None

_STANDARD_NETWORK_ERRNOS = frozenset(
    value
    for name in (
        "EADDRNOTAVAIL",
        "ECONNABORTED",
        "ECONNREFUSED",
        "ECONNRESET",
        "EHOSTDOWN",
        "EHOSTUNREACH",
        "ENETDOWN",
        "ENETRESET",
        "ENETUNREACH",
        "EPIPE",
        "ETIMEDOUT",
    )
    if isinstance(value := getattr(errno, name, None), int)
)

_WINDOWS_NETWORK_ERRNOS = frozenset(
    {
        10050,
        10051,
        10052,
        10053,
        10054,
        10055,
        10056,
        10057,
        10058,
        10060,
        10061,
        10064,
        10065,
        11001,
        11002,
        11003,
        11004,
    }
)

_NETWORK_EXC_NAME_MARKERS = (
    "connect",
    "dns",
    "network",
    "resolution",
    "socket",
    "timeout",
    "transport",
    "unreachable",
)

_NETWORK_TEXT_MARKERS = (
    "all connection attempts failed",
    "broken pipe",
    "cannot connect",
    "clientconnectorerror",
    "clientoserror",
    "connect call failed",
    "connect error",
    "connect timeout",
    "connecterror",
    "connection aborted",
    "connection attempt failed",
    "connection closed",
    "connection lost",
    "connection refused",
    "connection reset",
    "connectionerror",
    "dns error",
    "dnserror",
    "eof occurred in violation of protocol",
    "error sending request",
    "failed to lookup address information",
    "gaierror",
    "getaddrinfo",
    "host is unreachable",
    "host unreachable",
    "name or service not known",
    "name resolution",
    "network is down",
    "network is unreachable",
    "network unreachable",
    "networkerror",
    "no route to host",
    "nodename nor servname",
    "read timeout",
    "server closed the connection",
    "server disconnected",
    "serverdisconnectederror",
    "temporary failure in name resolution",
    "timed out",
    "timeouterror",
    "unexpected eof",
    "write timeout",
)


def _aiohttp_module() -> Any:
    global _aiohttp_module_cache
    if _aiohttp_module_cache is not None:
        return _aiohttp_module_cache
    try:
        module = importlib.import_module("aiohttp")
    except ImportError:
        return None
    _aiohttp_module_cache = module
    return module


def _aiohttp_error_types(*names: str) -> tuple[type[BaseException], ...]:
    module = _aiohttp_module()
    if module is None:
        return ()
    error_types: list[type[BaseException]] = []
    for name in names:
        error_type = getattr(module, name, None)
        if isinstance(error_type, type) and issubclass(error_type, BaseException):
            error_types.append(error_type)
    return tuple(error_types)


def is_network_error_text(text: str | None) -> bool:
    if not text:
        return False
    try:
        low = str(text).lower()
    except (ValueError, TypeError, UnicodeError):
        return False
    return any(marker in low for marker in _NETWORK_TEXT_MARKERS)


def is_network_error(exc: BaseException | None) -> bool:
    if exc is None:
        return False
    if isinstance(exc, _aiohttp_error_types("ClientResponseError")):
        return False
    if isinstance(
        exc,
        _aiohttp_error_types(
            "ClientSSLError",
            "ClientConnectorCertificateError",
            "ServerFingerprintMismatch",
        ),
    ):
        return False
    if isinstance(exc, _aiohttp_error_types("InvalidURL", "TooManyRedirects", "ContentTypeError")):
        return False
    if isinstance(exc, _aiohttp_error_types("ClientConnectionError", "ClientPayloadError", "ServerTimeoutError")):
        return True
    if isinstance(exc, _aiohttp_error_types("ClientError")):
        return True
    if isinstance(exc, (TimeoutError, ConnectionError, socket.gaierror)):
        return True
    name = type(exc).__name__.lower()
    if any(marker in name for marker in _NETWORK_EXC_NAME_MARKERS):
        return True
    if isinstance(exc, OSError):
        code = getattr(exc, "winerror", None)
        if not isinstance(code, int):
            code = getattr(exc, "errno", None)
        if isinstance(code, int) and (code in _STANDARD_NETWORK_ERRNOS or code in _WINDOWS_NETWORK_ERRNOS):
            return True
    try:
        text = str(exc)
    except (ValueError, TypeError, UnicodeError):
        return False
    return is_network_error_text(text)
