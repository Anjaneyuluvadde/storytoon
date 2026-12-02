import socket
from typing import Literal
from urllib.parse import urlparse

from app.config import Settings

HealthState = Literal["ok", "unavailable", "not_configured"]


def _parse_host_port(url: str, default_port: int) -> tuple[str, int] | None:
    """Extract (host, port) from a connection URL, or None if invalid."""
    parsed = urlparse(url.strip())
    if not parsed.scheme or not parsed.hostname:
        return None
    try:
        port = parsed.port or default_port
    except ValueError:
        return None
    return parsed.hostname, port


def probe_database(database_url: str | None, timeout_sec: float = 1.0) -> HealthState:
    """Check whether the configured Postgres database TCP endpoint is reachable."""
    if not database_url or not database_url.strip():
        return "not_configured"
    target = _parse_host_port(database_url, default_port=5432)
    if target is None:
        return "unavailable"
    host, port = target
    try:
        with socket.create_connection((host, port), timeout=timeout_sec):
            return "ok"
    except OSError:
        return "unavailable"


def probe_redis(redis_url: str | None, timeout_sec: float = 1.0) -> HealthState:
    """Check whether the configured Redis instance responds to PING."""
    if not redis_url or not redis_url.strip():
        return "not_configured"
    target = _parse_host_port(redis_url, default_port=6379)
    if target is None:
        return "unavailable"
    host, port = target
    try:
        with socket.create_connection((host, port), timeout=timeout_sec) as conn:
            conn.settimeout(timeout_sec)
            conn.sendall(b"*1\r\n$4\r\nPING\r\n")
            reply = conn.recv(64)
            return "ok" if reply.startswith(b"+PONG") else "unavailable"
    except OSError:
        return "unavailable"


def check_health(settings: Settings) -> dict[str, HealthState]:
    """Return non-crashing health statuses for the app, database, and Redis."""
    return {
        "app": "ok",
        "database": probe_database(settings.database_url),
        "redis": probe_redis(settings.redis_url),
    }
