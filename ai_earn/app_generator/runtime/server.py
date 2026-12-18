"""Bounded WSGI server and multi-page router used by generated projects."""
from __future__ import annotations

from http import HTTPStatus
import json
import logging
from pathlib import Path
import threading
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs

from . import api, database
from .frontend import render_forbidden, render_not_found, render_page
from .security import current_user, ensure_csrf
from .settings import APP, APP_ENV, HOST, LOG_LEVEL, MAX_REQUEST_BYTES, PORT


logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO), format="%(asctime)s %(levelname)s %(message)s")
_LOG = logging.getLogger("generated_app")
_STATIC_DIR = Path(__file__).with_name("static")
_INIT_LOCK = threading.Lock()
_INITIALIZED = False


class RequestError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def _initialize() -> None:
    global _INITIALIZED
    if _INITIALIZED:
        return
    with _INIT_LOCK:
        if not _INITIALIZED:
            database.initialize()
            _INITIALIZED = True


def _headers(content_type: str, length: int, extra: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    values = [
        ("Content-Type", content_type),
        ("Content-Length", str(length)),
        ("X-Content-Type-Options", "nosniff"),
        ("X-Frame-Options", "DENY"),
        ("Referrer-Policy", "strict-origin-when-cross-origin"),
        ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("Content-Security-Policy", "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:"),
    ]
    if extra:
        values.extend(extra)
    return values


def _send(start_response: Callable[..., Any], status: int, payload: bytes, content_type: str, extra: list[tuple[str, str]] | None = None):
    phrase = HTTPStatus(status).phrase if status in HTTPStatus._value2member_map_ else "Error"
    start_response(f"{status} {phrase}", _headers(content_type, len(payload), extra))
    return [payload]


def _parse_body(environ: Mapping[str, Any]) -> dict[str, Any]:
    raw_length = environ.get("CONTENT_LENGTH", "0")
    try:
        length = int(raw_length or "0")
    except (TypeError, ValueError) as exc:
        raise RequestError(400, "Invalid request length.") from exc
    if length < 0:
        raise RequestError(400, "Invalid request length.")
    if length > MAX_REQUEST_BYTES:
        raise RequestError(413, "Request body is too large.")
    if length == 0:
        return {}
    stream = environ.get("wsgi.input")
    if stream is None:
        raise RequestError(400, "Request body is missing.")
    # WSGI input may be a live socket stream. Reading length + 1 waits for a
    # byte beyond the HTTP body when the client keeps its connection open.
    payload = stream.read(length)
    if len(payload) > MAX_REQUEST_BYTES or len(payload) != length:
        raise RequestError(400, "Request body length does not match its header.")
    content_type = str(environ.get("CONTENT_TYPE", "")).split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        try:
            decoded = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RequestError(400, "Request JSON is invalid.") from exc
        if not isinstance(decoded, dict):
            raise RequestError(400, "Request JSON must be an object.")
        return decoded
    if content_type == "application/x-www-form-urlencoded":
        try:
            parsed = parse_qs(payload.decode("utf-8", "strict"), keep_blank_values=True, max_num_fields=30)
        except (UnicodeDecodeError, ValueError) as exc:
            raise RequestError(400, "Form data is invalid or contains too many fields.") from exc
        return {key: values[-1] for key, values in parsed.items() if values}
    raise RequestError(415, "Use JSON or form-encoded request data.")


def _static(start_response: Callable[..., Any], path: str):
    allowed = {"/static/styles.css": ("styles.css", "text/css; charset=utf-8"), "/static/app.js": ("app.js", "text/javascript; charset=utf-8")}
    item = allowed.get(path)
    if item is None:
        return _send(start_response, 404, b"Not found", "text/plain; charset=utf-8")
    filename, mime = item
    payload = (_STATIC_DIR / filename).read_bytes()
    return _send(start_response, 200, payload, mime, [("Cache-Control", "public, max-age=300")])


def _page_map() -> dict[str, dict[str, Any]]:
    pages = {page["path"]: page for page in APP["pages"]}
    if APP["auth_enabled"]:
        pages["/login"] = {"path": "/login", "label": "Sign in", "title": "Sign in", "kind": "login", "roles": []}
        pages["/register"] = {"path": "/register", "label": "Create account", "title": "Create account", "kind": "register", "roles": []}
    return pages


_PAGES = _page_map()


def application(environ: Mapping[str, Any], start_response: Callable[..., Any]):
    """WSGI callable; request bodies are bounded and user data never enters code."""
    method = str(environ.get("REQUEST_METHOD", "GET")).upper()
    path = str(environ.get("PATH_INFO", "/"))
    if not path.startswith("/") or "\\" in path or "\x00" in path:
        return _send(start_response, 400, b"Bad request", "text/plain; charset=utf-8")
    if len(path) > 2048:
        return _send(start_response, 414, b"Request path is too long.", "text/plain; charset=utf-8")
    try:
        _initialize()
        if method in {"GET", "HEAD"} and path.startswith("/static/"):
            result = _static(start_response, path)
            return [b""] if method == "HEAD" else result
        if path.startswith("/api/"):
            raw_query = str(environ.get("QUERY_STRING", ""))
            if len(raw_query) > 4096:
                raise RequestError(414, "Query string is too long.")
            try:
                query = parse_qs(raw_query, keep_blank_values=True, max_num_fields=20)
            except ValueError as exc:
                raise RequestError(400, "Query string contains too many fields.") from exc
            body = _parse_body(environ) if method in {"POST", "PUT", "PATCH", "DELETE"} else {}
            status, payload, headers = api.handle_api(method, path, query, body, environ)
            start_response(f"{status} {HTTPStatus(status).phrase}", _headers("application/json; charset=utf-8", len(payload), headers))
            return [payload]
        if method not in {"GET", "HEAD"}:
            return _send(start_response, 405, b"Method not allowed", "text/plain; charset=utf-8", [("Allow", "GET, HEAD")])
        user = current_user(environ) if APP["auth_enabled"] else None
        page = _PAGES.get(path)
        if page is None:
            payload = render_not_found(csrf_token="", user=user)
            return _send(start_response, 404, payload, "text/html; charset=utf-8")
        allowed_roles = page.get("roles") or []
        if allowed_roles and user is None:
            start_response("303 See Other", _headers("text/plain; charset=utf-8", 0, [("Location", "/login"), ("Cache-Control", "no-store")]))
            return [b""]
        if allowed_roles and user and user["role"] not in allowed_roles:
            payload = render_forbidden(csrf_token="", user=user)
            return _send(start_response, 403, payload, "text/html; charset=utf-8")
        if page["kind"] in {"login", "register"} and user:
            start_response("303 See Other", _headers("text/plain; charset=utf-8", 0, [("Location", APP["home_after_login"]), ("Cache-Control", "no-store")]))
            return [b""]
        csrf, csrf_headers = ensure_csrf(environ, user)
        payload = render_page(page, csrf_token=csrf, user=user)
        result = _send(start_response, 200, payload, "text/html; charset=utf-8", csrf_headers + [("Cache-Control", "no-store")])
        if method == "HEAD":
            return [b""]
        return result
    except RequestError as exc:
        return _send(start_response, exc.status, str(exc).encode("utf-8"), "text/plain; charset=utf-8")
    except Exception as exc:
        request_id = __import__("secrets").token_hex(8)
        _LOG.error("request failed id=%s error_type=%s", request_id, type(exc).__name__)
        if path.startswith("/api/"):
            payload = json.dumps({"ok": False, "error": {"code": "internal_error", "message": "The application could not complete this request."}}, separators=(",", ":")).encode("utf-8")
            return _send(start_response, 500, payload, "application/json; charset=utf-8")
        return _send(start_response, 500, b"The application could not complete this request.", "text/plain; charset=utf-8")
    finally:
        _LOG.info("request method=%s path=%s", method, path)


def serve(host: str | None = None, port: int | None = None) -> None:
    """Start the bundled local development server; production requires a WSGI host."""
    if APP_ENV == "production":
        raise RuntimeError("The bundled wsgiref server is for local development only; use a hardened WSGI server behind TLS in production.")
    from wsgiref.simple_server import make_server

    database.initialize()
    bind_host, bind_port = host or HOST, port or PORT
    _LOG.warning("starting local development server host=%s port=%d", bind_host, bind_port)
    with make_server(bind_host, bind_port, application) as httpd:
        httpd.serve_forever()
