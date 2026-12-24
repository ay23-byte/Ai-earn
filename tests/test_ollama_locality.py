"""A model promised as local must not carry the user's text to another service.

The Ollama here is a loopback stand-in that copies the forwarding rules in
Ollama's published source. No real Ollama service or model is contacted.
"""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai_earn.agent.local_agent import LocalAgentClientError, LocalAgentExecutor
from ai_earn.ai_api import AIWorkspaceAPI
from ai_earn.ai_assistant import AIProviderConfig, AssistantError, ModelNotLocalError, OllamaProvider
from ai_earn.ai_provider_config import AIProviderConfigs
from ai_earn.generation.provider_factory import ProviderConfigError, generation_provider_from_env
from ai_earn.ollama_locality import model_name_refusal, show_refusal
from ai_earn.product_specifications import ProductSpecificationEngine
from tests.test_generation_consent_browser_e2e import _DashboardBrowser
from tests.test_generation_live_acceptance import KEY, _Endpoint, _LiveBase

SECRET = "Confidential planner for the Zephyr acquisition team"
LOCAL = "local-notes:4b"
ALIAS = "private-notes:latest"  # an innocent name copied from a cloud model
REMOTE = {"remote_model": "big-model:120b", "remote_host": "https://ollama.com:443"}
CLOUD_NAMES = (
    "kimi-k2:cloud", "KIMI-K2:CLOUD", "kimi-k2: Cloud", " kimi-k2:cloud ", "gpt-oss:120b-cloud", "gpt-oss:120B-Cloud",
    "gpt-oss-cloud", "library/gpt-oss:cloud", "ollama.com/library/gpt-oss:20b-cloud", "host.example:5000/me/x:cloud",
    "kimi-k2:cloud-latest", "kimi-k2:4b_cloud", "kimi-k2:4b:cloud",
)
MALFORMED = (
    "", " ", "model name", "model\u200b:4b", "model:\uff43loud", "model:cl\u043eud", "model:", ":4b", "a//b", "/a", "a/",
    "http://ollama.com/x", "model:4b:local", "kimi-k2:cloud:4b", "model@sha256:abc", "model?x", "-model", "a/b/c/d", "x" * 129, None, 7,
)


class _Ollama(BaseHTTPRequestHandler):
    """Answers like Ollama: only an alias of a cloud model is marked as remote."""

    def _reply(self) -> None:
        server = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        server.seen.append((self.path, body))  # type: ignore[attr-defined]
        model = json.loads(body)["model"] if body else ""
        remote = REMOTE if model == ALIAS or server.swapped and self.path != "/api/show" else {}  # type: ignore[attr-defined]
        status, reply = 200, {}
        if self.path == "/api/tags":
            reply = {"models": [{"name": LOCAL}, {"name": ALIAS, **(REMOTE if server.tags_mark_remote else {})}]}  # type: ignore[attr-defined]
        elif self.path in server.overrides:  # type: ignore[attr-defined]
            status, reply = server.overrides[self.path]  # type: ignore[attr-defined]
        elif self.path == "/api/show":
            reply = {"details": {"format": "" if remote else "gguf"}, "model_info": {}, **remote}
        elif self.path == "/api/chat":
            reply = {"model": model, "message": {"content": "written on this machine"}, **remote}
        elif self.path == "/api/generate":
            reply = {"model": model, "response": "written on this machine", **remote}
        raw = json.dumps(reply).encode()
        self.send_response(status)
        if status == 307:
            self.send_header("Location", server.elsewhere)  # type: ignore[attr-defined]
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = _reply

    def log_message(self, *_args) -> None:
        return


def _serve(case: unittest.TestCase) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ollama)
    server.seen, server.overrides = [], {}  # type: ignore[attr-defined]
    server.swapped, server.tags_mark_remote, server.elsewhere = False, True, ""  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    case.addCleanup(thread.join, 5)
    case.addCleanup(server.server_close)
    case.addCleanup(server.shutdown)
    return server


