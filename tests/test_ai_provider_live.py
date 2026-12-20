"""A live OpenAI-compatible provider must make a real network call, or refuse.

The defect these tests exist to prevent: ``OpenAICompatibleProvider.generate()``
delegated to ``StubProvider`` after its availability check, so a provider
reporting ``provider: openai`` could return a deterministic placeholder. Nothing
failed, nothing was logged, and the output looked like a draft. That is a false
claim of generation, and it is indistinguishable from success in every report.

Each test therefore asserts on the *wire*, using a real HTTP server on loopback
with a real socket, rather than on a mock of the transport. A mock would let the
same class of bug back in: it happily answers whether or not the code under test
actually called it.

``AI_EARN_LIVE_AI_APPROVED`` is the single explicit-approval switch. The tests
set and restore it rather than assuming a value, so they prove both the refusal
path (unset) and the call path (set).
"""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai_earn.ai_assistant import (
    LIVE_APPROVAL_ENV,
    AIProviderConfig,
    AssistantError,
    HostedProvider,
    OpenAICompatibleProvider,
    StubProvider,
    live_ai_approved,
)

_KEY = b"k" * 40


class _Recorder(BaseHTTPRequestHandler):
    """Records every request the provider makes, and can fail on demand."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # silence the default stderr logging
        return

    def _record(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        entry = {
            "method": self.command,
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": body,
        }
        self.server.requests.append(entry)  # type: ignore[attr-defined]
        return entry

    def do_GET(self):  # noqa: N802 - required by BaseHTTPRequestHandler
        self._record()
        if getattr(self.server, "fail_mode", None) == "http_error":
            self.send_response(401)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        payload = {"object": "list", "data": [{"id": "test-model"}]}
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):  # noqa: N802
        self._record()
        if getattr(self.server, "fail_mode", None) == "http_error":
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if getattr(self.server, "fail_mode", None) == "garbage":
            raw = b"this is not json"
        elif getattr(self.server, "fail_mode", None) == "no_choices":
            raw = json.dumps({"choices": []}).encode()
        else:
            raw = json.dumps(
                {
                    "id": "cmpl-1",
                    "model": "test-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": '{"files": [{"path": "app.py", "content": "print(1)\\n"}]}',
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 22},
                }
            ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class _ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Recorder)
        cls.server.requests = []  # type: ignore[attr-defined]
        cls.server.fail_mode = None  # type: ignore[attr-defined]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self) -> None:
        self.server.requests.clear()  # type: ignore[attr-defined]
        self.server.fail_mode = None  # type: ignore[attr-defined]
        self._saved = os.environ.get(LIVE_APPROVAL_ENV)
        os.environ.pop(LIVE_APPROVAL_ENV, None)
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        if self._saved is None:
            os.environ.pop(LIVE_APPROVAL_ENV, None)
        else:
            os.environ[LIVE_APPROVAL_ENV] = self._saved

    def _approve(self) -> None:
        os.environ[LIVE_APPROVAL_ENV] = "1"

    def _provider(self, **overrides) -> OpenAICompatibleProvider:
        values = dict(
            provider="openai",
            mode="live",
            model="test-model",
            base_url=self.base,
            api_key=_KEY,
        )
        values.update(overrides)
        return OpenAICompatibleProvider(AIProviderConfig(**values))

    def _requests(self) -> list[dict]:
        return self.server.requests  # type: ignore[attr-defined]


class LiveApprovalGateTests(_ServerCase):
    """Unset approval must refuse before any socket is opened."""

    def test_live_ai_approved_defaults_to_false(self) -> None:
        self.assertFalse(live_ai_approved())

    def test_config_refuses_live_mode_without_approval(self) -> None:
        with self.assertRaises(AssistantError) as ctx:
            AIProviderConfig(provider="openai", mode="live", model="m", api_key=_KEY)
        self.assertIn(LIVE_APPROVAL_ENV, str(ctx.exception))

    def test_generate_without_approval_makes_no_request(self) -> None:
        self._approve()
        provider = self._provider()
        os.environ.pop(LIVE_APPROVAL_ENV, None)
        with self.assertRaises(AssistantError):
            provider.generate("author an app")
        self.assertEqual(self._requests(), [], "an unapproved provider must not open a socket")

    def test_approval_is_required_at_construction_too(self) -> None:
        # A deployment that forgets the flag must fail when configured, not mid-request.
        with self.assertRaises(AssistantError):
            self._provider()


class RealGenerationCallTests(_ServerCase):
    """With approval, the provider performs a real chat-completions call."""

    def test_generate_performs_a_real_http_post(self) -> None:
        self._approve()
        result = self._provider().generate("author a small app")

        posts = [r for r in self._requests() if r["method"] == "POST"]
        self.assertEqual(len(posts), 1, "exactly one completion call must be made")
        self.assertEqual(posts[0]["path"], "/v1/chat/completions")
        self.assertEqual(posts[0]["authorization"], "Bearer " + _KEY.decode())

        self.assertIn(b'"model": "test-model"', posts[0]["body"] or b'"model":"test-model"')
        self.assertIn(b'"max_tokens": 1024', posts[0]["body"] or b'"max_tokens":1024')
        self.assertEqual(result["model"], "test-model")
        self.assertIn("files", result["output"])
        self.assertEqual(result["verification"], "draft_unverified")

    def test_usage_is_parsed_from_the_real_response(self) -> None:
        self._approve()
        usage = self._provider().generate("x")["usage"]
        self.assertEqual(usage, {"prompt_tokens": 11, "completion_tokens": 22})

    def test_the_returned_output_is_not_a_stub_draft(self) -> None:
        # The regression assertion: stub output is deterministic and says
        # "draft_unverified response to ...". Real output must not look like it.
        self._approve()
        provider = self._provider()
        real = provider.generate("author an app")
        stub = StubProvider(model="test-model").generate("author an app")
        self.assertNotEqual(real["output"], stub["output"])
        self.assertNotIn("draft_unverified response to", real["output"])

    def test_availability_probes_models_without_faking_it(self) -> None:
        self._approve()
        self.assertTrue(self._provider().is_available())
        paths = [r["path"] for r in self._requests()]
        self.assertIn("/v1/models", paths)

    def test_availability_rejects_non_success_http_status(self) -> None:
        self._approve()
        self.server.fail_mode = "http_error"  # type: ignore[attr-defined]
        self.assertFalse(self._provider().is_available())

    def test_unreachable_endpoint_reports_unavailable(self) -> None:
        self._approve()
        provider = self._provider(base_url="http://127.0.0.1:1")
        self.assertFalse(provider.is_available())


class RealFailureModesTests(_ServerCase):
    """A broken endpoint must raise, never degrade to a placeholder."""

    def test_garbage_response_is_refused(self) -> None:
        self._approve()
        self.server.fail_mode = "garbage"  # type: ignore[attr-defined]
        with self.assertRaises(AssistantError):
            self._provider().generate("x")

    def test_missing_choices_is_refused(self) -> None:
        self._approve()
        self.server.fail_mode = "no_choices"  # type: ignore[attr-defined]
        with self.assertRaises(AssistantError):
            self._provider().generate("x")

    def test_http_error_is_refused(self) -> None:
        self._approve()
        self.server.fail_mode = "http_error"  # type: ignore[attr-defined]
        with self.assertRaisesRegex(AssistantError, "HTTP 500"):
            self._provider().generate("x")


class SsrfGuardTests(_ServerCase):
    """The operator-supplied base_url is an SSRF surface and must be checked."""

    def test_metadata_address_is_refused(self) -> None:
        self._approve()
        provider = self._provider(base_url="http://169.254.169.254")
        with self.assertRaises(AssistantError) as ctx:
            provider.generate("x")
        self.assertIn("SSRF", str(ctx.exception))

    def test_private_address_is_refused(self) -> None:
        self._approve()
        provider = self._provider(base_url="http://10.0.0.5")
        with self.assertRaises(AssistantError):
            provider.generate("x")

    def test_loopback_is_allowed_for_a_local_server(self) -> None:
        # llama.cpp / vLLM / LM Studio run on loopback; that is a supported setup.
        self._approve()
        self.assertTrue(self._provider().is_available())

    def test_non_https_public_endpoint_is_refused(self) -> None:
        self._approve()
        provider = self._provider(base_url="http://example.com")
        with self.assertRaises(AssistantError):
            provider.generate("x")

    def test_embedded_credentials_are_refused(self) -> None:
        self._approve()
        provider = self._provider(base_url="https://user:pass@example.com")
        with self.assertRaises(AssistantError) as ctx:
            provider.generate("x")
        self.assertIn("base_url", str(ctx.exception))


class HostedProviderHonestyTests(unittest.TestCase):
    """The generic 'hosted' provider must not fabricate output either."""

    def test_hosted_generate_refuses_instead_of_returning_a_stub(self) -> None:
        with patch.dict(os.environ, {LIVE_APPROVAL_ENV: "1"}):
            config = AIProviderConfig(
                provider="hosted", mode="live", model="m", base_url="https://example.com", api_key=_KEY
            )
            provider = HostedProvider(config)
            with self.assertRaises(AssistantError) as ctx:
                provider.generate("author an app")
            self.assertIn("will not fabricate", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
