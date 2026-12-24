"""Integration coverage for DNS-pinned outbound HTTP safety boundaries."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import threading
import time
import urllib.request
import unittest
from unittest.mock import patch

from ai_earn.connectors.safe_http import SafeHTTPError, _connect, _parse_target, open_request


class _RedirectHandler(BaseHTTPRequestHandler):
    hits: list[str] = []

    def do_GET(self) -> None:
        type(self).hits.append(self.path)
        if self.path.startswith("/drip"):
            # Always sends within the socket timeout, and never finishes in time.
            self.send_response(200)
            if self.path == "/drip":
                self.send_header("Content-Length", "100")
            self.end_headers()
            try:
                for _ in range(100):
                    self.wfile.write(b"x")
                    time.sleep(0.1)
            except OSError:
                pass
            return
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/target")
            self.end_headers()
            return
        body = b"target reached"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class SafeHTTPTransportTests(unittest.TestCase):
    def setUp(self) -> None:
        _RedirectHandler.hits = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_http_transport_does_not_follow_redirects(self) -> None:
        url = f"http://127.0.0.1:{self.server.server_port}/redirect"
        with open_request(url, timeout=60, allow_loopback=True) as response:
            self.assertEqual(response.getcode(), 302)
            self.assertEqual(response.read(1024), b"")
        self.assertEqual(_RedirectHandler.hits, ["/redirect"])

    def test_a_trickling_response_ends_at_the_total_time_limit(self) -> None:
        base = f"http://127.0.0.1:{self.server.server_port}"
        for path in ("/drip", "/drip-without-length"):
            with self.subTest(path=path):
                began = time.monotonic()
                with open_request(base + path, timeout=2, total_timeout=0.6, allow_loopback=True) as response:
                    with self.assertRaisesRegex(SafeHTTPError, "total time limit"):
                        response.read(1024)
                self.assertLess(time.monotonic() - began, 5)
        with open_request(base + "/target", timeout=2, total_timeout=2, allow_loopback=True) as response:
            self.assertEqual(response.read(1024), b"target reached")

    def test_time_limits_are_bounded(self) -> None:
        url = f"http://127.0.0.1:{self.server.server_port}/target"
        with open_request(url, timeout=600, total_timeout=600, allow_loopback=True) as response:
            self.assertEqual(response.getcode(), 200)
        for bad in ({"timeout": 601}, {"timeout": 0}, {"timeout": True}, {"timeout": 1, "total_timeout": 601}):
            with self.subTest(bad=bad), self.assertRaises(SafeHTTPError):
                open_request(url, allow_loopback=True, **bad)

    def test_proxy_environment_is_ignored(self) -> None:
        url = f"http://127.0.0.1:{self.server.server_port}/target"
        proxy_env = {
            "http_proxy": "http://127.0.0.1:1",
            "https_proxy": "http://127.0.0.1:1",
            "all_proxy": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "ALL_PROXY": "http://127.0.0.1:1",
            "no_proxy": "",
            "NO_PROXY": "",
        }
        with patch.dict(os.environ, proxy_env):
            with open_request(url, timeout=60, allow_loopback=True) as response:
                self.assertEqual(response.getcode(), 200)
                self.assertEqual(response.read(1024), b"target reached")
        self.assertEqual(_RedirectHandler.hits, ["/target"])

    def test_loopback_connection_uses_one_dns_lookup_and_numeric_socket_address(self) -> None:
        port = self.server.server_port
        url = f"http://localhost:{port}/target"
        # Resolve the server's actual IPv4 bind address, then use it as the pinned
        # result for localhost. This still exercises hostname preservation and the
        # single-resolution boundary without relying on OS-specific localhost order
        # (Windows may return ::1 before the IPv4-only test server's 127.0.0.1).
        ipv4_answers = socket.getaddrinfo("127.0.0.1", port, type=socket.SOCK_STREAM)
        with patch(
            "ai_earn.connectors.safe_http.socket.getaddrinfo", return_value=ipv4_answers
        ) as getaddrinfo:
            with open_request(url, timeout=60, allow_loopback=True) as response:
                self.assertEqual(response.getcode(), 200)
                self.assertEqual(response.read(1024), b"target reached")
        # A second hostname lookup between preflight and connect would re-open the
        # DNS-rebinding window. The HTTP socket is connected to the pinned sockaddr.
        self.assertEqual(getaddrinfo.call_count, 1)
        self.assertEqual(getaddrinfo.call_args.args[:2], ("localhost", port))
        self.assertEqual(_RedirectHandler.hits, ["/target"])

    def test_connection_budget_is_shared_across_pinned_addresses(self) -> None:
        class FakeSocket:
            def __init__(self, error: OSError | None = None) -> None:
                self.error = error
                self.timeouts: list[float] = []
                self.closed = False
                self.connected = False

            def settimeout(self, timeout: float) -> None:
                self.timeouts.append(timeout)

            def connect(self, _sockaddr: object) -> None:
                if self.error is not None:
                    raise self.error
                self.connected = True

            def close(self) -> None:
                self.closed = True

        addresses = (
            (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, ("::1", 8080, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, ("127.0.0.1", 8080)),
        )
        first = FakeSocket(TimeoutError("first address did not respond"))
        second = FakeSocket()
        # The first connect consumes half the deadline. The remaining pinned address
        # still gets the other half instead of being starved by the first socket.
        with (
            patch("ai_earn.connectors.safe_http.socket.socket", side_effect=[first, second]),
            patch(
                "ai_earn.connectors.safe_http.time.monotonic",
                side_effect=[10.0, 10.0, 10.5],
            ),
        ):
            connected = _connect(addresses, timeout=1.0)

        self.assertIs(connected, second)
        self.assertEqual(first.timeouts, [0.5])
        self.assertEqual(second.timeouts, [0.5, 1.0])
        self.assertTrue(first.closed)
        self.assertTrue(second.connected)
        self.assertFalse(second.closed)

    def test_mixed_public_and_private_dns_answers_are_rejected_before_connect(self) -> None:
        answers = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 443)),
        ]
        with (
            patch("ai_earn.connectors.safe_http.socket.getaddrinfo", return_value=answers),
            patch("ai_earn.connectors.safe_http.socket.socket") as socket_factory,
        ):
            with self.assertRaisesRegex(SafeHTTPError, "non-public IP"):
                open_request("https://public.example/metadata", timeout=2)
        socket_factory.assert_not_called()

    def test_loopback_permission_still_allows_public_provider_hosts(self) -> None:
        public_answer = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", 443)),
        ]
        with patch("ai_earn.connectors.safe_http.socket.getaddrinfo", return_value=public_answer):
            _parsed, host, port, addresses = _parse_target(
                "https://public.example/v1/models", allow_loopback=True
            )
        self.assertEqual((host, port), ("public.example", 443))
        self.assertEqual(addresses[0][3][0], "93.184.216.34")

    def test_resolution_failure_is_fail_closed(self) -> None:
        with (
            patch(
                "ai_earn.connectors.safe_http.socket.getaddrinfo",
                side_effect=socket.gaierror("temporary DNS failure"),
            ),
            patch("ai_earn.connectors.safe_http.socket.socket") as socket_factory,
        ):
            with self.assertRaisesRegex(SafeHTTPError, "resolve.*safely"):
                open_request("https://unresolved.example/", timeout=2)
        socket_factory.assert_not_called()

    def test_loopback_exception_cannot_be_used_by_a_public_hostname(self) -> None:
        private_answer = [
            (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 80)),
        ]
        with (
            patch("ai_earn.connectors.safe_http.socket.getaddrinfo", return_value=private_answer),
            patch("ai_earn.connectors.safe_http.socket.socket") as socket_factory,
        ):
            with self.assertRaisesRegex(SafeHTTPError, "non-public IP"):
                open_request("http://public.example/", timeout=2, allow_loopback=True)
        socket_factory.assert_not_called()

    def test_default_outbound_call_sites_reject_private_or_mixed_dns_before_socket(self) -> None:
        from ai_earn import ai_assistant, marketplace_engine, observability, product_research
        from ai_earn.agent.local_agent import LocalAgentClient, LocalAgentClientError, LocalAgentExecutor
        from ai_earn.connectors import auth, sources
        from ai_earn.connectors.base import ConnectorError

        class _QuietLogger:
            def log(self, *_args, **_kwargs) -> None:
                return

        public_url = "https://public.example/resource"
        public_request = urllib.request.Request(public_url)
        local_agent = LocalAgentClient("https://public.example", agent_token="disposable-test-token")
        ollama = LocalAgentExecutor()
        quiet_logger = _QuietLogger()
        cases = (
            (
                "sources.GitHubPublicBountySource default opener",
                lambda: sources.GitHubPublicBountySource().fetch_raw(),
                ConnectorError,
            ),
            (
                "product_research._default_research_opener",
                lambda: product_research._default_research_opener(public_request, timeout=1),
                SafeHTTPError,
            ),
            (
                "marketplace_engine._default_marketplace_opener",
                lambda: marketplace_engine._default_marketplace_opener(public_request, timeout=1),
                SafeHTTPError,
            ),
            (
                "connectors.auth.github_api_get default opener",
                lambda: auth.github_api_get(
                    "https://api.github.com/search/issues?per_page=1&q=outbound-test",
                    token=b"t" * 32,
                ),
                ConnectorError,
            ),
            (
                "ai_assistant._open_direct",
                lambda: ai_assistant._open_direct(public_request, timeout=1),
                SafeHTTPError,
            ),
            (
                "ai_assistant._open_local with a non-loopback host",
                lambda: ai_assistant._open_local(public_request, timeout=1),
                SafeHTTPError,
            ),
            (
                "observability.dispatch_alerts webhook default transport",
                lambda: observability.dispatch_alerts(
                    [{"id": "outbound-test", "severity": "warning", "summary": "synthetic alert"}],
                    webhook_url=public_url,
                    allow_insecure_http_for_test=True,
                    logger=quiet_logger,
                ),
                None,
            ),
            (
                "LocalAgentExecutor Ollama default transport",
                lambda: ollama.execute("ollama_inference", {"prompt": "synthetic test prompt"}),
                LocalAgentClientError,
            ),
            (
                "LocalAgentClient Cloud API default transport",
                lambda: local_agent._call("GET", "/api/v1/agent/health"),
                LocalAgentClientError,
            ),
        )
        answer_sets = {
            "private": [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.20.30.40", 443)),
            ],
            "mixed public and link-local": [
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("1.1.1.1", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 443)),
            ],
        }

        for callsite, invoke, expected_error in cases:
            for dns_case, answers in answer_sets.items():
                with self.subTest(callsite=callsite, dns_case=dns_case):
                    with (
                        patch("ai_earn.connectors.safe_http.socket.getaddrinfo", return_value=answers) as resolver,
                        patch("ai_earn.connectors.safe_http.socket.socket") as socket_factory,
                    ):
                        if expected_error is None:
                            result = invoke()
                            self.assertFalse(result["webhook_dispatched"])
                            self.assertEqual(result["webhook_error"], "SafeHTTPError")
                        else:
                            with self.assertRaises(expected_error):
                                invoke()
                        resolver.assert_called_once()
                        socket_factory.assert_not_called()

    def test_rejects_unsafe_url_and_method_before_dns_or_socket(self) -> None:
        bad_requests = (
            urllib.request.Request("http://user:password@example.org/"),
            urllib.request.Request("file:///etc/passwd"),
            urllib.request.Request("https://example.org/", method="TRACE"),
        )
        with (
            patch("ai_earn.connectors.safe_http.socket.getaddrinfo") as getaddrinfo,
            patch("ai_earn.connectors.safe_http.socket.socket") as socket_factory,
        ):
            for request in bad_requests:
                with self.subTest(request=request.full_url):
                    with self.assertRaises(SafeHTTPError):
                        open_request(request)
        getaddrinfo.assert_not_called()
        socket_factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
