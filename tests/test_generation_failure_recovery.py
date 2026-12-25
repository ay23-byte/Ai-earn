"""Feature 012 failure, cancellation and restart behaviour during provider repair.

Every provider answer comes from a loopback fixture, so these runs are simulated:
they show how failures are handled, not that a real provider was used.
"""
from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

from ai_earn.ai_assistant import (
    AIProviderConfig,
    OllamaProvider,
    OpenAICompatibleProvider,
    ProviderOutcomeUnknownError,
)
from ai_earn.generation.artifacts import GeneratedAttemptArtifacts
from ai_earn.generation.jobs import recorded_failure_code
from ai_earn.generation.provider_events import list_provider_events
from ai_earn.worker.cloud_worker import CloudWorker
from tests.test_generation_live_acceptance import PLAN, _Endpoint, _LiveBase, _site, _source

BROKEN = _site(status="500 Broken")


class _Crash(BaseException):
    """The worker process disappears; nothing in the pipeline may handle it."""


class RepairInterruptionTests(_LiveBase):
    def setUp(self) -> None:
        super().setUp()
        _Endpoint.script = {
            "plan": PLAN, "source": _source(BROKEN), "repair": {"path": "app.py", "content": _site()},
        }
        self.store = self.runner._store
        self.generation_id = self.authorize()

    def stages(self) -> list[str]:
        return [item["stage"] for item in _Endpoint.requests]

    def worker(self) -> CloudWorker:
        return CloudWorker(
            self.state, artifact_store=self.store, generation_provider=self.runner._server.generation_provider
        )

    def run_job(self) -> str:
        worker = self.worker()
        return worker.execute_claimed_job(worker.claim_next_job(owner_id=self.owner_id))["result"]["status"]

    def view(self) -> dict:
        status, body = self.runner._api.dispatch(
            "GET", f"/api/v1/workspace/generation/{self.generation_id}", self.token
        )
        self.assertEqual(status, 200, body)
        return body["data"]

    def kinds(self) -> list[str]:
        return [
            event["event_kind"]
            for event in list_provider_events(self.state, owner_id=self.owner_id, generation_id=self.generation_id)
            if event["event_kind"] != "candidate_bound"
        ]

    def assert_first_attempt_intact(self) -> None:
        """The rejected first version stays recorded, readable and unchanged."""
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT outcome,detail FROM product_generation_attempts WHERE generation_id=? AND attempt_number=1",
                (self.generation_id,),
            ).fetchone()
        files, digest = GeneratedAttemptArtifacts(self.store).read_attempt(
            owner_id=self.owner_id, generation_id=self.generation_id, attempt_number=1
        )
        self.assertEqual(files["app.py"].decode(), BROKEN)
        self.assertEqual(str(row["outcome"]), "failed")
        self.assertTrue(str(row["detail"]).startswith(f"candidate_sha256={digest};"))

    def attempt_count(self) -> int:
        with self.state.transaction() as conn:
            return int(conn.execute(
                "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?", (self.generation_id,)
            ).fetchone()[0])

    def test_cancellation_during_repair_wins_over_a_successful_repair(self) -> None:
        def cancel_then_answer() -> dict:
            status, body = self.runner._api.dispatch(
                "POST", f"/api/v1/workspace/generation/{self.generation_id}/cancel", self.token, {}
            )
            self.cancelled = (status, body)
            return {"path": "app.py", "content": _site()}

        _Endpoint.script["repair"] = cancel_then_answer
        self.assertEqual(self.run_job(), "cancelled")
        self.assertIn(self.cancelled[0], {200, 202}, self.cancelled[1])
        self.assertEqual(self.view()["status"], "cancelled")
        self.assertEqual(self.stages(), ["plan", "source", "repair"])
        self.assert_first_attempt_intact()
        self.assertIsNone(self.worker().claim_next_job(owner_id=self.owner_id))

    def test_revoking_consent_during_generation_stops_the_repair_call(self) -> None:
        def revoke_then_answer() -> dict:
            self.runner._api.dispatch(
                "POST", f"/api/v1/workspace/generation/{self.generation_id}/consent/revoke", self.token, {}
            )
            return _source(BROKEN)

        _Endpoint.script["source"] = revoke_then_answer
        self.assertEqual(self.run_job(), "failed")
        self.assertEqual(self.stages(), ["plan", "source"])
        self.assertEqual(self.failure_class(), "provider_call_blocked")
        self.assert_first_attempt_intact()

    def failure_class(self) -> str:
        with self.state.transaction() as conn:
            return recorded_failure_code(conn, self.owner_id, self.generation_id)

    def test_repair_timeout_is_outcome_unknown_and_is_not_resent(self) -> None:
        provider = self.runner._server.generation_provider
        object.__setattr__(provider.config, "timeout_seconds", 3)
        # The consent covers the configuration, so authorize the changed one.
        self.generation_id = self.authorize()
        _Endpoint.script["repair"] = lambda: time.sleep(6) or {"path": "app.py", "content": _site()}
        job = str(self.runner._generation(self.generation_id)["job_id"])
        worker = self.worker()
        result = worker.execute_claimed_job(worker.claim_next_job(owner_id=self.owner_id, job_id=job))
        self.assertEqual(result["result"]["status"], "failed")
        self.assertEqual(self.kinds()[-1], "outcome_unknown")
        self.assertEqual(self.failure_class(), "provider_outcome_unknown")
        self.assertEqual(self.stages(), ["plan", "source", "repair"])
        self.assertEqual(self.attempt_count(), 1)
        self.assert_first_attempt_intact()
        self.assertEqual(self.runner.verify(self.generation_id)["report"]["result"], "outcome_unknown")

    def test_worker_restart_during_repair_never_resends_the_request(self) -> None:
        provider = self.runner._server.generation_provider
        original = provider.generate

        def generate(prompt: str, **kwargs):
            if "Repair one failed" in prompt:
                raise _Crash()
            return original(prompt, **kwargs)

        crashed = self.worker()
        with patch.object(provider, "generate", side_effect=generate), self.assertRaises(_Crash):
            crashed.execute_claimed_job(crashed.claim_next_job(owner_id=self.owner_id))
        self.assertEqual(self.kinds()[-1], "started")

        replacement = self.worker()
        claimed = replacement.claim_next_job(owner_id=self.owner_id, now=int(time.time()) + 3600)
        self.assertIsNotNone(claimed, "an expired lease must be recoverable")
        self.assertEqual(replacement.execute_claimed_job(claimed)["result"]["status"], "failed")
        self.assertEqual(self.kinds()[-1], "outcome_unknown")
        self.assertEqual(self.failure_class(), "provider_outcome_unknown")
        self.assertEqual(self.stages(), ["plan", "source"])
        self.assert_first_attempt_intact()

    def test_a_worker_that_lost_its_lease_cannot_settle_the_repair(self) -> None:
        def reclaimed_then_answer() -> dict:
            other = self.worker()
            claimed = other.claim_next_job(owner_id=self.owner_id, now=int(time.time()) + 3600)
            self.other = other.execute_claimed_job(claimed)["result"]["status"]
            return {"path": "app.py", "content": _site()}

        _Endpoint.script["repair"] = reclaimed_then_answer
        stale = self.worker()
        result = stale.execute_claimed_job(stale.claim_next_job(owner_id=self.owner_id))
        self.assertEqual(self.other, "failed")
        self.assertNotIn("ready", json.dumps(result))
        self.assertEqual(self.view()["status"], "failed")
        self.assertEqual(self.kinds()[-1], "outcome_unknown")
        self.assertEqual(self.attempt_count(), 1)
        self.assert_first_attempt_intact()

    def test_an_exhausted_call_budget_blocks_repair_before_any_request(self) -> None:
        with patch("ai_earn.generation.provider_events.MAX_PROVIDER_CALLS_PER_GENERATION", 2):
            self.assertEqual(self.run_job(), "failed")
        self.assertEqual(self.stages(), ["plan", "source"])
        self.assertEqual(self.failure_class(), "provider_call_blocked")
        self.assert_first_attempt_intact()

    def test_a_failed_repair_call_is_a_provider_failure(self) -> None:
        _Endpoint.script["repair"] = 503
        self.assertEqual(self.run_job(), "failed")
        self.assertEqual(self.failure_class(), "provider_unavailable")
        report = self.runner.verify(self.generation_id)["report"]
        self.assertEqual((report["failed_stage"], report["failure_code"]), ("provider", "provider_unavailable"))
        self.assert_first_attempt_intact()

    def test_attempt_snapshots_match_their_recorded_digests_after_success(self) -> None:
        self.assertEqual(self.run_job(), "ready")
        self.assert_first_attempt_intact()
        files, _digest = GeneratedAttemptArtifacts(self.store).read_attempt(
            owner_id=self.owner_id, generation_id=self.generation_id, attempt_number=2
        )
        self.assertEqual(hashlib.sha256(files["app.py"]).digest(), hashlib.sha256(_site().encode()).digest())

    def test_an_oversized_answer_is_refused_and_counts_against_the_budget(self) -> None:
        _Endpoint.script["plan"] = {**PLAN, "summary": "x" * (3 * 1024 * 1024)}
        self.assertEqual(self.run_job(), "failed")
        self.assertEqual((self.stages(), self.kinds()), (["plan"], ["started", "failed"]))
        self.assertEqual(self.failure_class(), "provider_unavailable")
        self.assertEqual(self.attempt_count(), 0)


