"""SQLite v39 migration contract for Feature 004 M2 lifecycle persistence."""
from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import patch

from tests import private_temp_directory

import ai_earn.state_storage as storage_module
from ai_earn.migrations.v39 import _V39_SCHEMA
from ai_earn.state_storage import (
    LATEST_SCHEMA_VERSION,
    StateStorage,
    StateStorageError,
    _check_integrity,
)


class StateMigrationV39Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)

    def _state_at(self, version: int) -> StateStorage:
        state = StateStorage(self.root / f"state-v{version}.sqlite3", create=True, confirmed=True)
        for migration in range(2, version + 1):
            getattr(state, f"migrate_to_v{migration}")(
                self.root / f"v{version}-before-v{migration}.sqlite3", confirmed=True
            )
        return state

    @staticmethod
    def _version(state: StateStorage) -> int:
        with state.transaction() as conn:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def test_v38_upgrade_creates_owner_scoped_lifecycle_tables_and_indexes(self) -> None:
        state = self._state_at(38)
        backup = self.root / "before-v39.sqlite3"
        state.migrate_to_v39(backup, confirmed=True)

        self.assertTrue(backup.is_file())
        self.assertEqual(LATEST_SCHEMA_VERSION, 41)
        with sqlite3.connect(backup) as conn:
            self.assertEqual(int(conn.execute("PRAGMA user_version").fetchone()[0]), 38)
            self.assertEqual(
                int(conn.execute("SELECT MAX(version) FROM state_migrations").fetchone()[0]), 38
            )
            backup_tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        self.assertNotIn("product_lifecycles", backup_tables)
        self.assertNotIn("product_lifecycle_events", backup_tables)
        self.assertEqual(self._version(state), 39)

        with state.transaction() as conn:
            self.assertEqual(int(conn.execute("PRAGMA user_version").fetchone()[0]), 39)
            self.assertEqual(
                int(conn.execute("SELECT MAX(version) FROM state_migrations").fetchone()[0]), 39
            )
            lifecycle_columns = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(product_lifecycles)")
            }
            event_columns = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(product_lifecycle_events)")
            }
            indexes = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'product_lifecycle%'"
                )
            }
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_lifecycles"
                    "(id,owner_id,idea_id,state,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                    ("a" * 32, "b" * 32, "c" * 32, "NOT_A_STATE", 1, 1),
                )
            _check_integrity(conn)

        self.assertTrue(
            {"owner_id", "idea_id", "generation_id", "artifact_sha256", "repair_attempts"}
            <= lifecycle_columns
        )
        self.assertTrue(
            {"owner_id", "lifecycle_id", "sequence", "request_hash", "actor_type", "repair_number"}
            <= event_columns
        )
        self.assertEqual(
            indexes,
            {
                "product_lifecycles_owner_state_idx",
                "product_lifecycles_idea_idx",
                "product_lifecycles_generation_idx",
                "product_lifecycle_events_history_idx",
            },
        )
        with self.assertRaises(StateStorageError):
            state.migrate_to_v39(self.root / "not-used.sqlite3", confirmed=True)
        self.assertFalse((self.root / "not-used.sqlite3").exists())

    def test_integrity_replays_lifecycle_events_and_rejects_tampered_history(self) -> None:
        state = self._state_at(39)
        lifecycle_id = "a" * 32
        owner_id = "b" * 32
        with state.transaction() as conn:
            conn.execute(
                "INSERT INTO product_lifecycles(id,owner_id,idea_id,state,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?)",
                (lifecycle_id, owner_id, "c" * 32, "IDEA", 1, 1),
            )
            conn.execute(
                "INSERT INTO product_lifecycle_events "
                "(id,owner_id,lifecycle_id,sequence,from_state,to_state,action,operation_key,"
                "request_hash,actor_type,actor_id,details_json,occurred_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "d" * 32,
                    owner_id,
                    lifecycle_id,
                    1,
                    None,
                    "IDEA",
                    "create",
                    "migration_v39_integrity_01",
                    b"x" * 32,
                    "owner",
                    owner_id,
                    "{}",
                    1,
                ),
            )
            _check_integrity(conn)

        with self.assertRaises(StateStorageError):
            with state.transaction() as conn:
                conn.execute(
                    "UPDATE product_lifecycle_events SET to_state='SPECIFICATION' WHERE lifecycle_id=?",
                    (lifecycle_id,),
                )
                _check_integrity(conn)

        with self.assertRaises(StateStorageError):
            with state.transaction() as conn:
                conn.execute(
                    "UPDATE product_lifecycles SET state='REQUIREMENTS' WHERE id=?",
                    (lifecycle_id,),
                )
                _check_integrity(conn)

        with state.transaction() as conn:
            _check_integrity(conn)

    def test_v39_refuses_unconfirmed_wrong_version_and_existing_backup(self) -> None:
        state = self._state_at(37)
        unconfirmed_from_v37 = self.root / "unconfirmed-v37.sqlite3"
        with self.assertRaises(StateStorageError):
            state.migrate_to_v39(unconfirmed_from_v37, confirmed=False)
        self.assertFalse(unconfirmed_from_v37.exists())

        wrong_version_backup = self.root / "wrong-version-v39.sqlite3"
        with self.assertRaises(StateStorageError):
            state.migrate_to_v39(wrong_version_backup, confirmed=True)
        self.assertFalse(wrong_version_backup.exists())
        self.assertEqual(self._version(state), 37)

        state.migrate_to_v38(self.root / "before-v38.sqlite3", confirmed=True)
        unconfirmed_from_v38 = self.root / "unconfirmed-v38.sqlite3"
        with self.assertRaises(StateStorageError):
            state.migrate_to_v39(unconfirmed_from_v38, confirmed=False)
        self.assertFalse(unconfirmed_from_v38.exists())
        self.assertEqual(self._version(state), 38)

        existing_backup = self.root / "existing-v39-backup.sqlite3"
        sentinel = b"leave this pre-existing file untouched"
        existing_backup.write_bytes(sentinel)
        with self.assertRaises(StateStorageError):
            state.migrate_to_v39(existing_backup, confirmed=True)
        self.assertEqual(existing_backup.read_bytes(), sentinel)
        self.assertEqual(self._version(state), 38)

    def test_partial_v39_failure_rolls_back_schema_but_keeps_pre_migration_backup(self) -> None:
        state = self._state_at(38)
        backup = self.root / "failed-v39-backup.sqlite3"

        def fail_after_first_table(conn: sqlite3.Connection) -> None:
            conn.execute(next(iter(_V39_SCHEMA.values())))
            raise StateStorageError("injected failure after first v39 table")

        with patch.object(storage_module, "_apply_v39", fail_after_first_table):
            with self.assertRaisesRegex(StateStorageError, "injected failure"):
                state.migrate_to_v39(backup, confirmed=True)

        self.assertTrue(backup.is_file())
        self.assertEqual(self._version(state), 38)
        with sqlite3.connect(backup) as conn:
            self.assertEqual(int(conn.execute("PRAGMA user_version").fetchone()[0]), 38)
            backup_tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
        self.assertNotIn("product_lifecycles", backup_tables)
        self.assertNotIn("product_lifecycle_events", backup_tables)

        with state.transaction() as conn:
            live_tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            self.assertNotIn("product_lifecycles", live_tables)
            self.assertNotIn("product_lifecycle_events", live_tables)
            _check_integrity(conn)


if __name__ == "__main__":
    unittest.main()
