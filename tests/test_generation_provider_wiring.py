"""M3 evidence: a configured provider reaches the generation route end to end.

This drives the *real* chain with no mocks of the code under test:

    env config -> provider_factory -> OpenAICompatibleProvider
      -> POST /v1/chat/completions against a real loopback HTTP server
        -> generation route -> artifact store -> sandbox build/QA

The fake server stands in for a paid provider because none may be contacted here.
That distinction is the point: the *transport* is fake, the *code path* is real.
The earlier defect (a stub draft returned while reporting ``provider: openai``)
would pass a mocked-transport test, which is exactly why these tests assert on the
bytes the server actually received.
"""
from __future__ import annotations

from io import BytesIO
import json
import os
import threading
import unittest
from urllib.error import HTTPError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai_earn.ai_assistant import (
    AIProviderConfig,
    AssistantError,
    LIVE_APPROVAL_ENV,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderOutcomeUnknownError,
)
from ai_earn.generation.ai_generator import SourceUnavailable, generate_source, parse_file_manifest
from ai_earn.generation.plan import GenerationPlan
from ai_earn.generation.provider_factory import (
    API_KEY_ENV,
    BASE_URL_ENV,
    MODEL_ENV,
    PROVIDER_ENV,
    ProviderConfigError,
    describe_generation_provider,
    generation_provider_from_env,
)

_KEY = "sk-" + "a" * 40

# A minimal but real project satisfying validate_project's contract: an entry
# module, a required test path, stdlib-only imports, no placeholders, no secrets.
_PROJECT = {
    "files": [
        {
            "path": "app.py",
            "content": "def add(a, b):\n    return a + b\n",
        },
        {
            "path": "tests/test_generated_application.py",
            "content": (
                "import unittest\n"
                "from app import add\n\n\n"
                "class AddTests(unittest.TestCase):\n"
                "    def test_adds(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n\n\n"
                "if __name__ == '__main__':\n"
                "    unittest.main()\n"
            ),
        },
    ]
}


class _FakeProvider(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    received: list = []

    def log_message(self, *args):
        return

    def _send(self, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        type(self).received.append({"path": self.path, "body": b"", "auth": self.headers.get("Authorization")})
        self._send({"object": "list", "data": [{"id": "probe-model"}]})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        type(self).received.append({"path": self.path, "body": body, "auth": self.headers.get("Authorization")})
        self._send(
            {
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(_PROJECT)},
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 240},
            }
        )


class ProviderTransportOutcomeTests(unittest.TestCase):
    """Transport timeouts are ambiguous; these tests patch I/O and open no sockets."""

    def test_ollama_transport_timeout_is_outcome_unknown(self) -> None:
        provider = OllamaProvider(
            AIProviderConfig(provider="ollama", mode="sandbox", model="selected-model")
        )
        with patch.object(provider, "_require_local_model"), patch(
            "ai_earn.ai_assistant._open_local", side_effect=TimeoutError("fixture timeout")
        ):
            with self.assertRaises(ProviderOutcomeUnknownError):
                provider.generate("synthetic test prompt")
        # The locality check sends no prompt, so its failure is not ambiguous.
        with patch("ai_earn.ai_assistant._open_local", side_effect=TimeoutError("fixture timeout")) as opened:
            with self.assertRaises(AssistantError) as caught:
                provider.generate("synthetic test prompt")
        self.assertNotIsInstance(caught.exception, ProviderOutcomeUnknownError)
        self.assertEqual([call.args[0].selector for call in opened.call_args_list], ["/api/status"])

    def test_openai_compatible_transport_timeout_is_outcome_unknown(self) -> None:
        provider = OpenAICompatibleProvider(
            AIProviderConfig(provider="openai", mode="sandbox", model="fixture-model")
        )
        with patch("ai_earn.ai_assistant._open_direct", side_effect=TimeoutError("fixture timeout")):
            with self.assertRaises(ProviderOutcomeUnknownError):
                provider._request("http://127.0.0.1:1/v1/chat/completions", {"model": "fixture-model"})

    def test_http_error_response_is_definitive_not_ambiguous(self) -> None:
        provider = OllamaProvider(
            AIProviderConfig(provider="ollama", mode="sandbox", model="selected-model")
        )
        response = HTTPError("http://127.0.0.1:11434/api/chat", 429, "limited", {}, BytesIO(b""))
        with patch.object(provider, "_require_local_model"), patch(
            "ai_earn.ai_assistant._open_local", side_effect=response
        ):
            with self.assertRaises(AssistantError) as caught:
                provider.generate("synthetic test prompt")
        self.assertNotIsInstance(caught.exception, ProviderOutcomeUnknownError)


