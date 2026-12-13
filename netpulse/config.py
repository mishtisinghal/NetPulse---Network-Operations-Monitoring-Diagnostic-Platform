"""Environment settings and the operator's fixed target list."""

from dataclasses import dataclass
from functools import lru_cache
import ipaddress
import json
import math
import os
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ServiceTarget:
    id: str
    name: str
    host: str
    port: int
    url: str


@dataclass(frozen=True)
class Settings:
    database_url: str
    demo_mode: bool
    targets: tuple[ServiceTarget, ...]
    timeout_seconds: float
    interval_seconds: int
    retention_days: int
    slow_ms: float


DEMO_TARGETS = (
    ServiceTarget("gateway", "API Gateway", "gateway.demo.invalid", 443, "https://gateway.demo.invalid/health"),
    ServiceTarget("payments", "Payments API", "payments.demo.invalid", 443, "https://payments.demo.invalid/health"),
    ServiceTarget("catalog", "Service Catalog", "catalog.demo.invalid", 443, "https://catalog.demo.invalid/health"),
    ServiceTarget("status", "Status API", "status.demo.invalid", 443, "https://status.demo.invalid/health"),
)
SERVICE_ID = r"[a-z][a-z0-9-]{0,39}"
HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


def parse_target(entry: object) -> ServiceTarget:
    if not isinstance(entry, dict) or set(entry) != {"id", "name", "url"}:
        raise ValueError("Each target needs exactly id, name, and url")
    target_id, name, url = (entry[key] for key in ("id", "name", "url"))
    if not isinstance(target_id, str) or not re.fullmatch(SERVICE_ID, target_id):
        raise ValueError("Target IDs must start with a letter and use lowercase letters, digits or hyphens")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 70 or not name.isprintable():
        raise ValueError("Target names must contain 1 to 70 printable characters")
    if not isinstance(url, str) or not 1 <= len(url) <= 1024 or not url.isascii():
        raise ValueError("Target URL must be an ASCII URL of up to 1024 characters")
    if any(ord(char) <= 32 or ord(char) == 127 for char in url) or any(char in url for char in "\\?#"):
        raise ValueError("Target URL cannot contain whitespace, controls, backslashes, query strings or fragments")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
        if parts.scheme not in {"http", "https"} or not host or parts.username is not None or port == 0:
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if len(host) > 253 or not all(HOST_LABEL.fullmatch(label) for label in host.rstrip(".").split(".")):
                raise ValueError from None
        return ServiceTarget(target_id, name.strip(), host, port or (443 if parts.scheme == "https" else 80), url)
    except ValueError:
        raise ValueError("Use an HTTP or HTTPS target URL with a valid host and optional port") from None


def number(name: str, default: str, convert, lower: float, upper: float):
    try:
        value = convert(os.getenv(name, default))
        if math.isfinite(value) and lower <= value <= upper:
            return value
    except (ValueError, OverflowError):
        pass
    raise ValueError(f"{name} must be between {lower} and {upper}")


@lru_cache
def get_settings() -> Settings:
    database_url = os.getenv("NETPULSE_DATABASE_URL", "")
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ValueError("Set NETPULSE_DATABASE_URL to a PostgreSQL connection URI")
    mode = os.getenv("NETPULSE_DEMO_MODE", "true").strip().lower()
    if mode not in {"true", "false"}:
        raise ValueError("NETPULSE_DEMO_MODE must be true or false")
    demo_mode = mode == "true"
    targets = DEMO_TARGETS
    if not demo_mode:
        raw = os.getenv("NETPULSE_TARGETS_JSON", "")
        if len(raw) > 25000:
            raise ValueError("Target configuration exceeds 25,000 characters")
        try:
            entries = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError("Set NETPULSE_TARGETS_JSON to a JSON array of targets") from None
        if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
            raise ValueError("Configure between 1 and 20 targets")
        targets = tuple(parse_target(entry) for entry in entries)
        if len({target.id for target in targets}) != len(targets):
            raise ValueError("Target IDs must be unique")
    return Settings(
        database_url=database_url,
        demo_mode=demo_mode,
        targets=targets,
        timeout_seconds=number("NETPULSE_TIMEOUT_SECONDS", "4", float, 0.5, 10),
        interval_seconds=number("NETPULSE_INTERVAL_SECONDS", "60", int, 30, 3600),
        retention_days=number("NETPULSE_RETENTION_DAYS", "14", int, 7, 90),
        slow_ms=number("NETPULSE_SLOW_MS", "500", float, 1, 60000),
    )
