"""Unit & boundary tests for Phase 5 PR #104 storage abstraction."""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.config import ConfigurationError, Settings, load_settings, load_storage_config
from ai_earn.marketplace_engine import MarketplaceEngine
from ai_earn.product_factory import ProductFactory
from tests.product_spec_test_utils import approved_factory_job
from ai_earn.products import Products
from ai_earn.production_config import validate_production
from ai_earn.state_authorization import UnitOfWork, _authorized_transaction
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage import (
    ArtifactStoreError,
    InMemoryArtifactStore,
    LocalArtifactStore,
    SqliteDatabaseBackend,
    StorageBackendError,
    adapt_sql,
    check_integrity,
    resolve_artifact_store,
    resolve_storage_backend,
    schema_version,
    sqlite_application_id,
    table_columns,
)


class _FakeClock:
    def __init__(self, now: int = 1_800_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class StorageConfigAndDialectTests(unittest.TestCase):
    def test_load_settings_backwards_compatible_and_storage_config_fail_closed(self) -> None:
        self.assertEqual(load_settings({}), Settings("development", "INFO"))
        cfg = load_storage_config({})
        self.assertEqual(cfg.backend, "sqlite")
        self.assertFalse(cfg.postgres_dsn_configured)

        with self.assertRaises(ConfigurationError) as exc:
            load_storage_config({"AI_EARN_STORAGE_BACKEND": "mysql-SECRET"})
        self.assertIn("AI_EARN_STORAGE_BACKEND", str(exc.exception))
        self.assertNotIn("mysql-SECRET", str(exc.exception))

        # Requesting postgres without DSN must fail closed (never fall back to sqlite)
        with self.assertRaises(ConfigurationError) as dsn_exc:
            load_storage_config({"AI_EARN_STORAGE_BACKEND": "postgres"})
        self.assertIn("AI_EARN_POSTGRES_DSN", str(dsn_exc.exception))

        pg_cfg = load_storage_config({
            "AI_EARN_STORAGE_BACKEND": "postgres",
            "AI_EARN_POSTGRES_DSN": "postgresql://app@db.example/earn",
        })
        self.assertEqual(pg_cfg.backend, "postgres")
        self.assertTrue(pg_cfg.postgres_dsn_configured)

    def test_resolve_storage_backend_refuses_silent_fallback_when_psycopg_missing(self) -> None:
        self.assertEqual(resolve_storage_backend({}), "sqlite")
        with self.assertRaises(StorageBackendError):
            resolve_storage_backend({"AI_EARN_STORAGE_BACKEND": "postgres"})
        with patch.dict(sys.modules, {"psycopg": None}):
            with self.assertRaises(StorageBackendError) as exc:
                resolve_storage_backend({
                    "AI_EARN_STORAGE_BACKEND": "postgres",
                    "AI_EARN_POSTGRES_DSN": "postgresql://app@db.example/earn",
                })
            self.assertIn("refusing to fall back to SQLite", str(exc.exception))

    def test_production_config_checks_storage_backend_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory
                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            env = {
                "AI_EARN_ENV": "production",
                "AI_EARN_LOG_LEVEL": "INFO",
                "AI_EARN_AUTH_DB": str(priv / "auth.sqlite3"),
                "AI_EARN_STATE_DB": str(priv / "state.sqlite3"),
                "AI_EARN_STORAGE_BACKEND": "postgres",
            }
            checks = {c.id: c for c in validate_production(env)}
            self.assertFalse(checks["storage_backend"].passed)
            self.assertIn("refusing to fall back", checks["storage_backend"].detail)

    def test_adapt_sql_translates_only_unquoted_placeholders(self) -> None:
        sql = "SELECT * FROM items WHERE owner_id=? AND note='why?' AND \"col?\"=?"
        self.assertEqual(adapt_sql(sql, dialect="sqlite"), sql)
        self.assertEqual(
            adapt_sql(sql, dialect="postgres"),
            "SELECT * FROM items WHERE owner_id=%s AND note='why?' AND \"col?\"=%s",
        )
        # Escaped single quotes inside SQL literals must not leak placeholder state
        escaped = "SELECT 'it''s ok?' FROM items WHERE id=?"
        self.assertEqual(
            adapt_sql(escaped, dialect="postgres"),
            "SELECT 'it''s ok?' FROM items WHERE id=%s",
        )
        with self.assertRaises(StorageBackendError):
            adapt_sql(sql, dialect="oracle")

    def test_no_direct_pragma_calls_remain_in_domain_services(self) -> None:
        root = Path(__file__).resolve().parent.parent / "ai_earn"
        offenders: list[str] = []
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(root.parent).as_posix()
            if (
                rel.startswith("ai_earn/migrations/")
                or rel.startswith("ai_earn/storage/")
                or rel.startswith("ai_earn/app_generator/")
                or rel in {"ai_earn/state_storage.py", "ai_earn/auth_storage.py"}
            ):
                continue
            for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if "PRAGMA " in line and "PRAGMA internals" not in line:
                    offenders.append(f"{rel}:{idx}")
        self.assertEqual(offenders, [])


class BackendAndUnitOfWorkTests(unittest.TestCase):
    def test_unit_of_work_supports_non_sqlite_backend_without_paths_or_pragma(self) -> None:
        class FakeAuthConn:
            def execute(self, sql: str, params: tuple = ()) -> object:
                class _Row:
                    def fetchone(self):
                        return {"id": "owner_abc", "expires_at": 1_800_001_800}

                return _Row()

        class FakeAuthStore:
            @contextmanager
            def transaction(self):
                yield FakeAuthConn()

        class FakeStateConn:
            def schema_version(self) -> int:
                return LATEST_SCHEMA_VERSION

            def table_columns(self, table: str) -> list[str]:
                return ["id", "owner_id"]

            def check_integrity(self) -> str:
                return "ok"

            def execute(self, sql: str, params: tuple = ()) -> object:
                return None

        class FakeStateStore:
            @contextmanager
            def transaction(self):
                yield FakeStateConn()

        class FakeAuthService:
            storage = FakeAuthStore()
            clock = _FakeClock()

        fake_state = FakeStateStore()
        token = "A" * 43
        with _authorized_transaction(FakeAuthService(), fake_state, token) as (conn, actor, now):
            self.assertEqual(actor, "owner_abc")
            self.assertEqual(now, 1_800_000_000)
            self.assertEqual(schema_version(conn), LATEST_SCHEMA_VERSION)
            self.assertEqual(table_columns(conn, "products"), ["id", "owner_id"])
            self.assertEqual(check_integrity(conn), "ok")

        # UnitOfWork works directly as well
        uow = UnitOfWork(FakeAuthService(), fake_state)
        with uow.authorized_transaction(token) as (_conn, actor2, _now2):
            self.assertEqual(actor2, "owner_abc")

    @unittest.skipUnless(os.name in {"posix", "nt"}, "requires supported private filesystem")
    def test_sqlite_database_backend_metadata_helpers(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory
                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            auth_store = AuthStorage(priv / "auth.sqlite3")
            state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            state_store.migrate_to_v2(priv / "b2.sqlite3", confirmed=True)
            backend = SqliteDatabaseBackend(auth_store, state_store)
            self.assertEqual(backend.backend_name, "sqlite")
            with backend.state_transaction() as conn:
                self.assertEqual(backend.schema_version(conn), 2)
                self.assertIn("actor_id", backend.table_columns(conn, "state_audit"))
                self.assertEqual(check_integrity(conn), "ok")
                self.assertIsNotNone(sqlite_application_id(conn))


class ArtifactStoreTests(unittest.TestCase):
    def test_in_memory_and_local_artifact_stores_enforce_owner_isolation_and_traversal(self) -> None:
        mem = InMemoryArtifactStore()
        ref1 = mem.put_bytes("owner1", "prod1", "bundle.zip", b"hello-zip")
        self.assertTrue(mem.exists("owner1", ref1))
        self.assertEqual(mem.get_bytes("owner1", ref1), b"hello-zip")
        self.assertEqual(mem.display_name(ref1), "bundle.zip")
        self.assertFalse(mem.exists("owner2", ref1))
        with self.assertRaises(ArtifactStoreError):
            mem.get_bytes("owner2", ref1)
        with self.assertRaises(ArtifactStoreError):
            mem.put_bytes("owner1", "../escape", "bundle.zip", b"x")
        self.assertTrue(mem.delete("owner1", ref1))
        self.assertFalse(mem.exists("owner1", ref1))

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            local = LocalArtifactStore(Path(tmp) / "artifacts")
            lref = local.put_bytes("owner1", "prod1", "doc.pdf", b"%PDF-1.4")
            self.assertEqual(local.get_bytes("owner1", lref), b"%PDF-1.4")
            with self.assertRaises(ArtifactStoreError):
                local.get_bytes("owner2", lref)
            with self.assertRaises(ArtifactStoreError):
                local.put_bytes("owner1", "prod1", "../../evil.txt", b"x")

        with self.assertRaises(ArtifactStoreError):
            resolve_artifact_store({"AI_EARN_ARTIFACT_BACKEND": "s3"})

    @unittest.skipUnless(os.name in {"posix", "nt"}, "requires supported private filesystem")
    def test_product_factory_and_marketplace_engine_work_with_in_memory_artifact_store(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = Path(tmp) / "private"
            if os.name == "nt":
                from ai_earn.windows_security import create_private_directory
                create_private_directory(priv)
            else:
                priv.mkdir(mode=0o700)
            auth_store = AuthStorage(priv / "auth.sqlite3")
            clock = _FakeClock()
            with patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000):
                auth = AuthService(auth_store, clock)
                auth.register("owner1", "StrongPass!1234")
                tok = auth.login("owner1", "StrongPass!1234")
            state = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
            for v in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state, f"migrate_to_v{v}")(priv / f"before-v{v}.sqlite3", confirmed=True)

            mem_store = InMemoryArtifactStore()
            owner_id = auth.profile(tok)["id"]
            pid = Products(auth, state).create(
                tok,
                "Cloud Playbook",
                "Structured guide for cloud operators",
                "1.0.0",
                199900,
                operation_key="pr104_prod_1",
            )
            factory = ProductFactory(auth, state, artifact_store=mem_store)
            _spec_engine, _spec, job = approved_factory_job(
                auth, state, tok, pid, "pdf_ebook",
                operation_prefix="pr104_factory_build", factory=factory,
            )
            ran = factory.run_job(tok, job["id"])
            self.assertTrue(ran["package_path"].startswith("mem://tenants/"))
            verified = factory.verify_package(tok, job["id"])
            self.assertTrue(verified["verified"])
            approved = factory.approve_job(tok, job["id"])
            self.assertEqual(approved["stage"], "ready_to_sell")
            payload, filename = factory.read_package_bytes(tok, job["id"])
            self.assertTrue(payload.startswith(b"PK"))
            self.assertTrue(filename.endswith(".zip"))

            with self.assertRaises(ArtifactStoreError):
                factory._artifact_store.get_bytes("other_owner", ran["package_path"])

            engine = MarketplaceEngine(auth, state, artifact_store=mem_store)
            listing = engine.create_listing_draft(
                tok,
                product_id=pid,
                provider="manual_export",
                title="Cloud Playbook Pack",
                description="Comprehensive operational playbook for independent consultants.",
                tags=["ops", "playbook"],
                price_paise=199900,
            )
            published = engine.approve_and_publish(tok, listing["id"], confirm_publish=True)
            self.assertEqual(published["status"], "manual_publication_required")
            self.assertTrue(published["manual_export_path"].startswith("mem://tenants/"))
            exported = mem_store.get_bytes(owner_id, published["manual_export_path"])
            self.assertIn(b"Cloud Playbook Pack", exported)


if __name__ == "__main__":
    unittest.main()