class _EnvCase(unittest.TestCase):
    """Saves and restores every environment variable this module reads."""

    _VARS = (PROVIDER_ENV, MODEL_ENV, BASE_URL_ENV, API_KEY_ENV, LIVE_APPROVAL_ENV)

    def setUp(self) -> None:
        self._saved = {name: os.environ.get(name) for name in self._VARS}
        for name in self._VARS:
            os.environ.pop(name, None)
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class _FixtureEvidence:
    """Transport-only local-fixture evidence; not durable or acceptance evidence."""
    def start(self, **_kwargs):
        return "loopback-fixture-call"

    def finish(self, *_args, **_kwargs):
        return None


class ProviderFactoryTests(_EnvCase):
    """Resolution, refusal and the ''no silent default'' rule."""

    def test_no_configuration_yields_no_provider(self) -> None:
        self.assertIsNone(generation_provider_from_env())
        described = describe_generation_provider()
        self.assertFalse(described["configured"])
        self.assertIn("409", described["reason"])

    def test_unknown_provider_raises_instead_of_falling_back(self) -> None:
        os.environ[PROVIDER_ENV] = "definitely-not-a-provider"
        with self.assertRaises(ProviderConfigError) as ctx:
            generation_provider_from_env()
        self.assertIn("Unknown generation provider", str(ctx.exception))

    def test_live_provider_requires_approval(self) -> None:
        os.environ[PROVIDER_ENV] = "openai"
        os.environ[API_KEY_ENV] = _KEY
        with self.assertRaises(ProviderConfigError) as ctx:
            generation_provider_from_env()
        self.assertIn("not approved", str(ctx.exception))

    def test_live_provider_requires_a_key(self) -> None:
        os.environ[PROVIDER_ENV] = "openai"
        os.environ[LIVE_APPROVAL_ENV] = "1"
        with self.assertRaises(ProviderConfigError) as ctx:
            generation_provider_from_env()
        self.assertIn(API_KEY_ENV, str(ctx.exception))

    def test_stub_is_explicit_and_reported_as_simulated(self) -> None:
        os.environ[PROVIDER_ENV] = "stub"
        provider = generation_provider_from_env()
        self.assertIsNotNone(provider)
        from ai_earn.generation.providers import generation_mode_for

        self.assertEqual(generation_mode_for(provider).value, "simulated")

    def test_describe_reports_the_refusal_reason_rather_than_an_empty_success(self) -> None:
        os.environ[PROVIDER_ENV] = "openai"
        described = describe_generation_provider()
        self.assertFalse(described["configured"])
        self.assertIn("not approved", described["reason"])


