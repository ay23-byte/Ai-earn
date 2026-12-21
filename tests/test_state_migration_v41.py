"""Backup-first SQLite and generated PostgreSQL/RLS parity for consent schema v41."""
from __future__ import annotations

import sqlite3
import unittest

from tests import private_temp_directory

from ai_earn.migrations.v41 import _V41_SCHEMA
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError
from ai_earn.storage import build_postgres_schema


class StateMigrationV41Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.state = StateStorage(self.root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, 41):
            getattr(self.state, f"migrate_to_v{version}")(
                self.root / f"before-v{version}.sqlite3", confirmed=True
            )

    def test_v41_migration_is_backup_first_owner_scoped_and_postgres_generated(self) -> None:
        backup = self.root / "before-v41.sqlite3"
        self.state.migrate_to_v41(backup, confirmed=True)
        self.assertTrue(backup.is_file())
        self.assertEqual(LATEST_SCHEMA_VERSION, 41)
        with sqlite3.connect(backup) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 40)
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                ("product_generation_provider_consents",),
            ).fetchone())
        with self.state.transaction() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 41)
            columns = {str(row[1]) for row in conn.execute(
                "PRAGMA table_info(product_generation_provider_consents)"
            )}
            indexes = {str(row[0]) for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'product_generation_provider_consents_%'"
            )}
            self.assertTrue({
                "owner_id", "generation_id", "revision_id", "revision_hash", "provider",
                "model", "mode", "provider_config_sha256", "disclosure_version",
                "disclosure_text", "disclosure_sha256", "consented_at", "revoked_at",
                "revocation_code",
            } <= columns)
            self.assertEqual(indexes, {"product_generation_provider_consents_owner_idx"})
        schema = build_postgres_schema()
        self.assertEqual(schema.state_version, 41)
        self.assertIn("product_generation_provider_consents", schema.owner_tables)
        self.assertIn(
            "ALTER TABLE product_generation_provider_consents ENABLE ROW LEVEL SECURITY",
            schema.rls_statements,
        )
        self.assertEqual(list(_V41_SCHEMA), ["product_generation_provider_consents"])

    def test_v41_requires_confirmation_source_version_and_new_backup(self) -> None:
        unconfirmed = self.root / "unconfirmed.sqlite3"
        with self.assertRaises(StateStorageError):
            self.state.migrate_to_v41(unconfirmed, confirmed=False)
        self.assertFalse(unconfirmed.exists())
        self.state.migrate_to_v41(self.root / "before-v41.sqlite3", confirmed=True)
        with self.assertRaises(StateStorageError):
            self.state.migrate_to_v41(self.root / "second.sqlite3", confirmed=True)
        self.assertFalse((self.root / "second.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
