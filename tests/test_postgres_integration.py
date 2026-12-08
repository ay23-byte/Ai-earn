"""Optional real-Postgres RLS integration test.

Skipped unless AI_EARN_POSTGRES_DSN and AI_EARN_POSTGRES_APP_DSN (a non-owner
role) are explicitly set. Run against a disposable database only; see
docs/POSTGRES_RLS.md. CI does not require a Postgres server.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import secrets
import threading
import unittest
from unittest.mock import patch

_DSN = os.environ.get("AI_EARN_POSTGRES_DSN", "")
_APP_DSN = os.environ.get("AI_EARN_POSTGRES_APP_DSN", "")


@unittest.skipUnless(_DSN and _APP_DSN, "requires disposable Postgres DSNs")
class PostgresRLSIntegrationTests(unittest.TestCase):
    def test_owner_isolation_with_real_postgres(self):
        psycopg = __import__("psycopg")
        from ai_earn.postgres_adapter import PostgresAdapter

        table = "ai_earn_rls_probe"
        admin = psycopg.connect(_DSN, autocommit=True)
        try:
            admin.execute(f"DROP TABLE IF EXISTS {table}")
            admin.execute(f"CREATE TABLE {table} (id text, owner_id text)")
            admin.execute(f"INSERT INTO {table} VALUES ('1', %s), ('2', %s)", ("a" * 32, "b" * 32))
            admin.execute(f"GRANT SELECT ON {table} TO PUBLIC")
        finally:
            admin.close()
        try:
            PostgresAdapter(dsn=_DSN).apply_rls("a" * 32, [table])
            app = PostgresAdapter(dsn=_APP_DSN)
            for owner, expected in (("a" * 32, ["1"]), ("b" * 32, ["2"])):
                with app.transaction(owner) as cur:
                    cur.execute(f"SELECT id FROM {table} ORDER BY id")
                    self.assertEqual([row[0] for row in cur.fetchall()], expected)
        finally:
            admin = psycopg.connect(_DSN, autocommit=True)
            try:
                admin.execute(f"DROP TABLE IF EXISTS {table}")
            finally:
                admin.close()

    def test_pilot_account_cap_is_atomic_across_postgres_connections(self):
        import psycopg

        from ai_earn.auth import AuthService, RegistrationCapacityError
        from ai_earn.storage.postgres_backend import PostgresAuthStorage

        admin = psycopg.connect(_DSN)
        schema_storage = PostgresAuthStorage(dsn=_DSN, use_pool=False)
        runtime_stores = [
            PostgresAuthStorage(dsn=_DSN, use_pool=False),
            PostgresAuthStorage(dsn=_DSN, use_pool=False),
        ]
        prefix = f"pgp_{secrets.token_hex(8)}"
        usernames = (f"{prefix}_a", f"{prefix}_b")
        subjects = tuple(hashlib.sha256(name.encode("ascii")).hexdigest() for name in usernames)
        barrier = threading.Barrier(2)
        try:
            schema_storage.ensure_schema()
            existing = int(admin.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
            admin.commit()
            services = [AuthService(store) for store in runtime_stores]

            def register(service: AuthService, username: str) -> str:
                barrier.wait(timeout=15)
                try:
                    service.register(
                        username,
                        "PostgresPilotPass!1234",
                        max_accounts=existing + 1,
                    )
                    return "created"
                except RegistrationCapacityError:
                    return "capacity"

            with patch.dict("ai_earn.auth._LIMITS", {"register": (10, 100)}):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(register, services, usernames))
            self.assertCountEqual(outcomes, ["created", "capacity"])
            created = int(
                admin.execute(
                    "SELECT COUNT(*) FROM accounts WHERE username = ANY(%s)",
                    (list(usernames),),
                ).fetchone()[0]
            )
            admin.commit()
            self.assertEqual(created, 1)
        finally:
            try:
                with admin.transaction():
                    ids = [
                        row[0]
                        for row in admin.execute(
                            "SELECT id FROM accounts WHERE username = ANY(%s)",
                            (list(usernames),),
                        ).fetchall()
                    ]
                    admin.execute(
                        "DELETE FROM auth_attempts WHERE action='register' AND subject = ANY(%s)",
                        (list(subjects),),
                    )
                    if ids:
                        admin.execute("DELETE FROM sessions WHERE account_id = ANY(%s)", (ids,))
                        admin.execute("DELETE FROM auth_audit WHERE account_id = ANY(%s)", (ids,))
                        admin.execute("DELETE FROM accounts WHERE id = ANY(%s)", (ids,))
            finally:
                admin.close()
                schema_storage.close()
                for store in runtime_stores:
                    store.close()


if __name__ == "__main__":
    unittest.main()
