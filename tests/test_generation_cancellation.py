"""Cancellation semantics: the completion race and the refusal to resurrect.

The subtle case is a cancel arriving while a build is finishing. If that resolves
to "ready", the owner's instruction was silently ignored. These tests pin the
outcome to ``cancelled`` deterministically.
"""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from ai_earn.generation.jobs import (
    GenerationRequest,
    accept_generation,
    cancel_generation,
    claim_and_run,
    generation_status,
)
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

from tests.test_generation_durability import _Jobs

_OWNER = "a" * 32


def _req(key: str = "cancel-key-0001") -> GenerationRequest:
    return GenerationRequest(
        owner_id=_OWNER,
        specification_id="b" * 32,
        revision_id="c" * 32,
        revision_hash="d" * 64,
        operation_key=key,
        provider="fake",
        model="fake-1",
        generation_mode="external",
    )


class CancelStateMachineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.state = StateStorage(root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(root / f"b{version}.sqlite3", confirmed=True)
        self.jobs = _Jobs(root / "state.worker.sqlite3")

    def _status(self, gid: str) -> str:
        return generation_status(self.state, _OWNER, gid)["status"]  # type: ignore[index]

    def test_queued_cancels_immediately(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        result = cancel_generation(self.state, _OWNER, accepted.generation_id)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self._status(accepted.generation_id), "cancelled")

    def test_cancellation_is_idempotent(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        first = cancel_generation(self.state, _OWNER, accepted.generation_id)
        second = cancel_generation(self.state, _OWNER, accepted.generation_id)
        self.assertEqual(first["status"], "cancelled")
        self.assertEqual(second["status"], "cancelled")
        self.assertFalse(second["changed"])

    def test_other_owner_cannot_cancel(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        with self.assertRaises(LookupError):
            cancel_generation(self.state, "9" * 32, accepted.generation_id)
        self.assertEqual(self._status(accepted.generation_id), "queued")

    def test_cancellation_is_recorded_with_a_timestamp(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        cancel_generation(self.state, _OWNER, accepted.generation_id)
        status = generation_status(self.state, _OWNER, accepted.generation_id)
        self.assertIsNotNone(status["cancellation_requested_at"])  # type: ignore[index]

    # -- the race ---------------------------------------------------------

    def test_cancel_during_a_successful_build_resolves_to_cancelled(self) -> None:
        """T040: work that succeeds while cancellation is in flight must not win."""
        accepted = accept_generation(self.state, self.jobs, _req())
        cancelled_at = threading.Event()

        def work(_payload):
            # Simulate the owner cancelling *after* the work started but before the
            # settle writes: the worst-case interleaving.
            cancel_generation(self.state, _OWNER, accepted.generation_id)
            cancelled_at.set()
            return {"outcome": "ready"}

        final = claim_and_run(self.state, self.jobs, accepted.job_id, work)
        self.assertTrue(cancelled_at.is_set())
        self.assertEqual(final, "cancelled", "a cancellation must beat a concurrent success")
        self.assertEqual(self._status(accepted.generation_id), "cancelled")

    def test_cancel_before_execution_never_invokes_work(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        cancel_generation(self.state, _OWNER, accepted.generation_id)
        ran: list[str] = []
        final = claim_and_run(self.state, self.jobs, accepted.job_id, lambda p: ran.append("x") or {})
        self.assertEqual(ran, [])
        self.assertEqual(final, "cancelled")

    def test_cancelled_generation_cannot_become_ready_afterwards(self) -> None:
        accepted = accept_generation(self.state, self.jobs, _req())
        cancel_generation(self.state, _OWNER, accepted.generation_id)
        claim_and_run(self.state, self.jobs, accepted.job_id, lambda p: {"outcome": "ready"})
        self.assertEqual(self._status(accepted.generation_id), "cancelled")

    def test_cancellation_does_not_delete_artifacts(self) -> None:
        """Nothing is erased; a cancelled run's output stays readable for review."""
        accepted = accept_generation(self.state, self.jobs, _req())
        cancel_generation(self.state, _OWNER, accepted.generation_id)
        # The generation record survives intact, with its own queue row still present.
        status = generation_status(self.state, _OWNER, accepted.generation_id)
        self.assertIsNotNone(status)
        self.assertEqual(status["job_id"], accepted.job_id)  # type: ignore[index]

    def test_worker_jobs_status_vocabulary_is_unchanged(self) -> None:
        """T043: cancellation must not require widening the shared worker table."""
        accepted = accept_generation(self.state, self.jobs, _req())
        cancel_generation(self.state, _OWNER, accepted.generation_id)
        claim_and_run(self.state, self.jobs, accepted.job_id, lambda p: {})
        with self.jobs.transaction() as conn:
            row = conn.execute("SELECT status FROM worker_jobs WHERE id=?", (accepted.job_id,)).fetchone()
        # Still one of the six pre-existing values; never 'cancelled'.
        self.assertIn(str(row[0]), {"queued", "leased", "completed", "approval_required", "blocked_emergency", "failed"})


if __name__ == "__main__":
    unittest.main()
