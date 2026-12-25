"""A model promised as local must not carry the user's text to another service.

The Ollama here is a loopback stand-in that copies the forwarding rules in
Ollama's published source. No real Ollama service or model is contacted.
"""
from __future__ import annotations

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from ai_earn.agent.local_agent import LocalAgentClientError, LocalAgentExecutor
from ai_earn.ai_api import AIWorkspaceAPI
from ai_earn.ai_assistant import AIProviderConfig, AssistantError, ModelNotLocalError, OllamaProvider
from ai_earn.ai_provider_config import AIProviderConfigs
from ai_earn.generation.provider_factory import ProviderConfigError, generation_provider_from_env
from ai_earn.ollama_locality import local_only_name, model_name_refusal, show_refusal
from ai_earn.product_specifications import ProductSpecificationEngine
from tests.test_generation_consent_browser_e2e import _DashboardBrowser
from tests.test_generation_live_acceptance import KEY, _Endpoint, _LiveBase

SECRET = "Confidential planner for the Zephyr acquisition team"
LOCAL = "local-notes:4b"
CHECKED = ["/api/status", "/api/show"]
ALIAS = "private-notes:latest"  # an innocent name copied from a cloud model
REMOTE = {"remote_model": "big-model:120b", "remote_host": "https://ollama.com:443"}
CLOUD_NAMES = (
    "kimi-k2:cloud", "KIMI-K2:CLOUD", "kimi-k2: Cloud", " kimi-k2:cloud ", "gpt-oss:120b-cloud", "gpt-oss:120B-Cloud",
    "gpt-oss-cloud", "library/gpt-oss:cloud", "ollama.com/library/gpt-oss:20b-cloud", "host.example:5000/me/x:cloud",
    "kimi-k2:cloud-latest", "kimi-k2:4b_cloud", "kimi-k2:4b:cloud",
)
MALFORMED = (
    "", " ", "model name", "model\u200b:4b", "model:\uff43loud", "model:cl\u043eud", "model:", ":4b", "a//b", "/a", "a/",
    "http://ollama.com/x", "model:4b:local", "kimi-k2:cloud:4b", "model:local", "model:LOCAL", "model@sha256:abc", "model?x", "-model", "a/b/c/d", "x" * 129, None, 7,
)


