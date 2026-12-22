"""Durable CloudWorker handoff for Feature 004 product_generation jobs."""
from __future__ import annotations

import json
import types
import unittest
from unittest.mock import patch

from tests.test_generation_routes import _Base

from ai_earn.generation.build import BuildOutcome, BuildResult
from ai_earn.generation.artifacts import GeneratedArtifacts, GeneratedAttemptArtifacts
from ai_earn.worker.cloud_worker import CloudWorker


_PLAN = {
    "title": "Course Planner",
    "summary": "A small course planning web application.",
    "entities": [{"name": "course", "fields": [{"name": "title", "type": "text"}]}],
    "pages": [{"path": "/courses", "title": "Courses", "purpose": "List course plans"}],
    "api": [{"method": "GET", "path": "/api/courses", "purpose": "List course plans"}],
    "tests": ["Course listing is rendered"],
}
_FILES = {
    "files": [
        {
            "path": "app.py",
            "content": (
                "def application(environ, start_response):\n"
                "    start_response('200 OK', [('Content-Type', 'text/plain')])\n"
                "    return [b'course planner']\n"
            ),
        },
        {
            "path": "app/static/styles.css",
            "content": "body { margin: 0; }\n",
        },
        {
            "path": "tests/test_generated_application.py",
            "content": (
                "import unittest\n"
                "from app import application\n\n"
                "class ApplicationTests(unittest.TestCase):\n"
                "    def test_wsgi_response(self):\n"
                "        statuses = []\n"
                "        body = application({'PATH_INFO': '/'}, lambda status, headers: statuses.append(status))\n"
                "        self.assertEqual(statuses, ['200 OK'])\n"
                "        self.assertTrue(body)\n"
            ),
        },
    ]
}


class _FakeExternalProvider:
    # Provider-shaped test double; generation goes only to this in-process fixture.
    config = types.SimpleNamespace(provider="openai", model="fake-1")

    def info(self) -> dict[str, str]:
        return {"provider": "openai", "model": "fake-1"}

    def is_available(self) -> bool:
        return True

    def generate(self, prompt: str) -> dict[str, str]:
        if "You are generating the source files" in prompt:
            output = json.dumps(_FILES)
        else:
            output = json.dumps(_PLAN)
        return {"output": output}


class ProductGenerationWorkerTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.provider = _FakeExternalProvider()
        self.api._generation_provider = self.provider

    def test_cloud_worker_dispatches_and_settles_generation_with_persisted_evidence(self) -> None:
        accepted = self.create_generation(key="worker_generation_job_01")
        generation_id = accepted["generation_id"]
        worker = CloudWorker(
            self.state,
            artifact_store=self.store,
            generation_provider=self.provider,
        )
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["job_type"], "product_generation")

        passed = BuildResult(
            outcome=BuildOutcome.PASSED,
            detail="Generated tests passed in the isolated build runner.",
            executed=True,
            duration_ms=10,
        )
        with patch("ai_earn.generation.build.build_project", return_value=passed):
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["status"], "ready")

        with self.state.transaction() as conn:
            generation = conn.execute(
                "SELECT status,verified,job_id FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, self.owner_id),
            ).fetchone()
            attempts = conn.execute(
                "SELECT attempt_number,kind,outcome,detail FROM product_generation_attempts "
                "WHERE generation_id=? ORDER BY attempt_number",
                (generation_id,),
            ).fetchall()
        self.assertEqual(str(generation["status"]), "ready")
        self.assertEqual(int(generation["verified"]), 1)
        self.assertEqual(str(generation["job_id"]), claimed["id"])
        self.assertEqual(
            [(int(row["attempt_number"]), str(row["kind"]), str(row["outcome"])) for row in attempts],
            [(1, "initial", "passed")],
        )
        self.assertRegex(str(attempts[0]["detail"]), r"^candidate_sha256=[0-9a-f]{64};")
        manifest = GeneratedArtifacts(self.store).manifest(
            owner_id=self.owner_id, generation_id=generation_id
        )
        self.assertEqual({record.path for record in manifest.records}, {
            "app.py", "app/static/styles.css", "tests/test_generated_application.py"
        })
        snapshot, snapshot_digest = GeneratedAttemptArtifacts(self.store).read_attempt(
            owner_id=self.owner_id,
            generation_id=generation_id,
            attempt_number=1,
        )
        self.assertEqual(set(snapshot), {record.path for record in manifest.records})
        self.assertEqual(len(snapshot_digest), 64)
        jobs = worker._worker_store
        with jobs.transaction() as conn:
            settled = conn.execute(
                "SELECT status,lease_id FROM worker_jobs WHERE id=? AND owner_id=?",
                (claimed["id"], self.owner_id),
            ).fetchone()
        self.assertEqual(str(settled["status"]), "completed")
        self.assertIsNone(settled["lease_id"])

    def test_configured_provider_call_evidence_is_bound_to_generated_job(self) -> None:
        import types

        from ai_earn.generation.provider_events import list_provider_events

        class EvidenceProvider(_FakeExternalProvider):
            config = types.SimpleNamespace(provider="openai", model="gpt-test")

            def info(self) -> dict[str, str]:
                return {"provider": "openai", "model": "gpt-test"}

        provider = EvidenceProvider()
        self.api._generation_provider = provider
        accepted = self.create_generation(key="worker_generation_provider_events_01")
        generation_id = accepted["generation_id"]
        worker = CloudWorker(self.state, artifact_store=self.store, generation_provider=provider)
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        passed = BuildResult(
            outcome=BuildOutcome.PASSED,
            detail="Generated tests passed in the isolated build runner.",
            executed=True,
            duration_ms=10,
        )
        with patch("ai_earn.generation.build.build_project", return_value=passed):
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "ready")
        events = list_provider_events(self.state, owner_id=self.owner_id, generation_id=generation_id)
        self.assertEqual([event["event_kind"] for event in events], [
            "started", "response_received", "started", "response_received"
        ])
        self.assertEqual([event["stage"] for event in events], ["plan", "plan", "source", "source"])
        self.assertTrue(all(event["provider"] == "openai" and event["mode"] == "external" for event in events))
        self.assertTrue(all(len(event["request_sha256"]) == 64 for event in events))
        self.assertTrue(all(event["response_sha256"] for event in events if event["event_kind"] == "response_received"))
        self.assertFalse(any("You are generating" in str(event) for event in events))

    def test_provider_repair_uses_actual_failure_and_preserves_attempt_history(self) -> None:
        import types

        from ai_earn.generation.provider_events import list_provider_events

        repair_files = {
            "files": [
                {"path": "app.py", "content": "def message():\n    return 'broken'\n"},
                {
                    "path": "tests/test_generated_application.py",
                    "content": "import unittest\nfrom app import message\n\nclass AppTests(unittest.TestCase):\n    def test_message(self):\n        self.assertEqual(message(), 'fixed')\n",
                },
            ]
        }

        class RepairProvider:
            config = types.SimpleNamespace(provider="openai", model="gpt-test")
            prompts: list[str] = []

            def info(self) -> dict[str, str]:
                return {"provider": "openai", "model": "gpt-test"}

            def is_available(self) -> bool:
                return True

            def generate(self, prompt: str) -> dict[str, str]:
                self.prompts.append(prompt)
                if "Repair one failed generated Python application" in prompt:
                    output = json.dumps({"path": "app.py", "content": "def message():\n    return 'fixed'\n"})
                elif "You are generating the source files" in prompt:
                    output = json.dumps(repair_files)
                else:
                    output = json.dumps(_PLAN)
                return {"output": output, "usage": {"prompt_tokens": 20, "completion_tokens": 15}}

        provider = RepairProvider()
        self.api._generation_provider = provider
        accepted = self.create_generation(key="worker_generation_provider_repair_01")
        generation_id = accepted["generation_id"]
        worker = CloudWorker(self.state, artifact_store=self.store, generation_provider=provider)
        claimed = worker.claim_next_job(owner_id=self.owner_id)

        def measured_build(files: dict[str, bytes]) -> BuildResult:
            if b"broken" in files.get("app.py", b""):
                return BuildResult(
                    outcome=BuildOutcome.FAILED,
                    detail="Generated test assertion failed in app.py.",
                    executed=True,
                    duration_ms=12,
                    error_class="test_failure",
                    output_tail='File "/tmp/generated/app.py", line 2, in message\\nAuthorization: Bearer secret-token-value-should-never-leave-host\\nAssertionError: expected fixed',
                )
            return BuildResult(
                outcome=BuildOutcome.PASSED,
                detail="Generated tests passed after provider repair.",
                executed=True,
                duration_ms=14,
            )

        with patch("ai_earn.generation.build.build_project", side_effect=measured_build):
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "ready")
        repair_prompt = next(prompt for prompt in provider.prompts if "Repair one failed generated Python application" in prompt)
        self.assertIn("Authorization: Bearer [redacted]", repair_prompt)
        self.assertNotIn("secret-token-value-should-never-leave-host", repair_prompt)
        with self.state.transaction() as conn:
            attempts = conn.execute(
                "SELECT attempt_number,kind,outcome FROM product_generation_attempts "
                "WHERE generation_id=? ORDER BY attempt_number",
                (generation_id,),
            ).fetchall()
        self.assertEqual([(int(row[0]), str(row[1]), str(row[2])) for row in attempts], [
            (1, "initial", "failed"), (2, "repair", "passed")
        ])
        events = list_provider_events(self.state, owner_id=self.owner_id, generation_id=generation_id)
        self.assertEqual([event["stage"] for event in events if event["event_kind"] == "started"], [
            "plan", "source", "repair"
        ])
        self.assertEqual(events[-1]["usage"]["provenance"], "provider_reported")

    def test_reclaimed_job_does_not_retry_an_ambiguous_provider_call(self) -> None:
        from ai_earn.generation.provider_events import ProviderCallRecorder, list_provider_events
        from ai_earn.generation.providers import ProviderAdapter

        accepted = self.create_generation(key="worker_generation_ambiguous_01")
        adapter = ProviderAdapter(self.provider)
        recorder = ProviderCallRecorder(
            self.state,
            owner_id=self.owner_id,
            generation_id=accepted["generation_id"],
            revision_id=accepted["revision_id"],
            revision_hash=accepted["revision_hash"],
        )
        recorder.start(
            stage="plan",
            prompt="prior provider request with unknown result",
            provider="openai",
            model="fake-1",
            mode="external",
            provider_config_sha256=adapter.configuration_sha256(),
        )
        worker = CloudWorker(self.state, artifact_store=self.store, generation_provider=self.provider)
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        with patch.object(self.provider, "generate", side_effect=AssertionError("must not retry the provider call")) as invoke:
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "failed")
        invoke.assert_not_called()
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=accepted["generation_id"]
        )
        self.assertEqual([event["event_kind"] for event in events], ["started", "outcome_unknown"])
        self.assertEqual(events[-1]["error_code"], "worker_interrupted")

    def test_reclaimed_job_after_successful_provider_response_does_not_resend(self) -> None:
        """A durable response with no attempt ledger cannot be reconstructed on replay.

        Provider outputs are intentionally not persisted. If the worker exits after
        recording response_received but before reserving its build attempt, the only
        safe recovery is to fail closed; replaying the request can incur another
        external charge and is not idempotent.
        """
        from ai_earn.generation.provider_events import ProviderCallRecorder, list_provider_events
        from ai_earn.generation.providers import ProviderAdapter

        accepted = self.create_generation(key="worker_generation_completed_response_replay")
        adapter = ProviderAdapter(self.provider)
        recorder = ProviderCallRecorder(
            self.state,
            owner_id=self.owner_id,
            generation_id=accepted["generation_id"],
            revision_id=accepted["revision_id"],
            revision_hash=accepted["revision_hash"],
        )
        call_id = recorder.start(
            stage="plan",
            prompt="prior provider request whose response was received before worker restart",
            provider="openai",
            model="fake-1",
            mode="external",
            provider_config_sha256=adapter.configuration_sha256(),
        )
        recorder.finish(call_id, event_kind="response_received", response=json.dumps(_PLAN))

        worker = CloudWorker(self.state, artifact_store=self.store, generation_provider=self.provider)
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        with patch.object(self.provider, "generate", side_effect=AssertionError("must not resend a completed request")) as invoke:
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "failed")
        invoke.assert_not_called()
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=accepted["generation_id"]
        )
        self.assertEqual([event["event_kind"] for event in events], ["started", "response_received"])

    def test_provider_binding_change_fails_closed_without_a_build_attempt(self) -> None:
        accepted = self.create_generation(key="worker_generation_binding_01")
        generation_id = accepted["generation_id"]

        class ChangedProvider(_FakeExternalProvider):
            config = types.SimpleNamespace(provider="openai", model="other-model")

            def info(self) -> dict[str, str]:
                return {"provider": "openai", "model": "other-model"}

        worker = CloudWorker(
            self.state,
            artifact_store=self.store,
            generation_provider=ChangedProvider(),
        )
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["result"]["status"], "failed")
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT status,verified FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, self.owner_id),
            ).fetchone()
            count = conn.execute(
                "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
                (generation_id,),
            ).fetchone()[0]
        self.assertEqual(str(row["status"]), "failed")
        self.assertEqual(int(row["verified"]), 0)
        self.assertEqual(int(count), 0)


if __name__ == "__main__":
    unittest.main()
