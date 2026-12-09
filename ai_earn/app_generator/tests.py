"""Generated-project test-suite generator."""
from __future__ import annotations


def generate_test_files() -> dict[str, bytes]:
    source = r'''"""Smoke, API, authentication, and role tests for this generated project."""
from __future__ import annotations

from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import urlsplit


_TEMP = tempfile.TemporaryDirectory(prefix="generated-app-tests-")
os.environ["APP_ENV"] = "test"
os.environ["ALLOW_SIGNUP"] = "true"
os.environ["COOKIE_SECURE"] = "false"
os.environ["DATABASE_PATH"] = str(Path(_TEMP.name) / "test.sqlite3")

from app.server import application
from app.settings import APP
from app.database import connect, initialize


def call(path: str, method: str = "GET", payload: dict | None = None, *, cookies: dict | None = None, csrf: str = ""):
    parsed = urlsplit(path)
    path, query = parsed.path, parsed.query
    body = b""
    content_type = ""
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        content_type = "application/json"
    cookie_header = "; ".join(f"{key}={value}" for key, value in (cookies or {}).items())
    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": content_type,
        "HTTP_COOKIE": cookie_header,
        "HTTP_X_CSRF_TOKEN": csrf,
        "wsgi.input": BytesIO(body),
        "wsgi.url_scheme": "http",
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "8000",
    }
    captured = {}
    def start_response(status, headers, exc_info=None):
        captured["status"] = int(status.split()[0])
        captured["headers"] = list(headers)
    response = b"".join(application(environ, start_response))
    return captured["status"], captured["headers"], response


def cookies_from(headers: list[tuple[str, str]]) -> dict[str, str]:
    result = {}
    for key, value in headers:
        if key.lower() == "set-cookie":
            first = value.split(";", 1)[0]
            name, _, token = first.partition("=")
            result[name] = token
    return result


def header_names(headers: list[tuple[str, str]]) -> set[str]:
    return {key.lower() for key, _value in headers}


class GeneratedApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        initialize()

    def test_health_pages_security_headers_and_404(self):
        status, headers, raw = call("/api/health")
        self.assertEqual(status, 200)
        health = json.loads(raw)
        self.assertEqual(health["health"]["status"], "ok")
        self.assertIn("content-security-policy", header_names(headers))
        for page in APP["pages"]:
            code, page_headers, content = call(page["path"])
            if page.get("roles"):
                self.assertIn(code, (302, 303, 403))
            else:
                self.assertEqual(code, 200, page["path"])
                self.assertIn(b"<!doctype html>", content.lower())
                self.assertIn(b"name=\"csrf-token\"", content)
                self.assertIn("content-security-policy", header_names(page_headers))
        status, _headers, _body = call("/does-not-exist")
        self.assertEqual(status, 404)

    def test_internal_navigation_links_resolve(self):
        route_paths = {page["path"] for page in APP["pages"]}
        if APP["auth_enabled"]:
            route_paths.update({"/login", "/register"})
        for route in sorted(route_paths):
            status, _headers, content = call(route)
            self.assertIn(status, (200, 302, 303), route)
            for raw_href in re.findall(rb'href="([^"]+)"', content):
                href = raw_href.decode("utf-8", errors="replace")
                if not href.startswith("/") or href.startswith("/static/"):
                    continue
                target = href.split("?", 1)[0].split("#", 1)[0]
                self.assertIn(target, route_paths, f"{route} links to unconfigured route {target}")

    def test_contact_form_validation_and_local_persistence(self):
        status, headers, _body = call("/")
        self.assertEqual(status, 200)
        preauth = cookies_from(headers)
        csrf = preauth.get("csrf", "")
        self.assertTrue(csrf)
        status, _headers, _raw = call("/api/contact", "POST", {"name": "Test Visitor", "email": "visitor@example.test", "message": "Missing CSRF"})
        self.assertEqual(status, 403)
        status, _headers, raw = call("/api/contact", "POST", {"name": "Test Visitor", "email": "bad", "message": "Hello"}, cookies=preauth, csrf=csrf)
        self.assertEqual(status, 400)
        status, _headers, raw = call("/api/contact", "POST", {"name": "Test Visitor", "email": "visitor@example.test", "message": "A question about the product."}, cookies=preauth, csrf=csrf)
        self.assertEqual(status, 201, raw)
        with connect() as connection:
            count = connection.execute("SELECT count(*) FROM contact_messages").fetchone()[0]
        self.assertEqual(count, 1)

    def test_signup_session_role_checks_and_owner_scoped_records(self):
        if not APP["auth_enabled"]:
            self.skipTest("This website template intentionally has no account system")
        status, headers, _body = call("/register")
        self.assertEqual(status, 200)
        cookies = cookies_from(headers)
        csrf = cookies["csrf"]
        status, headers, raw = call(
            "/api/auth/register", "POST",
            {"name": "Generated Test", "email": "member@example.test", "password": "Safe-Local-Password-123"},
            cookies=cookies, csrf=csrf,
        )
        self.assertEqual(status, 201, raw)
        session_cookies = cookies_from(headers)
        cookies.update(session_cookies)
        csrf = cookies["csrf"]
        user = json.loads(raw)["user"]
        self.assertEqual(user["role"], APP["default_role"])
        status, _headers, raw = call("/api/me", cookies=cookies)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["user"]["email"], "member@example.test")
        status, _headers, _raw = call("/api/admin/overview", cookies=cookies)
        self.assertEqual(status, 403)

        permitted = [kind for kind in APP["record_kinds"] if user["role"] in APP["record_permissions"].get(kind, []) and kind not in {"course", "product"}]
        if permitted:
            kind = permitted[0]
            status, _headers, raw = call(
                "/api/records", "POST",
                {"kind": kind, "name": "Private record", "description": "Owned by the signed-in test account."},
                cookies=cookies, csrf=csrf,
            )
            self.assertEqual(status, 201, raw)
            status, _headers, raw = call("/api/records?kind=" + kind, cookies=cookies)
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["items"][0]["name"], "Private record")
            with connect() as connection:
                row = connection.execute("SELECT owner_id FROM app_records WHERE name='Private record'").fetchone()
            self.assertEqual(row["owner_id"], user["id"])

        status, _headers, _raw = call("/api/admin/overview", "GET")
        self.assertIn(status, (401, 403))
'''
    return {"tests/test_generated_application.py": source.encode("utf-8")}
