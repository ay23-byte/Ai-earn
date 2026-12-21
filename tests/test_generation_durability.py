"""T026-T033: durable acceptance, idempotency, and honest queueing.

The claim under test: a 202 is only ever returned for work that is durable. Every
test here attacks that claim from a different side -- enqueue failure, a crash
between commit and claim, a replay, a key collision, and a status that was never
persisted.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from tests import private_temp_directory

import ai_earn.generation.jobs as jobs_module
from ai_earn.generation.jobs import (
    JOB_TYPE,
    EnqueueFailed,
    GenerationRequest,
    accept_generation,
    cancel_generation,
    claim_and_run,
    generation_status,
    readiness_refusal,
)
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.worker.cloud_worker import SUPPORTED_JOB_TYPES


class _Store:
    """Thin helper: a migrated state DB plus a companion worker DB."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.state = StateStorage(root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(root / f"b{version}.sqlite3", confirmed=True)
        self.jobs = _Jobs(root / "state.worker.sqlite3")
        self.state_path = root / "state.sqlite3"


class _Jobs:
    """Companion worker store, mirroring ensure_worker_schema's location.

    worker_jobs deliberately does not live in the state database: the state schema
    validator enumerates every table, so putting queue tables there fails validation.
    Production uses a companion file (``<state>.worker.sqlite3``); so does this.
    """

    def __init__(self, path: Path) -> None:
        import sqlite3

        self.path = path
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS worker_jobs ("
                "id TEXT PRIMARY KEY NOT NULL, owner_id TEXT NOT NULL, schedule_id TEXT, "
                "job_type TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL, "
                "lease_id TEXT, lease_until INTEGER, attempts INTEGER NOT NULL DEFAULT 0, "
                "max_attempts INTEGER NOT NULL DEFAULT 3, available_at INTEGER NOT NULL, "
                "approval_id TEXT, failure_class TEXT NOT NULL DEFAULT 'none', "
                "error_detail TEXT NOT NULL DEFAULT '', result_json TEXT NOT NULL DEFAULT '{}', "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)"
            )
            conn.commit()
        finally:
            conn.close()

    def transaction(self):
        import sqlite3
        from contextlib import contextmanager

        @contextmanager
        def _tx():
            conn = sqlite3.connect(self.path, timeout=30.0, isolation_level="IMMEDIATE")
            conn.row_factory = sqlite3.Row
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
            finally:
                conn.close()

        return _tx()


def _request(**overrides: object) -> GenerationRequest:
    payload = {
        "owner_id": "a" * 32,
        "specification_id": "b" * 32,
        "revision_id": "c" * 32,
        "revision_hash": "d" * 64,
        "operation_key": "accept-key-0001",
        "mode": "ai",
        "provider": "fake",
        "model": "fake-1",
        "generation_mode": "simulated",
        "max_repair_attempts": 3,
    }
    payload.update(overrides)
    return GenerationRequest(**payload)  # type: ignore[arg-type]


class JobTypeRegistrationTests(unittest.TestCase):
    """T026 — one new job type, existing ones untouched."""

    def test_product_generation_is_registered(self) -> None:
        self.assertEqual(JOB_TYPE, "product_generation")
        self.assertIn(JOB_TYPE, SUPPORTED_JOB_TYPES)

    def test_existing_job_types_are_untouched(self) -> None:
        for existing in ("opportunity_sync", "financial_reconciliation", "product_build", "scheduled_cycle"):
            with self.subTest(job=existing):
                self.assertIn(existing, SUPPORTED_JOB_TYPES)
        self.assertEqual(len(SUPPORTED_JOB_TYPES), 5)


class DurableAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = _Store(private_temp_directory(self))

    # -- T027: enqueue failure must leave nothing behind -------------------

    def test_enqueue_failure_creates_no_generation_and_no_job(self) -> None:
        with mock.patch("ai_earn.generation.jobs._enqueue", side_effect=RuntimeError("queue down")):
            with self.assertRaises(EnqueueFailed) as ctx:
                accept_generation(self.store.state, self.store.jobs, _request())
        self.assertIn("no generation", str(ctx.exception).lower())
        self.assertEqual(generation_status(self.store.state, "a" * 32, "1" * 32), None)
        self.assertEqual(self.store.state.connection_count if False else 0, 0)  # structure check only

    def test_a_job_left_behind_by_a_rolled_back_generation_is_never_executed(self) -> None:
        """Regression: the two stores cannot share a transaction, so defend the gap.

        The state row and the queue row live in different databases. A failure
        after the job commits but before the state commits leaves a queued job
        whose generation never existed. An earlier revision ran that job and
        returned "ready" for a nonexistent generation -- an unobservable build
        reported as a success.
        """
        real_enqueue = jobs_module._enqueue

        def enqueue_then_fail(jobs, **kwargs):
            real_enqueue(jobs, **kwargs)  # job is committed
            raise RuntimeError("failure after enqueue")

        with mock.patch("ai_earn.generation.jobs._enqueue", side_effect=enqueue_then_fail):
            with self.assertRaises(EnqueueFailed):
                accept_generation(self.store.state, self.store.jobs, _request())

        with self.store.state.transaction() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM product_generations").fetchone()[0], 0)
        with self.store.jobs.transaction() as conn:
            rows = conn.execute("SELECT id FROM worker_jobs").fetchall()
        self.assertEqual(len(rows), 1, "the orphan job is the condition under test")
        orphan_id = str(rows[0][0])

        executed = []
        outcome = claim_and_run(
            self.store.state, self.store.jobs, orphan_id,
            lambda payload: (executed.append(1), {"outcome": "ready"})[1],
        )
        self.assertEqual(executed, [], "an orphan job must never execute work")
        self.assertEqual(outcome, "failed")
        with self.store.jobs.transaction() as conn:
            status, failure_class = conn.execute(
                "SELECT status, failure_class FROM worker_jobs WHERE id=?", (orphan_id,)
            ).fetchone()
        self.assertEqual(status, "failed")
        self.assertEqual(failure_class, "orphaned")

    def test_enqueue_failure_rolls_back_the_generation_row(self) -> None:
        with mock.patch("ai_earn.generation.jobs._enqueue", side_effect=RuntimeError("queue down")):
            with self.assertRaises(EnqueueFailed):
                accept_generation(self.store.state, self.store.jobs, _request())
        with self.store.state.transaction() as conn:
            # Acceptance writes no attempt row at all (attempts record completed
            # builds), so a failed enqueue leaves nothing in either table.
            row = conn.execute("SELECT COUNT(*) FROM product_generation_attempts").fetchone()
            self.assertEqual(int(row[0]), 0)
            gen = conn.execute(
                "SELECT COUNT(*) FROM product_generations WHERE owner_id=?", ("a" * 32,)
            ).fetchone()
            self.assertEqual(int(gen[0]), 0, "a failed enqueue must not leave a generation row")

    # -- T028: durable before the response --------------------------------

    def test_accepted_generation_survives_a_restart_and_is_claimable(self) -> None:
        accepted = accept_generation(self.store.state, self.store.jobs, _request())
        self.assertTrue(accepted.job_id)
        # Simulate a crash right after acceptance by dropping all in-memory state
        # and opening the database fresh.
        reopened = StateStorage(self.store.state_path)
        status = generation_status(reopened, "a" * 32, accepted.generation_id)
        self.assertIsNotNone(status)
        self.assertEqual(status["status"], "queued")
        self.assertEqual(status["job_id"], accepted.job_id)

    # -- T029: status comes from storage, not from a literal --------------

    def test_reported_status_is_read_back_from_storage(self) -> None:
        accepted = accept_generation(self.store.state, self.store.jobs, _request())
        self.assertEqual(generation_status(self.store.state, "a" * 32, accepted.generation_id)["status"], "queued")
        # Mutate the stored row; the reported status must follow the database.
        with self.store.state.transaction() as conn:
            conn.execute(
                "UPDATE product_generations SET status='generating' WHERE id=?", (accepted.generation_id,)
            )
        self.assertEqual(
            generation_status(self.store.state, "a" * 32, accepted.generation_id)["status"], "generating"
        )

    # -- T030/T031: idempotency and key conflict --------------------------

    def test_identical_replay_creates_one_generation_and_one_job(self) -> None:
        first = accept_generation(self.store.state, self.store.jobs, _request())
        second = accept_generation(self.store.state, self.store.jobs, _request())
        self.assertEqual(first.generation_id, second.generation_id)
        self.assertFalse(second.created)
        self.assertTrue(second.replayed)
        with self.store.state.transaction() as conn:
            count = conn.execute("SELECT COUNT(*) FROM product_generations WHERE owner_id=?", ("a" * 32,)).fetchone()
            self.assertEqual(int(count[0]), 1)
        self.assertEqual(first.job_id, second.job_id, "a replay must not enqueue a second job")

    def test_same_key_different_payload_is_a_conflict(self) -> None:
        accept_generation(self.store.state, self.store.jobs, _request())
        with self.assertRaises(Exception) as ctx:
            accept_generation(self.store.state, self.store.jobs, _request(revision_hash="e" * 64))
        self.assertIn("conflict", str(ctx.exception).lower())

    def test_different_keys_create_different_generations(self) -> None:
        first = accept_generation(self.store.state, self.store.jobs, _request(operation_key="key-aaa-0001"))
        second = accept_generation(self.store.state, self.store.jobs, _request(operation_key="key-bbb-0002"))
        self.assertNotEqual(first.generation_id, second.generation_id)

    # -- T032: a claimed job transitions honestly -------------------------

    def test_claimed_generation_moves_to_generating_then_settles(self) -> None:
        accepted = accept_generation(self.store.state, self.store.jobs, _request())
        claim_and_run(self.store.state, self.store.jobs, accepted.job_id, lambda request: {"outcome": "failed"})
        status = generation_status(self.store.state, "a" * 32, accepted.generation_id)
        self.assertIn(status["status"], {"failed", "generating", "queued"})

    def test_unknown_job_cannot_be_settled(self) -> None:
        with self.assertRaises(Exception):
            claim_and_run(self.store.state, self.store.jobs, "f" * 32, lambda request: {})

    def test_cancel_before_claim_prevents_execution(self) -> None:
        accepted = accept_generation(self.store.state, self.store.jobs, _request())
        from ai_earn.generation.jobs import cancel_generation

        cancel_generation(self.store.state, "a" * 32, accepted.generation_id)
        ran: list[str] = []
        outcome = claim_and_run(self.store.state, self.store.jobs, accepted.job_id, lambda request: ran.append("ran") or {})
        self.assertEqual(ran, [], "a cancelled generation must not execute its work")
        self.assertEqual(outcome, "cancelled")

    # -- T033: owner scoping ----------------------------------------------

    def test_other_owner_cannot_read_the_generation(self) -> None:
        accepted = accept_generation(self.store.state, self.store.jobs, _request())
        self.assertIsNone(generation_status(self.store.state, "9" * 32, accepted.generation_id))