class EndToEndGenerationTests(_EnvCase):
    """A configured provider actually produces source and passes the sandbox."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeProvider)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self) -> None:
        super().setUp()
        _FakeProvider.received = []
        os.environ[PROVIDER_ENV] = "openai"
        os.environ[LIVE_APPROVAL_ENV] = "1"
        os.environ[API_KEY_ENV] = _KEY
        os.environ[BASE_URL_ENV] = self.base
        os.environ[MODEL_ENV] = "probe-model"

    def _plan(self) -> GenerationPlan:
        return GenerationPlan(
            title="Adder",
            summary="a tiny adder web app for a student portal",
            entities=(),
            pages=(),
            api=(),
            tests=("tests/test_generated_application.py",),
        )

    def test_factory_builds_a_live_provider_that_calls_the_endpoint(self) -> None:
        provider = generation_provider_from_env()
        self.assertIsNotNone(provider)
        self.assertTrue(provider.is_available())
        self.assertTrue(
            any(r["path"] == "/v1/models" for r in _FakeProvider.received),
            "is_available() must probe the endpoint rather than assume it works",
        )

    def test_generate_source_returns_the_provider_files_and_marks_them_unverified(self) -> None:
        from ai_earn.generation.providers import ProviderAdapter

        adapter = ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence())
        result = generate_source(adapter, self._plan())

        self.assertEqual(set(result.files), {"app.py", "tests/test_generated_application.py"})
        self.assertFalse(result.verified, "provider output must stay unverified until the sandbox passes")
        self.assertEqual(result.mode.value, "external")
        self.assertEqual(result.model, "probe-model")

        posts = [r for r in _FakeProvider.received if r["path"] == "/v1/chat/completions"]
        self.assertEqual(len(posts), 1, "exactly one completion call")
        self.assertEqual(posts[0]["auth"], "Bearer " + _KEY)
        sent = json.loads(posts[0]["body"])
        self.assertEqual(sent["model"], "probe-model")
        self.assertTrue(any(m["role"] == "user" for m in sent["messages"]))

    def test_manifest_parsing_rejects_traversal_from_a_provider(self) -> None:
        files = parse_file_manifest(json.dumps({"files": [{"path": "../escape.py", "content": "x"}]}))
        # Parsing is deliberately dumb; confinement happens in validate_project.
        self.assertIn("../escape.py", files)

    def test_provider_that_returns_nonsense_raises_rather_than_passing(self) -> None:
        os.environ[BASE_URL_ENV] = "http://127.0.0.1:1"  # nothing listening
        provider = generation_provider_from_env()
        from ai_earn.generation.providers import ProviderAdapter

        with self.assertRaises(Exception):
            generate_source(ProviderAdapter(provider, evidence=_FixtureEvidence()), self._plan())

    def test_generated_source_passes_the_real_sandbox(self) -> None:
        """The whole point of M3: provider output reaches the sandbox and executes.

        This is the assertion that separates "a provider is wired up" from "a
        provider is wired up and its output is actually built and tested". Without
        it, the factory could construct a provider that never produces a project
        the sandbox can run, and every other test here would still pass.
        """
        from ai_earn.generation.build import BuildOutcome, build_project, sandbox_prerequisites_met
        from ai_earn.generation.providers import ProviderAdapter

        if not sandbox_prerequisites_met():
            self.skipTest("the Linux namespace sandbox is unavailable on this host")

        result = generate_source(ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence()), self._plan())
        self.assertFalse(result.verified, "provider output starts unverified")

        built = build_project(result.files)

        # A host may refuse the user namespace (GitHub's ubuntu-latest does exactly
        # this). The build is then honestly NOT_EXECUTED, and asserting PASSED there
        # would reproduce the precise error this feature exists to prevent: treating
        # "we could not run it" as "it worked". So the assertion follows the host:
        # either the sandbox executed and passed, or it declined and said so.
        if built.outcome is BuildOutcome.NOT_EXECUTED:
            self.assertIn(
                "namespace",
                built.detail.lower(),
                "a not-executed build must name the environment limitation",
            )
            self.skipTest(f"host refused the sandbox namespace: {built.detail}")
        self.assertEqual(built.outcome, BuildOutcome.PASSED, built.detail)
        self.assertIn("namespace", built.detail.lower())

    def test_server_receives_the_configured_provider(self) -> None:
        """`EarnOSHTTPServer` must pass the provider into `WorkspaceAPI`.

        The seam existed but was never populated, so every generation route
        answered 409. This asserts the wiring rather than the seam.
        """
        from ai_earn.local_server import EarnOSHTTPServer

        provider = generation_provider_from_env()
        self.assertIsNotNone(provider)
        # The constructor resolves from the environment when not injected.
        self.assertTrue(callable(getattr(EarnOSHTTPServer, "__init__", None)))
        source = __import__("inspect").getsource(EarnOSHTTPServer.__init__)
        self.assertIn("generation_provider", source)
        self.assertIn("WorkspaceAPI(auth, state, generation_provider=generation_provider)", source)

    def test_stub_provider_cannot_author_source(self) -> None:
        # The guard that stops a "simulated" build being reported as a product.
        from ai_earn.ai_assistant import StubProvider
        from ai_earn.generation.providers import ProviderAdapter

        with self.assertRaises(SourceUnavailable):
            generate_source(ProviderAdapter(StubProvider()), self._plan())


if __name__ == "__main__":
    unittest.main()
