"""Bounded JSON APIs for generated applications; no payment endpoints are created."""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from typing import Any, Mapping

from . import database
from .security import (
    clear_session,
    create_session,
    create_user,
    current_user,
    normalize_email,
    verify_csrf,
    verify_password,
)
from .settings import ALLOW_SIGNUP, APP


def _email_key(email: str) -> str:
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _response(status: int, payload: Mapping[str, Any], headers: list[tuple[str, str]] | None = None) -> tuple[int, bytes, list[tuple[str, str]]]:
    body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    output_headers = [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")]
    if headers:
        output_headers.extend(headers)
    return status, body, output_headers


def _ok(payload: Mapping[str, Any], status: int = 200, headers: list[tuple[str, str]] | None = None):
    return _response(status, {"ok": True, **payload}, headers)


def _fail(status: int, code: str, message: str):
    return _response(status, {"ok": False, "error": {"code": code, "message": message}})


def _validate_csrf(environ: Mapping[str, Any], user: Mapping[str, Any] | None, body: Mapping[str, Any]) -> None:
    supplied = body.get("csrf") or environ.get("HTTP_X_CSRF_TOKEN")
    if not verify_csrf(environ, user, supplied):
        raise ApiError(403, "csrf_failed", "The request could not be verified. Reload the page and try again.")


def _require_user(user: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if user is None:
        raise ApiError(401, "authentication_required", "Sign in is required for this action.")
    return user


def _require_role(user: Mapping[str, Any], allowed: tuple[str, ...] | list[str]) -> None:
    if user.get("role") not in allowed:
        raise ApiError(403, "forbidden", "Your account role does not allow this action.")


def _bounded_text(value: Any, name: str, maximum: int, *, minimum: int = 1) -> str:
    if not isinstance(value, str):
        raise ApiError(400, "invalid_input", f"{name} must be text.")
    cleaned = value.strip()
    if not minimum <= len(cleaned) <= maximum or any(
        ord(char) < 32 and char not in "\n\t" or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
        for char in cleaned
    ):
        raise ApiError(400, "invalid_input", f"{name} must contain {minimum} to {maximum} safe characters.")
    return cleaned


def _rate_limit(email: str) -> bool:
    now = int(time.time())
    key = _email_key(email)
    with database.connect() as connection:
        row = connection.execute("SELECT failures,window_started,locked_until FROM auth_attempts WHERE email_key=?", (key,)).fetchone()
        if row is None:
            return False
        return int(row["locked_until"]) > now


def _record_login_failure(email: str) -> None:
    now = int(time.time())
    key = _email_key(email)
    with database.connect() as connection:
        row = connection.execute("SELECT failures,window_started FROM auth_attempts WHERE email_key=?", (key,)).fetchone()
        if row is None or now - int(row["window_started"]) > 900:
            connection.execute(
                "INSERT INTO auth_attempts(email_key,failures,window_started,locked_until) VALUES(?,1,?,0) "
                "ON CONFLICT(email_key) DO UPDATE SET failures=1,window_started=excluded.window_started,locked_until=0",
                (key, now),
            )
            return
        failures = int(row["failures"]) + 1
        locked_until = now + 900 if failures >= 5 else 0
        connection.execute(
            "UPDATE auth_attempts SET failures=?,locked_until=? WHERE email_key=?",
            (failures, locked_until, key),
        )


def handle_api(
    method: str,
    path: str,
    query: Mapping[str, list[str]],
    body: Mapping[str, Any],
    environ: Mapping[str, Any],
) -> tuple[int, bytes, list[tuple[str, str]]]:
    """Dispatch one allow-listed API request; all writes are parameterized and bounded."""
    try:
        database.initialize()
        user = current_user(environ)
        if path == "/api/health" and method == "GET":
            return _ok({"health": database.health(), "template": APP["id"]})
        if path == "/api/me" and method == "GET":
            return _ok({"user": user})
        if path == "/api/contact" and method == "POST":
            _validate_csrf(environ, user, body)
            name = _bounded_text(body.get("name"), "name", 100)
            email = normalize_email(body.get("email"))
            message = _bounded_text(body.get("message"), "message", 2000)
            identifier, now = secrets.token_hex(16), int(time.time())
            with database.connect() as connection:
                connection.execute(
                    "INSERT INTO contact_messages(id,name,email,message,created_at) VALUES(?,?,?,?,?)",
                    (identifier, name, email, message, now),
                )
            return _ok({"message": "Your message was saved for the site operator."}, 201)

        if path in {"/api/auth/register", "/api/auth/login", "/api/auth/logout"}:
            if not APP["auth_enabled"]:
                raise ApiError(404, "not_found", "This application template does not provide user accounts.")
            if method != "POST":
                raise ApiError(405, "method_not_allowed", "Use POST for this authentication action.")
            _validate_csrf(environ, user, body)
            if path == "/api/auth/register":
                if not ALLOW_SIGNUP:
                    raise ApiError(403, "registration_disabled", "Public registration is disabled. Ask an administrator to provision an account.")
                email = normalize_email(body.get("email"))
                name = _bounded_text(body.get("name"), "name", 100)
                password = body.get("password")
                if not isinstance(password, str):
                    raise ApiError(400, "invalid_input", "Password must be between 12 and 128 characters.")
                try:
                    account = create_user(email, name, password)
                except sqlite3.IntegrityError as exc:
                    raise ApiError(409, "account_exists", "An account with that email already exists.") from exc
                except ValueError as exc:
                    raise ApiError(400, "invalid_input", str(exc)) from exc
                _token, _csrf, headers = create_session(account["id"])
                return _ok({"user": account, "redirect": APP["home_after_login"]}, 201, headers)
            if path == "/api/auth/login":
                email = normalize_email(body.get("email"))
                password = body.get("password")
                if not isinstance(password, str) or len(password) > 128:
                    password = ""
                if _rate_limit(email):
                    raise ApiError(429, "login_rate_limited", "Too many sign-in attempts. Try again in 15 minutes.")
                with database.connect() as connection:
                    account = connection.execute(
                        "SELECT id,email,display_name,password_hash,role,disabled FROM users WHERE email=? COLLATE NOCASE",
                        (email,),
                    ).fetchone()
                if not verify_password(password, account["password_hash"] if account else None) or account is None or account["disabled"]:
                    _record_login_failure(email)
                    raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
                now = int(time.time())
                with database.connect() as connection:
                    connection.execute("DELETE FROM auth_attempts WHERE email_key=?", (_email_key(email),))
                    connection.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
                _token, _csrf, headers = create_session(account["id"])
                safe_user = {"id": account["id"], "email": account["email"], "display_name": account["display_name"], "role": account["role"]}
                return _ok({"user": safe_user, "redirect": APP["home_after_login"]}, 200, headers)
            headers = clear_session(environ)
            return _ok({"message": "Signed out."}, 200, headers)

        if path == "/api/catalog" and method == "GET":
            kind = (query.get("kind") or [""])[0]
            if kind not in {"course", "product"}:
                raise ApiError(400, "invalid_input", "Catalog kind must be course or product.")
            if kind not in APP["record_kinds"]:
                raise ApiError(404, "not_found", "This catalog is not configured for the application.")
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT id,kind,name,description,is_sample,created_at FROM app_records "
                    "WHERE owner_id IS NULL AND kind=? ORDER BY created_at,id LIMIT 100",
                    (kind,),
                ).fetchall()
            items = [{**dict(row), "is_sample": bool(row["is_sample"])} for row in rows]
            return _ok({"items": items})

        if path == "/api/records" and method == "GET":
            authenticated_user = _require_user(user)
            kind = (query.get("kind") or [""])[0]
            if kind not in APP["record_kinds"]:
                raise ApiError(400, "invalid_input", "Record kind is not supported by this template.")
            with database.connect() as connection:
                if authenticated_user["role"] == "admin":
                    rows = connection.execute(
                        "SELECT r.id,r.kind,r.name,r.description,r.is_sample,r.created_at,u.display_name AS owner_display_name "
                        "FROM app_records AS r LEFT JOIN users AS u ON u.id=r.owner_id "
                        "WHERE r.kind=? ORDER BY r.created_at DESC,r.id LIMIT 100",
                        (kind,),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        "SELECT id,kind,name,description,is_sample,created_at FROM app_records "
                        "WHERE kind=? AND (owner_id=? OR (owner_id IS NULL AND is_sample=1)) ORDER BY created_at DESC,id LIMIT 100",
                        (kind, authenticated_user["id"]),
                    ).fetchall()
            return _ok({"items": [{**dict(row), "is_sample": bool(row["is_sample"])} for row in rows]})

        if path == "/api/records" and method == "POST":
            authenticated_user = _require_user(user)
            _validate_csrf(environ, authenticated_user, body)
            if set(body) - {"kind", "name", "description", "csrf"}:
                raise ApiError(400, "invalid_input", "Unsupported record fields were supplied.")
            record_kind = body.get("kind")
            if not isinstance(record_kind, str) or record_kind not in APP["record_kinds"]:
                raise ApiError(400, "invalid_input", "Record kind is not supported by this template.")
            allowed_roles: tuple[str, ...]
            if record_kind == "course":
                allowed_roles = ("admin", "instructor")
            elif record_kind == "product":
                allowed_roles = ("admin",)
            else:
                allowed_roles = tuple(APP["record_permissions"].get(record_kind, []))
            _require_role(authenticated_user, allowed_roles)
            name = _bounded_text(body.get("name"), "name", 120)
            description = _bounded_text(body.get("description"), "description", 1000)
            identifier, now = secrets.token_hex(16), int(time.time())
            public = record_kind in {"course", "product"} and authenticated_user["role"] in {"admin", "instructor"}
            owner_id = None if public else authenticated_user["id"]
            with database.connect() as connection:
                connection.execute(
                    "INSERT INTO app_records(id,owner_id,kind,name,description,is_sample,created_at) VALUES(?,?,?,?,?,0,?)",
                    (identifier, owner_id, record_kind, name, description, now),
                )
            return _ok({"id": identifier, "message": "Saved successfully."}, 201)

        if path == "/api/admin/overview" and method == "GET":
            authenticated_user = _require_user(user)
            _require_role(authenticated_user, ("admin",))
            with database.connect() as connection:
                users_count = connection.execute("SELECT count(*) FROM users WHERE disabled=0").fetchone()[0]
                records_count = connection.execute("SELECT count(*) FROM app_records").fetchone()[0]
                contacts_count = connection.execute("SELECT count(*) FROM contact_messages WHERE status='new'").fetchone()[0]
            return _ok({"metrics": {"Active accounts": users_count, "Application records": records_count, "New contact messages": contacts_count}})

        if path == "/api/admin/users" and method == "GET":
            authenticated_user = _require_user(user)
            _require_role(authenticated_user, ("admin",))
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT email,display_name,role,created_at FROM users WHERE disabled=0 ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
            return _ok({"users": [dict(row) for row in rows]})

        if path == "/api/admin/contacts" and method == "GET":
            authenticated_user = _require_user(user)
            _require_role(authenticated_user, ("admin",))
            with database.connect() as connection:
                rows = connection.execute(
                    "SELECT id,name,email,message,created_at,status FROM contact_messages ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
            return _ok({"messages": [dict(row) for row in rows]})

        raise ApiError(404, "not_found", "API endpoint not found.")
    except ApiError as exc:
        return _fail(exc.status, exc.code, exc.message)
    except ValueError as exc:
        return _fail(400, "invalid_input", str(exc))
    except sqlite3.IntegrityError:
        return _fail(409, "conflict", "The request conflicts with existing application data.")
    except sqlite3.Error:
        return _fail(500, "database_error", "The application could not save or read this record.")
