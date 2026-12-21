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
import secrets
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


# The PostgreSQL concurrency test runs against a real server or fails loudly.
#
# It must NOT skip in the PostgreSQL CI job: that job provisions a server and sets
# AI_EARN_POSTGRES_DSN, so a skip there would be a silent pass on the one claim the
# job exists to check. Set AI_EARN_REQUIRE_POSTGRES=1 (the workflow does) to turn
# "no server" into a failure instead of a skip.
_PG_DSN = os.environ.get("AI_EARN_POSTGRES_DSN", "")
_PG_REQUIRED = os.environ.get("AI_EARN_REQUIRE_POSTGRES") == "1"


@unittest.skipIf(not _PG_DSN and not _PG_REQUIRED, "PostgreSQL DSN not configured")
class PostgresCapTests(unittest.TestCase):
    """T021/T022: the same cap invariant on real PostgreSQL, concurrently.

    Why this needs its own test rather than an argument from the schema: SQLite
    serialises writers via BEGIN IMMEDIATE, so a broken allocator would often still
    look correct there. PostgreSQL READ COMMITTED does *not* serialise, and two
    transactions can each read the same MAX(attempt_number) before either inserts.
    Only a server can demonstrate which of those the code actually survives.
    """

    def setUp(self) -> None:
        if not _PG_DSN:
            self.fail(
                "AI_EARN_REQUIRE_POSTGRES=1 but AI_EARN_POSTGRES_DSN is unset: the "
                "PostgreSQL concurrency test cannot run, and reporting it as skipped "
                "would claim the job passed without checking anything."
            )
        try:
            self.psycopg = __import__("psycopg")
        except ImportError as exc:  # pragma: no cover - CI installs it
            self.fail(f"psycopg is required for the PostgreSQL cap test: {exc}")
        from ai_earn.storage.postgres_backend import PostgresStateStorage

        self.storage = PostgresStateStorage(dsn=_PG_DSN, use_pool=False)
        self.storage.ensure_schema()

    def tearDown(self) -> None:
        admin = self.psycopg.connect(_PG_DSN, autocommit=True)
        try:
            for generation in (_GEN, _GEN2):
                admin.execute(
                    "DELETE FROM product_generation_attempts WHERE generation_id=%s", (generation,)
                )
                admin.execute("DELETE FROM product_generations WHERE id=%s", (generation,))
        finally:
            admin.close()
            self.storage.close()

    def _seed_generation(self, generation_id: str) -> None:
        """A parent row so RLS/filters behave as they do for a real generation."""
        admin = self.psycopg.connect(_PG_DSN, autocommit=True)
        try:
            admin.execute("DELETE FROM product_generation_attempts WHERE generation_id=%s", (generation_id,))
            admin.execute(
                "INSERT INTO product_generations(id,owner_id,specification_id,revision_id,revision_hash,"
                "operation_key,request_hash,job_id,status,mode,provider,model,generation_mode,verified,"
                "max_repair_attempts,created_at,updated_at) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,'queued','ai','','fake',  'external',0,3,0,0) "
                "ON CONFLICT (id) DO NOTHING",
                (
                    generation_id,
                    _OWNER,
                    "1" * 32,
                    "2" * 32,
                    "3" * 64,
                    f"pgcap-{generation_id[:8]}-{secrets.token_hex(4)}",
                    b"\x00" * 32,
                ),
            )
        finally:
            admin.close()

    def _count(self, generation_id: str) -> int:
        admin = self.psycopg.connect(_PG_DSN, autocommit=True)
        try:
            return int(
                admin.execute(
                    "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=%s",
                    (generation_id,),
                ).fetchone()[0]
            )
        finally:
            admin.close()

    def _run_concurrently(self, generation_id: str, *, cap: int, workers: int) -> list:
        """Race `workers` separate connections, each its own READ COMMITTED transaction."""
        barrier = threading.Barrier(workers)
        results: list = []
        guard = threading.Lock()

        def worker(_index: int) -> None:
            barrier.wait(timeout=30)
            try:
                with self.storage.transaction(owner_id=_OWNER) as conn:
                    conn.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    allocation = allocate_attempt(
                        conn,
                        owner_id=_OWNER,
                        generation_id=generation_id,
                        kind="repair",
                        cap=cap,
                    )
                entry = ("won", allocation.attempt_number) if allocation.allocated else ("refused", allocation.reason)
            except Exception as exc:  # an aborted transaction is an expected outcome
                entry = ("error", type(exc).__name__, str(exc)[:120])
            with guard:
                results.append(entry)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        return results

    def test_postgres_cap_is_exact_under_concurrent_read_committed(self) -> None:
        cap, workers = 3, 10
        self._seed_generation(_GEN)
        results = self._run_concurrently(_GEN, cap=cap, workers=workers)

        won = [r for r in results if r[0] == "won"]
        stored = self._count(_GEN)
        # The safety property is a bound, not a quota: under READ COMMITTED a worker
        # may lose a tie and abort even while a number is still free, so fewer than
        # ``cap`` rows is legitimate. More than ``cap`` is the failure this test
        # exists to catch.
        self.assertLessEqual(stored, cap, f"the cap was exceeded: {stored} rows for cap {cap}")
        self.assertEqual(
            len(won), stored, "every reported allocation must correspond to a stored row"
        )
        self.assertGreater(stored, 0, "contention must not starve the allocator completely")

        admin = self.psycopg.connect(_PG_DSN, autocommit=True)
        try:
            numbers = [
                int(row[0])
                for row in admin.execute(
                    "SELECT attempt_number FROM product_generation_attempts WHERE generation_id=%s "
                    "ORDER BY attempt_number",
                    (_GEN,),
                ).fetchall()
            ]
        finally:
            admin.close()
        # Density is asserted up to the number of rows actually stored, *not* up to
        # ``cap``. ``allocate_attempt`` always inserts ``MAX(attempt_number)+1``, so the
        # numbers are necessarily 1..stored with no gaps. They reach ``cap`` only when no
        # worker lost a tie -- and losing a tie is an outcome this test's own preamble
        # calls legitimate, so requiring ``1..cap`` made the assertion contradict the
        # stated contract. That is a flaky test, not a weaker one: the density claim is
        # still exact, it is simply anchored to the rows that exist.
        self.assertEqual(
            numbers,
            list(range(1, stored + 1)),
            f"attempt numbers must be dense and unique: {numbers} for {stored} stored rows",
        )

        # Every non-winning worker must have stopped for an understood reason:
        # the HAVING clause refused, a unique tie aborted its transaction, or the
        # transaction wrapper reported the abort. Anything else is a surprise.
        for entry in results:
            if entry[0] == "won":
                continue
            if entry[0] == "refused":
                self.assertIn(entry[1], {"cap_reached", "contention"}, f"unexpected refusal: {entry}")
            else:
                self.assertIn(
                    entry[1],
                    {"UniqueViolation", "SerializationFailure", "OperationalError", "InternalError"},
                    f"unexpected failure mode: {entry}",
                )

    def test_postgres_contention_reports_a_retryable_condition(self) -> None:
        """A tie must surface as a handled outcome, never a silent extra row.

        On PostgreSQL a unique violation aborts the transaction (25P02), so the
        only correct handling is: report it, and let the caller retry with a *new*
        transaction. This asserts both halves.
        """
        cap, workers = 2, 6
        self._seed_generation(_GEN)
        results = self._run_concurrently(_GEN, cap=cap, workers=workers)
        stored = self._count(_GEN)
        winners = [entry for entry in results if entry[0] == "won"]
        self.assertEqual(len(results), workers, "every contender must settle")
        self.assertGreater(stored, 0, "contention must not starve the allocator completely")
        self.assertLessEqual(stored, cap, "a contention burst must never exceed the cap")
        self.assertEqual(
            len(winners), stored, "every reported allocation must correspond to a committed row"
        )
        self.assertTrue(any(entry[0] != "won" for entry in results), "a capped burst must reject contenders")

        # Unique-tie losers abort their whole PostgreSQL transaction; they do not
        # reserve an attempt number. A fresh transaction may explicitly retry into
        # any capacity left by the burst. Requiring the burst itself to fill cap
        # would be flaky: several callers can lose the same MAX(attempt_number) race.
        if stored < cap:
            with self.storage.transaction(owner_id=_OWNER) as conn:
                retry = allocate_attempt(
                    conn, owner_id=_OWNER, generation_id=_GEN, kind="repair", cap=cap
                )
            self.assertTrue(retry.allocated, "a fresh transaction must be able to use remaining capacity")
            stored = self._count(_GEN)
        self.assertEqual(stored, cap)

        # Once full, a separate transaction must report the ordinary cap condition.
        with self.storage.transaction(owner_id=_OWNER) as conn:
            outcome = allocate_attempt(
                conn, owner_id=_OWNER, generation_id=_GEN, kind="repair", cap=cap
            )
        self.assertFalse(outcome.allocated)
        self.assertEqual(outcome.reason, "cap_reached")

    def test_postgres_reporting_a_tie_does_not_leave_a_partial_row(self) -> None:
        """Evidence integrity: a refused allocation must add nothing to the ledger."""
        self._seed_generation(_GEN)
        before = self._count(_GEN)
        self._run_concurrently(_GEN, cap=3, workers=8)
        after = self._count(_GEN)
        self.assertLessEqual(after - before, 3, "no more rows than the cap allows may appear")
        self.assertLessEqual(after, 3, "the ledger must never exceed the cap")


