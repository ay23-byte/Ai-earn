"""Controlled distribution tests: local exports, approvals, history, and rollback."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from ai_earn.account_deletion import confirm_deletion, prepare_deletion_backup
from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.data_export import export_user_data
from ai_earn.deployment_engine import DeploymentEngine, DeploymentError
from ai_earn.marketplace_engine import MarketplaceEngine
from ai_earn.product_factory import ProductFactory
from ai_earn.products import Products
from ai_earn.state_recovery_comparison import StateRecoveryComparison
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError, _check_integrity
from ai_earn.storage.artifact_store import LocalArtifactStore
from ai_earn.workspace_api import WorkspaceAPI
from tests.product_spec_test_utils import approved_factory_job


def _create_private_test_directory(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700)


class DeploymentEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.private = self.root / "private"
        _create_private_test_directory(self.private)
        self._old_artifacts = os.environ.get("AI_EARN_ARTIFACTS_DIR")
        os.environ["AI_EARN_ARTIFACTS_DIR"] = str(self.private / "artifacts")
        self.addCleanup(self._restore_env)

        self.auth_path = self.private / "auth.sqlite3"
        self.state_path = self.private / "state.sqlite3"
        self.password = "StrongPass!1234"
        self.auth = AuthService(AuthStorage(self.auth_path), lambda: 1_800_000_000)
        self.auth.register("owner", self.password, "Website Owner")
        self.auth.register("other", "StrongPass!5678", "Other Owner")
        self.token = self.auth.login("owner", self.password)
        self.other_token = self.auth.login("other", "StrongPass!5678")

        StateStorage(self.state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(self.state_path), f"migrate_to_v{version}")(
                self.private / f"backup-before-v{version}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(self.state_path)

        self.product_id = Products(self.auth, self.state).create(
            self.token,
            "Deployment Readiness Site",
            "An owner-reviewed website asset for deployment workflow tests.",
            "1.0.0",
            0,
            operation_key="deployment_product_create",
        )
        self.factory = ProductFactory(self.auth, self.state)
        _spec_engine, _spec, job = approved_factory_job(
            self.auth,
            self.state,
            self.token,
            self.product_id,
            "website_asset",
            operation_prefix="deployment_factory",
            factory=self.factory,
        )
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Generated website test suite passed in the isolated test stub."),
        ):
            self.factory.run_job(self.token, job["id"])
        checks = [
            {"id": "browser_console_errors", "status": "passed", "evidence": "No preview runtime errors."},
            {"id": "browser_interactions", "status": "passed", "evidence": "Local interactions passed without network access."},
            {"id": "browser_accessibility", "status": "passed", "evidence": "Labels, landmarks, and keyboard focus passed."},
            {"id": "browser_responsiveness", "status": "passed", "evidence": "Desktop, tablet, and mobile previews had no horizontal overflow."},
            {"id": "browser_navigation", "status": "passed", "evidence": "Approved local routes rendered."},
            {"id": "browser_performance", "status": "passed", "evidence": "Local preview checks completed within the test budget."},
        ]
        self.factory.record_browser_qa(self.token, job["id"], checks=checks)
        self.factory.approve_job(self.token, job["id"])

        self.artifact_store = LocalArtifactStore(self.private / "artifacts")
        self.marketplace = MarketplaceEngine(
            self.auth,
            self.state,
            artifact_store=self.artifact_store,
        )
        self.engine = DeploymentEngine(
            self.auth,
            self.state,
            marketplace=self.marketplace,
            artifact_store=self.artifact_store,
        )

    def _restore_env(self) -> None:
        if self._old_artifacts is None:
            os.environ.pop("AI_EARN_ARTIFACTS_DIR", None)
        else:
            os.environ["AI_EARN_ARTIFACTS_DIR"] = self._old_artifacts

    def _zip_contents(self, data: bytes) -> tuple[dict, bytes]:
        with zipfile.ZipFile(io.BytesIO(data), "r") as outer:
            self.assertIsNone(outer.testzip())
            names = set(outer.namelist())
            self.assertEqual(names, {
                "DEPLOYMENT_PLAN.json",
                "README-DEPLOY.md",
                "site-package.zip",
                "environment/public-variable-names.json",
                "environment/secret-variable-names.json",
            })
            plan = json.loads(outer.read("DEPLOYMENT_PLAN.json"))
            package = outer.read("site-package.zip")
        return plan, package

    def test_staging_export_health_check_and_approved_rollback_are_manual_only(self) -> None:
        release = self.engine.create_release(
            self.token,
            product_id=self.product_id,
            target="staging",
            operation_key="deployment_stage_create_01",
            domain="stage.example.test",
            public_env=["SITE_TITLE"],
            secret_env_names=["CONTACT_API_TOKEN"],
            cost_estimate_minor=129900,
            cost_currency="INR",
            cost_period="month",
            cost_basis="Owner estimate for staging; provider quote not checked.",
        )
        self.assertEqual(release["status"], "manual_export_ready")
        self.assertEqual(release["provider"], "manual_export")
        self.assertEqual(release["verification"], "manual_export_ready")
        self.assertFalse(release["external_action_verified"])
        self.assertTrue(release["export_available"])
        self.assertNotIn("export_ref", release)
        self.assertNotIn("owner_id", release)
        self.assertNotIn("_request_hash", release)

        replay = self.engine.create_release(
            self.token,
            product_id=self.product_id,
            target="staging",
            operation_key="deployment_stage_create_01",
            domain="stage.example.test",
            public_env=["SITE_TITLE"],
            secret_env_names=["CONTACT_API_TOKEN"],
            cost_estimate_minor=129900,
            cost_currency="INR",
            cost_period="month",
            cost_basis="Owner estimate for staging; provider quote not checked.",
        )
        self.assertEqual(replay["id"], release["id"])
        with self.assertRaisesRegex(DeploymentError, "already used"):
            self.engine.create_release(
                self.token,
                product_id=self.product_id,
                target="staging",
                operation_key="deployment_stage_create_01",
                domain="different.example.test",
            )

        exported, filename = self.engine.download_export(self.token, release["id"])
        self.assertEqual(filename, f"deployment-{release['id'][:8]}.zip")
        plan, package = self._zip_contents(exported)
        self.assertEqual(plan["verification"], "unverified")
        self.assertEqual(plan["target"], "staging")
        self.assertFalse(plan["cost_estimate"]["provider_quote_verified"])
        self.assertEqual(plan["environment_variable_names"]["secret"], ["CONTACT_API_TOKEN"])
        self.assertFalse(plan["environment_variable_names"]["values_included"])
        self.assertEqual(hashlib.sha256(package).hexdigest(), release["artifact_sha256"])
        self.assertNotIn(b"CONTACT_API_TOKEN=", exported)
        self.assertNotIn(b"provider_confirmed", exported)

        checked = self.engine.health_check(self.token, release["id"])
        self.assertEqual(checked["health_status"], "passed")
        self.assertFalse(checked["external_action_verified"])
        with self.assertRaises(AccessDenied):
            self.engine.get_release(self.other_token, release["id"])
        with self.assertRaises(AccessDenied):
            self.engine.download_export(self.other_token, release["id"])

        rollback = self.engine.create_rollback(
            self.token,
            release["id"],
            operation_key="deployment_rollback_create_01",
        )
        self.assertEqual(rollback["action"], "rollback")
        self.assertEqual(rollback["target"], "staging")
        self.assertEqual(rollback["status"], "awaiting_approval")
        self.assertFalse(rollback["export_available"])
        with self.assertRaises(DeploymentError):
            self.engine.download_export(self.token, rollback["id"])
        with self.assertRaisesRegex(DeploymentError, "Explicit owner confirmation"):
            self.engine.approve_release(
                self.token,
                rollback["id"],
                confirmed=False,
                operation_key="deployment_rollback_approve_01",
            )
        rollback_ready = self.engine.approve_release(
            self.token,
            rollback["id"],
            confirmed=True,
            operation_key="deployment_rollback_approve_01",
        )
        self.assertEqual(rollback_ready["status"], "manual_rollback_ready")
        self.assertEqual(rollback_ready["rollback_of"], release["id"])
        self.assertFalse(rollback_ready["external_action_verified"])
        rollback_plan, rollback_package = self._zip_contents(
            self.engine.download_export(self.token, rollback["id"])[0]
        )
        self.assertEqual(rollback_plan["action"], "rollback")
        self.assertEqual(hashlib.sha256(rollback_package).hexdigest(), release["artifact_sha256"])
        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_production_requires_explicit_approval_and_never_claims_deployed(self) -> None:
        awaiting = self.engine.create_release(
            self.token,
            product_id=self.product_id,
            target="production",
            operation_key="deployment_prod_create_01",
            domain="www.example.test",
            public_env=["PUBLIC_SITE_NAME"],
            secret_env_names=["PAYMENT_SECRET"],
        )
        self.assertEqual(awaiting["status"], "awaiting_approval")
        self.assertFalse(awaiting["export_available"])
        self.assertEqual(awaiting["verification"], "unverified")
        with self.assertRaises(DeploymentError):
            self.engine.download_export(self.token, awaiting["id"])
        with self.assertRaises(DeploymentError):
            self.engine.create_release(
                self.token,
                product_id=self.product_id,
                target="production",
                operation_key="deployment_prod_https_bad",
                https_required=False,
            )
        with self.assertRaisesRegex(DeploymentError, "HTTPS is mandatory"):
            self.engine.create_release(
                self.token,
                product_id=self.product_id,
                target="staging",
                operation_key="deployment_stage_https_bad",
                https_required=False,
            )

        approved = self.engine.approve_release(
            self.token,
            awaiting["id"],
            confirmed=True,
            operation_key="deployment_prod_approve_01",
        )
        self.assertEqual(approved["status"], "manual_export_ready")
        self.assertTrue(approved["approval_id"])
        self.assertFalse(approved["external_action_verified"])
        self.assertEqual(approved["provider_status"], "unverified_manual_export")
        self.assertEqual(approved["deployment_url"], "")
        self.assertEqual(approved["external_deployment_id"], "")
        replay = self.engine.approve_release(
            self.token,
            awaiting["id"],
            confirmed=True,
            operation_key="deployment_prod_approve_01",
        )
        self.assertEqual(replay["id"], approved["id"])
        self.assertFalse(replay["external_action_verified"])
        self.engine.health_check(self.token, approved["id"])
        with self.state.transaction() as conn:
            _check_integrity(conn)

        exported = export_user_data(
            self.token,
            auth_db=self.auth_path,
            state_db=self.state_path,
        )
        approval_rows = exported["tables"]["distribution_approvals"]["rows"]
        self.assertEqual(exported["tables"]["distribution_approvals"]["count"], 1)
        self.assertEqual(approval_rows[0]["request_hash"], "[REDACTED]")
        release_rows = exported["tables"]["deployment_releases"]["rows"]
        exported_release = next(row for row in release_rows if row["id"] == approved["id"])
        self.assertEqual(exported_release["export_ref"], "[REDACTED]")
        self.assertGreater(exported["tables"]["deployment_events"]["count"], 0)

        recovery_copy = self.private / "state-recovery-copy.sqlite3"
        self.state.backup_to(recovery_copy, confirmed=True)
        comparison = StateRecoveryComparison(
            self.auth,
            self.state,
            StateStorage(recovery_copy),
        ).compare_records(self.token)
        for table in ("distribution_approvals", "deployment_releases", "deployment_events"):
            self.assertGreater(comparison["tables"][table]["matching"], 0, table)
            self.assertEqual(comparison["tables"][table]["current_only"], 0, table)
            self.assertEqual(comparison["tables"][table]["candidate_only"], 0, table)
            self.assertEqual(comparison["tables"][table]["conflicts"], 0, table)

        with self.state.transaction() as conn:
            owner_id = conn.execute(
                "SELECT owner_id FROM deployment_releases WHERE id=?", (approved["id"],)
            ).fetchone()[0]
        deletion_backup = self.private / "before-delete-distribution.sqlite3"
        prepared = prepare_deletion_backup(
            self.token,
            auth_db=self.auth_path,
            state_db=self.state_path,
            backup_path=deletion_backup,
        )
        deletion = confirm_deletion(
            self.token,
            self.password,
            prepared["confirmation_phrase"],
            auth_db=self.auth_path,
            state_db=self.state_path,
            backup_path=deletion_backup,
        )
        for table in ("distribution_approvals", "deployment_releases", "deployment_events"):
            self.assertGreater(deletion["deleted_counts"][table], 0, table)
        with self.state.transaction() as conn:
            for table in ("distribution_approvals", "deployment_releases", "deployment_events"):
                self.assertEqual(
                    conn.execute(f"SELECT COUNT(*) FROM {table} WHERE owner_id=?", (owner_id,)).fetchone()[0],
                    0,
                    table,
                )
            _check_integrity(conn)

    def test_workspace_api_routes_create_list_and_download_manual_release(self) -> None:
        api = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=LocalArtifactStore(self.private / "artifacts"),
        )
        status, response = api.dispatch(
            "POST",
            "/api/v1/workspace/deployments/releases",
            self.token,
            {
                "product_id": self.product_id,
                "target": "staging",
                "domain": "api-stage.example.test",
                "operation_key": "deployment_api_create_01",
            },
        )
        self.assertEqual(status, 201, response)
        release = response["data"]["release"]
        self.assertEqual(release["status"], "manual_export_ready")
        self.assertNotIn("export_ref", release)

        status, listed = api.dispatch(
            "GET",
            "/api/v1/workspace/deployments/releases",
            self.token,
            query=f"product_id={self.product_id}&limit=10",
        )
        self.assertEqual(status, 200, listed)
        self.assertEqual(listed["data"]["items"][0]["id"], release["id"])
        status, detail = api.dispatch(
            "GET",
            f"/api/v1/workspace/deployments/releases/{release['id']}",
            self.token,
        )
        self.assertEqual(status, 200, detail)
        self.assertTrue(detail["data"]["release"]["download_url"])

        status, archive, filename = api.deployment_export_zip(self.token, release["id"])
        self.assertEqual(status, 200)
        self.assertTrue(filename.endswith(".zip"))
        plan, _package = self._zip_contents(archive)
        self.assertEqual(plan["target"], "staging")

        owner_id = self.auth.profile(self.token)["id"]
        self.artifact_store.put_bytes(
            owner_id,
            "deployment_exports",
            f"{release['id']}.zip",
            b"tampered export bytes",
        )
        with self.assertRaisesRegex(DeploymentError, "checksum"):
            self.engine.download_export(self.token, release["id"])
        failed = self.engine.health_check(self.token, release["id"])
        self.assertEqual(failed["health_status"], "failed")
        self.assertFalse(failed["export_available"])
        status, _error, _filename = api.deployment_export_zip(self.token, release["id"])
        self.assertEqual(status, 400)

    def test_marketplace_publish_creates_bound_distribution_approval(self) -> None:
        listing = self.marketplace.create_listing_draft(
            self.token,
            product_id=self.product_id,
            provider="manual_export",
        )
        exported = self.marketplace.approve_and_publish(
            self.token,
            listing["id"],
            confirm_publish=True,
            operation_key="marketplace_publish_approve_01",
        )
        self.assertEqual(exported["status"], "manual_publication_required")
        self.assertEqual(len(exported["approval_id"]), 32)
        replay = self.marketplace.approve_and_publish(
            self.token,
            listing["id"],
            confirm_publish=True,
            operation_key="marketplace_publish_approve_01",
        )
        self.assertEqual(replay["approval_id"], exported["approval_id"])
        with self.state.transaction() as conn:
            approval = conn.execute(
                "SELECT action,target_type,target_id,status,request_hash FROM distribution_approvals WHERE id=?",
                (exported["approval_id"],),
            ).fetchone()
            self.assertIsNotNone(approval)
            self.assertEqual(approval["action"], "marketplace_publish")
            self.assertEqual(approval["target_type"], "marketplace_listing")
            self.assertEqual(approval["target_id"], listing["id"])
            self.assertEqual(approval["status"], "consumed")
            self.assertEqual(len(approval["request_hash"]), 32)
            _check_integrity(conn)

        with self.assertRaisesRegex(StateStorageError, "Current marketplace approval"):
            with self.state.transaction() as conn:
                conn.execute(
                    "UPDATE marketplace_listings SET approval_id=? WHERE id=?",
                    ("0" * 32, listing["id"]),
                )
                _check_integrity(conn)
        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_deployment_input_rejects_values_instead_of_secret_variable_names(self) -> None:
        with self.assertRaisesRegex(DeploymentError, "names only"):
            self.engine.create_release(
                self.token,
                product_id=self.product_id,
                target="staging",
                operation_key="deployment_secret_value",
                secret_env_names=[{"API_TOKEN": "do-not-store"}],
            )
        with self.assertRaises(DeploymentError):
            self.engine.create_release(
                self.token,
                product_id=self.product_id,
                target="staging",
                operation_key="deployment_bad_domain_01",
                domain="https://example.test/path",
            )


class LegacyMarketplaceApprovalMigrationTests(unittest.TestCase):
    def test_v35_legacy_marketplace_approval_marker_survives_v36_migration(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            private = Path(temporary) / "private"
            _create_private_test_directory(private)
            auth = AuthService(
                AuthStorage(private / "auth.sqlite3"),
                lambda: 1_800_000_000,
            )
            auth.register("legacy_owner", "StrongPass!1234", "Legacy Owner")
            token = auth.login("legacy_owner", "StrongPass!1234")
            state_path = private / "state.sqlite3"
            state = StateStorage(state_path, create=True, confirmed=True)
            for version in range(2, 36):
                getattr(state, f"migrate_to_v{version}")(
                    private / f"before-v{version}.sqlite3",
                    confirmed=True,
                )

            product_id = Products(auth, state).create(
                token,
                "Legacy website",
                "A synthetic marketplace record from before distribution approvals.",
                "1.0.0",
                0,
                operation_key="legacy_product_create_01",
            )
            marketplace = MarketplaceEngine(
                auth,
                state,
                artifact_store=LocalArtifactStore(private / "artifacts"),
            )
            listing = marketplace.create_listing_draft(
                token,
                product_id=product_id,
                provider="manual_export",
            )
            legacy_approval_id = "a" * 32
            with state.transaction() as conn:
                conn.execute(
                    "UPDATE marketplace_listings SET approval_id=? WHERE id=?",
                    (legacy_approval_id, listing["id"]),
                )
                _check_integrity(conn)

            state.migrate_to_v36(private / "before-v36.sqlite3", confirmed=True)
            with state.transaction() as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 36)
                self.assertEqual(
                    conn.execute(
                        "SELECT COUNT(*) FROM distribution_approvals WHERE target_id=?",
                        (listing["id"],),
                    ).fetchone()[0],
                    0,
                )
                _check_integrity(conn)
            self.assertEqual(marketplace.get_listing(token, listing["id"])["approval_id"], legacy_approval_id)


if __name__ == "__main__":
    unittest.main()
