"""Safety regressions for operator-run staging and loopback audit HTTP clients."""

from __future__ import annotations

from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import patch

from tools.audit_e2e_demo import _Http
from tools.staging_http import (
    StagingHTTPError,
    build_staging_opener,
    origin_from_staging_base_url,
    request_bytes,
    request_json,
    validate_staging_base_url,
    validate_staging_origin,
)


class _Handler(BaseHTTPRequestHandler):
    redirect_target = ""
    redirect_hits = 0

    def log_message(self, _format: str, *_args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        if self.path == "/redirect":
            type(self).redirect_hits += 1
            self.send_response(302)
            self.send_header("Location", type(self).redirect_target)
            self.end_headers()
            self.wfile.write(b"redirect")
            return
        if self.path == "/cookie":
            self.send_response(200)
            self.send_header("Set-Cookie", "stage_session=staging-only; Path=/; HttpOnly")
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        if self.path == "/check-cookie":
            cookie = self.headers.get("Cookie", "")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"cookie": cookie}).encode())
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')


def _server() -> ThreadingHTTPServer:
    _Handler.redirect_target = ""
    _Handler.redirect_hits = 0
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class StagingURLPolicyTests(unittest.TestCase):
    def test_local_and_docker_http_urls_are_allowed_but_named_http_is_not(self) -> None:
        self.assertEqual(validate_staging_base_url("http://127.0.0.1:8000/"), "http://127.0.0.1:8000")
        self.assertEqual(validate_staging_base_url("http://api:8000"), "http://api:8000")
        for unsafe_http in ("http://staging.example.test:8000", "http://10:8000", "http://0x7f000001:8000"):
            with self.subTest(value=unsafe_http), self.assertRaises(StagingHTTPError):
                validate_staging_base_url(unsafe_http)

    def test_https_base_path_is_preserved_and_origin_is_path_free(self) -> None:
        base = validate_staging_base_url("https://stage.example.test/app/")
        self.assertEqual(base, "https://stage.example.test/app")
        self.assertEqual(origin_from_staging_base_url(base), "https://stage.example.test")
        self.assertEqual(validate_staging_origin("https://stage.example.test/"), "https://stage.example.test")

    def test_credentials_queries_fragments_and_non_origin_paths_are_rejected(self) -> None:
        for value in (
            "http://user:secret@localhost:8000",
            "http://localhost:8000/?token=secret",
            "http://localhost:8000/#fragment",
            "file:///tmp/staging",
        ):
            with self.subTest(value=value), self.assertRaises(StagingHTTPError):
                validate_staging_base_url(value)
        with self.assertRaises(StagingHTTPError):
            validate_staging_origin("http://localhost:8000/app")


class StagingHTTPTransportTests(unittest.TestCase):
    def test_opener_ignores_proxy_environment_and_preserves_cookie_session(self) -> None:
        server = _server()
        opener = build_staging_opener(CookieJar())
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with patch.dict(
                os.environ,
                {
                    "http_proxy": "http://127.0.0.1:1",
                    "HTTP_PROXY": "http://127.0.0.1:1",
                    "https_proxy": "http://127.0.0.1:1",
                    "HTTPS_PROXY": "http://127.0.0.1:1",
                    "no_proxy": "",
                    "NO_PROXY": "",
                },
            ):
                status, first = request_json(opener, "GET", f"{base}/cookie")
                self.assertEqual((status, first), (200, {"ok": True}))
                status, second = request_json(opener, "GET", f"{base}/check-cookie")
            self.assertEqual(status, 200)
            self.assertIn("stage_session=staging-only", second["cookie"])
        finally:
            server.shutdown()
            server.server_close()

    def test_redirect_is_reported_without_following_or_forwarding_cookies(self) -> None:
        target = _server()
        source = _server()
        _Handler.redirect_target = f"http://127.0.0.1:{target.server_port}/cookie"
        opener = build_staging_opener(CookieJar())
        try:
            status, body = request_bytes(opener, f"http://127.0.0.1:{source.server_port}/redirect")
            self.assertEqual(status, 302)
            self.assertEqual(body, b"redirect")
            self.assertEqual(_Handler.redirect_hits, 1)
        finally:
            source.shutdown()
            target.shutdown()
            source.server_close()
            target.server_close()


class LoopbackAuditClientTests(unittest.TestCase):
    def test_audit_http_client_accepts_numeric_loopback_only(self) -> None:
        self.assertEqual(_Http("127.0.0.1:8765").host, "127.0.0.1:8765")
        self.assertEqual(_Http("[::1]:8765").host, "[::1]:8765")
        for host in ("localhost:8765", "example.com:8765", "127.0.0.1:8765/path", "127.0.0.1:0"):
            with self.subTest(host=host), self.assertRaises(ValueError):
                _Http(host)

    def test_audit_http_client_rejects_absolute_or_controlled_paths(self) -> None:
        client = _Http("127.0.0.1:8765")
        for path in ("https://example.test/", "//example.test/path", "/safe\r\nHost: evil"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                client.get(path)


if __name__ == "__main__":
    unittest.main()