class _Trickle(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.do_POST()

    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(200)
        if self.path in ("/api/status", "/api/show"):  # the locality checks answer promptly; generation trickles
            shown = b'{"cloud": {"disabled": true}, "details": {"format": "gguf"}}'
            self.send_header("Content-Length", str(len(shown)))
            self.end_headers()
            self.wfile.write(shown)
            return
        self.send_header("Content-Length", "1000")
        self.end_headers()
        try:
            for _ in range(80):
                self.wfile.write(b" ")
                time.sleep(0.1)
        except OSError:
            pass


class TotalTimeoutTests(unittest.TestCase):
    def test_a_trickling_provider_cannot_outlast_the_configured_timeout(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Trickle)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for name, provider_type in (("ollama", OllamaProvider), ("openai", OpenAICompatibleProvider)):
            with self.subTest(provider=name), patch.dict(os.environ, {"AI_EARN_LIVE_AI_APPROVED": "1"}):
                provider = provider_type(AIProviderConfig(
                    provider=name, mode="live" if name == "openai" else "sandbox", model="fixture-model",
                    base_url=f"http://127.0.0.1:{server.server_port}", timeout_seconds=1,
                    api_key=b"k" * 40 if name == "openai" else None,
                ))
                began = time.monotonic()
                with self.assertRaises(ProviderOutcomeUnknownError):
                    provider.generate("fixture prompt")
                self.assertLess(time.monotonic() - began, 6)


if __name__ == "__main__":
    unittest.main()
