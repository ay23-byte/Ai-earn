"""Migration v38: fresh creation, guarded upgrade, backup, and recovery.

These tests prove the upgrade is additive and that its safety rails behave:
explicit confirmation is required, the source must be exactly v37, a verified
backup exists before any DDL, and a failure mid-migration leaves the database at
v37 and readable.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import unittest.mock

from ai_earn.state_storage import (
    LATEST_SCHEMA_VERSION,
    SUPPORTED_STATE_VERSIONS,
    StateStorage,
    StateStorageError,
    _check_integrity,
)
from ai_earn.migrations.v38 import _V38_SCHEMA


class MigrationV38Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)

    def path(self, name: str) -> Path:
        return Path(self.tmp.name) / name

    def upgrade_to(self, store: StateStorage, target: int, *, prefix: str = "chain") -> None:
        for version in range(2, target + 1):
            getattr(store, f"migrate_to_v{version}")(
                self.path(f"{prefix}-backup-v{version}.sqlite3"), confirmed=True
            )

    def version_of(self, store: StateStorage) -> int:
        with store.transaction() as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0]

    # -- T017: latest version, fresh creation ------------------------------

    def test_latest_version_is_38(self) -> None:
        self.assertEqual(LATEST_SCHEMA_VERSION, 38)
        self.assertIn(38, SUPPORTED_STATE_VERSIONS)
        self.assertNotIn(39, SUPPORTED_STATE_VERSIONS)

    def test_fresh_database_reaches_v38_with_the_table(self) -> None:
        store = StateStorage(self.path("fresh.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, LATEST_SCHEMA_VERSION)
        self.assertEqual(self.version_of(store), 38)
        with store.transaction() as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            self.assertIn("product_generation_attempts", names)
            _check_integrity(conn)

    # -- guard rails -------------------------------------------------------

    def test_confirmation_is_required(self) -> None:
        store = StateStorage(self.path("noconfirm.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with self.assertRaises(StateStorageError):
            store.migrate_to_v38(self.path("nope.sqlite3"), confirmed=False)

    def test_only_v37_can_be_upgraded(self) -> None:
        store = StateStorage(self.path("wrong.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 36)
        with self.assertRaises(StateStorageError):
            store.migrate_to_v38(self.path("nope2.sqlite3"), confirmed=True)
        self.assertEqual(self.version_of(store), 36)

    def test_cannot_upgrade_twice(self) -> None:
        store = StateStorage(self.path("twice.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 38)
        with self.assertRaises(StateStorageError):
            store.migrate_to_v38(self.path("again.sqlite3"), confirmed=True)

    # -- backup before DDL -------------------------------------------------

    def test_backup_exists_before_the_new_table_does(self) -> None:
        store = StateStorage(self.path("backup.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        backup = self.path("pre-v38.sqlite3")
        store.migrate_to_v38(backup, confirmed=True)
        self.assertTrue(backup.exists())
        # The backup must predate the migration: it must still be v37 without v38's table.
        with sqlite3.connect(str(backup)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 37)
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("product_generation_attempts", names)

    def test_backup_restores_the_prior_state(self) -> None:
        store = StateStorage(self.path("restore.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        backup = self.path("restore-backup.sqlite3")
        store.migrate_to_v38(backup, confirmed=True)
        restored = StateStorage(backup, create=False)
        self.assertEqual(self.version_of(restored), 37)

    # -- recovery ----------------------------------------------------------

    def test_failure_mid_migration_leaves_v37_intact(self) -> None:
        """A DDL failure must roll back, not leave a half-created table."""
        store = StateStorage(self.path("recover.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)

        original = _V38_SCHEMA["product_generation_attempts"]

        def _explode(_conn: sqlite3.Connection) -> None:
            raise StateStorageError("simulated failure during v38 DDL")

        import ai_earn.state_storage as storage_module

        with unittest.mock.patch.object(storage_module, "_apply_v38", _explode):
            with self.assertRaises(StateStorageError):
                store.migrate_to_v38(self.path("recover-backup.sqlite3"), confirmed=True)

        self.assertEqual(self.version_of(store), 37)
        with store.transaction() as conn:
            _check_integrity(conn)
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("product_generation_attempts", names)
        self.assertEqual(original, _V38_SCHEMA["product_generation_attempts"])

    # -- schema shape ------------------------------------------------------

    def test_unique_constraint_and_checks_are_enforced(self) -> None:
        store = StateStorage(self.path("constraints.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 38)
        row = ("a" * 32, "b" * 32, "c" * 32, 1, "initial", "failed", "", 0, "", 0)
        with store.transaction() as conn:
            conn.execute(
                "INSERT INTO product_generation_attempts"
                "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                row,
            )
            # Same (generation_id, attempt_number) must be refused.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_generation_attempts"
                    "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("d" * 32, "b" * 32, "c" * 32, 1, "repair", "failed", "", 0, "", 0),
                )

    def test_outcome_vocabulary_is_closed(self) -> None:
        store = StateStorage(self.path("vocab.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 38)
        with store.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_generation_attempts"
                    "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("e" * 32, "b" * 32, "c" * 32, 1, "initial", "probably_fine", "", 0, "", 0),
                )

    def test_attempt_number_is_bounded(self) -> None:
        store = StateStorage(self.path("bound.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 38)
        with store.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_generation_attempts"
                    "(id,owner_id,generation_id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ("f" * 32, "b" * 32, "c" * 32, 11, "repair", "failed", "", 0, "", 0),
                )



if __name__ == "__main__":
    unittest.main()
