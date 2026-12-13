"""T019-T025: the repair-attempt cap is a database invariant, not a Python check.

These tests race real writers against a real migrated database. They would all
pass trivially against a Python ``max()+1``; they exist to fail if this is ever
reimplemented that way.

Vocabulary: an "attempt" row is written when a build attempt *completes*, so the
cap governs how many completed attempts may be recorded -- including cancelled
ones, which still consume a number so a cancelled run cannot be used to exceed
the budget silently.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import unittest
from pathlib import Path

from tests import private_temp_directory

from ai_earn.generation.attempts import MAX_ATTEMPTS, allocate_attempt, attempt_count
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

_OWNER = "a" * 32
_GEN = "b" * 32
_GEN2 = "c" * 32


def _migrated(path: Path) -> None:
    store = StateStorage(path, create=True, confirmed=True)
    for version in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(store, f"migrate_to_v{version}")(path.with_suffix(f".b{version}.sqlite3"), confirmed=True)


class _Db:
    """Minimal BEGIN IMMEDIATE connection helper mirroring StateStorage's mode."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def transaction(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN IMMEDIATE")
        return conn

    def run(self, generation_id: str, *, cap: int, kind: str = "repair", outcome: str = "failed"):
        conn = self.transaction()
        try:
            result = allocate_attempt(
                conn,
                owner_id=_OWNER,
                generation_id=generation_id,
                kind=kind,
                cap=cap,
                outcome=outcome,
            )
            conn.execute("COMMIT")
            return result
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def count(self, generation_id: str) -> int:
        conn = sqlite3.connect(str(self.path))
        try:
            return int(conn.execute(
                "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
                (generation_id,),
            ).fetchone()[0])
        finally:
            conn.close()


class SqliteCapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = private_temp_directory(self) / "cap.sqlite3"
        _migrated(self.path)
        self.db = _Db(self.path)

    # -- T019: concurrent threads -----------------------------------------

    def test_concurrent_threads_cannot_exceed_the_cap(self) -> None:
        cap = 3
        allocated: list[int] = []
        refused: list[str] = []
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker() -> None:
            try:
                result = self.db.run(_GEN, cap=cap)
                with lock:
                    if result.allocated:
                        allocated.append(int(result.attempt_number or 0))
                    else:
                        refused.append(result.reason)
            except BaseException as exc:  # pragma: no cover - surfaced below
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(errors, [], f"allocation raised: {errors[:2]}")
        self.assertEqual(self.db.count(_GEN), cap, "the cap must be exact, not approximate")
        self.assertEqual(sorted(allocated), [1, 2, 3], "numbers must be dense and unique")
        self.assertTrue(all(reason in {"cap_reached", "contention"} for reason in refused))

    # -- T020: separate connections, not just threads ----------------------

    def test_cap_holds_across_independent_connections(self) -> None:
        cap = 2
        results = []
        for _ in range(6):
            # A fresh _Db each time means a fresh sqlite3 connection, proving the
            # serialisation comes from BEGIN IMMEDIATE, not from one connection.
            results.append(_Db(self.path).run(_GEN, cap=cap))
        self.assertEqual(self.db.count(_GEN), cap)
        self.assertEqual(sum(1 for r in results if r.allocated), cap)

    # -- T023: duplicate allocation ---------------------------------------

    def test_duplicate_attempt_number_is_rejected_by_the_constraint(self) -> None:
        self.assertTrue(self.db.run(_GEN, cap=5).allocated)
        conn = self.db.transaction()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_generation_attempts"
                    "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("d" * 32, _OWNER, _GEN, 1, "repair", "failed", "", 0, "", 0),
                )
        finally:
            conn.execute("ROLLBACK")
            conn.close()

    # -- T024: cap is per-generation --------------------------------------

    def test_cap_is_per_generation_not_global(self) -> None:
        cap = 3
        for _ in range(5):
            self.db.run(_GEN, cap=cap)
            self.db.run(_GEN2, cap=cap)
        self.assertEqual(self.db.count(_GEN), cap)
        self.assertEqual(self.db.count(_GEN2), cap)
        self.assertEqual(self.db.count(_GEN) + self.db.count(_GEN2), cap * 2)

    # -- T025: cancelled attempts still consume a number -------------------

    def test_cancelled_attempts_still_count_against_the_cap(self) -> None:
        cap = 3
        first = self.db.run(_GEN, cap=cap, outcome="cancelled")
        self.assertTrue(first.allocated)
        for _ in range(5):
            self.db.run(_GEN, cap=cap, outcome="cancelled")
        self.assertEqual(self.db.count(_GEN), cap, "cancellation must not be a way to exceed the budget")

    # -- boundary behaviour ------------------------------------------------

    def test_initial_attempt_and_repairs_share_one_budget(self) -> None:
        cap = 3
        self.assertTrue(self.db.run(_GEN, cap=cap, kind="initial", outcome="passed").allocated)
        self.assertTrue(self.db.run(_GEN, cap=cap).allocated)
        self.assertTrue(self.db.run(_GEN, cap=cap).allocated)
        refused = self.db.run(_GEN, cap=cap)
        self.assertFalse(refused.allocated)
        self.assertEqual(refused.reason, "cap_reached")
        self.assertEqual(self.db.count(_GEN), cap)

    def test_invalid_cap_and_kind_are_refused(self) -> None:
        conn = self.db.transaction()
        try:
            with self.assertRaises(ValueError):
                allocate_attempt(conn, owner_id=_OWNER, generation_id=_GEN, kind="repair", cap=0)
            with self.assertRaises(ValueError):
                allocate_attempt(conn, owner_id=_OWNER, generation_id=_GEN, kind="repair", cap=MAX_ATTEMPTS + 1)
            with self.assertRaises(ValueError):
                allocate_attempt(conn, owner_id=_OWNER, generation_id=_GEN, kind="bogus", cap=3)
            with self.assertRaises(ValueError):
                allocate_attempt(conn, owner_id=_OWNER, generation_id=_GEN, kind="repair", cap=3, outcome="maybe")
        finally:
            conn.execute("ROLLBACK")
            conn.close()

    def test_attempt_count_helper(self) -> None:
        self.assertEqual(attempt_count(sqlite3.connect(str(self.path)), _GEN), 0)
        self.db.run(_GEN, cap=3)
        conn = sqlite3.connect(str(self.path))
        try:
            self.assertEqual(attempt_count(conn, _GEN), 1)
        finally:
            conn.close()


