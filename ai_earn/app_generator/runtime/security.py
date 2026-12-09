"""Password, session, and CSRF primitives for generated applications."""
from __future__ import annotations

from http.cookies import SimpleCookie
import hashlib
import hmac
import re
import secrets
import time
from typing import Any, Mapping

from .database import connect
from .settings import APP, COOKIE_SECURE, SESSION_TTL_SECONDS


_PASSWORD_ITERATIONS = 600_000
_EMAIL_RE = re.compile(r"^[^\s@]{1,64}@[^\s@.]+(?:\.[^\s@.]+)+$")
_DUMMY_SALT = b"generated-app-dummy-salt"
_DUMMY_HASH = hashlib.pbkdf2_hmac("sha256", b"not-a-real-user-password", _DUMMY_SALT, _PASSWORD_ITERATIONS)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    email = value.strip().lower()
    try:
        email.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Enter a valid email address.") from exc
    if len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        raise ValueError("Enter a valid email address.")
    return email


def password_hash(password: Any) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 128 or "\x00" in password:
        raise ValueError("Password must be between 12 and 128 characters.")
    try:
        password_bytes = password.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Password must contain valid UTF-8 characters.") from exc
    salt = secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password_bytes, salt, _PASSWORD_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        _PASSWORD_ITERATIONS,
        salt.hex(),
        derived.hex(),
    )


