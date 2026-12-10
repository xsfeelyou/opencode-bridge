from __future__ import annotations

import hashlib
import random
import time
import urllib.parse
from dataclasses import dataclass, field

from core import constants as c

DIRECT_ID = "direct"
SUPPORTED_SCHEMES = ("http", "https", "socks", "socks4", "socks4a", "socks5", "socks5h")


@dataclass
class EgressEntry:
    id: str
    url: str = field(repr=False)


@dataclass
class EgressSlot:
    entry: EgressEntry
    cooling_until: float = 0.0
    failures: int = 0
    last_code: str = ""
    avoided_until: float = 0.0


class EgressCoolingError(RuntimeError):
    def __init__(self, wait_seconds: float) -> None:
        wait = max(1.0, float(wait_seconds))
        self.wait_seconds = wait
        super().__init__(c.MSG_EGRESS_COOLING.format(wait))


def redact_url(url: str) -> str:
    if not str(url or "").strip():
        return c.MSG_EGRESS_DIRECT_LABEL
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
        host = parsed.hostname or ""
    except ValueError:
        return c.MSG_EGRESS_INVALID_LABEL
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port_text = f":{port}" if port else ""
    return f"{parsed.scheme}://{host}{port_text}"


def normalize_entry(raw: str) -> tuple[EgressEntry | None, str]:
    text = str(raw or "").strip()
    if not text or text.lower() in ("direct", "none"):
        return EgressEntry(DIRECT_ID, ""), ""
    if "://" not in text:
        text = f"http://{text}"
    try:
        parsed = urllib.parse.urlsplit(text)
        port = parsed.port
    except ValueError:
        return None, c.MSG_EGRESS_INVALID_URL
    scheme = parsed.scheme.lower()
    scheme = "socks5h" if scheme == "socks" else scheme
    if scheme not in SUPPORTED_SCHEMES:
        return None, c.MSG_EGRESS_UNSUPPORTED
    if not parsed.hostname:
        return None, c.MSG_EGRESS_NO_HOST
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None, c.MSG_EGRESS_PATH_REJECTED
    username = parsed.username
    password = parsed.password
    if username is not None or password is not None:
        if password is not None and username is None:
            return None, c.MSG_EGRESS_BAD_CREDENTIALS
        if scheme in ("socks4", "socks4a") and password is not None:
            return None, c.MSG_EGRESS_SOCKS4_PASSWORD
        for value in (username, password):
            if value is None:
                continue
            decoded = urllib.parse.unquote(value)
            if "\x00" in decoded or len(decoded.encode("utf-8", "surrogatepass")) > 255:
                return None, c.MSG_EGRESS_BAD_CREDENTIALS
    host = parsed.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    default_port = 1080 if scheme.startswith("socks") else 443 if scheme == "https" else 80
    if port is None:
        port = default_port
    userinfo = ""
    if username is not None:
        userinfo = username
        if password is not None:
            userinfo = f"{userinfo}:{password}"
        userinfo = f"{userinfo}@"
    authority = f"{userinfo}{host}"
    if port != default_port or scheme.startswith("socks"):
        authority = f"{authority}:{port}"
    canonical = f"{scheme}://{authority}"
    digest = hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    entry_id = f"egress:{host}:{port}#{digest}"
    return EgressEntry(entry_id, canonical), ""