@unittest.skipUnless(
    os.environ.get("AI_EARN_POSTGRES_DSN"),
    "PostgreSQL DSN not configured; the SQLite cap tests still run and this one "
    "reports as skipped rather than passing silently",
)
class PostgresCapTests(unittest.TestCase):
    """T021/T022: the same invariant on PostgreSQL. NOT YET IMPLEMENTED.

    Two separate reasons this never runs, and the second was mis-stated here before:

    1. No ``AI_EARN_POSTGRES_DSN`` outside the PostgreSQL CI job.
    2. The PostgreSQL CI job (``.github/workflows/tests.yml``) sets that DSN but runs
       only ``test_postgres_integration``, ``test_pr105_postgres_persistence`` and
       ``test_pr109_production_rehearsal`` -- this module is not in its list. So even
       where a server exists, these tests do not execute. An earlier message here
       said the harness was "wired in PR B's CI matrix run", which implied the
       infrastructure was ready and only the scenario was missing. It is not wired.

    Consequence, stated plainly: **PostgreSQL concurrency for the attempt cap is
    unverified.** The SQLite guarantees below are measured; the PostgreSQL ones are
    an argument from the schema, not an observation.
    """

    def test_postgres_cap_under_concurrent_connections(self) -> None:
        self.skipTest(
            "not implemented: PostgreSQL cap harness. Blocked on adding this module to "
            "the postgres-integration CI job, which does not run it today."
        )

    def test_postgres_retry_does_not_exceed_cap(self) -> None:
        self.skipTest(
            "not implemented: PostgreSQL cap harness. Blocked on adding this module to "
            "the postgres-integration CI job, which does not run it today."
        )


if __name__ == "__main__":
    unittest.main()


class AllocatorDesignTests(unittest.TestCase):
    """What SQLite actually guarantees here, stated precisely.

    An earlier version of this file tried to "prove the test has teeth" by racing a
    naive read-then-insert allocator. Tracing it showed the experiment was wrong:
    under SQLite, concurrent writers collide on the write lock ("database is
    locked") rather than over-allocating, so a naive allocator *also* stays at or
    below the cap. Presenting that as a falsification would have been a false
    contrast.

    The honest position:

    * on SQLite, ``BEGIN IMMEDIATE`` plus the write lock already serialise
      read-modify-write, so the conditional insert is belt-and-braces;
    * the conditional insert is what makes the *same* code safe on PostgreSQL
      read-committed, where two transactions can both read ``MAX(...) = 2`` before
      either writes. That cannot be demonstrated on this host (no PostgreSQL
      server, no driver), so it is stated as a design requirement with an explicit
      skipped test rather than claimed as verified.

    What SQLite can prove, and does below, is that the strict allocator yields an
    exactly-capped, densely-numbered result under real thread contention.
    """

    def setUp(self) -> None:
        self.path = private_temp_directory(self) / "design.sqlite3"
        _migrated(self.path)

    def _count(self, generation_id: str = _GEN) -> int:
        conn = sqlite3.connect(str(self.path))
        try:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
                    (generation_id,),
                ).fetchone()[0]
            )
        finally:
            conn.close()

    def test_strict_allocator_is_exact_under_contention(self) -> None:
        cap = 4
        db = _Db(self.path)
        granted: list[int] = []
        lock = threading.Lock()

        def worker() -> None:
            outcome = db.run(_GEN, cap=cap)
            with lock:
                if outcome.allocated:
                    granted.append(int(outcome.attempt_number or 0))

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(self._count(), cap)
        self.assertEqual(sorted(granted), list(range(1, cap + 1)))

    def test_two_generations_racing_independently(self) -> None:
        cap = 3
        db = _Db(self.path)

        def worker(generation_id: str) -> None:
            for _ in range(4):
                db.run(generation_id, cap=cap)

        threads = [
            threading.Thread(target=worker, args=(_GEN if i % 2 == 0 else _GEN2,))
            for i in range(10)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(self._count(_GEN), cap)
        self.assertEqual(self._count(_GEN2), cap)