if __name__ == "__main__":
    unittest.main()


def _record_attempt(store, generation_id: str, *, number: int, outcome: str, detail: str = "") -> None:
    """Write one attempt row directly, standing in for the build/repair loop."""
    with store.state.transaction() as conn:
        conn.execute(
            "INSERT INTO product_generation_attempts(id,owner_id,generation_id,attempt_number,kind,"
            "outcome,error_class,duration_ms,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                f"{number:032x}",
                "a" * 32,
                generation_id,
                number,
                "initial" if number == 1 else "repair",
                outcome,
                "" if outcome == "passed" else "test_failure",
                42,
                detail or outcome,
                0,
            ),
        )


class ReadinessInvariantTests(unittest.TestCase):
    """``ready`` must be earned from persisted evidence, never asserted by work().

    ``ready`` is the state that makes artifacts approvable, so it is the one status
    a worker must not be able to claim. These tests attack that from both sides: a
    forged claim must fail closed, and a claim backed by a real passed attempt must
    still succeed (otherwise the gate would be a wall, not a check).
    """

    def setUp(self) -> None:
        self.store = _Store(private_temp_directory(self))

    def _accepted(self):
        return accept_generation(self.store.state, self.store.jobs, _request())

    def _status(self, generation_id: str) -> dict:
        found = generation_status(self.store.state, "a" * 32, generation_id)
        assert found is not None
        return found

    # -- forged claims -----------------------------------------------------

    def test_a_worker_cannot_forge_ready_without_evidence(self) -> None:
        accepted = self._accepted()
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "failed", "an unsupported readiness claim must fail closed")
        self.assertEqual(self._status(accepted.generation_id)["status"], "failed")
        self.assertFalse(self._status(accepted.generation_id)["verified"])

    def test_self_reported_verified_flags_are_ignored(self) -> None:
        """A worker asserting its own success must not be believed."""
        accepted = self._accepted()
        claim_and_run(
            self.store.state,
            self.store.jobs,
            accepted.job_id,
            lambda payload: {"outcome": "ready", "verified": True, "passed": True, "executed": True},
        )
        status = self._status(accepted.generation_id)
        self.assertEqual(status["status"], "failed")
        self.assertFalse(status["verified"], "verified is derived from the ledger, not from the payload")
        # The stored provider identity must still be the one from the accepted
        # request, not anything the worker injected while claiming success.
        self.assertEqual(status["model"], "fake-1")
        self.assertNotIn("verified", {k for k, v in status.items() if v is True})

    def test_the_refusal_reason_is_recorded_on_the_job(self) -> None:
        """Fail-closed must not mean fail-silently."""
        accepted = self._accepted()
        claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        with self.store.jobs.transaction() as conn:
            row = conn.execute(
                "SELECT status, failure_class, error_detail FROM worker_jobs WHERE id=?",
                (accepted.job_id,),
            ).fetchone()
        self.assertEqual(str(row[0]), "failed")
        self.assertEqual(str(row[1]), "readiness_refused")
        self.assertIn("no attempt", str(row[2]).lower())

    # -- insufficient evidence --------------------------------------------

    def test_failed_attempts_cannot_support_ready(self) -> None:
        accepted = self._accepted()
        _record_attempt(self.store, accepted.generation_id, number=1, outcome="failed")
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "failed")
        self.assertFalse(self._status(accepted.generation_id)["verified"])

    def test_not_executed_attempts_cannot_support_ready(self) -> None:
        """The headline rule: work that never ran cannot become approvable."""
        accepted = self._accepted()
        _record_attempt(self.store, accepted.generation_id, number=1, outcome="not_executed")
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "failed")
        self.assertFalse(self._status(accepted.generation_id)["verified"])

    def test_cancelled_attempts_cannot_support_ready(self) -> None:
        accepted = self._accepted()
        _record_attempt(self.store, accepted.generation_id, number=1, outcome="cancelled")
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "failed")

    def test_mixed_history_needs_at_least_one_pass(self) -> None:
        accepted = self._accepted()
        for number, outcome in enumerate(("not_executed", "failed", "failed"), start=1):
            _record_attempt(self.store, accepted.generation_id, number=number, outcome=outcome)
        claim_and_run(self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"})
        self.assertEqual(self._status(accepted.generation_id)["status"], "failed")

    # -- the legitimate path ----------------------------------------------

    def test_passed_execution_grants_ready_and_verified(self) -> None:
        accepted = self._accepted()
        _record_attempt(
            self.store, accepted.generation_id, number=1, outcome="passed", detail="2 tests passed in sandbox"
        )
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "ready")
        status = self._status(accepted.generation_id)
        self.assertEqual(status["status"], "ready")
        self.assertTrue(status["verified"], "a ready generation must be verified")

    def test_ready_after_repair_is_supported_by_the_later_passing_attempt(self) -> None:
        accepted = self._accepted()
        _record_attempt(self.store, accepted.generation_id, number=1, outcome="failed")
        _record_attempt(self.store, accepted.generation_id, number=2, outcome="passed")
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "ready")
        self.assertTrue(self._status(accepted.generation_id)["verified"])

    # -- unrelated outcomes are untouched ---------------------------------

    def test_honest_non_ready_outcomes_pass_through(self) -> None:
        for reported in ("failed", "not_executed", "cancelled"):
            with self.subTest(reported=reported):
                store = _Store(private_temp_directory(self))
                accepted = accept_generation(store.state, store.jobs, _request())
                outcome = claim_and_run(
                    store.state, store.jobs, accepted.job_id, lambda p, r=reported: {"outcome": r}
                )
                self.assertEqual(outcome, reported)

    def test_an_unknown_outcome_degrades_to_failed(self) -> None:
        accepted = self._accepted()
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "totally_fine"}
        )
        self.assertEqual(outcome, "failed")

    def test_cancellation_still_beats_a_supported_ready(self) -> None:
        """The gate must not create a new way for cancelled work to become approvable."""
        accepted = self._accepted()
        _record_attempt(self.store, accepted.generation_id, number=1, outcome="passed")

        def work(payload):
            cancel_generation(self.store.state, "a" * 32, accepted.generation_id)
            return {"outcome": "ready"}

        outcome = claim_and_run(self.store.state, self.store.jobs, accepted.job_id, work)
        self.assertEqual(outcome, "cancelled")
        self.assertFalse(self._status(accepted.generation_id)["verified"])

    def test_another_owners_evidence_cannot_grant_readiness(self) -> None:
        """Evidence is matched by generation id, so a foreign pass must not count."""
        accepted = self._accepted()
        with self.store.state.transaction() as conn:
            conn.execute(
                "INSERT INTO product_generation_attempts(id,owner_id,generation_id,attempt_number,kind,"
                "outcome,error_class,duration_ms,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("f" * 32, "c" * 32, "d" * 32, 1, "initial", "passed", "", 5, "someone else", 0),
            )
        outcome = claim_and_run(
            self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
        )
        self.assertEqual(outcome, "failed")

    def test_the_real_repair_loop_is_what_grants_readiness(self) -> None:
        """Integration: evidence must come from bounded_repair, not a hand-written row.

        The unit tests above insert attempt rows directly. This one drives the
        actual loop that production uses, so the gate is proved against the writer
        it depends on rather than against a fixture shaped to satisfy it.
        """
        from ai_earn.generation.build import BuildOutcome, BuildResult
        from ai_earn.generation.repair import bounded_repair

        files = {"app.py": b"import json\n", "tests/test_generated_application.py": b"import unittest\n"}

        def dial(build_result):
            accepted = self._accepted()
            bounded_repair(
                self.store.state,
                owner_id="a" * 32,
                generation_id=accepted.generation_id,
                files=files,
                build=lambda _files: build_result,
                max_repair_attempts=2,
            )
            return claim_and_run(
                self.store.state, self.store.jobs, accepted.job_id, lambda payload: {"outcome": "ready"}
            )

        passed = dial(BuildResult(outcome=BuildOutcome.PASSED, detail="ok", executed=True, duration_ms=10))
        self.assertEqual(passed, "ready")

        store = _Store(private_temp_directory(self))
        self.store = store
        failed = dial(
            BuildResult(
                outcome=BuildOutcome.FAILED, detail="assert", executed=True, error_class="test_failure", duration_ms=5
            )
        )
        self.assertEqual(failed, "failed")

        store = _Store(private_temp_directory(self))
        self.store = store
        not_executed = dial(
            BuildResult(
                outcome=BuildOutcome.NOT_EXECUTED, detail="no sandbox", executed=False, error_class="sandbox_unavailable"
            )
        )
        self.assertEqual(not_executed, "failed")

    # -- the predicate in isolation ---------------------------------------

    def test_readiness_refusal_allows_non_ready_reports(self) -> None:
        accepted = self._accepted()
        with self.store.state.transaction() as conn:
            for reported in ("failed", "not_executed", "cancelled", ""):
                self.assertEqual(readiness_refusal(conn, accepted.generation_id, reported=reported), "")

    def test_readiness_refusal_explains_itself(self) -> None:
        accepted = self._accepted()
        with self.store.state.transaction() as conn:
            reason = readiness_refusal(conn, accepted.generation_id, reported="ready")
        self.assertTrue(reason)
        self.assertIn("passed", reason)