def verify_password(password: Any, encoded: str | None) -> bool:
    if not isinstance(password, str) or len(password) > 128:
        candidate = b""
    else:
        try:
            candidate = password.encode("utf-8")
        except UnicodeEncodeError:
            candidate = b""
    try:
        if not isinstance(encoded, str):
            raise ValueError("missing hash")
        scheme, iterations_text, salt_text, digest_text = encoded.split("$", 3)
        iterations = int(iterations_text)
        if scheme != "pbkdf2_sha256" or not 300_000 <= iterations <= 1_000_000:
            raise ValueError("unsupported hash")
        salt, expected = bytes.fromhex(salt_text), bytes.fromhex(digest_text)
        actual = hashlib.pbkdf2_hmac("sha256", candidate, salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        actual = hashlib.pbkdf2_hmac("sha256", candidate, _DUMMY_SALT, _PASSWORD_ITERATIONS)
        hmac.compare_digest(actual, _DUMMY_HASH)
        return False


def create_user(email: str, display_name: str, password: str, *, role: str | None = None) -> dict[str, str]:
    if not APP["auth_enabled"]:
        raise ValueError("Authentication is not enabled for this template.")
    normalized = normalize_email(email)
    if not isinstance(display_name, str) or not 1 <= len(display_name.strip()) <= 100:
        raise ValueError("Name must be between 1 and 100 characters.")
    try:
        display_name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Name must contain valid UTF-8 characters.") from exc
    selected_role = role or APP["default_role"]
    if selected_role not in APP["roles"] or selected_role == "visitor":
        raise ValueError("Role is not supported for this application.")
    encoded = password_hash(password)
    identifier = secrets.token_hex(16)
    with connect() as connection:
        connection.execute(
            "INSERT INTO users(id,email,display_name,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
            (identifier, normalized, display_name.strip(), encoded, selected_role, int(time.time())),
        )
    return {"id": identifier, "email": normalized, "display_name": display_name.strip(), "role": selected_role}


def parse_cookies(environ: Mapping[str, Any]) -> dict[str, str]:
    raw = environ.get("HTTP_COOKIE", "")
    if not isinstance(raw, str) or len(raw) > 4096:
        return {}
    try:
        parsed = SimpleCookie()
        parsed.load(raw)
        return {key: morsel.value for key, morsel in parsed.items()}
    except (TypeError, ValueError):
        return {}


def session_row(environ: Mapping[str, Any]) -> tuple[Any, Any] | tuple[None, None]:
    cookies = parse_cookies(environ)
    token = cookies.get("session", "")
    if not token or len(token) > 128:
        return None, None
    token_hash = _digest(token)
    with connect() as connection:
        row = connection.execute(
            "SELECT s.token_hash,s.csrf_hash,s.expires_at,u.id,u.email,u.display_name,u.role "
            "FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND u.disabled=0",
            (token_hash,),
        ).fetchone()
    if row is None or int(row["expires_at"]) <= int(time.time()):
        return None, None
    user = {"id": row["id"], "email": row["email"], "display_name": row["display_name"], "role": row["role"]}
    return row, user


def current_user(environ: Mapping[str, Any]) -> dict[str, str] | None:
    _session, user = session_row(environ)
    return user


def _cookie(name: str, value: str, *, max_age: int, http_only: bool) -> str:
    secure = "; Secure" if COOKIE_SECURE else ""
    http = "; HttpOnly" if http_only else ""
    return f"{name}={value}; Path=/; Max-Age={max_age}; SameSite=Strict{http}{secure}"


def issue_anonymous_csrf() -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    expires = int(time.time()) + 3600
    with connect() as connection:
        connection.execute("DELETE FROM csrf_tokens WHERE expires_at<=?", (int(time.time()),))
        connection.execute("INSERT INTO csrf_tokens(token_hash,expires_at) VALUES(?,?)", (_digest(token), expires))
    return token, _cookie("csrf", token, max_age=3600, http_only=False)


def ensure_csrf(environ: Mapping[str, Any], user: Mapping[str, Any] | None) -> tuple[str, list[tuple[str, str]]]:
    cookies = parse_cookies(environ)
    token = cookies.get("csrf", "")
    if token and len(token) <= 128:
        token_hash = _digest(token)
        with connect() as connection:
            if user:
                row, _ = session_row(environ)
                valid = bool(row and hmac.compare_digest(row["csrf_hash"], token_hash))
            else:
                row = connection.execute(
                    "SELECT 1 FROM csrf_tokens WHERE token_hash=? AND expires_at>?",
                    (token_hash, int(time.time())),
                ).fetchone()
                valid = row is not None
        if valid:
            return token, []
    if user:
        active_session, _active_user = session_row(environ)
        if active_session is not None:
            token = secrets.token_urlsafe(32)
            with connect() as connection:
                connection.execute(
                    "UPDATE sessions SET csrf_hash=? WHERE token_hash=?",
                    (_digest(token), active_session["token_hash"]),
                )
            return token, [("Set-Cookie", _cookie("csrf", token, max_age=SESSION_TTL_SECONDS, http_only=False))]
    token, cookie = issue_anonymous_csrf()
    return token, [("Set-Cookie", cookie)]


def verify_csrf(environ: Mapping[str, Any], user: Mapping[str, Any] | None, supplied: Any) -> bool:
    cookies = parse_cookies(environ)
    cookie_token = cookies.get("csrf", "")
    if not isinstance(supplied, str) or not cookie_token or len(cookie_token) > 128 or len(supplied) > 128:
        return False
    if not hmac.compare_digest(cookie_token, supplied):
        return False
    token_hash = _digest(cookie_token)
    with connect() as connection:
        if user:
            session, _ = session_row(environ)
            return bool(
                session
                and int(session["expires_at"]) > int(time.time())
                and hmac.compare_digest(session["csrf_hash"], token_hash)
            )
        row = connection.execute(
            "SELECT 1 FROM csrf_tokens WHERE token_hash=? AND expires_at>?",
            (token_hash, int(time.time())),
        ).fetchone()
    return row is not None


def create_session(user_id: str) -> tuple[str, str, list[tuple[str, str]]]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    now = int(time.time())
    with connect() as connection:
        connection.execute(
            "INSERT INTO sessions(token_hash,csrf_hash,user_id,expires_at,created_at) VALUES(?,?,?,?,?)",
            (_digest(token), _digest(csrf), user_id, now + SESSION_TTL_SECONDS, now),
        )
        connection.execute("DELETE FROM csrf_tokens WHERE token_hash=?", (_digest(csrf),))
    cookies = [
        ("Set-Cookie", _cookie("session", token, max_age=SESSION_TTL_SECONDS, http_only=True)),
        ("Set-Cookie", _cookie("csrf", csrf, max_age=SESSION_TTL_SECONDS, http_only=False)),
    ]
    return token, csrf, cookies


def clear_session(environ: Mapping[str, Any]) -> list[tuple[str, str]]:
    cookies = parse_cookies(environ)
    session_token = cookies.get("session", "")
    csrf_token = cookies.get("csrf", "")
    with connect() as connection:
        if session_token:
            connection.execute("DELETE FROM sessions WHERE token_hash=?", (_digest(session_token),))
        if csrf_token:
            connection.execute("DELETE FROM csrf_tokens WHERE token_hash=?", (_digest(csrf_token),))
    return [
        ("Set-Cookie", _cookie("session", "", max_age=0, http_only=True)),
        ("Set-Cookie", _cookie("csrf", "", max_age=0, http_only=False)),
    ]
