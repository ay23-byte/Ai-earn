"""Durable CloudWorker handoff for Feature 004 product_generation jobs."""
from __future__ import annotations

import json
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
    def info(self) -> dict[str, str]:
        return {"provider": "fake", "model": "fake-1"}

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

    def test_provider_binding_change_fails_closed_without_a_build_attempt(self) -> None:
        accepted = self.create_generation(key="worker_generation_binding_01")
        generation_id = accepted["generation_id"]

        class ChangedProvider(_FakeExternalProvider):
            def info(self) -> dict[str, str]:
                return {"provider": "other-provider", "model": "other-model"}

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
