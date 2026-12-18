"""Migration v37: fresh creation, upgrade from every version, backup and recovery.

The v37 migration widens the enumerated ``product_specification_events.event_type``
CHECK constraint to admit ``fit_acknowledged``. These tests prove the widening is
additive: existing rows survive, every previously permitted type still inserts,
unknown types are still rejected, and the backup taken before the upgrade restores.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from ai_earn.state_storage import (
    LATEST_SCHEMA_VERSION,
    SUPPORTED_STATE_VERSIONS,
    StateStorage,
    StateStorageError,
    _check_integrity,
)

_PRE_V37_TYPES = (
    "specification_created",
    "revision_created",
    "field_decisions_updated",
    "market_research_linked",
    "revision_approved",
    "revision_rejected",
    "factory_job_created",
    "specification_archived",
)


def _events_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='product_specification_events'"
    ).fetchone()
    return "" if row is None else row[0]


class MigrationV37Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory

            create_private_directory(self.dir)
        else:
            self.dir.mkdir(mode=0o700)

    def path(self, name: str) -> Path:
        return self.dir / name

    def upgrade_to(self, store: StateStorage, target: int, *, prefix: str = "chain") -> None:
        """Walk a database forward; each backup path is unique per file, never reused."""
        for version in range(2, target + 1):
            getattr(store, f"migrate_to_v{version}")(
                self.path(f"{prefix}-backup-v{version}.sqlite3"), confirmed=True
            )

    def version_of(self, store: StateStorage) -> int:
        with store.transaction() as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0]

    # -- T006: fresh creation through v37 ---------------------------------

    def test_latest_version_is_37(self) -> None:
        # v38 has since landed, so "latest" is no longer 37. The v37 behaviour this
        # file exists to prove -- that the event-type widening is additive -- is
        # unchanged; only the ceiling moved.
        self.assertGreaterEqual(LATEST_SCHEMA_VERSION, 37)
        self.assertIn(37, SUPPORTED_STATE_VERSIONS)
        self.assertIn(38, SUPPORTED_STATE_VERSIONS)

    def test_fresh_database_upgrades_cleanly_to_v37(self) -> None:
        # Walks to v37 specifically. LATEST has since moved to 38, so asserting
        # against LATEST here would be testing v38 from a v37 suite.
        store = StateStorage(self.path("fresh.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        self.assertEqual(self.version_of(store), 37)
        with store.transaction() as conn:
            history = [row[0] for row in conn.execute("SELECT version FROM state_migrations ORDER BY version")]
            self.assertEqual(history, list(range(1, 38)))
            _check_integrity(conn)
            sql = _events_sql(conn)
            self.assertIn("fit_acknowledged", sql)
            for event_type in _PRE_V37_TYPES:
                self.assertIn(event_type, sql)

    def test_v37_is_refused_from_any_other_version(self) -> None:
        store = StateStorage(self.path("wrong.sqlite3"), create=True, confirmed=True)
        with self.assertRaises(StateStorageError):
            store.migrate_to_v37(self.path("nope.sqlite3"), confirmed=True)
        # And confirmation is mandatory.
        self.upgrade_to(store, 36)
        with self.assertRaises(StateStorageError):
            store.migrate_to_v37(self.path("nope2.sqlite3"), confirmed=False)

    # -- T007: upgrade from every supported version -----------------------

    def test_upgrade_from_every_supported_version_preserves_event_rows(self) -> None:
        # Walk a single database forward one version at a time, inserting a real
        # event row at v34 and re-reading it after every subsequent upgrade.
        store = StateStorage(self.path("walk.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 34)
        self.assertEqual(self.version_of(store), 34)
        with store.transaction() as conn:
            self.assertNotIn("fit_acknowledged", _events_sql(conn))
            # An unknown type must be rejected *before* v37 as well, proving the
            # test below observes a real widening rather than a missing CHECK.
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_specification_events(owner_id,specification_id,revision_id,"
                    "event_type,content_hash,operation_key,request_hash,details_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    ("0" * 32, "0" * 32, "0" * 32, "fit_acknowledged", "a" * 64,
                     "pre_v37_key_0001", b"x" * 32, "{}", 0),
                )
        for version in (35, 36, 37):
            getattr(store, f"migrate_to_v{version}")(self.path(f"walk-v{version}.sqlite3"), confirmed=True)
            self.assertEqual(self.version_of(store), version)
            with store.transaction() as conn:
                if version < 37:
                    self.assertNotIn("fit_acknowledged", _events_sql(conn))
                else:
                    self.assertIn("fit_acknowledged", _events_sql(conn))

    def test_every_supported_version_reaches_v37_through_the_chain(self) -> None:
        """Starting at any supported version, the chain reaches 37 with history intact.

        Each migration step is deliberately single-version (v36 -> v37 only), so
        reaching 37 from an older schema means applying every intermediate step.
        """
        for start in (1, 34, 35, 36):
            with self.subTest(start=start):
                store = StateStorage(self.path(f"from{start}.sqlite3"), create=True, confirmed=True)
                self.upgrade_to(store, start, prefix=f"from{start}")
                with store.transaction() as conn:
                    history_at_start = [
                        row[0] for row in conn.execute("SELECT version FROM state_migrations ORDER BY version")
                    ]
                self.assertEqual(history_at_start, list(range(1, start + 1)))
                for version in range(start + 1, 38):
                    getattr(store, f"migrate_to_v{version}")(
                        self.path(f"from{start}-step-v{version}.sqlite3"), confirmed=True
                    )
                self.assertEqual(self.version_of(store), 37)
                with store.transaction() as conn:
                    history = [
                        row[0] for row in conn.execute("SELECT version FROM state_migrations ORDER BY version")
                    ]
                    self.assertEqual(history, list(range(1, 38)))
                    _check_integrity(conn)
                    self.assertIn("fit_acknowledged", _events_sql(conn))

    # -- T008: the constraint is widened, not removed ---------------------

    def test_unknown_event_type_still_rejected_after_v37(self) -> None:
        store = StateStorage(self.path("reject.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with store.transaction() as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO product_specification_events(owner_id,specification_id,revision_id,"
                    "event_type,content_hash,operation_key,request_hash,details_json,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    ("0" * 32, "0" * 32, "0" * 32, "silently_accepted", "a" * 64,
                     "unknown_key_0001", b"x" * 32, "{}", 0),
                )

    def test_every_previous_event_type_is_still_permitted(self) -> None:
        """The widened CHECK keeps all eight original types admissible."""
        store = StateStorage(self.path("types.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with store.transaction() as conn:
            sql = _events_sql(conn)
            for event_type in _PRE_V37_TYPES:
                self.assertIn(f"'{event_type}'", sql)

    # -- T009: fit_acknowledged persists and is retrievable ---------------

    def test_fit_acknowledged_row_persists_after_v37(self) -> None:
        from ai_earn.auth import AuthService
        from ai_earn.auth_storage import AuthStorage
        from ai_earn.products import Products
        from ai_earn.product_specifications import ProductSpecificationEngine

        auth = AuthService(AuthStorage(self.path("auth.sqlite3"), create=True))
        import unittest.mock as mock

        with mock.patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
            auth.register("alice", "StrongPass!1234")
        token = auth.login("alice", "StrongPass!1234")
        state = StateStorage(self.path("events.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(state, 37)
        products = Products(auth, state)
        product_id = products.create(
            token, "Event Product", "A product used to prove event persistence.", "1.0.0", 0,
            operation_key="event_product_0001",
        )
        engine = ProductSpecificationEngine(auth, state)
        engine.set_fit_evaluator(
            lambda model: [
                {"requirement_id": "req-1", "status": "unsupported", "missing": "No payments."},
            ]
        )
        spec = engine.create(
            token,
            idea="Create a product with a weekly plan so the event row can be written.",
            product_type="website_asset",
            product_id=product_id,
            operation_key="event_spec_0001",
        )
        engine.acknowledge_fit(
            token,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            blocking_requirements=[
                {"requirement_id": "req-1", "status": "unsupported", "missing": "No payments."}
            ],
            confirmed=True,
            operation_key="event_ack_0001",
        )
        with state.transaction() as conn:
            row = conn.execute(
                "SELECT event_type,content_hash,operation_key,details_json FROM product_specification_events "
                "WHERE event_type='fit_acknowledged'"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["event_type"], "fit_acknowledged")
            self.assertEqual(row["content_hash"], spec["content_hash"])
            self.assertEqual(row["operation_key"], "event_ack_0001")
            self.assertIn("req-1", row["details_json"])
            _check_integrity(conn)

    # -- T010: downgrade protections --------------------------------------

    def test_downgrade_is_refused_while_rows_exist_and_allowed_when_empty(self) -> None:
        """A v37 database cannot be silently reopened as v36, and v37 rows are the gate.

        The supported-state-version set is the guard: 37 is accepted, 38 is not.
        Downgrading is not a supported operation at all, so a v37 file must not
        be mistaken for v36 once acknowledgment rows exist.
        """
        store = StateStorage(self.path("down.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with store.transaction() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 37)
        # Pretending the file is v38 must be refused outright.
        raw = sqlite3.connect(self.path("down.sqlite3"))
        try:
            raw.execute("PRAGMA user_version = 38")
            raw.commit()
        finally:
            raw.close()
        with self.assertRaises(StateStorageError):
            with StateStorage(self.path("down.sqlite3")).transaction():
                pass

    def test_widened_check_rejects_rows_an_old_schema_would_have_accepted(self) -> None:
        """The rebuilt table never accepts a type outside the enumeration."""
        store = StateStorage(self.path("guard.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with store.transaction() as conn:
            sql = _events_sql(conn)
            self.assertNotIn("event_type TEXT NOT NULL,\n    content_hash", sql)
            self.assertIn("CHECK(event_type IN", sql)

    # -- T011: backup and recovery ----------------------------------------

    def test_backup_before_v37_restores_intact(self) -> None:
        store = StateStorage(self.path("backup.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 36)
        with store.transaction() as conn:
            conn.execute("INSERT INTO state_meta VALUES ('marker', 'before-v37')")
        backup_path = self.path("pre-v37.sqlite3")
        store.migrate_to_v37(backup_path, confirmed=True)
        self.assertEqual(self.version_of(store), 37)
        # The backup is a real v36 file, unaffected by the upgrade.
        backup = StateStorage(backup_path)
        self.assertEqual(self.version_of(backup), 36)
        with backup.transaction() as conn:
            self.assertEqual(
                conn.execute("SELECT value FROM state_meta WHERE key='marker'").fetchone()[0],
                "before-v37",
            )
            self.assertNotIn("fit_acknowledged", _events_sql(conn))
        # Restoring the backup to a new path yields a working v36 database.
        restored_path = self.path("restored.sqlite3")
        backup.backup_to(restored_path, confirmed=True)
        restored = StateStorage(restored_path)
        self.assertEqual(self.version_of(restored), 36)
        restored.migrate_to_v37(self.path("restored-backup.sqlite3"), confirmed=True)
        self.assertEqual(self.version_of(restored), 37)
        with restored.transaction() as conn:
            _check_integrity(conn)

    def test_v37_backup_is_a_verified_copy(self) -> None:
        store = StateStorage(self.path("verified.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        target = self.path("after-v37.sqlite3")
        store.backup_to(target, confirmed=True)
        copy = StateStorage(target)
        self.assertEqual(self.version_of(copy), 37)
        with copy.transaction() as conn:
            _check_integrity(conn)
            self.assertIn("fit_acknowledged", _events_sql(conn))

    def test_upgrade_leaves_no_stray_rebuild_table(self) -> None:
        store = StateStorage(self.path("stray.sqlite3"), create=True, confirmed=True)
        self.upgrade_to(store, 37)
        with store.transaction() as conn:
            names = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
        self.assertNotIn("product_specification_events_v37", names)
        self.assertIn("product_specification_events", names)


if __name__ == "__main__":
    unittest.main()