class _Ollama(BaseHTTPRequestHandler):
    """Copies the rules of Ollama's published source (v0.18.0 to v0.40.25).

    ``leaked`` records each request body that Ollama would pass to ollama.com.
    ``source_aware=False`` copies releases before v0.18.0, where ``name:tag:local``
    is not a valid name. ``after`` runs once a path has been answered, which is how
    another program changes the service between two of our requests.
    """

    def _answer(self, body: dict) -> tuple[int, object]:
        server = self.server
        if self.path == "/api/status":
            return 200, {"cloud": {"disabled": server.cloud_disabled, "source": "env" if server.cloud_disabled else "none"}}  # type: ignore[attr-defined]
        if self.path == "/api/tags":
            marked = lambda name: REMOTE if name in server.cloud_models and server.tags_mark_remote else {}  # type: ignore[attr-defined]  # noqa: E731
            return 200, {"models": [{"name": name, **marked(name)} for name in (LOCAL, ALIAS)]}
        asked = body["model"]
        name, _, source = asked.rpartition(":")
        if source != "local" or not server.source_aware:  # type: ignore[attr-defined]
            name, source = asked, ""
        if name.count(":") != 1:
            return 400, {"error": "invalid model name"}
        if name not in (LOCAL, ALIAS):
            return 404, {"error": f"model '{asked}' not found"}
        if name in server.cloud_models:  # type: ignore[attr-defined]
            if source == "local":
                return 404, {"error": f"model '{asked}' not found"}
            if server.cloud_disabled:  # type: ignore[attr-defined]
                return 403, {"error": "ollama cloud is disabled: remote model is unavailable"}
            if self.path == "/api/show":
                return 200, {"details": {"format": ""}, "model_info": {}, **REMOTE}
            server.leaked.append(json.dumps(body))  # type: ignore[attr-defined]
            return 200, {"model": asked, "message": {"content": "from ollama.com"}, "response": "from ollama.com", **REMOTE}
        if self.path == "/api/show":
            return 200, {"details": {"format": "gguf"}, "model_info": {}}
        return 200, {"model": asked, "message": {"content": "written on this machine"}, "response": "written on this machine"}

    def _reply(self) -> None:
        server = self.server
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        server.seen.append((self.path, body))  # type: ignore[attr-defined]
        status, reply = server.overrides.get(self.path) or self._answer(json.loads(body) if body else {})  # type: ignore[attr-defined]
        server.after.pop(self.path, lambda: None)()  # type: ignore[attr-defined]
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
    server.seen, server.leaked, server.overrides, server.after = [], [], {}, {}  # type: ignore[attr-defined]
    server.cloud_models, server.cloud_disabled, server.source_aware = {ALIAS}, True, True  # type: ignore[attr-defined]
    server.tags_mark_remote, server.elsewhere = True, ""  # type: ignore[attr-defined]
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

    def become_cloud(self, *, cloud_disabled: bool = False, source_aware: bool = True) -> None:
        """Another program replaces the checked model with a cloud alias, and may restart Ollama."""
        self.ollama.cloud_models = {LOCAL, ALIAS}
        self.ollama.cloud_disabled, self.ollama.source_aware = cloud_disabled, source_aware

    def assert_nothing_sent(self) -> None:
        self.assertEqual(self.ollama.leaked, [])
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
                self.assertEqual(self.paths(), CHECKED + ["/api/chat"])
                self.assertEqual([self.ollama.seen[0][1], json.loads(self.ollama.seen[1][1])], ["", {"model": f"{LOCAL}:local"}])
                self.assertEqual(json.loads(self.ollama.seen[2][1])["model"], f"{LOCAL}:local")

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
            with self.subTest(purpose=purpose), self.assertRaisesRegex(ModelNotLocalError, "Could not confirm.*was not sent"):
                self.provider(ALIAS, purpose=purpose).generate(SECRET)
        self.assertEqual(self.paths(), CHECKED * 2)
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
            self.assertEqual(self.paths(), CHECKED + ["/api/chat"])
        self.assertEqual(other.seen, [])

    def test_a_model_replaced_after_the_check_is_never_forwarded(self) -> None:
        """The race left open by PR #161, in each way the service can change."""
        changes = {
            "model replaced": {"cloud_disabled": True},
            "model replaced and cloud features turned on by a restart": {},
            "restarted into a release that does not know ':local'": {"source_aware": False},
        }
        for change, state in changes.items():
            for purpose in ("assistant", "generation"):
                self.ollama.seen.clear()
                self.ollama.cloud_models, self.ollama.cloud_disabled, self.ollama.source_aware = {ALIAS}, True, True
                self.ollama.after = {"/api/show": lambda state=state: self.become_cloud(**state)}
                with self.subTest(change=change, purpose=purpose):
                    with self.assertRaises(AssistantError):
                        self.provider(LOCAL, purpose=purpose).generate(SECRET)
                    self.assertEqual(self.ollama.leaked, [], "the prompt left this machine")
                    self.assertEqual(self.paths(), CHECKED + ["/api/chat"], "one attempt, no retry")

    def test_the_same_race_forwards_a_request_that_is_not_marked_local(self) -> None:
        """Control: the stand-in does leak what PR #161 sent, so the test above can fail."""
        self.become_cloud()
        self.provider(LOCAL)._request("/api/chat", {"model": LOCAL, "messages": [{"role": "user", "content": SECRET}]})
        self.assertIn("Zephyr", self.ollama.leaked[0])

    def test_nothing_is_sent_unless_cloud_features_are_reported_off(self) -> None:
        replies = [(200, reply) for reply in (
            {}, [], {"cloud": None}, {"cloud": {}}, {"cloud": {"disabled": False}}, {"cloud": {"disabled": "true"}},
            {"cloud": {"disabled": 1}}, {"disabled": True},
        )] + [(307, {}), (404, {}), (500, {})]
        for status, reply in replies:
            self.ollama.seen.clear()
            self.ollama.overrides = {"/api/status": (status, reply)}
            provider = self.provider(LOCAL)
            with self.subTest(status=status, reply=reply):
                with self.assertRaisesRegex(ModelNotLocalError, "was not sent.*OLLAMA_NO_CLOUD=1"):
                    provider.generate(SECRET)
                self.assertEqual(self.paths(), ["/api/status"])
                self.assertFalse(provider.is_available())
                self.assertIn("OLLAMA_NO_CLOUD=1", provider.info()["refusal"])
        self.assert_nothing_sent()

    def test_a_release_that_cannot_enforce_local_only_gets_no_prompt(self) -> None:
        self.ollama.source_aware = False
        with self.assertRaisesRegex(ModelNotLocalError, "was not sent.*0\\.18\\.0"):
            self.provider(LOCAL).generate(SECRET)
        self.assert_nothing_sent()

    def test_an_answer_that_reports_a_remote_host_is_discarded(self) -> None:
        self.ollama.overrides = {"/api/chat": (200, {"message": {"content": "x"}, **REMOTE})}
        with self.assertRaisesRegex(ModelNotLocalError, "already been sent"):
            self.provider(LOCAL).generate(SECRET)

    def test_the_marked_name_always_has_three_parts(self) -> None:
        """Two parts could be read as an ordinary tag called 'local' by an older release."""
        for name, marked in (("m", "m:latest:local"), ("m:4b", "m:4b:local"), ("host:5000/a/m", "host:5000/a/m:latest:local")):
            with self.subTest(name=name):
                self.assertEqual(local_only_name(name), marked)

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
        with self.assertRaisesRegex(LocalAgentClientError, "was not sent"):
            self.run_job(LOCAL)
        self.assert_nothing_sent()
        self.ollama.overrides = {}
        self.assertEqual(self.run_job(LOCAL)["response"], "written on this machine")
        self.ollama.after = {"/api/show": self.become_cloud}
        with self.assertRaises(LocalAgentClientError):
            self.run_job(LOCAL)
        self.assertEqual((self.ollama.leaked, self.paths()[-1]), ([], "/api/generate"))
        self.ollama.cloud_models, self.ollama.cloud_disabled = {ALIAS}, False
        with self.assertRaisesRegex(LocalAgentClientError, "OLLAMA_NO_CLOUD=1"):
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
            reason = "remote service" if marked else "Could not confirm"
            self.ollama.tags_mark_remote = marked
            with self.subTest(marked=marked):
                status, body = self.call("POST", "chat", {"prompt": SECRET, "external_content": SECRET})
                self.assertEqual((status, body["error"]["code"]), (400, "model_not_local"))
                self.assertIn(reason, body["error"]["message"])
                spec = self.create()
                self.assertEqual(spec["generation"]["provider"], "local_template")
                self.assertIn("Could not confirm", spec["generation"]["fallback_reason"])
                proposal = self.engine.fit_proposal(self.token, spec["id"])
                self.assertIn("Could not confirm", json.dumps(proposal))
        self.assert_nothing_sent()

    def test_no_writing_path_leaks_when_the_model_is_replaced_mid_request(self) -> None:
        self.assertEqual(self.save(LOCAL)[0], 200)
        spec = self.create()
        paths = {
            "chat": lambda: self.call("POST", "chat", {"prompt": SECRET, "external_content": SECRET})[1],
            "draft": lambda: self.create()["generation"],
            "fit": lambda: self.engine.fit_proposal(self.token, spec["id"]),
        }
        for name, use in paths.items():
            self.ollama.cloud_models, self.ollama.cloud_disabled = {ALIAS}, True
            self.ollama.after = {"/api/show": self.become_cloud}
            with self.subTest(path=name):
                shown = json.dumps(use())
                self.assertEqual(self.ollama.leaked, [])
                self.assertIn("refused to run this model", shown)
                self.assertNotIn("from ollama.com", shown)

    def test_a_busy_local_service_is_not_called_unavailable(self) -> None:
        self.assertEqual(self.save(LOCAL)[0], 200)
        for path in ("/api/status", "/api/tags"):
            self.ollama.after = {path: lambda: time.sleep(1.3)}
            with self.subTest(path=path):
                _status, body = self.call("POST", "chat", {"prompt": SECRET})
                self.assertEqual(body["data"]["response"]["output"], "written on this machine")

    def test_a_setting_changed_mid_request_does_not_move_the_request(self) -> None:
        """The checks and the prompt use one frozen setting, so they reach one service."""
        other = _serve(self)
        other.cloud_disabled = False
        self.assertEqual(self.save(LOCAL)[0], 200)

        def change_settings() -> None:
            with self.state.transaction() as conn:
                conn.execute("UPDATE ai_provider_configs SET model=?, base_url=?", (ALIAS, f"http://127.0.0.1:{other.server_port}"))

        self.ollama.after = {"/api/show": change_settings}
        status, body = self.call("POST", "chat", {"prompt": SECRET})
        self.assertEqual((status, body["data"]["response"]["output"]), (200, "written on this machine"))
        self.assertEqual(other.seen, [])
        # The next request uses the new setting, which is checked from the start.
        status, body = self.call("POST", "chat", {"prompt": SECRET})
        self.assertEqual((status, body["error"]["code"]), (400, "model_not_local"))
        self.assertEqual({path for path, _body in other.seen}, {"/api/status"})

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
        self.assertEqual((sent, self.ollama.leaked), ([f"{LOCAL}:local"], []))


if __name__ == "__main__":
    unittest.main()
