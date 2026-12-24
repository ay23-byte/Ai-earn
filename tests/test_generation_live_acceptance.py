"""Feature 012 live-acceptance runner, exercised without any real provider.

A loopback HTTP server stands in for the provider, so the real adapter, consent,
ledger, worker, sandbox, preview and Chromium paths run. Its answers are fixtures:
nothing here is, or may be reported as, live-provider acceptance.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn import generation_cli
from ai_earn.generation import live_acceptance as live
from ai_earn.generation.artifacts import GeneratedArtifacts
from ai_earn.generation.build import BuildOutcome, BuildResult, build_project, sandbox_prerequisites_met
from ai_earn.generation.plan import plan_prompt
from ai_earn.generation.preview import isolation_available
from ai_earn.generation.provider_events import ProviderCallRecorder
from ai_earn.generation.providers import ProviderAdapter
from ai_earn.generation.provider_factory import generation_provider_from_env
from ai_earn.generation.worker import SPECIFICATION_PREFIX
from tests.product_spec_test_utils import acknowledge_disclosed_fit
from tests.test_generation_routes import _Base

KEY = "sk-" + "b" * 40
SCENARIO = live.load_scenario()
PLAN = {
    "title": "Digital services website",
    "summary": "A single page website for a digital services business awaiting owner review.",
    "entities": [{"name": "section", "fields": [{"name": "title", "type": "text"}]}],
    "pages": [{"path": "/", "title": "Home", "purpose": "All sections"}],
    "api": [],
    "tests": ["The page contains every section."],
}


def _site(extra: str = "", *, status: str = "200 OK") -> str:
    name, scope, price, about, contact = SCENARIO["required_placeholders"]
    links = "".join(f"<a href='#{s}'>{s.title()}</a> " for s in SCENARIO["required_sections"])
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'><title>Digital services</title>"
        "<style>body{font-family:sans-serif;margin:1rem;overflow-wrap:anywhere}nav a{margin-right:.5rem}"
        "@media(min-width:700px){#services{columns:2}}</style></head><body>"
        f"<header><nav aria-label='Main'>{links}</nav></header><main>"
        f"<section id='hero'><h1>{name}</h1><p>Websites and digital content.</p></section>"
        f"<section id='services'><h2>Services</h2><p>{scope}</p></section>"
        f"<section id='pricing'><h2>Pricing</h2><p>{price}</p></section>"
        f"<section id='about'><h2>About</h2><p>{about}</p></section>"
        f"<section id='contact'><h2>Contact</h2><p>{contact}</p></section>{extra}</main></body></html>"
    )
    return (
        f"HTML = {html!r}\n\n\ndef application(environ, start_response):\n"
        f"    start_response({status!r}, [('Content-Type', 'text/html; charset=utf-8')])\n"
        "    return [HTML.encode('utf-8')]\n"
    )


_TEST = (
    "import unittest\nfrom app import application\n\n\nclass PageTests(unittest.TestCase):\n"
    "    def test_page(self):\n        seen = []\n"
    "        body = b''.join(application({'PATH_INFO': '/'}, lambda s, h: seen.append(s)))\n"
    "        self.assertEqual(seen, ['200 OK'])\n        self.assertIn(b\"id='contact'\", body)\n"
)


class _Endpoint(BaseHTTPRequestHandler):
    """Fixture endpoint. ``script`` maps a stage to its reply, HTTP status, or a callable giving one."""

    requests: list[dict] = []
    script: dict = {}

    def log_message(self, *args) -> None:
        return

    def do_POST(self) -> None:  # noqa: N802
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        prompt = json.loads(raw)["messages"][-1]["content"]
        stage = (
            "repair" if "Repair one failed" in prompt
            else "source" if "You are generating the source files" in prompt else "plan"
        )
        type(self).requests.append({"stage": stage, "prompt": prompt})
        reply = type(self).script[stage]
        if callable(reply):
            reply = reply()
        if isinstance(reply, int):
            self.send_response(reply)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        finish = "stop"
        if isinstance(reply, tuple):
            reply, finish = reply
        body = json.dumps({
            "model": "fixture-model-served",
            "choices": [{"index": 0, "finish_reason": finish,
                         "message": {"role": "assistant", "content": json.dumps(reply)}}],
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _TTY(io.StringIO):
    def isatty(self) -> bool:
        return True


def _source(app: str) -> dict:
    return {"files": [
        {"path": "app.py", "content": app},
        {"path": "tests/test_generated_application.py", "content": _TEST},
    ]}


def _fake_browser(config, output_dir):
    """Stands in for Chromium in tests about everything except the browser."""
    views = []
    for name in ("desktop", "mobile"):
        image = f"image-{name}".encode()
        (output_dir / f"{name}.png").write_bytes(image)
        views.append({"name": name, "screenshot_sha256": hashlib.sha256(image).hexdigest()})
    return {
        "result": "passed", "served_artifact_sha256": config["artifact_sha256"], "views": views,
        "failures": [], "text": "Websites and digital content.",
    }


#: Some Linux hosts, GitHub's runners among them, have ``unshare`` but refuse namespaces.
HOST_EXECUTES = build_project(live._HOST_PROBE).outcome is BuildOutcome.PASSED


def _fixture_build(files, **_kwargs) -> BuildResult:
    """Stands in for the sandbox only where the host refuses it. It runs no generated code."""
    failed = b"500 Broken" in files["app.py"]
    return BuildResult(
        outcome=BuildOutcome.FAILED if failed else BuildOutcome.PASSED,
        detail="Fixture build result; the sandbox was not used.", executed=True, duration_ms=1,
        error_class="test_failure" if failed else "",
        output_tail="AssertionError: ['500 Broken'] != ['200 OK']" if failed else "",
    )


class _LiveBase(_Base):
    username, password = "owner", "StrongPass!1234"

    def setUp(self) -> None:
        super().setUp()
        _Endpoint.requests = []
        _Endpoint.script = {"plan": PLAN, "source": _source(_site())}
        endpoint = ThreadingHTTPServer(("127.0.0.1", 0), _Endpoint)
        thread = threading.Thread(target=endpoint.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(endpoint.server_close)
        self.addCleanup(endpoint.shutdown)
        environ = patch.dict(os.environ, {
            "AI_EARN_ENV": "development",
            "AI_EARN_AUTH_DB": str(self.auth.storage.path),
            "AI_EARN_STATE_DB": str(self.state.path),
            "AI_EARN_ARTIFACTS_DIR": str(self.root / "live-artifacts"),
            "AI_EARN_GENERATION_PROVIDER": "openai",
            "AI_EARN_GENERATION_MODEL": "fixture-model",
            "AI_EARN_GENERATION_BASE_URL": f"http://127.0.0.1:{endpoint.server_port}",
            "AI_EARN_GENERATION_MAX_OUTPUT_TOKENS": "4096",
            "AI_EARN_GENERATION_TIMEOUT_SECONDS": "30",
            "AI_EARN_LIVE_AI_APPROVED": "1",
            "AI_EARN_LIVE_AI_API_KEY": KEY,
        })
        environ.start()
        self.addCleanup(environ.stop)
        if not HOST_EXECUTES:
            build = patch("ai_earn.generation.build.build_project", side_effect=_fixture_build)
            build.start()
            self.addCleanup(build.stop)
        self.sha = "a" * 40
        for target, value in (
            ("clean_code_sha", lambda: self.sha),
            ("require_execution_host", lambda: None),
        ):
            patcher = patch.object(generation_cli, target, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runner = self.make_runner(self.token)
        draft = live.prepare_scenario(self.runner._api, self.token, SCENARIO)
        engine = self.runner._api.product_specifications
        self.draft = draft
        approved = engine.approve(
            self.token, draft["id"], revision_id=draft["revision_id"], content_hash=draft["content_hash"],
            confirmed=True, operation_key="live-test-approve",
        )
        self.spec = acknowledge_disclosed_fit(engine, self.token, approved, operation_prefix="live-test")

    def make_runner(self, token: str, browser=_fake_browser) -> live.LiveAcceptance:
        from ai_earn.dashboard_metrics import DashboardMetrics
        from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer

        server = EarnOSHTTPServer(
            ("127.0.0.1", 0), EarnOSHandler, self.auth, self.state,
            DashboardMetrics(self.auth, self.state), DASHBOARD_ROOT,
            generation_provider=generation_provider_from_env(),
        )
        self.addCleanup(server.server_close)
        return live.LiveAcceptance(
            server=server, token=token, code_sha=self.sha, scenario=SCENARIO, browser=browser
        )

    def authorize(self) -> str:
        return self.runner.authorize(self.spec["id"], self.runner.disclose(self.spec["id"]))

    def cli(self, *args: str, answers: tuple[str, ...] = (), username: str | None = None, browser=_fake_browser):
        out, err = _TTY(), io.StringIO()
        stdin = _TTY("".join(f"{line}\n" for line in (username or self.username, *answers)))
        original = generation_cli.LiveAcceptance
        with patch("ai_earn.auth_cli.getpass.getpass", return_value=self.password), patch.object(
            generation_cli, "LiveAcceptance", side_effect=lambda **kw: original(**kw, browser=browser)
        ):
            code = generation_cli.run(args, os.environ, stdin, out, err)
        return code, out.getvalue(), err.getvalue()

    def phrase(self) -> str:
        return "AUTHORIZE " + self.runner.disclose(self.spec["id"])["disclosure"]["sha256"][:12]


class RefusalTests(_LiveBase):
    """Nothing reaches the endpoint without an exact, interactive authorization."""

    def tearDown(self) -> None:
        self.assertEqual(_Endpoint.requests, [])
        super().tearDown()

    def generations(self) -> int:
        with self.state.transaction() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM product_generations").fetchone()[0])

    def test_without_the_flag_only_the_disclosure_is_shown(self) -> None:
        code, out, err = self.cli("accept-live", "--specification", self.spec["id"])
        self.assertEqual((code, err), (0, ""))
        for expected in ("openai", "fixture-model", "http://127.0.0.1", self.spec["revision_id"],
                         self.spec["content_hash"], "Call ceiling: 12", "Output tokens per call: 4096",
                         "Time limit per call: 30 seconds"):
            self.assertIn(expected, out)
        self.assertNotIn(KEY, out)
        self.assertEqual(self.generations(), 0)

    def test_the_flag_alone_is_not_an_authorization(self) -> None:
        for answer in ("", "yes", "AUTHORIZE 000000000000"):
            with self.subTest(answer=answer):
                code, out, _err = self.cli(
                    "accept-live", "--specification", self.spec["id"], "--approve-live", answers=(answer,)
                )
                self.assertEqual(code, 2)
                self.assertIn("Not authorized", out)
        self.assertEqual(self.generations(), 0)

    def test_pipes_are_refused_before_sign_in(self) -> None:
        err = io.StringIO()
        with patch("ai_earn.auth_cli.getpass.getpass", side_effect=AssertionError("must not prompt")):
            code = generation_cli.run(
                ["accept-live", "--specification", self.spec["id"], "--approve-live"],
                os.environ, io.StringIO("owner\n"), _TTY(), err,
            )
        self.assertEqual(code, 2)
        self.assertIn("interactive terminal", err.getvalue())

    def test_wrong_password_and_other_owner_are_refused(self) -> None:
        with patch.object(self, "password", "not the right password"):
            self.assertEqual(self.cli("accept-live", "--specification", self.spec["id"], "--approve-live")[0], 2)
        with patch.object(self, "password", "StrongPass!5678"):
            code, out, err = self.cli(
                "accept-live", "--specification", self.spec["id"], "--approve-live", username="other"
            )
        self.assertEqual(code, 2)
        self.assertNotIn("Disclosure SHA-256", out)
        self.assertNotIn(self.spec["content_hash"], out + err)

    def test_incomplete_or_simulated_configuration_is_refused(self) -> None:
        for change in (
            {"AI_EARN_GENERATION_MODEL": ""},
            {"AI_EARN_GENERATION_MAX_OUTPUT_TOKENS": ""},
            {"AI_EARN_GENERATION_MAX_OUTPUT_TOKENS": "999999"},
            {"AI_EARN_GENERATION_TIMEOUT_SECONDS": ""},
            {"AI_EARN_GENERATION_PROVIDER": "ollama", "AI_EARN_GENERATION_MODEL": "some-model:cloud"},
            {"AI_EARN_GENERATION_PROVIDER": "ollama", "AI_EARN_GENERATION_MODEL": "some-model:120b-cloud"},
            {"AI_EARN_LIVE_AI_APPROVED": ""},
            {"AI_EARN_LIVE_AI_API_KEY": ""},
            {"AI_EARN_GENERATION_PROVIDER": ""},
            {"AI_EARN_GENERATION_PROVIDER": "stub"},
            {"AI_EARN_ENV": "production"},
        ):
            with self.subTest(change=change), patch.dict(os.environ, change):
                code, _out, err = self.cli("accept-live", "--specification", self.spec["id"], "--approve-live")
                self.assertEqual(code, 2)
                self.assertTrue(err)
                self.assertNotIn(KEY, err)

    def test_preparing_the_scenario_never_asks_the_saved_assistant_provider(self) -> None:
        # The dashboard's writing assistant has its own saved provider, which drafts
        # ordinary specifications. The acceptance scenario is a fixed file.
        from ai_earn.ai_provider_config import AIProviderConfigs

        base_url = os.environ["AI_EARN_GENERATION_BASE_URL"]
        for provider, key in (("ollama", None), ("openai", KEY)):
            with self.subTest(provider=provider):
                AIProviderConfigs(self.auth, self.state).configure(
                    self.token, provider=provider, model="saved-model", base_url=base_url, api_key=key,
                    operation_key=f"saved-assistant-{provider}",
                )
                code, out, err = self.cli("prepare-scenario")
                self.assertEqual((code, err), (0, ""), out)
                self.assertIn("It is not approved", out)
                self.assertEqual(_Endpoint.requests, [])

    def test_configuration_changed_after_disclosure_is_refused(self) -> None:
        disclosed = self.runner.disclose(self.spec["id"])
        with patch.dict(os.environ, {"AI_EARN_LIVE_AI_API_KEY": "sk-" + "c" * 40}):
            changed = self.make_runner(self.token)
        with self.assertRaises(live.LiveAcceptanceError):
            changed.authorize(self.spec["id"], disclosed)
        self.assertEqual(self.generations(), 0)

    def test_a_specification_that_is_not_the_scenario_is_refused(self) -> None:
        with self.assertRaisesRegex(live.LiveAcceptanceError, "differs from the acceptance scenario"):
            self.runner.disclose(self.specification_id)

    def test_an_edited_revision_makes_the_disclosure_stale(self) -> None:
        disclosed = self.runner.disclose(self.spec["id"])
        self.runner._api.product_specifications.patch(
            self.token, self.spec["id"], patch={"product_category": "Changed"}, operation_key="live-test-late-edit",
            expected_revision_id=self.spec["revision_id"], expected_hash=self.spec["content_hash"],
        )
        with self.assertRaises(live.LiveAcceptanceError):
            self.runner.authorize(self.spec["id"], disclosed)

    def test_revocation_before_execution_stops_every_call(self) -> None:
        generation_id = self.authorize()
        status, _body = self.runner._api.dispatch(
            "POST", f"/api/v1/workspace/generation/{generation_id}/cancel", self.token, {}, operation_key="live-cancel-1"
        )
        self.assertEqual(status, 200)
        self.runner.execute(generation_id)
        report = self.runner.verify(generation_id)["report"]
        self.assertEqual((report["result"], report["provider_calls"]["calls_started"]), ("cancelled", 0))
        self.assertIsNotNone(report["consent"]["revoked_at"])
        self.assertIn(
            "product_generation_consent_revoked", [e["event"] for e in self.runner.history(generation_id)]
        )

    def test_only_the_authorized_job_is_claimed(self) -> None:
        from ai_earn.worker.cloud_worker import CloudWorker, CloudWorkerError

        first, second = self.authorize(), self.authorize()
        worker = CloudWorker(self.state, artifact_store=self.store)
        job = str(self.runner._generation(second)["job_id"])
        claimed = worker.claim_next_job(owner_id=self.owner_id, job_id=job)
        self.assertEqual(claimed["id"], job)
        self.assertIsNone(worker.claim_next_job(owner_id=self.owner_id, job_id=job))
        with self.assertRaises(CloudWorkerError):
            worker.claim_next_job(job_id=job)
        with self.assertRaisesRegex(live.LiveAcceptanceError, "not available"):
            self.runner.execute(second)
        self.assertEqual(self.runner._generation(first)["status"], "queued")


class OutcomeTests(_LiveBase):
    """Each kind of failure is reported as what it was, and never retried."""

    def run_once(self) -> dict:
        generation_id = self.authorize()
        self.runner.execute(generation_id)
        return self.runner.verify(generation_id)["report"]

    def stages(self) -> list[str]:
        return [item["stage"] for item in _Endpoint.requests]

    def test_provider_failure(self) -> None:
        _Endpoint.script["plan"] = 503
        report = self.run_once()
        self.assertEqual((report["result"], report["failed_stage"], report["failure_code"]),
                         ("failed", "provider", "provider_unavailable"))
        self.assertEqual(self.stages(), ["plan"])
        status, body = self.runner._api.dispatch(
            "GET", f"/api/v1/workspace/generation/{report['generation_id']}", self.token
        )
        self.assertEqual((status, body["data"]["failure"]["code"]), (200, "provider_unavailable"))

    def test_truncated_output_is_never_used(self) -> None:
        _Endpoint.script["source"] = (_source(_site()), "length")
        report = self.run_once()
        self.assertEqual(report["failure_code"], "provider_output_truncated")
        self.assertEqual(report["attempts"], [])

    def test_invalid_output_is_a_validation_failure(self) -> None:
        _Endpoint.script["source"] = {"files": [{"path": "../escape.py", "content": "x"}]}
        report = self.run_once()
        self.assertEqual((report["failed_stage"], report["failure_code"]),
                         ("generation_validation", "provider_output_invalid"))

    def test_lost_response_is_outcome_unknown_and_is_not_resent(self) -> None:
        with patch("ai_earn.ai_assistant._open_direct", side_effect=TimeoutError("fixture")):
            report = self.run_once()
        self.assertEqual((report["result"], report["failure_code"]), ("outcome_unknown", "provider_outcome_unknown"))
        self.assertEqual(report["provider_calls"]["calls_started"], 1)
        self.assertEqual(self.stages(), [])

    def test_interrupted_run_is_settled_by_verify_without_a_call(self) -> None:
        generation_id = self.authorize()
        row = self.runner._generation(generation_id)
        provider = self.runner._server.generation_provider
        ProviderCallRecorder(
            self.state, owner_id=self.owner_id, generation_id=generation_id,
            revision_id=row["revision_id"], revision_hash=row["revision_hash"],
        ).start(
            stage="plan", prompt="sent before the crash", provider="openai", model="fixture-model", mode="external",
            provider_config_sha256=ProviderAdapter(provider).configuration_sha256(),
        )
        with self.state.transaction() as conn:
            conn.execute("UPDATE product_generations SET status='generating' WHERE id=?", (generation_id,))
        report = self.runner.verify(generation_id)["report"]
        self.assertEqual((report["result"], report["provider_calls"]["calls_outcome_unknown"]), ("outcome_unknown", 1))
        self.assertEqual(self.stages(), [])

    @unittest.skipUnless(sandbox_prerequisites_met(), "Linux build namespaces are unavailable on this host")
    def test_build_failure_repair_and_refused_repair(self) -> None:
        broken = _source(_site(status="500 Broken"))
        _Endpoint.script = {"plan": PLAN, "source": broken, "repair": {"path": "app.py", "content": _site()}}
        report = self.run_once()
        self.assertEqual((report["result"], [a["outcome"] for a in report["attempts"]]), ("passed", ["failed", "passed"]))
        authors = [a["authoring_provider_call_id"] for a in report["attempts"]]
        by_call = {e["provider_call_id"]: e["stage"] for e in report["provider_calls"]["events"]}
        self.assertEqual([by_call[call] for call in authors], ["source", "repair"])

        _Endpoint.script["repair"] = {"path": "app.py", "content": "import socket\n" + _site()}
        report = self.run_once()
        self.assertEqual((report["failed_stage"], report["failure_code"]), ("repair", "repair_refused"))
        self.assertIn("network access", report["attempts"][-1]["repair_refused"])

        _Endpoint.script["repair"] = {"path": "app.py", "content": broken["files"][0]["content"] + "# still\n"}
        report = self.run_once()
        self.assertEqual((report["failed_stage"], report["failure_code"]), ("build", "test_failure"))
        self.assertEqual(len(report["attempts"]), live.MAX_BUILD_ATTEMPTS)


@unittest.skipUnless(sandbox_prerequisites_met(), "Linux build namespaces are unavailable on this host")
class EvidenceTests(_LiveBase):
    def passed(self) -> tuple[str, str, dict]:
        generation_id = self.authorize()
        self.runner.execute(generation_id)
        result = self.runner.verify(generation_id)
        self.assertEqual(result["report"]["result"], "passed", result["report"]["problems"])
        return generation_id, result["report_sha256"], result["report"]

    def stored(self, pattern: str) -> list[Path]:
        return sorted((self.root / "live-artifacts").rglob(pattern))

    def test_report_binds_everything_and_survives_restart(self) -> None:
        generation_id, digest, report = self.passed()
        self.assertEqual(report["code_sha"], self.sha)
        self.assertEqual((report["revision_id"], report["revision_hash"]),
                         (self.spec["revision_id"], self.spec["content_hash"]))
        self.assertEqual(report["artifact_sha256"], report["attempts"][-1]["candidate_sha256"])
        self.assertTrue(report["provider_calls"]["destination_is_loopback"])
        received = [e for e in report["provider_calls"]["events"] if e["event_kind"] == "response_received"]
        # The endpoint sent no counters, so none may be reported.
        self.assertEqual(received[0]["usage"], {"provenance": "provider_reported", "reported_model": "fixture-model-served"})
        text = json.dumps(report)
        for secret in (KEY, self.token, self.password, "You are generating"):
            self.assertNotIn(secret, text)
        source_prompt = _Endpoint.requests[1]["prompt"]
        for placeholder in SCENARIO["required_placeholders"]:
            self.assertIn(placeholder, source_prompt)

        restarted = self.make_runner(self.auth.login(self.username, self.password))
        self.assertEqual(restarted.latest_report(generation_id), (digest, report))
        self.assertEqual(len(_Endpoint.requests), 2)
        events = [e["event"] for e in restarted.history(generation_id)]
        for event in (live.AUTHORIZED_EVENT, "product_generation_ready", live.REPORT_EVENT + ":passed"):
            self.assertIn(event, events)

    def test_other_owner_gets_nothing(self) -> None:
        generation_id, digest, _report = self.passed()
        other = self.make_runner(self.other_token)
        for call in (
            lambda: other.history(generation_id),
            lambda: other.read_report(generation_id, digest),
            lambda: other.verify(generation_id),
            lambda: other.export(generation_id, self.root / "stolen"),
            lambda: other.review(generation_id, digest, "REJECT"),
            lambda: self.runner.use_token(self.other_token),
        ):
            with self.assertRaises(live.LiveAcceptanceError):
                call()
        self.assertFalse((self.root / "stolen").exists())

    def test_a_label_without_lineage_is_not_provenance(self) -> None:
        with patch("ai_earn.generation.worker.record_provider_lineage"):
            generation_id = self.authorize()
            self.runner.execute(generation_id)
        report = self.runner.verify(generation_id)["report"]
        self.assertEqual((report["provider"], report["result"], report["failure_code"]),
                         ("openai", "failed", "artifact_lineage_unproven"))

    def test_other_commit_or_unauthorized_generation_cannot_pass(self) -> None:
        generation_id, _digest, _report = self.passed()
        self.sha = "b" * 40
        report = self.make_runner(self.token).verify(generation_id)["report"]
        self.assertEqual((report["result"], report["failure_code"]), ("failed", "provenance_unproven"))

    def test_replaced_artifact_or_edited_report_is_detected(self) -> None:
        generation_id, digest, _report = self.passed()
        GeneratedArtifacts(self.runner._store).store_generation(
            owner_id=self.owner_id, generation_id=generation_id, files={"app.py": b"HTML = 'swapped'\n"}
        )
        with self.assertRaisesRegex(live.LiveAcceptanceError, "no longer matches"):
            self.runner.review(generation_id, digest, "ACCEPT")
        self.assertEqual(self.runner.verify(generation_id)["report"]["failure_code"], "artifact_lineage_unproven")
        path = next(p for p in self.stored("*.json") if digest in p.name)
        path.write_bytes(path.read_bytes().replace(b'"passed"', b'"failed"'))
        with self.assertRaisesRegex(live.LiveAcceptanceError, "changed after"):
            self.runner.read_report(generation_id, digest)

    def test_browser_problems_fail_the_run(self) -> None:
        def with_text(text: str, **changes):
            return lambda config, out: {**_fake_browser(config, out), "text": text, **changes}

        generation_id, _digest, _report = self.passed()
        for browser, problem in (
            (with_text("Websites from $499"), "price"),
            (with_text("Write to sales@invented.example"), "email address"),
            (with_text("Trusted by 250+ clients"), "client claim"),
            (with_text("ok", served_artifact_sha256="0" * 64), "not served the persisted artifact"),
            (with_text("ok", failures=["mobile: page overflows"]), "overflows"),
        ):
            with self.subTest(problem=problem):
                report = self.make_runner(self.token, browser).verify(generation_id)["report"]
                self.assertEqual((report["result"], report["failed_stage"]), ("failed", "browser"))
                self.assertIn(problem, " ".join(report["problems"]))
        absent = self.make_runner(self.token, lambda c, o: {"result": "not_executed", "failures": ["no browser"]})
        self.assertEqual(absent.verify(generation_id)["report"]["result"], "blocked")

    def test_cli_run_report_export_and_review(self) -> None:
        code, out, err = self.cli(
            "accept-live", "--specification", self.spec["id"], "--approve-live", answers=(self.phrase(),)
        )
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("Provider calls: 2 of 12", out)
        self.assertIn("only you can confirm that a real model answered", out)
        generation_id = re.search(r"Generation: ([0-9a-f]{32})", out).group(1)
        digest = re.search(r"Report SHA-256: ([0-9a-f]{64})", out).group(1)

        target = self.root / "review"
        code, out, _err = self.cli("live-report", "--generation", generation_id, "--export", str(target))
        self.assertEqual(code, 0)
        self.assertEqual({p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()}, {
            "report.json", "desktop.png", "mobile.png", "source/app.py", "source/tests/test_generated_application.py",
        })
        self.assertEqual(hashlib.sha256((target / "report.json").read_bytes()).hexdigest(), digest)

        self.assertEqual(self.cli("live-review", "--generation", generation_id, answers=("ACCEPT",))[0], 2)
        code, _out, _err = self.cli("live-review", "--generation", generation_id, answers=(f"ACCEPT {digest[:12]}",))
        self.assertEqual(code, 0)
        self.assertEqual(self.runner.history(generation_id)[-1]["event"], live.REVIEW_EVENTS["ACCEPT"])
        self.assertEqual(len(_Endpoint.requests), 2)

    def test_real_chromium_checks_the_exact_artifact(self) -> None:
        if not HOST_EXECUTES:
            self.skipTest("this host refused an isolated test build")
        isolated, reason = isolation_available()
        if not isolated:
            self.skipTest(f"preview isolation is unavailable ({reason})")
        if not (live._BROWSER_DIR / "node_modules" / "@sparticuz" / "chromium").is_dir():
            self.skipTest("run npm ci --prefix tools/browser_qa to install pinned Chromium QA dependencies")
        generation_id, _digest, _report = self.passed()
        report = self.make_runner(self.token, live.run_chromium).verify(generation_id)["report"]
        self.assertEqual(report["result"], "passed", report["problems"])
        self.assertEqual(report["browser"]["served_artifact_sha256"], report["artifact_sha256"])
        self.assertEqual([v["name"] for v in report["browser"]["views"]], ["desktop", "mobile"])
        self.assertEqual(report["browser"]["external_requests"], 0)

        # The same driver must also reject a page that breaks the scenario.
        _Endpoint.script["source"] = _source(_site(
            "<div style='width:2000px'>wide</div><img src='https://tracker.invalid/p.png'>"
            "<form><input></form><p>Plans from $99</p>"
        ))
        bad = self.authorize()
        self.runner.execute(bad)
        report = self.make_runner(self.token, live.run_chromium).verify(bad)["report"]
        self.assertEqual((report["result"], report["failed_stage"]), ("failed", "browser"))
        problems = " ".join(report["problems"])
        for expected in ("overflows horizontally", "forms", "no alt attribute", "price"):
            self.assertIn(expected, problems)


class SupportTests(unittest.TestCase):
    def test_the_whole_scenario_fits_the_prompt(self) -> None:
        text = json.dumps(SCENARIO["specification"], sort_keys=True, separators=(",", ":"))
        prompt = plan_prompt(SPECIFICATION_PREFIX + text)
        self.assertIn(text, prompt)
        for placeholder in SCENARIO["required_placeholders"]:
            self.assertIn(placeholder, prompt)

    def test_prompts_state_the_rules_the_parsers_enforce(self) -> None:
        prompt = plan_prompt("A page.")
        for rule in ("At least one entity and one page", "start with /", "at most 60", "Each test: at most 200"):
            self.assertIn(rule, prompt)

    def test_an_oversized_specification_is_refused_not_cut(self) -> None:
        from ai_earn.generation.plan import PlanPromptTooLarge

        with self.assertRaises(PlanPromptTooLarge):
            plan_prompt("x" * 20_000)

    def test_code_identity_needs_a_clean_checkout(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with self.assertRaises(live.LiveAcceptanceError):
                live.clean_code_sha(root)
            git = ["git", "-C", name, "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
            (root / "ai_earn").mkdir()
            (root / "ai_earn" / "a.py").write_text("A = 1\n", encoding="utf-8")
            for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "one"]):
                subprocess.run([*git, *args], check=True, capture_output=True)
            self.assertRegex(live.clean_code_sha(root), r"^[0-9a-f]{40}$")
            (root / "ai_earn" / "new.py").write_text("B = 1\n", encoding="utf-8")
            with self.assertRaisesRegex(live.LiveAcceptanceError, "uncommitted"):
                live.clean_code_sha(root)

    def test_a_host_that_refuses_the_sandbox_is_caught_before_any_call(self) -> None:
        refused = BuildResult(outcome=BuildOutcome.NOT_EXECUTED, detail="operation not permitted", executed=False)
        with patch.object(live, "build_project", return_value=refused):
            with self.assertRaisesRegex(live.LiveAcceptanceError, "refused an isolated test build"):
                live.require_execution_host()

    @unittest.skipUnless(HOST_EXECUTES, "this host refused an isolated test build")
    def test_a_capable_host_passes_the_build_check(self) -> None:
        with patch.object(live, "_BROWSER_DIR", Path("/nonexistent")):
            with self.assertRaisesRegex(live.LiveAcceptanceError, "Chromium is missing"):
                live.require_execution_host()

    def test_ollama_keeps_a_large_generation_and_reports_only_given_usage(self) -> None:
        from ai_earn.ai_assistant import AIProviderConfig, AssistantError, OllamaProvider

        reply = {"message": {"content": "x" * 30_000}, "done_reason": "stop"}
        checks = [{"cloud": {"disabled": True}}, {"details": {"format": "gguf"}}]
        provider = OllamaProvider(AIProviderConfig(
            provider="ollama", mode="sandbox", model="m", purpose="generation",
            max_prompt_chars=20_000, max_output_tokens=4096, timeout_seconds=30,
        ))
        with patch.object(provider, "_request", side_effect=[*checks, reply]) as request:
            result = provider.generate("p" * 12_000)
        self.assertEqual((len(result["output"]), result["usage"], result["truncated"]), (30_000, {}, False))
        self.assertGreaterEqual(request.call_args.args[1]["options"]["num_ctx"], 4096 + 3000)

        for field in ("remote_host", "remote_model"):
            with patch.object(provider, "_request", side_effect=[*checks, {**reply, field: "elsewhere"}]):
                with self.assertRaisesRegex(AssistantError, "remote service"):
                    provider.generate("p")


if __name__ == "__main__":
    unittest.main()
