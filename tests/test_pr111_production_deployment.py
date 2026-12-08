"""PR #111 tests: Production deployment foundation, fail-closed PG/S3/TLS configs, and promotion gate."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.cloud_api.__main__ import main as cloud_cli_main
from ai_earn.cloud_api.runtime import (
    require_cloud_production_ready,
    run_cloud_migrations,
    run_cloud_preflight,
    verify_postgres_app_role,
)
from ai_earn.production_config import cloud_production_summary, validate_cloud_production
from ai_earn.storage import (
    ArtifactStoreError,
    S3ArtifactStore,
    StorageBackendError,
    build_private_s3_bucket_policy,
    resolve_artifact_store,
)
from ai_earn.worker.__main__ import main as worker_cli_main
from tools.production_deploy_gate import (
    REQUIRED_PROD_FOUNDATION_PATHS,
    evaluate_production_foundation,
    main as prod_gate_cli,
)

ROOT = Path(__file__).resolve().parents[1]


def _valid_prod_env() -> dict[str, str]:
    return {
        "AI_EARN_ENV": "production",
        "AI_EARN_LOG_LEVEL": "INFO",
        "AI_EARN_ALLOWED_HOSTS": "app.example.com",
        "AI_EARN_ALLOWED_ORIGINS": "https://app.example.com",
        "AI_EARN_STORAGE_BACKEND": "postgres",
        "AI_EARN_POSTGRES_DSN": "postgresql://ai_earn_app:prod_app_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_POSTGRES_ADMIN_DSN": "postgresql://ai_earn_migrator:prod_admin_secret_val@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
        "AI_EARN_ARTIFACT_BACKEND": "s3",
        "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
        "AI_EARN_S3_REGION": "ap-south-1",
        "AI_EARN_S3_SSE": "aws:kms",
        "AI_EARN_S3_KMS_KEY_ID": "alias/ai-earn-prod-s3",
        "AI_EARN_PILOT_MODE": "invite_only",
        "AI_EARN_PILOT_INVITE_CODES": "prod-pilot-invite-code-01",
        "AI_EARN_PILOT_MAX_USERS": "25",
        "AI_EARN_OPS_TOKEN": "prod-ops-token-value-0123456789-ABCD",
    }


class _FakeS3SecurityClient:
    def __init__(
        self,
        *,
        pab: dict[str, bool] | None = None,
        versioning: str = "Enabled",
        sse: str = "aws:kms",
        policy: dict[str, object] | None = None,
    ) -> None:
        self._pab = pab if pab is not None else {
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        }
        self._versioning = versioning
        self._sse = sse
        self._policy = (
            policy
            if policy is not None
            else build_private_s3_bucket_policy("ai-earn-prod-artifacts", require_kms=True)
        )
        self.puts: list[dict[str, object]] = []

    def head_bucket(self, *, Bucket: str) -> dict[str, object]:
        return {"Bucket": Bucket}

    def put_object(self, **kwargs: object) -> dict[str, object]:
        self.puts.append(dict(kwargs))
        return {"ETag": '"ok"'}

    def get_public_access_block(self, *, Bucket: str) -> dict[str, object]:
        return {"PublicAccessBlockConfiguration": dict(self._pab)}

    def get_bucket_versioning(self, *, Bucket: str) -> dict[str, object]:
        return {"Status": self._versioning}

    def get_bucket_encryption(self, *, Bucket: str) -> dict[str, object]:
        return {
            "ServerSideEncryptionConfiguration": {
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": self._sse}}]
            }
        }

    def get_bucket_policy(self, *, Bucket: str) -> dict[str, object]:
        return {"Policy": json.dumps(self._policy)}


class _FakeRoleConn:
    def __init__(
        self,
        *,
        role_row: tuple[bool, bool, bool] | None = (False, False, True),
        audit_update: bool = False,
        audit_delete: bool = False,
    ) -> None:
        self._role_row = role_row
        self._audit_update = audit_update
        self._audit_delete = audit_delete

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> object:
        role_row = self._role_row
        audit_update = self._audit_update
        audit_delete = self._audit_delete

        class _Res:
            def fetchone(self_inner) -> object:
                if "FROM pg_roles" in sql:
                    return role_row
                if "'UPDATE'" in sql:
                    return (audit_update,)
                if "'DELETE'" in sql:
                    return (audit_delete,)
                raise AssertionError(f"Unexpected SQL: {sql}")

        return _Res()


class TestCloudProductionValidation(unittest.TestCase):
    def test_valid_cloud_production_env_passes_and_blocks_live_payments(self) -> None:
        summary = cloud_production_summary(_valid_prod_env())
        self.assertTrue(summary["ok"], json.dumps(summary, indent=2))
        self.assertTrue(summary["infra_provisioned"])
        self.assertTrue(summary["live_blocked"])

    def test_api_only_production_controls_do_not_leak_into_worker_and_migration_roles(self) -> None:
        env = {
            key: value
            for key, value in _valid_prod_env().items()
            if key
            not in {
                "AI_EARN_PILOT_MODE",
                "AI_EARN_PILOT_INVITE_CODES",
                "AI_EARN_PILOT_MAX_USERS",
                "AI_EARN_OPS_TOKEN",
            }
        }
        api_checks = {c.id: c for c in validate_cloud_production(env)}
        self.assertFalse(api_checks["cloud_pilot_policy"].passed)
        self.assertFalse(api_checks["ops_auth"].passed)

        role_checks = {c.id: c for c in validate_cloud_production(env, include_api_controls=False)}
        self.assertNotIn("cloud_pilot_policy", role_checks)
        self.assertNotIn("ops_auth", role_checks)
        self.assertTrue(all(check.passed for check in role_checks.values()))

    def test_cloud_production_validation_fails_closed_and_redacts_secrets(self) -> None:
        base = _valid_prod_env()
        secret_dsn = "postgresql://ai_earn_app:ULTRA_SECRET_PW_98765@pg.prod.internal:5432/ai_earn?sslmode=disable"
        cases = [
            ({**base, "AI_EARN_ENV": "development"}, "environment"),
            ({**base, "AI_EARN_STORAGE_BACKEND": "sqlite"}, "storage_backend"),
            ({**base, "AI_EARN_POSTGRES_DSN": secret_dsn}, "postgres_tls"),
            (
                {
                    **base,
                    "AI_EARN_POSTGRES_DSN": "postgresql://postgres:prod_secret_99@pg.prod.internal:5432/ai_earn?sslmode=verify-full",
                },
                "postgres_role_separation",
            ),
            ({**base, "AI_EARN_POSTGRES_ADMIN_DSN": base["AI_EARN_POSTGRES_DSN"]}, "postgres_role_separation"),
            ({**base, "AI_EARN_ARTIFACT_BACKEND": "local"}, "artifact_backend"),
            ({**base, "AI_EARN_S3_BUCKET": "ai-earn-staging"}, "artifact_backend"),
            ({**base, "AI_EARN_S3_ENDPOINT_URL": "http://minio:9000"}, "s3_encryption_and_tls"),
            ({**base, "AI_EARN_S3_SSE": "none"}, "s3_encryption_and_tls"),
            ({**base, "AI_EARN_ALLOWED_ORIGINS": "http://app.example.com"}, "cloud_http_tls_security"),
            ({**base, "AI_EARN_ALLOW_INSECURE_HTTP_COOKIES": "1"}, "cloud_http_tls_security"),
            ({**base, "AI_EARN_LOG_LEVEL": "DEBUG"}, "secrets_hygiene"),
            ({**base, "AI_EARN_WEBHOOK_SECRET": "too-short"}, "secrets_hygiene"),
            ({**base, "AI_EARN_LIVE_PAYMENTS_ENABLED": "1"}, "live_payments_blocked"),
        ]
        for bad_env, expected_fail_id in cases:
            checks = {c.id: c for c in validate_cloud_production(bad_env)}
            self.assertFalse(checks[expected_fail_id].passed, f"Expected {expected_fail_id} to fail")
            serialized = json.dumps([c.detail for c in checks.values()])
            self.assertNotIn("ULTRA_SECRET_PW_98765", serialized)
            self.assertNotIn("prod_app_secret_val", serialized)

    def test_unprovisioned_env_truthfully_reports_infra_not_provisioned(self) -> None:
        report = run_cloud_preflight({"AI_EARN_ENV": "production"}, check_live_infra=False)
        self.assertFalse(report["ok"])
        self.assertFalse(report["infra_provisioned"])
        self.assertTrue(report["live_blocked"])

        out = io.StringIO()
        err = io.StringIO()
        rc = cloud_cli_main(["preflight"], environ={"AI_EARN_ENV": "production"}, out=out, err=err)
        self.assertEqual(rc, 2)
        parsed = json.loads(out.getvalue())
        self.assertFalse(parsed["infra_provisioned"])
        self.assertTrue(parsed["live_blocked"])

    def test_runtime_and_worker_fail_closed_in_production_with_insecure_env(self) -> None:
        bad_env = {**_valid_prod_env(), "AI_EARN_S3_SSE": "none"}
        with self.assertRaises(StorageBackendError):
            require_cloud_production_ready(bad_env)
        with self.assertRaises(StorageBackendError):
            run_cloud_migrations(bad_env)

        out = io.StringIO()
        err = io.StringIO()
        rc = worker_cli_main(["--once"], environ=bad_env, out=out, err=err)
        self.assertEqual(rc, 2)
        self.assertIn("Worker production environment validation failed closed", err.getvalue())


class TestPrivateS3PoliciesAndPostgresRole(unittest.TestCase):
    def test_resolve_artifact_store_production_guards_and_kms_header(self) -> None:
        client = _FakeS3SecurityClient()
        with self.assertRaises(ArtifactStoreError):
            resolve_artifact_store(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ARTIFACT_BACKEND": "s3",
                    "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
                    "AI_EARN_S3_SSE": "none",
                },
                client=client,
            )
        with self.assertRaises(ArtifactStoreError):
            resolve_artifact_store(
                {
                    "AI_EARN_ENV": "production",
                    "AI_EARN_ARTIFACT_BACKEND": "s3",
                    "AI_EARN_S3_BUCKET": "ai-earn-prod-artifacts",
                    "AI_EARN_S3_ENDPOINT_URL": "http://minio:9000",
                    "AI_EARN_S3_SSE": "AES256",
                },
                client=client,
            )

        store = resolve_artifact_store(_valid_prod_env(), client=client)
        assert isinstance(store, S3ArtifactStore)
        ref = store.put_bytes("owner1", "exports", "report.json", b"{}")
        self.assertTrue(ref.startswith("s3://ai-earn-prod-artifacts/tenants/owner1/"))
        self.assertEqual(client.puts[0]["ServerSideEncryption"], "aws:kms")
        self.assertEqual(client.puts[0]["SSEKMSKeyId"], "alias/ai-earn-prod-s3")

    def test_s3_bucket_security_verifier_passes_and_fails_closed(self) -> None:
        good_store = S3ArtifactStore(bucket="ai-earn-prod-artifacts", client=_FakeS3SecurityClient())
        ok_res = good_store.verify_bucket_security()
        self.assertTrue(ok_res["ok"], ok_res)
        self.assertTrue(ok_res["public_access_block_ok"])
        self.assertEqual(ok_res["versioning_status"], "Enabled")
        self.assertTrue(ok_res["tls_policy_ok"])

        bad_client = _FakeS3SecurityClient(
            pab={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": False,
                "RestrictPublicBuckets": True,
            },
            versioning="Suspended",
            sse="none",
            policy={"Version": "2012-10-17", "Statement": []},
        )
        bad_store = S3ArtifactStore(bucket="ai-earn-prod-artifacts", client=bad_client)
        bad_res = bad_store.verify_bucket_security()
        self.assertFalse(bad_res["ok"])
        self.assertEqual(len(bad_res["issues"]), 4)

    def test_verify_postgres_app_role_enforces_nobypassrls_and_immutable_audit(self) -> None:
        good = verify_postgres_app_role(_FakeRoleConn())
        self.assertTrue(good["ok"], good)

        bad_super = verify_postgres_app_role(_FakeRoleConn(role_row=(True, False, True)))
        self.assertFalse(bad_super["ok"])

        bad_rls = verify_postgres_app_role(_FakeRoleConn(role_row=(False, True, True)))
        self.assertFalse(bad_rls["ok"])

        bad_audit = verify_postgres_app_role(_FakeRoleConn(audit_delete=True))
        self.assertFalse(bad_audit["ok"])

        missing = verify_postgres_app_role(_FakeRoleConn(role_row=None))
        self.assertFalse(missing["ok"])
        self.assertFalse(missing["exists"])


class TestProductionDeploymentGateAndManifests(unittest.TestCase):
    def test_production_deploy_gate_passes_on_repo_and_respects_unprovisioned_env(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            report = evaluate_production_foundation()
            self.assertTrue(report["ok"], json.dumps(report, indent=2))
            self.assertFalse(report["infra_provisioned"])
            self.assertTrue(report["live_blocked"])
            guards = report["checks"]["fail_closed_guards"]
            self.assertTrue(guards["rejects_open_registration"])
            self.assertTrue(guards["rejects_unbounded_invite_cohort"])
            self.assertTrue(guards["requires_dedicated_ops_token"])
            self.assertEqual(prod_gate_cli(["--json"]), 0)
            # Strict --check-env must fail closed when production env is unprovisioned
            self.assertEqual(prod_gate_cli(["--check-env", "--json"]), 1)

    def test_production_deploy_gate_fails_closed_when_files_missing(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            report = evaluate_production_foundation(root=Path(td))
            self.assertFalse(report["ok"])
            self.assertEqual(
                len(report["checks"]["production_artifacts"]["missing"]),
                len(REQUIRED_PROD_FOUNDATION_PATHS),
            )
            self.assertFalse(report["checks"]["manifests_and_workflow"]["ok"])


if __name__ == "__main__":
    unittest.main()
