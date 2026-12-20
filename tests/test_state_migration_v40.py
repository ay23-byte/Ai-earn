"""SQLite/PostgreSQL schema contract for provider-call evidence migration v40."""
from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import patch

from tests import private_temp_directory

import ai_earn.state_storage as storage_module
from ai_earn.migrations.v40 import _V40_SCHEMA
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError
from ai_earn.storage import build_postgres_schema


class StateMigrationV40Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.state = StateStorage(self.root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, 40):
            getattr(self.state, f"migrate_to_v{version}")(
                self.root / f"before-v{version}.sqlite3", confirmed=True
            )

    def test_v40_migration_is_backup_first_owner_scoped_and_postgres_generated(self) -> None:
        backup = self.root / "before-v40.sqlite3"
        self.state.migrate_to_v40(backup, confirmed=True)
        self.assertTrue(backup.is_file())
        self.assertEqual(LATEST_SCHEMA_VERSION, 40)
        with sqlite3.connect(backup) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 39)
            self.assertEqual(
                conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                             ("product_generation_provider_events",)).fetchone(),
                None,
            )
        with self.state.transaction() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 40)
            columns = {str(row[1]) for row in conn.execute(
                "PRAGMA table_info(product_generation_provider_events)"
            )}
            indexes = {str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'product_generation_provider_events_%'"
            )}
            self.assertTrue({"owner_id", "generation_id", "revision_hash", "request_sha256", "response_sha256"} <= columns)
            self.assertEqual(indexes, {
                "product_generation_provider_events_history_idx",
                "product_generation_provider_events_call_idx",
            })
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_generation_provider_events "
                    "(id,owner_id,generation_id,revision_id,revision_hash,provider_call_id,stage,event_kind,"
                    "provider,model,mode,request_sha256,usage_json,occurred_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    ("a" * 32, "b" * 32, "c" * 32, "d" * 32, "e" * 64, "f" * 32,
                     "unsafe", "started", "openai", "model", "external", "1" * 64, "{}", 1),
                )
        schema = build_postgres_schema()
        self.assertIn("product_generation_provider_events", schema.owner_tables)
        self.assertEqual(schema.state_version, 40)
        self.assertIn("ALTER TABLE product_generation_provider_events ENABLE ROW LEVEL SECURITY", schema.rls_statements)
        self.assertEqual(list(_V40_SCHEMA), ["product_generation_provider_events"])

    def test_v40_requires_confirmation_exact_source_version_and_new_backup(self) -> None:
        with self.assertRaises(StateStorageError):
            self.state.migrate_to_v40(self.root / "not-created.sqlite3", confirmed=False)
        self.assertFalse((self.root / "not-created.sqlite3").exists())
        self.state.migrate_to_v40(self.root / "before-v40.sqlite3", confirmed=True)
        with self.assertRaises(StateStorageError):
            self.state.migrate_to_v40(self.root / "second.sqlite3", confirmed=True)
        self.assertFalse((self.root / "second.sqlite3").exists())

    def test_partial_migration_rolls_back_but_preserves_verified_backup(self) -> None:
        backup = self.root / "before-v40-partial.sqlite3"

        def partial(conn):
            conn.execute(next(iter(_V40_SCHEMA.values())))
            raise RuntimeError("injected migration failure")

        with patch.object(storage_module, "_apply_v40", side_effect=partial):
            with self.assertRaises(RuntimeError):
                self.state.migrate_to_v40(backup, confirmed=True)
        self.assertTrue(backup.is_file())
        with self.state.transaction() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 39)
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='product_generation_provider_events'"
            ).fetchone())


if __name__ == "__main__":
    unittest.main()
