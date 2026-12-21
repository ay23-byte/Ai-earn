"""PR #105 tests: PostgreSQL schema parity, HybridRow, adapters, and real Postgres integration."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import threading
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import types
import unittest
from unittest import mock

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.crm import CustomerOrders
from ai_earn.customers import Customers
from ai_earn.finance import ExpenseRecords
from ai_earn.invoices import Invoices
from ai_earn.opportunities import Opportunities
from ai_earn.order_drafts import OrderDrafts
from ai_earn.postgres_adapter import PostgresAdapterUnavailable
from ai_earn.generation.artifacts import GeneratedArtifacts, GeneratedArtifactStoreError
from ai_earn.generation.provider_events import ProviderCallRecorder, ProviderEventError
from ai_earn.product_factory import ProductFactory
from ai_earn.product_fit import to_acknowledgment_fit
from ai_earn.product_specifications import (
    ProductSpecificationEngine,
    _normalize_current_fit,
)
from ai_earn.products import Products
from ai_earn.services import Services
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore
from ai_earn.workspace_api import WorkspaceAPI
from ai_earn.storage import (
    HybridRow,
    PostgresAuthStorage,
    PostgresConnectionAdapter,
    PostgresCursorAdapter,
    PostgresDatabaseBackend,
    PostgresStateStorage,
    StorageBackendError,
    UnitOfWork,
    build_postgres_schema,
    create_storage_stores,
    resolve_storage_backend,
    table_exists,
    translate_sqlite_ddl_to_postgres,
)
from ai_earn.task_queue import TaskQueue

_DSN = os.environ.get("AI_EARN_POSTGRES_DSN", "")
_APP_DSN = os.environ.get("AI_EARN_POSTGRES_APP_DSN", "")


class _FakeRawCursor:
    def __init__(self, cols: list[str], rows: list[tuple[object, ...]], rowcount: int = 1) -> None:
        self.description = [(c,) for c in cols]
        self._rows = list(rows)
        self._idx = 0
        self.rowcount = rowcount

    def fetchone(self) -> object:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[tuple[object, ...]]:
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem

    def __iter__(self):
        return iter(self.fetchall())


class _FakeRawConnection:
    def __init__(self, handler=None) -> None:
        self.executed: list[tuple[str, tuple[object, ...]]] = []
        self.committed = False
        self.rolled_back = False
        self._handler = handler

    def execute(self, sql: str, params: tuple[object, ...] = ()):
        self.executed.append((sql, tuple(params)))
        if self._handler is not None:
            return self._handler(sql, tuple(params))
        return _FakeRawCursor([], [])

    def cursor(self):
        conn = self

        class _Ctx:
            def __enter__(self):
                return conn

            def __exit__(self, *_args):
                return False

        return _Ctx()

    def executemany(self, sql: str, seq):
        for params in seq:
            self.executed.append((sql, tuple(params)))

    @contextmanager
    def transaction(self):
        yield self

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        return None


def _private_dir(tmp: str) -> Path:
    priv = Path(tmp) / "private"
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(priv)
    else:
        priv.mkdir(mode=0o700)
    return priv


class PostgresSchemaParityTests(unittest.TestCase):
    def test_postgres_schema_parity_with_sqlite_latest_schema(self) -> None:
        pg_schema = build_postgres_schema()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = _private_dir(tmp)
            auth_db = priv / "auth.db"
            state_db = priv / "state.db"
            AuthStorage(auth_db, create=True)
            state_store = StateStorage(state_db, create=True, confirmed=True)
            for v in range(2, LATEST_SCHEMA_VERSION + 1):
                getattr(state_store, f"migrate_to_v{v}")(priv / f"bak_v{v}.sqlite3", confirmed=True)

            with sqlite3.connect(auth_db) as ac:
                sqlite_auth_tables = {
                    r[0]
                    for r in ac.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }
                sqlite_auth_indexes = {
                    r[0]
                    for r in ac.execute(
                        "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
                    ).fetchall()
                }

            with sqlite3.connect(state_db) as sc:
                sqlite_state_tables = {
                    r[0]
                    for r in sc.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                }
                sqlite_state_indexes = {
                    r[0]
                    for r in sc.execute(
                        "SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
                    ).fetchall()
                }

        self.assertEqual(set(pg_schema.auth_tables), sqlite_auth_tables)
        self.assertEqual(set(pg_schema.state_tables), sqlite_state_tables)
        self.assertEqual(len(pg_schema.auth_tables), 4)
        # 92 as of v41, including lifecycle, provider-call evidence, and consent
        # tables. The count moves with every additive migration; keep it exact to
        # catch drift.
        self.assertEqual(len(pg_schema.state_tables), 92)
        self.assertEqual(pg_schema.state_version, LATEST_SCHEMA_VERSION)

        # Every SQLite explicit CREATE INDEX has a corresponding Postgres CREATE INDEX.
        state_ddl_blob = "\n".join(pg_schema.state_statements)
        auth_ddl_blob = "\n".join(pg_schema.auth_statements)
        for idx_name in sqlite_auth_indexes:
            self.assertIn(idx_name, auth_ddl_blob)
        for idx_name in sqlite_state_indexes:
            self.assertIn(idx_name, state_ddl_blob)

    def test_postgres_schema_classifies_all_state_tables_for_rls(self) -> None:
        pg_schema = build_postgres_schema()
        self.assertEqual(pg_schema.global_tables, ("state_meta", "state_migrations"))
        self.assertEqual(pg_schema.actor_tables, ("state_audit",))
        self.assertEqual(
            len(pg_schema.owner_tables) + len(pg_schema.actor_tables) + len(pg_schema.global_tables),
            len(pg_schema.state_tables),
        )
        rls_blob = "\n".join(pg_schema.rls_statements)
        for tbl in pg_schema.owner_tables:
            self.assertIn(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY", rls_blob)
            self.assertIn(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY", rls_blob)
            self.assertIn(f"ON {tbl}", rls_blob)
        self.assertIn("NULLIF(current_setting('app.owner_id', true), '')", rls_blob)
        self.assertIn("actor_id = NULLIF(current_setting('app.owner_id', true), '')", rls_blob)

    def test_ddl_translation_rules(self) -> None:
        raw = """CREATE TABLE sample (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
            payload BLOB NOT NULL CHECK(typeof(payload)='blob'),
            source_url TEXT NOT NULL CHECK(source_url GLOB 'http://*' OR source_url GLOB 'https://*'),
            created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0)
        )"""
        pg = translate_sqlite_ddl_to_postgres(raw)
        self.assertIn("BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", pg)
        self.assertIn("owner_id ~ '^[0-9a-f]*$'", pg)
        self.assertIn("payload BYTEA", pg)
        self.assertIn("source_url LIKE 'http://%'", pg)
        self.assertIn("source_url LIKE 'https://%'", pg)
        self.assertNotIn("GLOB", pg)
        self.assertNotIn("typeof(", pg)


class PostgresAdapterUnitTests(unittest.TestCase):
    def test_hybrid_row_sqlite_row_compatibility(self) -> None:
        row = HybridRow(["id", "owner_id", "blob_col"], ["abc", "f" * 32, memoryview(b"\x01\x02")])
        self.assertEqual(row[0], "abc")
        self.assertEqual(row[-1], b"\x01\x02")
        self.assertEqual(row[0:2], ("abc", "f" * 32))
        self.assertEqual(row["owner_id"], "f" * 32)
        self.assertEqual(row.get("missing", "fallback"), "fallback")
        self.assertEqual(row.keys(), ("id", "owner_id", "blob_col"))
        self.assertEqual(dict(zip(row.keys(), row)), {"id": "abc", "owner_id": "f" * 32, "blob_col": b"\x01\x02"})
        a, b, c = row
        self.assertEqual((a, b, c), ("abc", "f" * 32, b"\x01\x02"))

    def test_postgres_cursor_and_connection_adapter_sql_translation(self) -> None:
        def handler(sql: str, params: tuple[object, ...]):
            if "information_schema.columns" in sql:
                return _FakeRawCursor(["column_name"], [("id",), ("owner_id",)])
            if "information_schema.tables" in sql:
                return _FakeRawCursor(["?column?"], [(1,)])
            if "state_migrations" in sql:
                return _FakeRawCursor(["coalesce"], [(LATEST_SCHEMA_VERSION,)])
            return _FakeRawCursor(["id", "title"], [("rec1", "What's up?")])

        raw = _FakeRawConnection(handler=handler)
        conn = PostgresConnectionAdapter(raw)
        rows = conn.execute("SELECT id, title FROM opportunities WHERE owner_id=? AND note!='?'", ("a" * 32,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIsInstance(rows[0], HybridRow)
        self.assertEqual(rows[0]["title"], "What's up?")
        self.assertIn("WHERE owner_id=%s AND note!='?'", raw.executed[0][0])

        conn.bind_owner("b" * 32)
        self.assertEqual(conn.bound_owner, "b" * 32)
        self.assertEqual(raw.executed[-1][0], "SELECT set_config('app.owner_id', %s, true)")
        self.assertEqual(raw.executed[-1][1], ("b" * 32,))

        with self.assertRaises(ValueError):
            conn.bind_owner("not-a-valid-owner")

        self.assertEqual(conn.schema_version(), LATEST_SCHEMA_VERSION)
        self.assertEqual(conn.table_columns("opportunities"), ["id", "owner_id"])
        self.assertTrue(table_exists(conn, "opportunities"))
        self.assertEqual(conn.check_integrity(), "ok")

    def test_unit_of_work_binds_owner_on_postgres_state_connection(self) -> None:
        raw_auth = _FakeRawConnection(
            handler=lambda sql, params: _FakeRawCursor(
                ["id", "expires_at"],
                [("c" * 32, 9_999_999_999)],
            )
        )
        raw_state = _FakeRawConnection(
            handler=lambda sql, params: _FakeRawCursor(["coalesce"], [(LATEST_SCHEMA_VERSION,)])
            if "state_migrations" in sql
            else _FakeRawCursor([], [])
        )

        pg_auth = PostgresAuthStorage(connection_factory=lambda _dsn: raw_auth)
        pg_state = PostgresStateStorage(connection_factory=lambda _dsn: raw_state)
        class _ClockAuth:
            storage = pg_auth

            @staticmethod
            def clock() -> int:
                return 1000

        uow = UnitOfWork(_ClockAuth(), pg_state)
        backend = PostgresDatabaseBackend(pg_auth, pg_state)
        self.assertEqual(backend.backend_name, "postgres")

        with uow.authorized_transaction("t" * 43) as (state_conn, owner_id, now):
            self.assertEqual(owner_id, "c" * 32)
            self.assertEqual(now, 1000)
            self.assertEqual(state_conn.bound_owner, "c" * 32)
            self.assertEqual(raw_state.executed[0][0], "SELECT set_config('app.owner_id', %s, true)")

    def test_postgres_backend_fail_closed_without_dsn_or_psycopg(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(PostgresAdapterUnavailable):
                PostgresAuthStorage()
            with self.assertRaises(PostgresAdapterUnavailable):
                PostgresStateStorage()
            self.assertEqual(resolve_storage_backend({}), "sqlite")

        with self.assertRaises(StorageBackendError):
            resolve_storage_backend({"AI_EARN_STORAGE_BACKEND": "postgres"})

        with mock.patch("builtins.__import__", side_effect=ImportError("no psycopg")):
            with self.assertRaises(StorageBackendError):
                resolve_storage_backend(
                    {
                        "AI_EARN_STORAGE_BACKEND": "postgres",
                        "AI_EARN_POSTGRES_DSN": "postgresql://u:p@localhost:5432/db",
                    }
                )

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            priv = _private_dir(tmp)
            auth_store, state_store = create_storage_stores(
                {},
                auth_db=priv / "auth.db",
                state_db=priv / "state.db",
                create=True,
                confirmed=True,
            )
            self.assertIsInstance(auth_store, AuthStorage)
            self.assertIsInstance(state_store, StateStorage)

    def test_claim_next_queued_task_uses_for_update_skip_locked(self) -> None:
        owner = "d" * 32
        raw_state = _FakeRawConnection(
            handler=lambda sql, params: _FakeRawCursor(
                ["id", "owner_id", "title", "priority", "attempts", "max_attempts", "available_at", "deadline_at"],
                [("e" * 32, owner, "Run job", 5, 0, 3, 100, 0)],
            )
            if "FOR UPDATE OF task_queue SKIP LOCKED" in sql
            else _FakeRawCursor([], [])
        )
        pg_state = PostgresStateStorage(connection_factory=lambda _dsn: raw_state)
        claimed = pg_state.claim_next_queued_task(now=500, lease_seconds=60, owner_id=owner)
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed["id"], "e" * 32)
        self.assertEqual(claimed["owner_id"], owner)
        self.assertEqual(claimed["attempts"], 1)
        self.assertEqual(claimed["lease_until"], 560)
        sql_statements = [s for s, _ in raw_state.executed]
        self.assertTrue(any("FOR UPDATE OF task_queue SKIP LOCKED LIMIT 1" in s for s in sql_statements))
        self.assertTrue(any("INSERT INTO queue_leases" in s for s in sql_statements))
        self.assertTrue(any("UPDATE task_queue SET status = 'leased'" in s for s in sql_statements))
        self.assertTrue(any("INSERT INTO state_audit" in s for s in sql_statements))

    def test_cursor_adapter_handles_dict_rows(self) -> None:
        raw = _FakeRawCursor(["x"], [{"x": 42}])
        cur = PostgresCursorAdapter(raw)
        row = cur.fetchone()
        assert row is not None
        self.assertEqual(row["x"], 42)
        self.assertEqual(row[0], 42)


@unittest.skipUnless(_DSN, "requires disposable AI_EARN_POSTGRES_DSN")
class RealPostgresDomainParityTests(unittest.TestCase):
    def setUp(self) -> None:
        psycopg = __import__("psycopg")
        self._psycopg = psycopg
        self._schema_name = f"pr105_test_{os.getpid()}_{id(self)}"
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {self._schema_name} CASCADE")
            admin.execute(f"CREATE SCHEMA {self._schema_name}")
        sep = "&" if "?" in _DSN else "?"
        self._scoped_dsn = f"{_DSN}{sep}options=-csearch_path%3D{self._schema_name}"
        self.pg_auth = PostgresAuthStorage(dsn=self._scoped_dsn, use_pool=False)
        self.pg_state = PostgresStateStorage(dsn=self._scoped_dsn, use_pool=False)
        self.pg_auth.ensure_schema()
        self.pg_state.ensure_schema(apply_rls=True)

    def tearDown(self) -> None:
        self.pg_auth.close()
        self.pg_state.close()
        with self._psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {self._schema_name} CASCADE")

    def test_real_postgres_full_v36_schema_and_domain_roundtrip(self) -> None:
        auth = AuthService(self.pg_auth, clock=lambda: 10_000)
        auth.register("pg_founder", "StrongPass!123456")
        token = auth.login("pg_founder", "StrongPass!123456")
        owner_id = auth.profile(token)["id"]
        assert owner_id is not None
        self.assertEqual(len(owner_id), 32)

        opps = Opportunities(auth, self.pg_state)
        opp_id = opps.create(
            token,
            "Build Postgres SaaS",
            "https://example.com/opp",
            50000,
            skill_tags="python,postgres",
            operation_key="opp-pg-1",
        )
        self.assertEqual(opps.get(token, opp_id)["title"], "Build Postgres SaaS")
        self.assertEqual([r["id"] for r in opps.list(token, skill_contains="POSTGRES")], [opp_id])

        products = Products(auth, self.pg_state)
        prod_id = products.create(
            token,
            "SQLite-to-PG Kit",
            "Migration toolkit",
            "1.0.0",
            4900,
            operation_key="prod-pg-1",
        )
        self.assertEqual(products.get(token, prod_id)["price_paise"], 4900)

        product_factory = ProductFactory(auth, self.pg_state)
        specifications = ProductSpecificationEngine(auth, self.pg_state, product_factory=product_factory)
        specifications.set_fit_evaluator_from_module()
        specification = specifications.create(
            token,
            idea="Create a practical migration checklist for small teams with clear validation and rollback steps.",
            product_type="website_asset",
            product_id=prod_id,
            operation_key="spec-pg-create",
        )
        approved = specifications.approve(
            token,
            specification["id"],
            revision_id=specification["revision_id"],
            content_hash=specification["content_hash"],
            confirmed=True,
            operation_key="spec-pg-approve",
        )
        # Generation is gated on the owner confirming the disclosed fit; this runs
        # against real PostgreSQL, so the gate's reads must work there too.
        blocking = _normalize_current_fit(
            to_acknowledgment_fit(specifications.fit_evaluation(token, approved["id"]))
        )
        if blocking:
            specifications.acknowledge_fit(
                token,
                approved["id"],
                revision_id=approved["revision_id"],
                content_hash=approved["content_hash"],
                blocking_requirements=[
                    {"requirement_id": requirement_id, **entry}
                    for requirement_id, entry in blocking.items()
                ],
                confirmed=True,
                operation_key="spec-pg-fit-ack",
            )
        queued = specifications.queue_factory_job(
            token,
            approved["id"],
            revision_id=approved["revision_id"],
            content_hash=approved["content_hash"],
            operation_key="spec-pg-queue",
        )
        self.assertEqual(queued["stage"], "generation_queued")
        self.assertEqual(specifications.get(token, approved["id"])["content_hash"], approved["content_hash"])
        loaded_revision = specifications.get_revision(token, approved["id"], approved["revision_id"])
        self.assertEqual(loaded_revision["generation"], specification["generation"])
        with self.pg_state.transaction(owner_id=owner_id) as conn:
            binding = conn.execute(
                "SELECT revision_hash FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (queued["id"], owner_id),
            ).fetchone()
            self.assertEqual(binding["revision_hash"], approved["content_hash"])

        services = Services(auth, self.pg_state)
        svc_id = services.create(
            token,
            "Database Audit",
            "Security and RLS review",
            "Written audit report",
            15000,
            2,
            operation_key="svc-pg-1",
        )
        self.assertEqual(services.get(token, svc_id)["price_paise"], 15000)

        customers = Customers(auth, self.pg_state)
        cust_id = customers.create(token, "Acme Corp", "ops@acme.example.com", operation_key="cust-pg-1")
        self.assertEqual(customers.get(token, cust_id)["name"], "Acme Corp")

        orders = CustomerOrders(auth, self.pg_state)
        order_id = orders.create(
            token,
            cust_id,
            "Retainer Order",
            "Monthly Postgres advisory",
            15000,
            operation_key="ord-pg-1",
        )
        self.assertEqual(orders.get(token, order_id)["amount_paise"], 15000)

        order_drafts = OrderDrafts(auth, self.pg_state)
        draft_id = order_drafts.create(
            token,
            "Draft Retainer",
            15000,
            operation_key="draft-pg-1",
        )

        expenses = ExpenseRecords(auth, self.pg_state)
        exp_id = expenses.create(
            token,
            2500,
            "infra",
            "Managed Postgres cluster",
            operation_key="exp-pg-1",
        )
        self.assertEqual(expenses.get(token, exp_id)["amount_paise"], 2500)

        invoices = Invoices(auth, self.pg_state)
        inv_id = invoices.create(
            token,
            draft_id,
            operation_key="inv-pg-1",
        )
        self.assertEqual(invoices.get(token, inv_id)["amount_paise"], 15000)

        queue = TaskQueue(auth, self.pg_state)
        q_id = queue.enqueue(token, "Sync billing ledger", operation_key="q-pg-1")
        lease_id = queue.claim(token, q_id, operation_key="ql-pg-1", lease_seconds=120)
        self.assertEqual(queue.get(token, q_id)["status"], "leased")
        self.assertTrue(queue.get_lease(token, lease_id)["active"])
        queue.retry(token, q_id, lease_id, operation_key="qr-pg-1")
        self.assertEqual(queue.get(token, q_id)["status"], "queued")

    def test_real_postgres_concurrent_skip_locked_task_claiming(self) -> None:
        auth = AuthService(self.pg_auth, clock=lambda: 20_000)
        auth.register("pg_worker_owner", "StrongPass!123456")
        token = auth.login("pg_worker_owner", "StrongPass!123456")
        owner_id = auth.profile(token)["id"]
        assert owner_id is not None
        queue = TaskQueue(auth, self.pg_state)
        t1 = queue.enqueue(token, "Worker Task 1", priority=5, operation_key="skip-1")
        t2 = queue.enqueue(token, "Worker Task 2", priority=5, operation_key="skip-2")

        def worker(_idx: int):
            store = PostgresStateStorage(dsn=self._scoped_dsn, use_pool=False)
            try:
                return store.claim_next_queued_task(now=20_050, lease_seconds=60, owner_id=owner_id)
            finally:
                store.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, [1, 2]))

        claimed_ids = {r["id"] for r in results if r is not None}
        self.assertEqual(claimed_ids, {t1, t2})
        self.assertIsNone(self.pg_state.claim_next_queued_task(now=20_050, lease_seconds=60, owner_id=owner_id))


@unittest.skipUnless(_DSN and _APP_DSN, "requires disposable AI_EARN_POSTGRES_DSN and AI_EARN_POSTGRES_APP_DSN")
class RealPostgresRLSIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        psycopg = __import__("psycopg")
        self._psycopg = psycopg
        self._schema_name = f"pr105_rls_{os.getpid()}_{id(self)}"
        with psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {self._schema_name} CASCADE")
            admin.execute(f"CREATE SCHEMA {self._schema_name}")
        sep_a = "&" if "?" in _DSN else "?"
        sep_b = "&" if "?" in _APP_DSN else "?"
        self._admin_dsn = f"{_DSN}{sep_a}options=-csearch_path%3D{self._schema_name}"
        self._app_dsn = f"{_APP_DSN}{sep_b}options=-csearch_path%3D{self._schema_name}"

        self.pg_auth_admin = PostgresAuthStorage(dsn=self._admin_dsn, use_pool=False)
        self.pg_state_admin = PostgresStateStorage(dsn=self._admin_dsn, use_pool=False)
        self.pg_auth_admin.ensure_schema()
        self.pg_state_admin.ensure_schema(apply_rls=True)

        with psycopg.connect(self._admin_dsn, autocommit=True) as admin:
            admin.execute(f"GRANT USAGE ON SCHEMA {self._schema_name} TO PUBLIC")
            admin.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {self._schema_name} TO PUBLIC")
            admin.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {self._schema_name} TO PUBLIC")

        self.pg_auth_app = PostgresAuthStorage(dsn=self._app_dsn, use_pool=False)
        self.pg_state_app = PostgresStateStorage(dsn=self._app_dsn, use_pool=False)

    def tearDown(self) -> None:
        self.pg_auth_app.close()
        self.pg_state_app.close()
        self.pg_auth_admin.close()
        self.pg_state_admin.close()
        with self._psycopg.connect(_DSN, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {self._schema_name} CASCADE")

    def test_real_postgres_rls_strict_tenant_isolation_with_nobypassrls_role(self) -> None:
        auth = AuthService(self.pg_auth_app, clock=lambda: 30_000)
        auth.register("tenant_a", "StrongPass!123456")
        auth.register("tenant_b", "StrongPass!123456")
        tok_a = auth.login("tenant_a", "StrongPass!123456")
        tok_b = auth.login("tenant_b", "StrongPass!123456")
        owner_a = auth.profile(tok_a)["id"]
        owner_b = auth.profile(tok_b)["id"]
        assert owner_a is not None and owner_b is not None

        opps = Opportunities(auth, self.pg_state_app)
        opp_a = opps.create(tok_a, "Tenant A Secret", "https://a.example.com", 10000, operation_key="ta-1")
        opp_b = opps.create(tok_b, "Tenant B Secret", "https://b.example.com", 20000, operation_key="tb-1")

        self.assertEqual([r["id"] for r in opps.list(tok_a)], [opp_a])
        self.assertEqual([r["id"] for r in opps.list(tok_b)], [opp_b])

        products = Products(auth, self.pg_state_app)
        product_id = products.create(
            tok_a,
            "Tenant A Spec Product",
            "Private owner-scoped specification test product.",
            "1.0.0",
            0,
            operation_key="tenant-a-spec-product",
        )
        specification_engine = ProductSpecificationEngine(
            auth,
            self.pg_state_app,
            product_factory=ProductFactory(auth, self.pg_state_app),
        )
        specification_engine.set_fit_evaluator_from_module()
        specification = specification_engine.create(
            tok_a,
            idea="Create a private owner-scoped workspace specification for a small team with audit history.",
            product_type="website_asset",
            product_id=product_id,
            operation_key="tenant-a-spec-create",
        )
        approved = specification_engine.approve(
            tok_a,
            specification["id"],
            revision_id=specification["revision_id"],
            content_hash=specification["content_hash"],
            confirmed=True,
            operation_key="tenant-a-spec-approve",
        )
        # Generation is gated on the owner confirming the disclosed fit.
        blocking = _normalize_current_fit(
            to_acknowledgment_fit(
                specification_engine.fit_evaluation(tok_a, approved["id"])
            )
        )
        if blocking:
            specification_engine.acknowledge_fit(
                tok_a,
                approved["id"],
                revision_id=approved["revision_id"],
                content_hash=approved["content_hash"],
                blocking_requirements=[
                    {"requirement_id": requirement_id, **entry}
                    for requirement_id, entry in blocking.items()
                ],
                confirmed=True,
                operation_key="tenant-a-spec-fit-ack",
            )
        queued = specification_engine.queue_factory_job(
            tok_a,
            approved["id"],
            revision_id=approved["revision_id"],
            content_hash=approved["content_hash"],
            operation_key="tenant-a-spec-queue",
        )

        # Feature 012 v41 consent and generation ownership are verified against the
        # actual PostgreSQL schema under the provisioned NOBYPASSRLS application role.
        self.assertEqual(LATEST_SCHEMA_VERSION, 41)
        with self.pg_state_admin.transaction() as schema_conn:
            self.assertEqual(schema_conn.schema_version(), 41)
        from ai_earn.worker.cloud_worker import ensure_worker_schema
        ensure_worker_schema(self.pg_state_admin, apply_rls=True)
        with self._psycopg.connect(self._admin_dsn, autocommit=True) as grant_conn:
            grant_conn.execute(
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {self._schema_name} TO PUBLIC"
            )
            grant_conn.execute(
                f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {self._schema_name} TO PUBLIC"
            )

        class FixtureProvider:
            config = types.SimpleNamespace(provider="openai", model="pg-fixture-only")

            def is_available(self):
                return True

            def generate(self, _prompt):
                raise AssertionError("The PostgreSQL consent acceptance must not call a provider.")

        artifact_tmp = tempfile.TemporaryDirectory(prefix="pg-feature012-artifacts-")
        self.addCleanup(artifact_tmp.cleanup)
        artifact_store = LocalArtifactStore(Path(artifact_tmp.name) / "store")
        api = WorkspaceAPI(
            auth,
            self.pg_state_app,
            artifact_store=artifact_store,
            generation_provider=FixtureProvider(),
        )
        # The schema was installed through the privileged fixture connection;
        # requests use only the least-privileged owner-bound application store.
        api._generation_worker_store = self.pg_state_app
        readiness_path = f"/api/v1/workspace/product-specifications/{specification['id']}/generation"
        readiness_status, readiness_body = api.dispatch("GET", readiness_path, tok_a)
        self.assertEqual(readiness_status, 200, readiness_body)
        readiness = readiness_body["data"]
        self.assertTrue(readiness["requires_explicit_consent"])
        disclosure = readiness["disclosure"]
        consent = {
            "confirmed": True,
            "provider": readiness["provider"],
            "model": readiness["model"],
            "mode": readiness["mode"],
            "revision_id": readiness["revision_id"],
            "revision_hash": readiness["revision_hash"],
            "provider_config_sha256": disclosure["provider_config_sha256"],
            "disclosure_version": disclosure["version"],
            "disclosure_sha256": disclosure["sha256"],
        }
        accept_status, accepted_body = api.dispatch(
            "POST",
            readiness_path,
            tok_a,
            {
                "expected_revision_id": readiness["revision_id"],
                "expected_hash": readiness["revision_hash"],
                "provider_consent": consent,
                "max_repair_attempts": 1,
            },
            operation_key="pg-feature012-generation-accept",
        )
        self.assertEqual(accept_status, 202, accepted_body)
        generation_id = accepted_body["data"]["generation_id"]
        revision_hash = str(approved["content_hash"])
        with self.pg_state_app.transaction(owner_id=owner_a) as conn:
            worker_job_id_row = conn.execute(
                "SELECT job_id FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, owner_a),
            ).fetchone()
            self.assertIsNotNone(worker_job_id_row)
            worker_job_id = str(worker_job_id_row[0])
            self.assertEqual(
                conn.execute("SELECT status FROM worker_jobs WHERE id=?", (worker_job_id,)).fetchone(),
                ("queued",),
            )
        with self.pg_state_app.transaction(owner_id=owner_b) as conn:
            self.assertEqual(
                conn.execute("SELECT id FROM worker_jobs WHERE id=?", (worker_job_id,)).fetchall(),
                [],
            )
        self.assertEqual(accepted_body["data"]["revision_hash"], revision_hash)

        with self.pg_state_app.transaction(owner_id=owner_a) as conn:
            self.assertEqual(
                conn.execute("SELECT owner_id,status FROM product_generations WHERE id=?", (generation_id,)).fetchone(),
                (owner_a, "queued"),
            )
            consent_row = conn.execute(
                "SELECT owner_id,revision_id,revision_hash,provider,mode,revoked_at "
                "FROM product_generation_provider_consents WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
            self.assertEqual(
                consent_row,
                (owner_a, approved["revision_id"], revision_hash, "openai", "external", None),
            )

        # API reads and a fresh DB connection both confirm durable owner-scoped state.
        status_code, status_body = api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}", tok_a
        )
        self.assertEqual(status_code, 200, status_body)
        self.assertEqual(status_body["data"]["status"], "queued")
        self.assertEqual(
            api.dispatch("GET", f"/api/v1/workspace/generation/{generation_id}", tok_b)[0],
            404,
        )
        reopened = PostgresStateStorage(dsn=self._app_dsn, use_pool=False)
        try:
            with reopened.transaction(owner_id=owner_a) as conn:
                self.assertEqual(
                    conn.execute("SELECT status FROM product_generations WHERE id=?", (generation_id,)).fetchone(),
                    ("queued",),
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT generation_id FROM product_generation_provider_consents WHERE generation_id=?",
                        (generation_id,),
                    ).fetchone(),
                    (generation_id,),
                )
        finally:
            reopened.close()

        # Artifact retrieval additionally requires the authenticated owner's RLS-visible
        # ready generation and the artifact backend's owner namespace.
        artifacts = GeneratedArtifacts(artifact_store)
        artifacts.store_generation(
            owner_id=owner_a,
            generation_id=generation_id,
            files={"app.py": b"FEATURE_012_PG_FIXTURE = True\n"},
        )
        with self.pg_state_app.transaction(owner_id=owner_a) as conn:
            conn.execute(
                "UPDATE product_generations SET status='ready',verified=0,updated_at=30001 WHERE id=? AND owner_id=?",
                (generation_id, owner_a),
            )
        file_status, source, _headers = api.generation_file(tok_a, generation_id, "app.py")
        self.assertEqual(file_status, 200)
        self.assertEqual(source, b"FEATURE_012_PG_FIXTURE = True\n")
        hidden_status, _hidden, _headers = api.generation_file(tok_b, generation_id, "app.py")
        self.assertEqual(hidden_status, 404)
        with self.assertRaises(GeneratedArtifactStoreError):
            artifacts.manifest(owner_id=owner_b, generation_id=generation_id)

        with self._psycopg.connect(self._app_dsn) as app_connection:
            app_role_name = str(app_connection.execute("SELECT current_user").fetchone()[0])
        with self._psycopg.connect(self._admin_dsn) as inspection:
            role_flags = inspection.execute(
                "SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=%s",
                (app_role_name,),
            ).fetchone()
            self.assertIsNotNone(role_flags, "RLS assertions must use the configured application role")
            self.assertFalse(bool(role_flags[0]), "The application role must not be PostgreSQL superuser")
            self.assertFalse(bool(role_flags[1]), "The application role must be NOBYPASSRLS")
            for table_name in ("product_generations", "product_generation_provider_consents"):
                policy_state = inspection.execute(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid=%s::regclass",
                    (table_name,),
                ).fetchone()
                self.assertIsNotNone(policy_state, table_name)
                self.assertTrue(bool(policy_state[0]), f"RLS is disabled for {table_name}")
                self.assertTrue(bool(policy_state[1]), f"FORCE RLS is disabled for {table_name}")

        # Direct SQL under owner_b cannot see, update, delete, or spoof owner_a rows.
        with self.pg_state_app.transaction(owner_id=owner_b) as conn:
            leaked = conn.execute("SELECT id FROM opportunities WHERE id = %s", (opp_a,)).fetchall()
            self.assertEqual(leaked, [])
            self.assertEqual(
                conn.execute("SELECT id FROM product_specifications WHERE id=%s", (specification["id"],)).fetchall(),
                [],
            )
            self.assertEqual(
                conn.execute("SELECT id FROM product_specification_revisions WHERE id=%s", (approved["revision_id"],)).fetchall(),
                [],
            )
            self.assertEqual(
                conn.execute("SELECT id FROM product_specification_events WHERE specification_id=%s", (specification["id"],)).fetchall(),
                [],
            )
            self.assertEqual(
                conn.execute("SELECT id FROM product_generations WHERE id=%s", (generation_id,)).fetchall(),
                [],
            )
            self.assertEqual(
                conn.execute(
                    "SELECT id FROM product_generation_provider_consents WHERE generation_id=%s",
                    (generation_id,),
                ).fetchall(),
                [],
            )
            self.assertEqual(
                conn.execute("UPDATE product_generations SET status='failed' WHERE id=%s", (generation_id,)).rowcount,
                0,
            )
            self.assertEqual(
                conn.execute(
                    "UPDATE product_generation_provider_consents SET revoked_at=30001, "
                    "revocation_code='owner_revoked' WHERE generation_id=%s",
                    (generation_id,),
                ).rowcount,
                0,
            )
            self.assertEqual(
                conn.execute("SELECT job_id FROM product_specification_job_bindings WHERE job_id=%s", (queued["id"],)).fetchall(),
                [],
            )
            upd = conn.execute("UPDATE opportunities SET title = 'hacked' WHERE id = %s", (opp_a,))
            self.assertEqual(upd.rowcount, 0)

        with self.assertRaises(self._psycopg.errors.InsufficientPrivilege):
            with self.pg_state_app.transaction(owner_id=owner_b) as conn:
                conn.execute(
                    "INSERT INTO opportunities(id, owner_id, title, source_url, source_type, connector_id, "
                    "budget_paise, currency, deadline_at, risk_level, skill_tags, status, created_at, updated_at) "
                    "VALUES (%s, %s, 'Spoof', 'https://spoof.example.com', 'manual', NULL, "
                    "1000, 'INR', 0, 'unknown', '', 'discovered', 30000, 30000)",
                    ("f" * 32, owner_a),
                )

        # Unset app.owner_id fails closed: 0 rows returned, writes rejected.
        with self.pg_state_app.transaction(owner_id=None) as conn:
            rows = conn.execute("SELECT id FROM opportunities").fetchall()
            self.assertEqual(rows, [])

        # At the 11-call boundary, two simultaneous provider-call admissions must
        # not both observe the same remaining slot. The delay widens the read/insert
        # race for the old COUNT-then-INSERT implementation; the per-generation row
        # lock makes the second transaction recount after the first commits.
        recorder = ProviderCallRecorder(
            self.pg_state_app,
            owner_id=owner_a,
            generation_id=generation_id,
            revision_id=str(readiness["revision_id"]),
            revision_hash=revision_hash,
        )
        call_arguments = {
            "stage": "source",
            "prompt": "concurrency-budget-test",
            "provider": "openai",
            "model": "pg-fixture-only",
            "mode": "external",
            "provider_config_sha256": disclosure["provider_config_sha256"],
        }
        for _ in range(11):
            recorder.start(**call_arguments)

        original_next_timestamp = ProviderCallRecorder._next_timestamp

        def delay_after_read(current_recorder, conn):
            timestamp = original_next_timestamp(current_recorder, conn)
            time.sleep(0.1)
            return timestamp

        def concurrent_start(_index: int) -> str:
            try:
                recorder.start(**call_arguments)
            except ProviderEventError:
                return "budget_refused"
            return "started"

        with mock.patch.object(ProviderCallRecorder, "_next_timestamp", delay_after_read):
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(concurrent_start, (1, 2)))
        self.assertCountEqual(outcomes, ["started", "budget_refused"])
        with self.pg_state_app.transaction(owner_id=owner_a) as conn:
            total_calls = conn.execute(
                "SELECT COUNT(DISTINCT provider_call_id) FROM product_generation_provider_events "
                "WHERE owner_id=? AND generation_id=?",
                (owner_a, generation_id),
            ).fetchone()
        self.assertEqual(int(total_calls[0]), 12)

        # A consent revocation racing call admission is serialized on the consent
        # grant row. The call marker is the admission boundary: it commits either
        # before revocation or admission observes revoked consent; no start may be
        # written after a revocation that won the row-lock race.
        second_status, second_body = api.dispatch(
            "POST",
            readiness_path,
            tok_a,
            {
                "expected_revision_id": readiness["revision_id"],
                "expected_hash": readiness["revision_hash"],
                "provider_consent": consent,
                "max_repair_attempts": 1,
            },
            operation_key="pg-feature012-revoke-race",
        )
        self.assertEqual(second_status, 202, second_body)
        second_generation_id = second_body["data"]["generation_id"]
        revoke_recorder = ProviderCallRecorder(
            self.pg_state_app,
            owner_id=owner_a,
            generation_id=second_generation_id,
            revision_id=str(readiness["revision_id"]),
            revision_hash=revision_hash,
        )
        from ai_earn.generation import provider_consent as provider_consent_module

        consent_checked = threading.Event()
        release_admission = threading.Event()
        original_check = provider_consent_module.assert_active_provider_consent

        def pause_after_check(*args, **kwargs):
            row = original_check(*args, **kwargs)
            consent_checked.set()
            if not release_admission.wait(timeout=5):
                raise TimeoutError("test did not release provider-call admission")
            return row

        def admit_call() -> str:
            try:
                return revoke_recorder.start(**call_arguments)
            except ProviderEventError as exc:
                return f"refused:{exc}"

        def revoke_grant() -> bool:
            from ai_earn.generation.provider_consent import revoke_provider_consent

            with self.pg_state_app.transaction(owner_id=owner_a) as conn:
                return revoke_provider_consent(
                    conn,
                    owner_id=owner_a,
                    generation_id=second_generation_id,
                )

        with mock.patch.object(
            provider_consent_module,
            "assert_active_provider_consent",
            side_effect=pause_after_check,
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                admission_future = pool.submit(admit_call)
                self.assertTrue(consent_checked.wait(timeout=5), "call did not reach the consent check")
                revoke_future = pool.submit(revoke_grant)
                try:
                    time.sleep(0.1)
                    self.assertFalse(revoke_future.done(), "revocation bypassed the in-progress call admission lock")
                finally:
                    release_admission.set()
                admitted_call = admission_future.result(timeout=5)
                self.assertRegex(admitted_call, r"^[0-9a-f]{32}$")
                self.assertTrue(revoke_future.result(timeout=5))
        with self.pg_state_app.transaction(owner_id=owner_a) as conn:
            admitted_event = conn.execute(
                "SELECT event_kind FROM product_generation_provider_events "
                "WHERE generation_id=? AND provider_call_id=?",
                (second_generation_id, admitted_call),
            ).fetchone()
            revoked = conn.execute(
                "SELECT revoked_at FROM product_generation_provider_consents "
                "WHERE generation_id=? AND owner_id=?",
                (second_generation_id, owner_a),
            ).fetchone()
        self.assertEqual(str(admitted_event[0]), "started")
        self.assertIsNotNone(revoked[0])


if __name__ == "__main__":
    unittest.main()