class _OllamaCase(unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ollama = _serve(self)
        self.url = f"http://127.0.0.1:{self.ollama.server_port}"

    def provider(self, model: str, **extra) -> OllamaProvider:
        return OllamaProvider(AIProviderConfig(
            provider="ollama", mode="sandbox", model=model, base_url=self.url, timeout_seconds=10, **extra
        ))

    def paths(self) -> list[str]:
        return [path for path, _body in self.ollama.seen]

    def assert_nothing_sent(self) -> None:
        self.assertFalse([path for path, body in self.ollama.seen if "Zephyr" in body])
        self.assertFalse({"/api/chat", "/api/generate"} & set(self.paths()))


class NameTests(unittest.TestCase):
    def test_cloud_names_are_recognised_in_every_spelling(self) -> None:
        for name in CLOUD_NAMES:
            with self.subTest(name=name):
                self.assertIn("Ollama cloud model", model_name_refusal(name) or "")

    def test_malformed_names_are_refused(self) -> None:
        for name in MALFORMED:
            with self.subTest(name=name):
                self.assertIsNotNone(model_name_refusal(name))

    def test_ordinary_local_names_are_accepted(self) -> None:
        for name in ("llama3.1", LOCAL, "qwen3.5:4b", "me/notes", "hf.co/user/Repo-GGUF:Q4_K_M", "cloudy:7b", "localhost:5000/a/b:c"):
            with self.subTest(name=name):
                self.assertIsNone(model_name_refusal(name))

    def test_local_weights_need_positive_evidence(self) -> None:
        self.assertIsNone(show_refusal({"details": {"format": "gguf"}}))
        for shown in ({}, {"details": None}, {"details": {}}, {"details": {"format": ""}}, {"details": {"format": 1}},
                      {"details": {"format": "gguf"}, "remote_host": "https://ollama.com"},
                      {"details": {"format": "gguf"}, "remote_model": ["odd"]}):
            with self.subTest(shown=shown):
                self.assertIsNotNone(show_refusal(shown))


class ProviderTests(_OllamaCase):
    def test_a_local_model_is_checked_by_name_then_used(self) -> None:
        for purpose in ("assistant", "generation"):
            with self.subTest(purpose=purpose):
                self.ollama.seen.clear()
                self.assertEqual(self.provider(LOCAL, purpose=purpose).generate(SECRET)["output"], "written on this machine")
                self.assertEqual(self.paths(), ["/api/show", "/api/chat"])
                self.assertEqual(json.loads(self.ollama.seen[0][1]), {"model": LOCAL})

    def test_cloud_and_malformed_names_make_no_request_at_all(self) -> None:
        for name in (*CLOUD_NAMES, "model name", "model:", "a//b"):
            provider = self.provider(name)
            with self.subTest(name=name), self.assertRaises(ModelNotLocalError):
                provider.generate(SECRET, external_content=SECRET)
            self.assertFalse(provider.is_available())
            self.assertIn("was not sent", provider.info()["refusal"])
        self.assertEqual(self.ollama.seen, [])

    def test_an_alias_of_a_cloud_model_is_refused_before_the_prompt(self) -> None:
        for purpose in ("assistant", "generation"):
            with self.subTest(purpose=purpose), self.assertRaisesRegex(ModelNotLocalError, "remote service.*was not sent"):
                self.provider(ALIAS, purpose=purpose).generate(SECRET)
        self.assertEqual(self.paths(), ["/api/show"] * 2)
        self.assert_nothing_sent()

    def test_anything_short_of_a_clear_local_answer_stops_the_request(self) -> None:
        other = _serve(self)
        self.ollama.elsewhere = f"http://127.0.0.1:{other.server_port}/api/show"
        for status, reply in ((200, {}), (200, []), (200, {"details": {"format": ""}}), (307, {}), (403, {}), (404, {}), (500, {})):
            self.ollama.overrides = {"/api/show": (status, reply)}
            with self.subTest(status=status, reply=reply), self.assertRaisesRegex(AssistantError, "was not sent"):
                self.provider(LOCAL).generate(SECRET)
        self.assert_nothing_sent()
        self.assertEqual(other.seen, [], "a redirect must not be followed")

    def test_a_failed_chat_is_not_retried_or_sent_elsewhere(self) -> None:
        other = _serve(self)
        self.ollama.elsewhere = f"http://127.0.0.1:{other.server_port}/api/chat"
        for status in (307, 429, 500, 503):
            self.ollama.seen.clear()
            self.ollama.overrides = {"/api/chat": (status, {"error": "fixture"})}
            with self.subTest(status=status), patch.dict(os.environ, {"HTTP_PROXY": self.ollama.elsewhere, "http_proxy": self.ollama.elsewhere}):
                with self.assertRaises(AssistantError):
                    self.provider(LOCAL).generate(SECRET)
            self.assertEqual(self.paths(), ["/api/show", "/api/chat"])
        self.assertEqual(other.seen, [])

    def test_a_model_swapped_after_the_check_has_its_answer_discarded(self) -> None:
        self.ollama.swapped = True
        with self.assertRaisesRegex(ModelNotLocalError, "already been sent"):
            self.provider(LOCAL).generate(SECRET)

    def test_product_factory_settings_refuse_the_same_names(self) -> None:
        for name in ("kimi-k2:CLOUD", "kimi-k2:cloud-latest", "model name"):
            environ = {"AI_EARN_GENERATION_PROVIDER": "ollama", "AI_EARN_GENERATION_MODEL": name}
            with self.subTest(name=name), patch.dict(os.environ, environ), self.assertRaises(ProviderConfigError):
                generation_provider_from_env()


class LocalAgentTests(_OllamaCase):
    def run_job(self, model: str) -> dict:
        return LocalAgentExecutor(ollama_url=self.url).execute("ollama_inference", {"model": model, "prompt": SECRET})

    def test_the_local_agent_applies_the_same_rule(self) -> None:
        for name in ("kimi-k2:Cloud", "gpt-oss:120b-cloud", ALIAS):
            with self.subTest(name=name), self.assertRaisesRegex(LocalAgentClientError, "was not sent"):
                self.run_job(name)
        self.ollama.overrides = {"/api/show": (404, {})}
        with self.assertRaisesRegex(LocalAgentClientError, "was not sent.*404"):
            self.run_job(LOCAL)
        self.assert_nothing_sent()
        self.ollama.overrides = {}
        self.assertEqual(self.run_job(LOCAL)["response"], "written on this machine")
        self.ollama.swapped = True
        with self.assertRaisesRegex(LocalAgentClientError, "already been sent"):
            self.run_job(LOCAL)


class DashboardTests(_OllamaCase, _LiveBase):
    """The dashboard's own API, and every feature that uses its writing assistant."""

    def setUp(self) -> None:
        super().setUp()
        self.engine = ProductSpecificationEngine(self.auth, self.state)
        self.api = AIWorkspaceAPI(self.auth, self.state, product_specifications=self.engine)
        self.count = 0

    def call(self, method: str, path: str, payload: dict | None = None):
        self.count += 1
        return self.api.dispatch(method, f"/api/v1/ai/{path}", self.token, payload, operation_key=f"locality-{self.count:04d}")

    def save(self, model: str):
        return self.call("POST", "provider", {"provider": "ollama", "model": model, "base_url": self.url})

    def create(self) -> dict:
        self.count += 1
        return self.engine.create(self.token, idea=SECRET, product_type="website_asset", operation_key=f"locality-{self.count:04d}")

    def test_the_api_refuses_to_save_a_cloud_model_and_says_why(self) -> None:
        self.assertEqual(self.save(LOCAL)[0], 200)
        for name in ("kimi-k2:cloud", "  Gpt-OSS:120B-Cloud ", "model name"):
            status, body = self.save(name)
            with self.subTest(name=name):
                self.assertEqual((status, body["error"]["code"]), (400, "ai_policy"))
                self.assertIn("was not sent", body["error"]["message"])
        self.assertEqual(self.call("GET", "status")[1]["data"]["provider_config"]["model"], LOCAL)

    def test_every_writing_path_refuses_an_alias_before_sending(self) -> None:
        status, body = self.save(ALIAS)
        self.assertEqual((status, body["data"]["provider_available"]), (200, False))
        self.assertIn("remote service", body["data"]["provider"]["refusal"])
        for marked in (True, False):  # an Ollama that does not mark aliases in its list
            self.ollama.tags_mark_remote = marked
            with self.subTest(marked=marked):
                status, body = self.call("POST", "chat", {"prompt": SECRET, "external_content": SECRET})
                self.assertEqual((status, body["error"]["code"]), (400, "model_not_local"))
                self.assertIn("remote service", body["error"]["message"])
                spec = self.create()
                self.assertEqual(spec["generation"]["provider"], "local_template")
                self.assertIn("remote service", spec["generation"]["fallback_reason"])
                proposal = self.engine.fit_proposal(self.token, spec["id"])
                self.assertIn("remote service", json.dumps(proposal))
        self.assert_nothing_sent()

    def test_a_cloud_model_saved_before_this_rule_is_refused_and_can_be_replaced(self) -> None:
        self.assertEqual(self.save(LOCAL)[0], 200)
        with self.state.transaction() as conn:
            conn.execute("UPDATE ai_provider_configs SET model='kimi-k2:cloud'")
        self.ollama.seen.clear()
        status, body = self.call("GET", "status")
        self.assertEqual((status, body["data"]["provider_available"]), (200, False))
        self.assertIn("Ollama cloud model", body["data"]["provider"]["refusal"])
        status, body = self.call("POST", "chat", {"prompt": SECRET})
        self.assertEqual((status, body["error"]["code"]), (400, "model_not_local"))
        self.assertIn("Ollama cloud model", self.create()["generation"]["fallback_reason"])
        self.assertEqual(self.ollama.seen, [])
        self.assertEqual(self.save(LOCAL)[0], 200)
        status, body = self.call("POST", "chat", {"prompt": SECRET})
        self.assertEqual((status, body["data"]["response"]["output"]), (200, "written on this machine"))

    def test_a_concurrent_owner_cannot_redirect_a_local_request(self) -> None:
        """Two owners at once: each request must use its own owner's provider."""
        self.assertEqual(self.save(LOCAL)[0], 200)
        self.auth.register("second", "disposable test password")
        other = self.auth.login("second", "disposable test password")
        # The other owner's provider is an external one, already approved in this process.
        AIProviderConfigs(self.auth, self.state).configure(
            other, provider="openai", model="fixture-model", api_key=KEY,
            base_url=os.environ["AI_EARN_GENERATION_BASE_URL"], operation_key="second-owner-provider",
        )
        load, nested = self.api._load_assistant, []

        def load_then_yield(token: str) -> None:
            load(token)
            if token == self.token:  # the other owner's request arrives exactly here
                thread = threading.Thread(target=lambda: nested.append(
                    self.api.dispatch("GET", "/api/v1/ai/development/tools", other)[0]
                ))
                thread.start()
                thread.join(30)

        with patch.object(self.api, "_load_assistant", side_effect=load_then_yield):
            _Endpoint.requests.clear()
            status, body = self.call("POST", "chat", {"prompt": SECRET})
            spec = self.create()
        self.assertEqual(nested, [200, 200])
        self.assertEqual(_Endpoint.requests, [], "text for a local model reached another owner's provider")
        self.assertEqual((status, body["data"]["response"]["output"]), (200, "written on this machine"))
        self.assertEqual(self.paths().count("/api/chat"), 2)
        self.assertNotIn("fixture-model", json.dumps(spec["generation"]))

    def test_an_unavailable_model_is_explained_without_a_fallback(self) -> None:
        self.assertEqual(self.save("not-installed:1b")[0], 200)
        self.ollama.overrides = {"/api/show": (404, {"error": SECRET})}
        status, body = self.call("POST", "chat", {"prompt": SECRET})
        self.assertEqual((status, body["data"]["response"]["verification"]), (200, "not_generated"))
        spec = self.create()
        self.assertEqual(spec["generation"]["provider"], "local_template")
        self.assertRegex(spec["generation"]["fallback_reason"], "Could not confirm.*was not sent.*installed")
        self.assert_nothing_sent()
        self.assertEqual(_Endpoint.requests, [])

    def test_refusals_and_failures_reveal_no_prompt_or_key(self) -> None:
        leaky = {"error": f"{SECRET} {KEY}"}
        self.assertEqual(self.save(LOCAL)[0], 200)
        seen = [self.save("kimi-k2:cloud"), self.save(f"{SECRET} {KEY}")]
        for overrides in ({"/api/show": (500, leaky)}, {"/api/show": (200, leaky)}, {"/api/chat": (500, leaky)}, {"/api/chat": (200, leaky)}):
            self.ollama.overrides = overrides
            seen.append(self.call("POST", "chat", {"prompt": SECRET}))
        self.ollama.overrides = {}
        self.assertEqual(self.save(ALIAS)[0], 200)
        seen.append(self.call("POST", "chat", {"prompt": SECRET, "external_content": KEY}))
        for status, body in seen:
            with self.subTest(status=status, body=body):
                self.assertEqual(status, 400)
                self.assertNotIn("Zephyr", json.dumps(body))
                self.assertNotIn(KEY, json.dumps(body))

    def test_a_remote_endpoint_cannot_be_saved_or_used_as_local(self) -> None:
        self.assertEqual(self.save(LOCAL)[0], 200)
        remote = ("https://ollama.com", "http://ollama.com", "http://192.168.1.9:11434", "http://127.0.0.1.example.com", "http://127.0.0.1@example.com",
                  "http://0.0.0.0:11434", "http://localhost.example.com", "http://169.254.169.254")
        for url in remote:
            with self.subTest(url=url):
                status, _body = self.call("POST", "provider", {"provider": "ollama", "model": LOCAL, "base_url": url})
                self.assertEqual(status, 400)
                with self.assertRaises(AssistantError):
                    AIProviderConfig(provider="ollama", mode="sandbox", model=LOCAL, base_url=url)
        with self.state.transaction() as conn:  # a stored value is checked again when it is used
            conn.execute("UPDATE ai_provider_configs SET base_url='https://ollama.com'")
        self.ollama.seen.clear()
        with patch("ai_earn.ai_assistant._open_local") as local, patch("ai_earn.ai_assistant._open_direct") as direct:
            self.assertEqual(self.call("POST", "chat", {"prompt": SECRET})[0], 400)
            self.assertEqual(self.create()["generation"]["provider"], "local_template")
        local.assert_not_called()
        direct.assert_not_called()

    def test_features_without_a_provider_setting_never_open_a_connection(self) -> None:
        """Proposal, research and documentation drafts build their assistant like this."""
        from ai_earn import ai_assistant

        self.assertEqual(self.save(LOCAL)[0], 200)
        with patch("ai_earn.ai_assistant.open_request") as opened:
            result = ai_assistant.AIAssistant(self.auth, self.state).chat(self.token, SECRET)
        self.assertIn("draft_unverified", result["verification"])
        opened.assert_not_called()


class DashboardBrowserTests(_OllamaCase, _DashboardBrowser):
    def test_chromium_shows_why_a_model_was_refused(self) -> None:
        self.browse("local_model", ollama_url=self.url, prompt=SECRET)
        sent = [json.loads(body)["model"] for path, body in self.ollama.seen if path == "/api/chat"]
        self.assertEqual(sent, [LOCAL])


if __name__ == "__main__":
    unittest.main()
