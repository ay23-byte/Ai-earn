"""Cloud HTTP security policy: __Host- cookies, CSRF, strict Host/Origin, CSP, and caps."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import hmac
import math
import threading
import time
from typing import Callable, Mapping
from urllib.parse import urlsplit

SESSION_COOKIE = "__Host-ai_earn_session"
CSRF_COOKIE = "ai_earn_csrf"
MAX_BODY = 16 * 1024
MAX_SPECIFICATION_BODY = 128 * 1024
MAX_IMPORT_BODY = 1_048_576
MAX_DEVELOPMENT_BODY = 8 * 1024 * 1024
SESSION_MAX_AGE = 30 * 60

CSP_HEADER = (
    "default-src 'none'; "
    "script-src 'self' 'sha256-VZtLCmPCmfP1J9sUcgWhe64zNyMCoHu9QvcvpyBkTWE='; "
    "style-src 'self' 'sha256-ExLjijXKEdYrz92TpOmCa6bGTMSAQJz3rqzpEm4u34c='; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "frame-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)

SECURITY_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": CSP_HEADER,
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
}


class CloudSecurityError(ValueError):
    """Raised on invalid Cloud API security allowlist configuration."""


def safe_equal(left: str, right: str) -> bool:
    return bool(left and right and hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8")))


def _normalize_host(raw: str) -> str:
    value = raw.strip().lower()
    if not value or "*" in value or any(c in value for c in "\r\n/@ "):
        raise CloudSecurityError("Invalid host in AI_EARN_ALLOWED_HOSTS.")
    return value


def _canonical_origin(raw: str) -> str | None:
    value = raw.strip()
    if not value or value == "*" or any(c in value for c in "\r\n "):
        return None
    parts = urlsplit(value)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.netloc or parts.path not in {"", "/"} or parts.query or parts.fragment:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    hostname = (parts.hostname or "").lower()
    if not hostname:
        return None
    host_fmt = f"[{hostname}]" if ":" in hostname else hostname
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return f"{scheme}://{host_fmt}"
    return f"{scheme}://{host_fmt}:{port}"


def _normalize_origin(raw: str, *, require_https: bool) -> str:
    canonical = _canonical_origin(raw)
    if canonical is None:
        raise CloudSecurityError("Origin must be a bare scheme://host[:port] URL.")
    if require_https and not canonical.startswith("https://"):
        raise CloudSecurityError("Production AI_EARN_ALLOWED_ORIGINS entries must use https://.")
    return canonical


@dataclass(frozen=True)
class CloudSecurityConfig:
    """Validated Host and Origin allowlists for the Cloud API."""

    allowed_hosts: frozenset[str]
    allowed_origins: frozenset[str]
    require_https_cookies: bool = True
    local_agents_enabled: bool = True

    @property
    def session_cookie_name(self) -> str:
        return SESSION_COOKIE if self.require_https_cookies else "ai_earn_session"

    def host_allowed(self, host_header: str) -> bool:
        if not host_header or any(c in host_header for c in "\r\n/@ "):
            return False
        raw = host_header.strip().lower()
        if raw in self.allowed_hosts:
            return True
        # Also allow bare hostname match when host header carries an explicit port (e.g. example.com:443)
        if raw.startswith("[") and "]" in raw:
            hostname = raw[1 : raw.index("]")]
        elif raw.count(":") == 1:
            hostname = raw.rsplit(":", 1)[0]
        else:
            hostname = raw
        return hostname in self.allowed_hosts

    def origin_allowed(self, origin_header: str) -> bool:
        canonical = _canonical_origin(origin_header)
        if canonical is None:
            return False
        return canonical in self.allowed_origins

    def csrf_valid(self, cookie_value: str, header_value: str) -> bool:
        return safe_equal(cookie_value, header_value)


def load_cloud_security_config(environ: Mapping[str, str]) -> CloudSecurityConfig:
    """Load fail-closed Cloud API Host/Origin allowlists from environment variables."""
    env_name = environ.get("AI_EARN_ENV", "development")
    is_prod = env_name == "production"

    raw_hosts = environ.get("AI_EARN_ALLOWED_HOSTS", "").strip()
    if raw_hosts:
        hosts = frozenset(_normalize_host(item) for item in raw_hosts.split(",") if item.strip())
    elif is_prod:
        raise CloudSecurityError("AI_EARN_ALLOWED_HOSTS must be explicitly set in production.")
    else:
        hosts = frozenset({"127.0.0.1", "localhost", "testserver"})

    raw_origins = environ.get("AI_EARN_ALLOWED_ORIGINS", "").strip()
    if raw_origins:
        origins = frozenset(
            _normalize_origin(item, require_https=is_prod) for item in raw_origins.split(",") if item.strip()
        )
    elif is_prod:
        raise CloudSecurityError("AI_EARN_ALLOWED_ORIGINS must be explicitly set in production.")
    else:
        origins = frozenset(
            {
                "https://127.0.0.1",
                "https://localhost",
                "https://testserver",
                "http://127.0.0.1",
                "http://localhost",
                "http://testserver",
                "http://127.0.0.1:8000",
                "http://localhost:8000",
                "https://127.0.0.1:8000",
                "https://localhost:8000",
            }
        )

    if not hosts or not origins:
        raise CloudSecurityError("Allowed hosts and origins must not be empty.")
    allow_insecure_cookies = environ.get("AI_EARN_ALLOW_INSECURE_HTTP_COOKIES", "").strip() == "1"
    if is_prod and allow_insecure_cookies:
        raise CloudSecurityError("AI_EARN_ALLOW_INSECURE_HTTP_COOKIES cannot be enabled in production.")
    raw_agents = environ.get("AI_EARN_LOCAL_AGENTS_ENABLED", "1").strip().lower()
    local_agents_enabled = raw_agents not in {"0", "false", "off", "no"}
    return CloudSecurityConfig(
        allowed_hosts=hosts,
        allowed_origins=origins,
        require_https_cookies=not allow_insecure_cookies,
        local_agents_enabled=local_agents_enabled,
    )


class SlidingWindowRateLimiter:
    """Bounded, thread-safe in-memory sliding-window rate limiter."""

    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        max_keys: int = 4096,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1.")
        if window_seconds <= 0.0:
            raise ValueError("window_seconds must be > 0.")
        if max_keys < 1:
            raise ValueError("max_keys must be >= 1.")
        self._max_requests = int(max_requests)
        self._window_seconds = float(window_seconds)
        self._max_keys = int(max_keys)
        self._clock = clock if clock is not None else time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    @property
    def max_keys(self) -> int:
        return self._max_keys

    def tracked_keys(self) -> int:
        with self._lock:
            return len(self._buckets)

    def allow(self, key: str, *, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) for key at the current timestamp."""
        ts = self._clock() if now is None else float(now)
        cutoff = ts - self._window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is not None:
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if not bucket:
                    self._buckets.pop(key, None)
                    bucket = None

            if bucket is not None and len(bucket) >= self._max_requests:
                retry_after = max(1, math.ceil((bucket[0] + self._window_seconds) - ts))
                return False, retry_after

            if bucket is None:
                if len(self._buckets) >= self._max_keys:
                    expired = [
                        k
                        for k, q in self._buckets.items()
                        if not q or q[-1] <= cutoff
                    ]
                    for k in expired:
                        self._buckets.pop(k, None)
                if len(self._buckets) >= self._max_keys:
                    oldest_key = next(iter(self._buckets))
                    self._buckets.pop(oldest_key, None)
                bucket = deque()
                self._buckets[key] = bucket
            else:
                # Refresh insertion order on active key
                self._buckets.pop(key, None)
                self._buckets[key] = bucket

            bucket.append(ts)
            return True, 0


