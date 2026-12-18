"""Bounded, proxy-independent HTTP helpers for operator-run staging drills.

This module is intentionally separate from ``ai_earn.connectors.safe_http``:
staging rehearsals must reach explicitly configured Docker service names and
loopback servers, including private HTTP endpoints in a disposable stack. These
functions are not a safe transport for application/runtime traffic or
untrusted URLs. They disable ambient proxies and automatic redirects, validate
base/origin syntax, and bound response bodies; operators must supply a trusted,
disposable staging endpoint and must not point these drills at production.
"""

from __future__ import annotations

from http.cookiejar import CookieJar
import ipaddress
import json
from typing import Any
from urllib.error import HTTPError
from urllib.parse import SplitResult, urlsplit
from urllib.request import (
    HTTPCookieProcessor,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

MAX_STAGING_URL_LENGTH = 2048
MAX_STAGING_JSON_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_STAGING_BINARY_RESPONSE_BYTES = 12 * 1024 * 1024
_LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain"})


class StagingHTTPError(ValueError):
    """A staging URL or response violated the local rehearsal transport policy."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        # Let urllib surface the 3xx as HTTPError. In particular, do not forward
        # a Cookie or Authorization header to a different host.
        return None


def build_staging_opener(cookie_jar: CookieJar | None = None) -> Any:
    """Create an opener that ignores proxy env vars and never follows redirects."""
    return build_opener(
        ProxyHandler({}),
        _NoRedirectHandler(),
        HTTPCookieProcessor(cookie_jar if cookie_jar is not None else CookieJar()),
    )


def _split_staging_url(value: str, *, label: str, allow_path: bool) -> tuple[SplitResult, str]:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_STAGING_URL_LENGTH:
        raise StagingHTTPError(f"{label} must be a non-empty URL no longer than {MAX_STAGING_URL_LENGTH} characters.")
    if any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in value):
        raise StagingHTTPError(f"{label} must not contain whitespace or control characters.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise StagingHTTPError(f"{label} has an invalid host or port.") from exc
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise StagingHTTPError(f"{label} must use HTTP or HTTPS.")
    if parsed.username is not None or parsed.password is not None:
        raise StagingHTTPError(f"{label} must not embed credentials.")
    host = parsed.hostname
    if not host or "%" in host:
        raise StagingHTTPError(f"{label} must have a valid hostname without a zone identifier.")
    try:
        host_ascii = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise StagingHTTPError(f"{label} has an invalid hostname.") from exc
    if not host_ascii:
        raise StagingHTTPError(f"{label} must have a valid hostname.")
    if port is not None and not 1 <= port <= 65535:
        raise StagingHTTPError(f"{label} port must be between 1 and 65535.")
    if parsed.query or parsed.fragment:
        raise StagingHTTPError(f"{label} must not include a query string or fragment.")
    if not allow_path and parsed.path not in {"", "/"}:
        raise StagingHTTPError(f"{label} must be an origin without a path.")

    if scheme == "http":
        # HTTP is retained only for local development and explicit Docker
        # service names (e.g. api:8000). A dotted/private staging hostname must
        # use HTTPS; no ambient proxy may turn this into a different endpoint.
        try:
            local_http = ipaddress.ip_address(host_ascii).is_loopback
        except ValueError:
            local_http = host_ascii in _LOCAL_NAMES or (
                "." not in host_ascii
                and host_ascii[0].isalpha()
                and all(char.isascii() and (char.isalnum() or char == "-") for char in host_ascii)
            )
        if not local_http:
            raise StagingHTTPError(
                f"{label} uses cleartext HTTP for a non-local host; use HTTPS for named staging services."
            )

    authority = parsed.netloc
    # Reject a malformed authority whose parsed host does not correspond to its
    # displayed authority (such as unusual escaping or empty port syntax).
    if not authority or "@" in authority or authority.endswith(":"):
        raise StagingHTTPError(f"{label} has an invalid authority.")
    normalized = f"{scheme}://{authority}"
    if allow_path and parsed.path:
        normalized += parsed.path
    return parsed, normalized.rstrip("/")


def validate_staging_base_url(value: str) -> str:
    """Validate and normalize an explicit staging API base URL (path is optional)."""
    _parsed, normalized = _split_staging_url(value, label="Staging base URL", allow_path=True)
    return normalized


def validate_staging_origin(value: str) -> str:
    """Validate and normalize the Origin value sent by the staging browser client."""
    _parsed, normalized = _split_staging_url(value, label="Staging Origin", allow_path=False)
    return normalized


def origin_from_staging_base_url(value: str) -> str:
    """Derive an Origin from a validated base URL, discarding any path prefix."""
    base = validate_staging_base_url(value)
    parsed = urlsplit(base)
    return validate_staging_origin(f"{parsed.scheme}://{parsed.netloc}")


def _read_bounded(response: Any, limit: int, *, label: str) -> bytes:
    length_header = None
    headers = getattr(response, "headers", None)
    if headers is not None:
        try:
            length_header = headers.get("Content-Length")
        except (AttributeError, TypeError):
            length_header = None
    if length_header is not None:
        try:
            content_length = int(length_header)
        except (TypeError, ValueError):
            # A malformed Content-Length is ignored; the streaming read remains
            # bounded and is authoritative.
            content_length = None
        if content_length is not None and content_length > limit:
            raise StagingHTTPError(f"{label} exceeds the {limit}-byte response limit.")
    try:
        raw = response.read(limit + 1)
    except TypeError:
        # Small test doubles and older response-like objects may not accept a
        # size argument. Retain the bound after their read completes.
        raw = response.read()
    if not isinstance(raw, (bytes, bytearray)):
        raise StagingHTTPError(f"{label} returned a non-byte response body.")
    if len(raw) > limit:
        raise StagingHTTPError(f"{label} exceeds the {limit}-byte response limit.")
    return bytes(raw)


def _json_object(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict):
        raise StagingHTTPError("Staging JSON response must be a JSON object.")
    return value


def request_json(
    opener: Any,
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15,
) -> tuple[int, dict[str, Any]]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = Request(url, data=data, method=method, headers=req_headers)
    try:
        with opener.open(req, timeout=timeout) as response:
            status = int(response.status)
            raw = _read_bounded(response, MAX_STAGING_JSON_RESPONSE_BYTES, label="Staging JSON response")
    except HTTPError as exc:
        status = int(exc.code)
        raw = _read_bounded(exc, MAX_STAGING_JSON_RESPONSE_BYTES, label="Staging error response")
        try:
            body = _json_object(raw)
        except (UnicodeDecodeError, json.JSONDecodeError, StagingHTTPError):
            body = {"raw": raw.decode("utf-8", errors="replace")}
        return status, body
    return status, _json_object(raw)


def request_bytes(
    opener: Any,
    url: str,
    *,
    timeout: float = 15,
) -> tuple[int, bytes]:
    req = Request(url, method="GET")
    try:
        with opener.open(req, timeout=timeout) as response:
            return int(response.status), _read_bounded(
                response, MAX_STAGING_BINARY_RESPONSE_BYTES, label="Staging binary response"
            )
    except HTTPError as exc:
        return int(exc.code), _read_bounded(
            exc, MAX_STAGING_BINARY_RESPONSE_BYTES, label="Staging error response"
        )