class AttemptDensityInvariantTests(unittest.TestCase):
    """The invariant the PostgreSQL assertion must express: dense to ``stored``.

    ``allocate_attempt`` inserts ``MAX(attempt_number)+1``, so a successful allocation
    can never leave a gap -- but when a concurrent worker loses the UNIQUE tie its
    transaction aborts and its number is *never consumed*. The stored set is then
    ``1..stored`` with ``stored < cap``. An assertion of ``1..cap`` therefore fails on
    the very contention the surrounding test documents as legitimate.

    This is the regression test for that defect: it constructs the reachable state
    (two rows under a cap of three) and pins the invariant that actually holds.
    """

    def setUp(self) -> None:
        # A plain tempfile directory is not private on Windows: the ACL check that
        # guards the state database rejects it ("Unexpected number of Windows ACL
        # entries"). `private_temp_directory` is the repository's established way to
        # build one with the expected owner-only DACL, so it is used here too.
        root = private_temp_directory(self)
        path = root / "density.sqlite3"
        StateStorage(path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(path), f"migrate_to_v{version}")(
                root / f"density-v{version}.sqlite3", confirmed=True
            )
        self.store = StateStorage(path)
        self.path = path
        self.owner = "a" * 32
        self.generation = "b" * 32
        with self.store.transaction() as conn:
            conn.execute(
                "INSERT INTO product_generations(id,owner_id,specification_id,revision_id,revision_hash,"
                "operation_key,request_hash,job_id,status,mode,provider,model,generation_mode,verified,"
                "max_repair_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,NULL,'queued','ai','','fake',"
                "'external',0,3,0,0)",
                (self.generation, self.owner, "1" * 32, "2" * 32, "3" * 64, "density-key-1", b"\x00" * 32),
            )

    def _numbers(self) -> list[int]:
        conn = sqlite3.connect(self.path)
        try:
            return [
                int(row[0])
                for row in conn.execute(
                    "SELECT attempt_number FROM product_generation_attempts WHERE generation_id=? "
                    "ORDER BY attempt_number",
                    (self.generation,),
                ).fetchall()
            ]
        finally:
            conn.close()

    def _allocate(self, cap: int) -> bool:
        with self.store.transaction() as conn:
            return allocate_attempt(
                conn, owner_id=self.owner, generation_id=self.generation, kind="repair", cap=cap
            ).allocated

    def test_numbers_are_dense_up_to_the_count_even_below_the_cap(self) -> None:
        # Two allocations under a cap of three: the state a tie-loss burst produces.
        self.assertTrue(self._allocate(cap=3))
        self.assertTrue(self._allocate(cap=3))

        stored = len(self._numbers())
        self.assertEqual(stored, 2, "two successful allocations must store two rows")
        self.assertLess(stored, 3, "stored must be able to sit below the cap")

        numbers = self._numbers()
        self.assertEqual(numbers, list(range(1, stored + 1)), "dense with no gaps up to the count")
        self.assertNotEqual(numbers, list(range(1, 4)), "density must not be claimed up to the cap")

    def test_a_full_burst_is_still_bounded_and_dense(self) -> None:
        cap = 3
        for _ in range(cap):
            self._allocate(cap=cap)
        self.assertFalse(self._allocate(cap=cap), "allocation past the cap must be refused")

        numbers = self._numbers()
        self.assertEqual(numbers, list(range(1, cap + 1)))
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)), "dense up to the count too")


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