class EgressPool:
    def __init__(
        self,
        raw_entries: list[str] | tuple[str, ...] | None = None,
        cooldown_seconds: float = c.DEFAULT_EGRESS_COOLDOWN_SECONDS,
        max_cooldown_seconds: float = c.DEFAULT_EGRESS_MAX_COOLDOWN_SECONDS,
        avoid_seconds: float = c.EGRESS_AVOID_SECONDS,
    ) -> None:
        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self.max_cooldown_seconds = max(self.cooldown_seconds, float(max_cooldown_seconds))
        self.avoid_seconds = max(0.0, float(avoid_seconds))
        self.slots: list[EgressSlot] = []
        self.rejected: list[tuple[str, str]] = []
        self.replace(list(raw_entries or []))

    def replace(self, raw_entries: list[str]) -> None:
        entries: list[EgressEntry] = []
        rejected: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw in raw_entries:
            entry, reason = normalize_entry(raw)
            if entry is None:
                rejected.append((str(raw), reason))
                continue
            if entry.id in seen:
                continue
            seen.add(entry.id)
            entries.append(entry)
        if not entries:
            entries = [EgressEntry(DIRECT_ID, "")]
        previous = {slot.entry.id: slot for slot in self.slots}
        self.slots = [previous.get(entry.id) or EgressSlot(entry) for entry in entries]
        self.rejected = rejected

    def __len__(self) -> int:
        return len(self.slots)

    def display(self, index: int) -> str:
        if index < 0 or index >= len(self.slots):
            return c.MSG_EGRESS_INVALID_LABEL
        return redact_url(self.slots[index].entry.url)

    def entry(self, index: int) -> EgressEntry | None:
        if index < 0 or index >= len(self.slots):
            return None
        return self.slots[index].entry

    def index_of(self, entry_id: str) -> int:
        for index, slot in enumerate(self.slots):
            if slot.entry.id == entry_id:
                return index
        return -1

    def acquire(self, excluded: set[str] | None = None) -> int | None:
        blocked = excluded or set()
        now = time.monotonic()
        fallback: int | None = None
        for index, slot in enumerate(self.slots):
            if slot.entry.id in blocked or slot.cooling_until > now:
                continue
            if slot.avoided_until > now:
                if fallback is None:
                    fallback = index
                continue
            return index
        return fallback

    def ready(self) -> list[tuple[int, EgressEntry]]:
        candidates: list[tuple[int, EgressEntry]] = []
        excluded: set[str] = set()
        while True:
            index = self.acquire(excluded)
            if index is None:
                break
            entry = self.entry(index)
            if entry is None:
                break
            excluded.add(entry.id)
            candidates.append((index, entry))
        return candidates

    def has_ready(self) -> bool:
        now = time.monotonic()
        return any(slot.cooling_until <= now and slot.avoided_until <= now for slot in self.slots)

    def has_ready_except(self, index: int) -> bool:
        now = time.monotonic()
        return any(
            position != index and slot.cooling_until <= now and slot.avoided_until <= now
            for position, slot in enumerate(self.slots)
        )

    def avoid(self, index: int, seconds: float | None = None) -> float:
        if index < 0 or index >= len(self.slots):
            return 0.0
        delay = self.avoid_seconds if seconds is None else max(0.0, float(seconds))
        if delay <= 0:
            return 0.0
        slot = self.slots[index]
        slot.avoided_until = max(slot.avoided_until, time.monotonic() + delay)
        return delay

    def succeeded(self, index: int) -> None:
        if index < 0 or index >= len(self.slots):
            return
        slot = self.slots[index]
        if slot.cooling_until > time.monotonic():
            return
        slot.failures = 0
        slot.last_code = ""
        slot.avoided_until = 0.0

    def failed(self, index: int, code: str = "") -> float:
        if index < 0 or index >= len(self.slots):
            return 0.0
        slot = self.slots[index]
        slot.failures += 1
        slot.last_code = str(code)[:64]
        base = min(c.EGRESS_TRANSPORT_COOLDOWN_SECONDS, self.cooldown_seconds)
        delay = min(self.max_cooldown_seconds, base * random.uniform(0.85, 1.15))
        slot.cooling_until = max(slot.cooling_until, time.monotonic() + delay)
        return delay

    def rate_limited(
        self,
        index: int,
        retry_after_seconds: float | None = None,
    ) -> float:
        if index < 0 or index >= len(self.slots):
            return 0.0
        slot = self.slots[index]
        slot.failures += 1
        slot.last_code = "429"
        if retry_after_seconds is not None and retry_after_seconds > 0:
            delay = min(float(retry_after_seconds), c.SERVER_RETRY_AFTER_CAP_SECONDS)
        else:
            base = max(c.DEFAULT_EGRESS_COOLDOWN_SECONDS, self.cooldown_seconds)
            delay = min(self.max_cooldown_seconds, base * (2 ** min(slot.failures - 1, 16)))
            delay = min(self.max_cooldown_seconds, delay * (1.0 + 0.2 * random.random()))
        slot.cooling_until = max(slot.cooling_until, time.monotonic() + delay)
        return delay

    def wait_seconds(self) -> float:
        now = time.monotonic()
        if not self.slots:
            return 0.0
        waits = [max(slot.cooling_until, slot.avoided_until) - now for slot in self.slots]
        return max(0.0, min(waits))

    def health(self) -> list[dict[str, object]]:
        now = time.monotonic()
        result: list[dict[str, object]] = []
        for slot in self.slots:
            cooling = slot.cooling_until > now
            avoiding = slot.avoided_until > now
            state = "cooling" if cooling else "avoiding" if avoiding else "ready"
            item: dict[str, object] = {
                "id": slot.entry.id,
                "egress": redact_url(slot.entry.url),
                "state": state,
                "failures": slot.failures,
            }
            if cooling:
                item["cooling_for"] = round(slot.cooling_until - now, 1)
            if slot.avoided_until > now:
                item["avoiding_for"] = round(slot.avoided_until - now, 1)
            if slot.last_code:
                item["last_code"] = slot.last_code
            result.append(item)
        return result