_ALLOWED_PILOT_MODES: frozenset[str] = frozenset({"off", "invite_only", "closed"})
PILOT_INVITE_MIN_LEN = 12
PILOT_INVITE_MAX_LEN = 128
PILOT_MAX_USERS_LIMIT = 10_000


@dataclass(frozen=True)
class PilotAccessConfig:
    """Controlled pilot onboarding policy for Cloud API registration."""

    mode: str = "off"
    invite_codes: frozenset[str] = frozenset()
    max_users: int | None = None

    @property
    def invite_required(self) -> bool:
        return self.mode == "invite_only"

    @property
    def registration_open(self) -> bool:
        return self.mode != "closed"

    def invite_code_valid(self, presented: str) -> bool:
        if not isinstance(presented, str) or not self.invite_codes:
            return False
        candidate = presented.strip()
        if not (PILOT_INVITE_MIN_LEN <= len(candidate) <= PILOT_INVITE_MAX_LEN):
            return False
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in candidate):
            return False
        matched = False
        for expected in self.invite_codes:
            if safe_equal(candidate, expected):
                matched = True
        return matched


def load_pilot_access_config(environ: Mapping[str, str]) -> PilotAccessConfig:
    """Load fail-closed controlled pilot registration policy from environment."""
    raw_mode = environ.get("AI_EARN_PILOT_MODE", "").strip().lower()
    mode = raw_mode if raw_mode else "off"
    if mode not in _ALLOWED_PILOT_MODES:
        raise CloudSecurityError(
            "AI_EARN_PILOT_MODE must be one of: off, invite_only, closed."
        )

    raw_codes = environ.get("AI_EARN_PILOT_INVITE_CODES", "").strip()
    codes: set[str] = set()
    if raw_codes:
        for item in raw_codes.split(","):
            code = item.strip()
            if not code:
                continue
            if not (PILOT_INVITE_MIN_LEN <= len(code) <= PILOT_INVITE_MAX_LEN):
                raise CloudSecurityError(
                    "Each AI_EARN_PILOT_INVITE_CODES entry must be 12..128 characters."
                )
            if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in code):
                raise CloudSecurityError(
                    "AI_EARN_PILOT_INVITE_CODES entries must not contain whitespace or control characters."
                )
            codes.add(code)

    if mode == "invite_only" and not codes:
        raise CloudSecurityError(
            "AI_EARN_PILOT_INVITE_CODES must be set when AI_EARN_PILOT_MODE=invite_only."
        )

    raw_max = environ.get("AI_EARN_PILOT_MAX_USERS", "").strip()
    max_users: int | None = None
    if raw_max:
        try:
            parsed = int(raw_max)
        except ValueError as exc:
            raise CloudSecurityError("AI_EARN_PILOT_MAX_USERS must be an integer.") from exc
        if not (1 <= parsed <= PILOT_MAX_USERS_LIMIT):
            raise CloudSecurityError(
                f"AI_EARN_PILOT_MAX_USERS must be between 1 and {PILOT_MAX_USERS_LIMIT}."
            )
        max_users = parsed

    return PilotAccessConfig(
        mode=mode,
        invite_codes=frozenset(codes),
        max_users=max_users,
    )
