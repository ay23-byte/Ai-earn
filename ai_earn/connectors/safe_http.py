"""DNS-pinned, no-proxy, no-redirect HTTP transport for externally supplied URLs.

A preflight DNS check followed by ``urllib`` is not an SSRF boundary: the HTTP
client resolves the name a second time, so DNS rebinding can change a public
answer into a private destination between validation and connection. This module
resolves once, validates every answer, and connects only to those numeric socket
addresses while retaining the original Host header and TLS SNI name.

The transport deliberately has no proxy support and never follows redirects.
Callers own response-size limits and HTTP status policy.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
from typing import Any

_MAX_URL_LENGTH = 2048
_MAX_DNS_ANSWERS = 16
#: Long enough for a slow local model; callers choose much shorter limits.
MAX_TIMEOUT_SECONDS = 600
_ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
_LOCALHOST_NAMES = frozenset({"localhost", "localhost.localdomain"})


class SafeHTTPError(OSError):
    """A request target or transport failed the safe outbound-HTTP policy."""


_DNSAddress = tuple[int, int, int, tuple[Any, ...]]


class _Deadline:
    """Closes one connection when its total time is up.

    A socket timeout restarts with every received byte, so an endpoint that
    trickles data can otherwise hold a request open without limit.
    """

    def __init__(self, sock: socket.socket, seconds: float) -> None:
        self._sock = sock
        self.expired = False
        self._timer = threading.Timer(max(seconds, 0.001), self._expire)
        self._timer.daemon = True
        self._timer.start()

    def _expire(self) -> None:
        self.expired = True
        try:
            # The base method: SSLSocket.shutdown would drop TLS state that the
            # reading thread is still using.
            socket.socket.shutdown(self._sock, socket.SHUT_RDWR)
        except OSError:
            pass

    def cancel(self) -> None:
        self._timer.cancel()

    def check(self, cause: BaseException | None = None) -> None:
        if self.expired:
            raise SafeHTTPError("The response did not finish within the total time limit.") from cause


class _SafeResponse:
    """Small urllib-compatible response wrapper that owns its connection."""

    def __init__(
        self,
        connection: http.client.HTTPConnection,
        response: http.client.HTTPResponse,
        deadline: _Deadline | None = None,
    ) -> None:
        self._connection = connection
        self._deadline = deadline
        self._response = response
        self.status = response.status
        self.headers = response.headers
        self._closed = False

    def getcode(self) -> int:
        return self._response.status

    def read(self, amount: int = -1) -> bytes:
        if self._deadline is None:
            return self._response.read(amount)
        try:
            body = self._response.read(amount)
        except Exception as exc:
            self._deadline.check(exc)
            raise
        # A forced close can look like a normal end of a body without a length.
        self._deadline.check()
        return body

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._deadline is not None:
            self._deadline.cancel()
        try:
            self._response.close()
        finally:
            self._connection.close()

    def __enter__(self) -> _SafeResponse:
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()


def _is_explicit_loopback_host(host: str) -> bool:
    normalized = host.rstrip(".").lower()
    if normalized in _LOCALHOST_NAMES:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _validated_addresses(host: str, port: int, *, allow_loopback: bool) -> tuple[_DNSAddress, ...]:
    """Resolve once, reject mixed/private answers, and return the exact dial targets."""
    local_host = _is_explicit_loopback_host(host)

    try:
        answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        # Never fall back to a second, implicit resolver inside an HTTP client.
        raise SafeHTTPError("Unable to resolve the requested host safely.") from exc
    if not answers or len(answers) > _MAX_DNS_ANSWERS:
        raise SafeHTTPError("Host resolution returned no addresses or too many addresses.")

    resolved: list[_DNSAddress] = []
    seen: set[tuple[int, tuple[Any, ...]]] = set()
    for family, socktype, proto, _canonname, sockaddr in answers:
        if family not in {socket.AF_INET, socket.AF_INET6} or socktype != socket.SOCK_STREAM:
            raise SafeHTTPError("Host resolution returned an unsupported address type.")
        if not isinstance(sockaddr, tuple) or not sockaddr or not isinstance(sockaddr[0], str):
            raise SafeHTTPError("Host resolution returned an invalid socket address.")
        address_text = sockaddr[0]
        if "%" in address_text:
            # Scoped IPv6 literals can select an interface outside the DNS policy.
            raise SafeHTTPError("Scoped IP addresses are not allowed.")
        try:
            address = ipaddress.ip_address(address_text)
        except ValueError as exc:
            raise SafeHTTPError("Host resolution returned a non-numeric address.") from exc

        if allow_loopback and local_host:
            if not address.is_loopback:
                raise SafeHTTPError("Explicit loopback host resolved to a non-loopback address.")
        elif not address.is_global:
            # is_global also excludes shared, documentation, benchmark, reserved,
            # unspecified, link-local and IPv4-mapped private ranges.
            raise SafeHTTPError("Host resolved to a non-public IP address.")

        key = (family, sockaddr)
        if key not in seen:
            seen.add(key)
            resolved.append((family, socktype, proto, sockaddr))

    if not resolved:
        raise SafeHTTPError("Host resolution returned no usable addresses.")
    return tuple(resolved)


def _parse_target(url: str, *, allow_loopback: bool) -> tuple[urllib.parse.SplitResult, str, int, tuple[_DNSAddress, ...]]:
    if not isinstance(url, str) or not 1 <= len(url) <= _MAX_URL_LENGTH:
        raise SafeHTTPError("Invalid or oversized request URL.")
    if any(ord(char) < 32 or ord(char) == 127 or char.isspace() for char in url):
        raise SafeHTTPError("Request URL contains whitespace or control characters.")

    try:
        parsed = urllib.parse.urlsplit(url)
        port_value = parsed.port
    except ValueError as exc:
        raise SafeHTTPError("Request URL has an invalid host or port.") from exc
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SafeHTTPError("Only HTTP and HTTPS request URLs are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise SafeHTTPError("Credentials must not be embedded in a request URL.")
    raw_host = parsed.hostname
    if not raw_host or "%" in raw_host:
        raise SafeHTTPError("Request URL has an invalid hostname.")
    if raw_host.rstrip(".").lower().endswith(".local"):
        raise SafeHTTPError("Local network hostnames are not allowed.")
    try:
        host = raw_host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise SafeHTTPError("Request URL hostname is invalid.") from exc
    if not host:
        raise SafeHTTPError("Request URL has an invalid hostname.")

    port = port_value if port_value is not None else (443 if scheme == "https" else 80)
    if not 1 <= port <= 65535:
        raise SafeHTTPError("Request URL port is outside the valid range.")
    addresses = _validated_addresses(host, port, allow_loopback=allow_loopback)
    return parsed, host, port, addresses


def _connect(addresses: tuple[_DNSAddress, ...], timeout: float) -> socket.socket:
    deadline = time.monotonic() + timeout
    last_error: OSError | None = None
    for index, (family, socktype, proto, sockaddr) in enumerate(addresses):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        # Share the remaining connect budget across unresolved candidates. A
        # black-holed IPv6 answer must not consume the whole timeout before an
        # otherwise reachable IPv4 address is attempted.
        candidates_left = len(addresses) - index
        attempt_timeout = remaining / candidates_left
        sock = socket.socket(family, socktype, proto)
        try:
            sock.settimeout(attempt_timeout)
            # sockaddr is the numeric result already validated by _validated_addresses.
            # Do not pass a hostname to connect() and do not resolve it again.
            sock.connect(sockaddr)
            # The attempt slice is only for connect; preserve the caller's timeout
            # for HTTP response reads after a connection has been established.
            sock.settimeout(timeout)
            return sock
        except OSError as exc:
            last_error = exc
            sock.close()
    if last_error is not None:
        raise SafeHTTPError("Unable to connect to the validated host addresses.") from last_error
    raise SafeHTTPError("Connection timed out before a validated address could be tried.")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, addresses: tuple[_DNSAddress, ...], timeout: float) -> None:
        super().__init__(host, port=port, timeout=timeout)
        self._addresses = addresses
        self._safe_timeout = timeout

    def connect(self) -> None:
        self.sock = _connect(self._addresses, self._safe_timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, addresses: tuple[_DNSAddress, ...], timeout: float) -> None:
        context = ssl.create_default_context()
        super().__init__(host, port=port, timeout=timeout, context=context)
        self._addresses = addresses
        self._safe_timeout = timeout
        self._safe_context = context

    def connect(self) -> None:
        raw_sock = _connect(self._addresses, self._safe_timeout)
        try:
            # Preserve hostname verification and SNI even though the TCP socket is
            # connected to a previously validated numeric address.
            self.sock = self._safe_context.wrap_socket(raw_sock, server_hostname=self.host)
        except Exception:
            raw_sock.close()
            raise


def open_request(
    request: urllib.request.Request | str,
    *,
    timeout: float = 10.0,
    total_timeout: float | None = None,
    allow_loopback: bool = False,
) -> _SafeResponse:
    """Open an HTTP request using one validated DNS resolution and a pinned socket.

    No environment proxy is consulted, redirects are returned to the caller rather
    than followed, and every address in the DNS answer must satisfy the policy.
    ``allow_loopback`` is intended only for explicitly configured local model
    endpoints; it cannot authorize a public hostname that happens to resolve locally.
    ``timeout`` limits each socket operation. ``total_timeout`` also limits the whole
    exchange once connected, however slowly the endpoint sends.
    """
    for value in (timeout, timeout if total_timeout is None else total_timeout):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= MAX_TIMEOUT_SECONDS:
            raise SafeHTTPError(f"Timeout must be greater than 0 and no more than {MAX_TIMEOUT_SECONDS} seconds.")
    if isinstance(request, urllib.request.Request):
        url = request.full_url
        method = request.get_method().upper()
        body = request.data
        headers = {str(key): str(value) for key, value in request.header_items()}
    elif isinstance(request, str):
        url = request
        method = "GET"
        body = None
        headers = {}
    else:
        raise SafeHTTPError("Request must be a URL string or urllib Request.")

    if method not in _ALLOWED_METHODS:
        raise SafeHTTPError("HTTP method is not allowed by the safe transport.")
    parsed, host, port, addresses = _parse_target(url, allow_loopback=allow_loopback)
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    host_header = f"[{host}]" if ":" in host else host
    if port != default_port:
        host_header = f"{host_header}:{port}"
    request_headers = {key: value for key, value in headers.items() if key.lower() != "host"}
    request_headers["Host"] = host_header
    request_headers.setdefault("Connection", "close")

    target = parsed.path or "/"
    if parsed.query:
        target += "?" + parsed.query
    if parsed.scheme.lower() == "https":
        connection: http.client.HTTPConnection = _PinnedHTTPSConnection(host, port, addresses, float(timeout))
    else:
        connection = _PinnedHTTPConnection(host, port, addresses, float(timeout))
    deadline: _Deadline | None = None
    try:
        if total_timeout is not None:
            began = time.monotonic()
            connection.connect()
            deadline = _Deadline(connection.sock, total_timeout - (time.monotonic() - began))
        connection.request(method, target, body=body, headers=request_headers)
        response = connection.getresponse()
    except Exception as exc:
        connection.close()
        if deadline is not None:
            deadline.cancel()
            deadline.check(exc)
        raise
    return _SafeResponse(connection, response, deadline)
