"""Cloud HTTP security policy: __Host- cookies, CSRF, strict Host/Origin, CSP, and caps."""

from __future__ import annotations

from dataclasses import dataclass
import hmac
from typing import Mapping
from urllib.parse import urlsplit

SESSION_COOKIE = "__Host-ai_earn_session"
CSRF_COOKIE = "ai_earn_csrf"
MAX_BODY = 16 * 1024
MAX_IMPORT_BODY = 1_048_576
SESSION_MAX_AGE = 30 * 60

CSP_HEADER = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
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


def _normalize_origin(raw: str, *, require_https: bool) -> str:
    value = raw.strip()
    if not value or value == "*" or any(c in value for c in "\r\n "):
        raise CloudSecurityError("Wildcard or malformed origin is not allowed in AI_EARN_ALLOWED_ORIGINS.")
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc or parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise CloudSecurityError("Origin must be a bare scheme://host[:port] URL.")
    if require_https and parts.scheme != "https":
        raise CloudSecurityError("Production AI_EARN_ALLOWED_ORIGINS entries must use https://.")
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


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
        if not origin_header or any(c in origin_header for c in "\r\n "):
            return False
        return origin_header.strip().lower() in self.allowed_origins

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
