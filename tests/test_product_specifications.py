"""Product specification creation, evidence, revision, approval and isolation tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.account_deletion import confirm_deletion, prepare_deletion_backup
from ai_earn.ai_api import AIWorkspaceAPI
from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.data_export import export_user_data
from ai_earn.product_factory import ProductFactory, ProductFactoryError
from ai_earn.product_qa import (
    _QA_SANDBOX_TASKS,
    _SANDBOX_SETUP,
    _namespace_sandbox_unavailable,
    _qa_ambient_task_count,
    _qa_task_cap,
    _normalized_project_files,
    _sandbox_python_runtime_paths,
    _secret_scan,
    _test_suite,
    acceptance_digest,
    qa_report_valid_for_approval,
    update_browser_checks,
)
from ai_earn.product_research import ProductResearchEngine
from ai_earn.product_specification_model import (
    CONTENT_FIELDS,
    ProductSpecification,
    legacy_revision_hash,
    ProductSpecificationValidationError,
)
from ai_earn.product_fit import to_acknowledgment_fit
from ai_earn.product_specifications import (
    ProductSpecificationEngine,
    ProductSpecificationError,
    _normalize_current_fit,
)
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError, _check_integrity
from ai_earn.storage.artifact_store import InMemoryArtifactStore
from ai_earn.workspace_api import WorkspaceAPI
from tests.product_spec_test_utils import approved_factory_job


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self.body = body
        self.status = status

    def getcode(self) -> int:
        return self.status

    def read(self, _limit: int = -1) -> bytes:
        return self.body

    def close(self) -> None:
        return None


class ProductQASandboxRuntimeTests(unittest.TestCase):
    def test_unshare_permission_failure_is_classified_as_unverified(self) -> None:
        self.assertTrue(_namespace_sandbox_unavailable(
            "unshare: write failed /proc/self/uid_map: Operation not permitted"
        ))
        self.assertTrue(_namespace_sandbox_unavailable(
            "unshare: unshare failed: Permission denied"
        ))
        self.assertFalse(_namespace_sandbox_unavailable(
            "Generated test failed with PermissionError"
        ))

    def test_sandbox_fork_exhaustion_is_classified_as_unverified(self) -> None:
        # A busy host -- e.g. a shared CI runner -- fails to fork the sandbox
        # before any generated test runs.  That is host resource pressure and
        # must stay unverified, never a failing verdict on the project.
        for diagnostic in (
            "unshare: fork failed: Resource temporarily unavailable",
            "unshare: fork failed: Cannot allocate memory",
            "unshare: clone failed: Resource temporarily unavailable",
        ):
            with self.subTest(diagnostic=diagnostic):
                self.assertTrue(_namespace_sandbox_unavailable(diagnostic))

    def test_genuine_test_failures_are_not_classified_as_unverified(self) -> None:
        for diagnostic in (
            "FAIL: test_add (tests.test_generated_application)",
            "ERROR: test_div (tests.test_generated_application)",
            "Ran 3 tests in 0.120s",
            "Generated test cases failed inside the Linux QA sandbox",
        ):
            with self.subTest(diagnostic=diagnostic):
                self.assertFalse(_namespace_sandbox_unavailable(diagnostic))

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA sandbox is Linux-only")
    def test_task_cap_exceeds_the_ambient_task_count(self) -> None:
        # RLIMIT_NPROC bounds every task owned by the user, so a fixed absolute
        # cap cannot fork on a busy host.  The cap must clear ambient load.
        ambient = _qa_ambient_task_count()
        cap = _qa_task_cap()

        self.assertGreater(ambient, 0)
        self.assertGreater(cap, ambient)
        self.assertGreaterEqual(cap - ambient, 32)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA sandbox is Linux-only")
    def test_task_cap_is_relative_to_ambient_load(self) -> None:
        with patch("ai_earn.product_qa._qa_ambient_task_count", return_value=1_000):
            self.assertEqual(_qa_task_cap(), 1_000 + _QA_SANDBOX_TASKS)
        with patch("ai_earn.product_qa._qa_ambient_task_count", return_value=10):
            self.assertEqual(_qa_task_cap(), 10 + _QA_SANDBOX_TASKS)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA namespace sandbox is Linux-only")
    def test_host_denied_user_namespace_is_reported_as_unverified(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qa-unshare-denied-") as tmp:
            unshare = Path(tmp) / "unshare"
            unshare.write_text(
                chr(10).join((
                    "#!/bin/sh",
                    "echo 'unshare: write failed /proc/self/uid_map: Operation not permitted' >&2",
                    "exit 1",
                    "",
                )),
                encoding="utf-8",
            )
            unshare.chmod(0o755)
            test_files = {
                "tests/test_generated_application.py": b"import unittest\n",
            }
            with patch.dict(os.environ, {"PATH": tmp}):
                status, failure, _evidence = _test_suite(test_files)

        self.assertEqual(status, "unverified", failure)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA namespace sandbox is Linux-only")
    def test_external_interpreter_prefix_is_mounted_read_only(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qa-python-runtime-") as tmp:
            prefix = Path(tmp) / "runtime"
            executable = prefix / "bin" / "python"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"trusted interpreter placeholder")

            runtime_paths = _sandbox_python_runtime_paths(str(executable), str(prefix))

        self.assertIsNotNone(runtime_paths)
        assert runtime_paths is not None
        self.assertEqual(runtime_paths[0], str(executable.resolve()))
        self.assertEqual(runtime_paths[1], str(prefix.resolve()))
        self.assertIn('mount --bind "$python_root" "$target"', _SANDBOX_SETUP)
        self.assertIn('mount -o remount,ro,bind "$target"', _SANDBOX_SETUP)
        self.assertIn('export LD_LIBRARY_PATH="$python_lib_path"', _SANDBOX_SETUP)

    @unittest.skipUnless(
        sys.platform.startswith("linux") and shutil.which("unshare"),
        "requires the Linux product QA namespace sandbox",
    )
    def test_generated_tests_run_with_an_external_read_only_interpreter_mount(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qa-python-runtime-") as tmp:
            prefix = Path(tmp) / "runtime"
            executable = prefix / "bin" / "python"
            executable.parent.mkdir(parents=True)
            (prefix / "lib").mkdir()
            executable.write_text(
                chr(10).join(("#!/bin/sh", 'exec /usr/bin/python3 "$@"', "")),
                encoding="utf-8",
            )
            executable.chmod(0o755)
            files = {
                "tests/test_generated_application.py": chr(10).join((
                    "import unittest",
                    "class RuntimeMountSmokeTest(unittest.TestCase):",
                    "    def test_generated_suite_executes(self):",
                    "        self.assertTrue(True)",
                    "",
                )).encode("utf-8"),
            }
            with patch.object(sys, "_base_executable", str(executable)), patch.object(sys, "base_prefix", str(prefix)):
                status, failure, evidence = _test_suite(files)

        if status == "unverified":
            self.skipTest(f"host namespace sandbox unavailable: {failure}")
        self.assertEqual(status, "passed", failure or evidence)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA namespace sandbox is Linux-only")
    def test_interpreter_outside_its_declared_prefix_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qa-python-runtime-") as tmp:
            prefix = Path(tmp) / "runtime"
            executable = Path(tmp) / "other" / "python"
            prefix.mkdir()
            executable.parent.mkdir()
            executable.write_bytes(b"not in the declared runtime")

            runtime_paths = _sandbox_python_runtime_paths(str(executable), str(prefix))

        self.assertIsNone(runtime_paths)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the product QA namespace sandbox is Linux-only")
    def test_broad_temp_prefix_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory(prefix="qa-python-runtime-") as tmp:
            executable = Path(tmp) / "bin" / "python"
            executable.parent.mkdir()
            executable.write_bytes(b"runtime placeholder")
            runtime_paths = _sandbox_python_runtime_paths(str(executable), tempfile.gettempdir())

        self.assertIsNone(runtime_paths)


class ProductSpecificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.private = Path(self.tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(self.private)
        else:
            self.private.mkdir(mode=0o700)
        self.auth_path = self.private / "auth.sqlite3"
        self.state_path = self.private / "state.sqlite3"
        self.password_patch = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        self.password_patch.start()
        self.addCleanup(self.password_patch.stop)
        self.auth = AuthService(AuthStorage(self.auth_path, create=True))
        self.auth.register("alice", "StrongPass!1234")
        self.auth.register("bob", "StrongPass!5678")
        self.alice = self.auth.login("alice", "StrongPass!1234")
        self.bob = self.auth.login("bob", "StrongPass!5678")
        self.state = StateStorage(self.state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(
                self.private / f"before-v{version}.sqlite3", confirmed=True
            )
        self.products = Products(self.auth, self.state)
        self.product_id = self.products.create(
            self.alice,
            "Study Planning Toolkit",
            "A practical and accessible study planning product.",
            "1.0.0",
            49900,
            operation_key="spec_product_alice",
        )
        self.bob_product_id = self.products.create(
            self.bob,
            "Bob Product",
            "A separate owner-scoped product record.",
            "1.0.0",
            0,
            operation_key="spec_product_bob",
        )
        self.factory = ProductFactory(self.auth, self.state, artifact_store=InMemoryArtifactStore())
        self.research = ProductResearchEngine(self.auth, self.state)
        self.engine = ProductSpecificationEngine(
            self.auth,
            self.state,
            research_engine=self.research,
            product_factory=self.factory,
        )
        self.engine.set_fit_evaluator_from_module()

    def _create(self, *, product_type: str = "website_asset", key: str = "spec_create_case", product_id: str | None = None) -> dict:
        return self.engine.create(
            self.alice,
            idea="Create a practical study planner for high-school students with quizzes and weekly progress tracking.",
            product_type=product_type,
            product_id=self.product_id if product_id is None else product_id,
            operation_key=key,
        )

    def _acknowledge(self, specification: dict, *, key: str) -> dict:
        """Confirm the disclosed fit for this revision.

        Generation now requires this for any blocking revision, so tests that
        exercise the generation path acknowledge first rather than the control
        being bypassed. A fully supported revision needs no acknowledgment and is
        returned unchanged.
        """
        from ai_earn.product_fit import to_acknowledgment_fit
        from ai_earn.product_specifications import _normalize_current_fit

        fit = self.engine.fit_evaluation(self.alice, specification["id"])
        blocking = _normalize_current_fit(to_acknowledgment_fit(fit))
        if not blocking:
            return specification
        return self.engine.acknowledge_fit(
            self.alice,
            specification["id"],
            revision_id=specification["revision_id"],
            content_hash=specification["content_hash"],
            blocking_requirements=[
                {"requirement_id": requirement_id, **entry}
                for requirement_id, entry in blocking.items()
            ],
            confirmed=True,
            operation_key=key,
        )

    def _approve(self, specification: dict, *, key: str) -> dict:
        return self.engine.approve(
            self.alice,
            specification["id"],
            revision_id=specification["revision_id"],
            content_hash=specification["content_hash"],
            confirmed=True,
            operation_key=key,
        )

    def test_ai_structured_product_draft_from_natural_language_is_editable(self) -> None:
        class _StructuredProvider:
            prompt = ""

            def generate(self, prompt: str) -> dict[str, str]:
                self.prompt = prompt
                return {
                    "output": json.dumps({
                        "product_name": "AI Study Planner Draft",
                        "description": "A structured, editable planner for students to plan weekly study sessions.",
                        "features": [{
                            "name": "Weekly study plan",
                            "description": "Organize study activities by week.",
                            "priority": "must",
                            "requirements": ["Users can create a weekly plan."],
                            "included": True,
                        }],
                    }),
                    "model": "synthetic-structured-model",
                }

        class _Assistant:
            def __init__(self) -> None:
                self.provider = _StructuredProvider()

            @staticmethod
            def provider_info() -> dict[str, str]:
                return {"provider": "synthetic-local", "model": "synthetic-structured-model"}

        assistant = _Assistant()
        AIWorkspaceAPI(
            self.auth,
            self.state,
            assistant=assistant,
            product_specifications=self.engine,
        )
        idea = "Build an accessible study planner for high-school students with weekly goals and progress tracking."
        drafted = self.engine.create(
            self.alice,
            idea=idea,
            product_type="website_asset",
            product_id=self.product_id,
            operation_key="spec_ai_structured_draft",
        )

        self.assertIn(idea, assistant.provider.prompt)
        self.assertEqual(drafted["generation"]["mode"], "model_structured")
        self.assertEqual(drafted["generation"]["provider"], "synthetic-local")
        self.assertEqual(drafted["generation"]["model"], "synthetic-structured-model")
        self.assertEqual(drafted["generation"]["verification"], "draft_unverified")
        self.assertEqual(drafted["content"]["product_name"], "AI Study Planner Draft")
        self.assertEqual(drafted["approval_status"], "pending")

        edited = self.engine.patch(
            self.alice,
            drafted["id"],
            patch={"product_name": "Owner-edited Study Planner"},
            operation_key="spec_ai_structured_owner_edit",
            expected_revision_id=drafted["revision_id"],
            expected_hash=drafted["content_hash"],
        )
        self.assertEqual(edited["generation"]["mode"], "owner_edit")
        self.assertEqual(edited["content"]["product_name"], "Owner-edited Study Planner")
        self.assertEqual(edited["provenance"]["product_name"]["source"], "owner_decision")
        self.assertEqual(edited["approval_status"], "pending")

    def test_qa_file_normalization_and_secret_scan_avoid_package_false_positives(self) -> None:
        normalized = _normalized_project_files({
            "README.md": b"Outer package instructions.",
            "MANIFEST.json": b"outer manifest",
            "website_app/README.md": b"Generated app instructions.",
            "website_app/app.py": b"print('safe')",
        })
        self.assertEqual(normalized, {
            "README.md": b"Generated app instructions.",
            "app.py": b"print('safe')",
        })
        clean, clean_paths = _secret_scan({
            "app/entrypoint.py": b'password = getpass("Password (12-128 characters): ")\\nconfirmation = getpass("Confirm password: ")',
        })
        self.assertTrue(clean, clean_paths)
        detected, secret_paths = _secret_scan({
            "app/settings.py": b'password = "actual-secret-material-that-is-long"',
        })
        self.assertFalse(detected)
        self.assertEqual(secret_paths, ["app/settings.py"])

    def test_browser_and_owner_review_evidence_merges_without_bypassing_gates(self) -> None:
        website_criteria = [
            "Every internal navigation link targets a configured route and each configured page responds successfully.",
            "A human review confirms the verified package is understandable.",
        ]
        browser_ids = (
            "browser_console_errors",
            "browser_interactions",
            "browser_accessibility",
            "browser_responsiveness",
            "browser_navigation",
            "browser_performance",
        )
        website_report = {
            "qa_version": 2,
            "passed": False,
            "server_passed": True,
            "product_type": "website_asset",
            "specification_revision_id": "1" * 32,
            "specification_revision_hash": "a" * 64,
            "acceptance_hash": acceptance_digest(website_criteria),
            "tests": [
                {"id": "broken_links", "status": "passed", "passed": True, "evidence": "All internal routes resolve."},
                *[
                    {"id": check_id, "status": "not_run", "passed": False, "evidence": "Pending browser check."}
                    for check_id in browser_ids
                ],
            ],
            "acceptance_criteria": [],
            "acceptance_gate": {},
            "browser_gate": {"status": "not_run", "passed": None},
            "preview": {"authentication_enabled": False},
        }
        first_check = {
            "id": browser_ids[0],
            "status": "passed",
            "evidence": "No uncaught errors appeared in the isolated data-only preview.",
        }
        partial = update_browser_checks(
            website_report,
            [first_check],
            [],
            acceptance_criteria=website_criteria,
        )
        self.assertEqual(partial["browser_gate"], {"status": "not_run", "passed": None})
        self.assertFalse(partial["passed"])
        self.assertEqual(next(item for item in partial["browser_tests"] if item["id"] == browser_ids[0])["status"], "passed")
        self.assertEqual(sum(item["status"] == "not_run" for item in partial["browser_tests"]), 5)

        completed = update_browser_checks(
            partial,
            [
                {"id": check_id, "status": "passed", "evidence": "The isolated data-only preview check passed."}
                for check_id in browser_ids[1:]
            ],
            [],
            acceptance_criteria=website_criteria,
        )
        self.assertFalse(completed["passed"])
        self.assertEqual(completed["status"], "pending_review")
        self.assertEqual(completed["browser_gate"], {"status": "passed", "passed": True})
        reviewed_website = update_browser_checks(
            completed,
            [{"id": "human_review_plan", "status": "passed", "evidence": "I inspected the verified package and checked the contact form instructions."}],
            [],
            acceptance_criteria=website_criteria,
        )
        self.assertTrue(reviewed_website["passed"])
        self.assertTrue(qa_report_valid_for_approval(
            reviewed_website,
            product_type="website_asset",
            revision_id="1" * 32,
            revision_hash_value="a" * 64,
            acceptance_criteria=website_criteria,
        ))

        manual_criteria = ["A human review confirms the package installation guide is understandable."]
        manual_report = {
            "qa_version": 2,
            "passed": False,
            "server_passed": True,
            "product_type": "python_tool",
            "specification_revision_id": "2" * 32,
            "specification_revision_hash": "b" * 64,
            "acceptance_hash": acceptance_digest(manual_criteria),
            "tests": [{"id": "format_validation", "status": "passed", "passed": True, "evidence": "Package format passed."}],
            "acceptance_criteria": [],
            "acceptance_gate": {},
            "browser_gate": {"status": "not_applicable", "passed": True},
        }
        with self.assertRaisesRegex(ValueError, "bounded, readable findings"):
            update_browser_checks(
                manual_report,
                [{"id": "human_review_plan", "status": "passed", "evidence": "Reviewed."}],
                [],
                acceptance_criteria=manual_criteria,
            )
        reviewed = update_browser_checks(
            manual_report,
            [{"id": "human_review_plan", "status": "passed", "evidence": "I inspected the verified guide and its setup steps."}],
            [],
            acceptance_criteria=manual_criteria,
        )
        self.assertTrue(reviewed["passed"])
        self.assertEqual(reviewed["browser_tests"], [])
        self.assertTrue(qa_report_valid_for_approval(
            reviewed,
            product_type="python_tool",
            revision_id="2" * 32,
            revision_hash_value="b" * 64,
            acceptance_criteria=manual_criteria,
        ))

    def test_typed_model_tracks_assumptions_facts_and_validation(self) -> None:
        spec = self._create()
        self.assertTrue(spec["validation"]["can_approve"])
        self.assertEqual(spec["schema_version"], 1)
        self.assertEqual(spec["provenance"]["product_name"]["source"], "ai_assumption")
        self.assertEqual(spec["provenance"]["target_customers"]["source"], "user_input")
        self.assertEqual(spec["content"]["design_template"], "classroom")
        self.assertEqual(spec["content"]["brand_identity"]["brand_name"], spec["content"]["product_name"])
        self.assertEqual(len(spec["content"]["brand_identity"]["primary_color"]), 7)
        self.assertEqual(spec["content"]["market_research"]["verified_facts"], [])
        self.assertTrue(spec["content"]["market_research"]["assumptions"])
        self.assertIn("unverified", " ".join(spec["validation"]["warnings"]).lower())

        payload = spec["content"]
        model = ProductSpecification.from_payload(payload)
        self.assertEqual(model.design_template, "classroom")
        self.assertEqual(model.brand_identity.brand_name, spec["content"]["product_name"])
        with self.assertRaises(ProductSpecificationValidationError):
            ProductSpecification.from_payload({**payload, "design_template": "untrusted-css"})
        with self.assertRaises(ProductSpecificationValidationError):
            ProductSpecification.from_payload({
                **payload,
                "brand_identity": {**payload["brand_identity"], "brand_name": "Bad\tBrand"},
            })
        with self.assertRaises(ProductSpecificationValidationError):
            ProductSpecification.from_payload({**payload, "arbitrary_code": "print('bad')"})
        invalid = dict(payload)
        invalid["market_research"] = {
            **payload["market_research"],
            "verified_facts": [{
                "claim": "This claim has no verifiable source.",
                "source_url": "http://example.invalid/",
                "checked_at": 1800000000,
                "verification_method": "claim",
                "limitations": "",
            }],
        }
        with self.assertRaises(ProductSpecificationValidationError):
            ProductSpecification.from_payload(invalid)

    def test_all_product_types_creation_idempotency_and_persistence(self) -> None:
        types = ("pdf_ebook", "spreadsheet_xlsx", "notion_template", "python_tool", "website_asset")
        identifiers = []
        for index, product_type in enumerate(types):
            spec = self._create(product_type=product_type, key=f"spec_type_{index}_create")
            self.assertEqual(spec["product_type"], product_type)
            identifiers.append(spec["id"])
        original = self._create(key="spec_idempotent_create")
        duplicate = self._create(key="spec_idempotent_create")
        self.assertEqual(original["id"], duplicate["id"])
        summaries = self.engine.list(self.alice)
        self.assertEqual(len(summaries), 6)
        self.assertNotIn("content", summaries[0])

        reopened_state = StateStorage(self.state_path)
        reopened = ProductSpecificationEngine(self.auth, reopened_state)
        saved = reopened.get(self.alice, identifiers[0])
        self.assertEqual(saved["content"]["product_name"], self.engine.get(self.alice, identifiers[0])["content"]["product_name"])
        self.assertEqual(saved["revision_number"], 1)
        with reopened_state.transaction() as conn:
            _check_integrity(conn)

    def test_revision_history_is_append_only_at_the_api(self) -> None:
        spec = self._create(key="spec_append_only_create")
        first_revision = self.engine.get_revision(self.alice, spec["id"], spec["revision_id"])
        second_revision = self.engine.patch(
            self.alice,
            spec["id"],
            patch={"product_category": "Owner-reviewed category"},
            operation_key="spec_append_only_edit",
            expected_revision_id=spec["revision_id"],
            expected_hash=spec["content_hash"],
        )
        self.assertEqual(second_revision["revision_number"], 2)
        self.assertNotEqual(second_revision["revision_id"], first_revision["revision_id"])
        self.assertNotEqual(second_revision["content_hash"], first_revision["content_hash"])
        self.assertEqual(
            self.engine.get_revision(self.alice, spec["id"], first_revision["revision_id"]),
            first_revision,
        )
        with self.assertRaises(ProductSpecificationError):
            self.engine.patch(
                self.alice,
                spec["id"],
                patch={"product_category": "Stale overwrite attempt"},
                operation_key="spec_append_only_stale_edit",
                expected_revision_id=first_revision["revision_id"],
                expected_hash=first_revision["content_hash"],
            )
        self.assertEqual(self.engine.get(self.alice, spec["id"])["content"]["product_category"], "Owner-reviewed category")
        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_legacy_v34_revision_hashes_remain_readable_and_can_be_refreshed(self) -> None:
        def rewrite_as_legacy_hash(spec: dict) -> str:
            digest = legacy_revision_hash(
                spec["content"],
                spec["provenance"],
                spec["locked_fields"],
                schema_version=spec["schema_version"],
            )
            with sqlite3.connect(self.state_path) as conn:
                conn.execute(
                    "UPDATE product_specification_revisions SET content_hash=? WHERE id=?",
                    (digest, spec["revision_id"]),
                )
                conn.execute(
                    "UPDATE product_specification_events SET content_hash=? WHERE specification_id=? AND revision_id=?",
                    (digest, spec["id"], spec["revision_id"]),
                )
            return digest

        spec = self._create(key="spec_legacy_hash_create")
        legacy_digest = rewrite_as_legacy_hash(spec)
        legacy = self.engine.get(self.alice, spec["id"])
        self.assertEqual(legacy["content_hash"], legacy_digest)
        self.assertFalse(legacy["generation_integrity_verified"])
        self.assertFalse(self.engine.get_revision(self.alice, spec["id"], spec["revision_id"])["generation_integrity_verified"])
        with self.state.transaction() as conn:
            _check_integrity(conn)

        refreshed = self.engine.patch(
            self.alice,
            spec["id"],
            patch={"product_category": "Hash-protected after refresh"},
            operation_key="spec_legacy_hash_refresh",
            expected_revision_id=legacy["revision_id"],
            expected_hash=legacy["content_hash"],
        )
        self.assertTrue(refreshed["generation_integrity_verified"])
        self.assertFalse(
            self.engine.get_revision(self.alice, spec["id"], legacy["revision_id"])["generation_integrity_verified"]
        )
        with self.state.transaction() as conn:
            _check_integrity(conn)

        approved_spec = self._create(key="spec_legacy_hash_factory_create")
        legacy_factory_hash = rewrite_as_legacy_hash(approved_spec)
        legacy_factory_spec = self.engine.get(self.alice, approved_spec["id"])
        self.assertEqual(legacy_factory_spec["content_hash"], legacy_factory_hash)
        approved = self._approve(legacy_factory_spec, key="spec_legacy_hash_factory_approve")
        approved = self._acknowledge(approved, key="spec_legacy_hash_factory_ack")
        queued = self.engine.queue_factory_job(
            self.alice,
            approved["id"],
            revision_id=approved["revision_id"],
            content_hash=approved["content_hash"],
            operation_key="spec_legacy_hash_factory_queue",
        )
        self.assertEqual(queued["stage"], "generation_queued")
        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_generation_provenance_is_included_in_revision_hash(self) -> None:
        spec = self._create(key="spec_generation_hash_create")
        with sqlite3.connect(self.state_path) as conn:
            row = conn.execute(
                "SELECT generation_json FROM product_specification_revisions WHERE id=?",
                (spec["revision_id"],),
            ).fetchone()
            generation = json.loads(row[0])
            generation["provider"] = "tampered-provider"
            conn.execute(
                "UPDATE product_specification_revisions SET generation_json=? WHERE id=?",
                (json.dumps(generation, sort_keys=True, separators=(",", ":")), spec["revision_id"]),
            )
        with self.assertRaises(StateStorageError):
            self.engine.get(self.alice, spec["id"])

    def test_validation_blocks_incomplete_approval_and_stale_revision_edits(self) -> None:
        spec = self._create(key="spec_validation_create")
        incomplete = self.engine.patch(
            self.alice,
            spec["id"],
            patch={"features": []},
            operation_key="spec_validation_empty_features",
            expected_revision_id=spec["revision_id"],
            expected_hash=spec["content_hash"],
        )
        self.assertFalse(incomplete["validation"]["can_approve"])
        self.assertTrue(any("feature" in message.lower() for message in incomplete["validation"]["errors"]))
        with self.assertRaises(ProductSpecificationError):
            self._approve(incomplete, key="spec_validation_approve_blocked")
        with self.assertRaises(ProductSpecificationError):
            self.engine.patch(
                self.alice,
                spec["id"],
                patch={"product_category": "Other"},
                operation_key="spec_stale_edit",
                expected_revision_id=spec["revision_id"],
                expected_hash=spec["content_hash"],
            )

    def test_editing_regeneration_preserves_owner_decisions_and_unlock_is_explicit(self) -> None:
        spec = self._create(key="spec_version_create")
        edited = self.engine.patch(
            self.alice,
            spec["id"],
            patch={"product_name": "Owner-approved Study Plan"},
            operation_key="spec_owner_edit",
            expected_revision_id=spec["revision_id"],
            expected_hash=spec["content_hash"],
        )
        self.assertEqual(edited["revision_number"], 2)
        self.assertIn("product_name", edited["locked_fields"])
        self.assertEqual(edited["provenance"]["product_name"]["source"], "owner_decision")

        self.engine.set_draft_generator(lambda _token, _prompt: {
            "output": json.dumps({"product_name": "AI replacement", "description": "A new AI description for a planning draft that remains unverified."}),
            "model": "test-model",
        })
        regenerated = self.engine.regenerate(
            self.alice,
            edited["id"],
            operation_key="spec_regenerate_locked",
            expected_revision_id=edited["revision_id"],
            expected_hash=edited["content_hash"],
        )
        self.assertEqual(regenerated["revision_number"], 3)
        self.assertEqual(regenerated["content"]["product_name"], "Owner-approved Study Plan")
        self.assertEqual(regenerated["provenance"]["product_name"]["source"], "owner_decision")
        history = self.engine.revisions(self.alice, spec["id"])
        self.assertEqual([row["revision_number"] for row in history], [3, 2, 1])

        approved = self._approve(regenerated, key="spec_version_approve")
        self.assertTrue(approved["approved"])
        self.assertEqual(len(approved["protected_fields"]), len(CONTENT_FIELDS))
        unlocked = self.engine.patch(
            self.alice,
            approved["id"],
            patch={},
            operation_key="spec_unlock_product_name",
            expected_revision_id=approved["revision_id"],
            expected_hash=approved["content_hash"],
            unlock_fields=["product_name"],
        )
        self.assertNotIn("product_name", unlocked["locked_fields"])
        changed = self.engine.regenerate(
            self.alice,
            unlocked["id"],
            operation_key="spec_regenerate_unlocked",
            expected_revision_id=unlocked["revision_id"],
            expected_hash=unlocked["content_hash"],
        )
        self.assertEqual(changed["content"]["product_name"], "AI replacement")
        self.assertNotEqual(changed["approval_status"], "approved")

    def test_research_records_only_checked_observations_and_competitor_signals(self) -> None:
        def opener(request, timeout=10):
            if "/search/repositories" in request.full_url:
                return _FakeResponse(json.dumps({"items": [{
                    "full_name": "example/study-planner",
                    "html_url": "https://github.com/example/study-planner",
                    "stargazers_count": 17,
                    "description": "Open study planner sample",
                }]}).encode("utf-8"))
            return _FakeResponse(b"<html><title>Study planning research</title></html>")

        research = ProductResearchEngine(self.auth, self.state, opener=opener)
        engine = ProductSpecificationEngine(self.auth, self.state, research_engine=research)
        spec = engine.create(
            self.alice,
            idea="A study planning tool for university students with weekly learning goals and progress review.",
            product_type="website_asset",
            operation_key="spec_research_create",
        )
        with patch("ai_earn.product_research.validate_public_fetch_url", lambda _url: None):
            researched = engine.run_research(
                self.alice,
                spec["id"],
                operation_key="spec_research_refresh",
                expected_revision_id=spec["revision_id"],
                expected_hash=spec["content_hash"],
                evidence_urls=["https://example.com/study-planning"],
                competitor_query="study planner",
            )
        market = researched["content"]["market_research"]
        self.assertEqual(len(market["verified_facts"]), 1)
        self.assertIn("HTTP 200", market["verified_facts"][0]["claim"])
        self.assertIn("not proof", market["competitor_analysis"][0]["signal"])
        self.assertEqual(researched["provenance"]["market_research"]["source"], "verified_fact")
        self.assertTrue(market["assumptions"])
        self.assertEqual(researched["revision_number"], 2)

    def test_owner_authorization_and_workspace_api_routes(self) -> None:
        spec = self._create(key="spec_idor_create")
        with self.assertRaises(AccessDenied):
            self.engine.get(self.bob, spec["id"])
        self.assertEqual(self.engine.list(self.bob), [])
        with self.assertRaises(AccessDenied):
            self.engine.create(
                self.bob,
                idea="A product idea long enough to pass validation for Bob.",
                product_type="website_asset",
                product_id=self.product_id,
                operation_key="spec_cross_owner_link",
            )

        api = WorkspaceAPI(self.auth, self.state)
        status, created = api.dispatch(
            "POST",
            "/api/v1/workspace/product-specifications",
            self.alice,
            {"idea": "A private study plan for learners with a weekly review journey.", "product_type": "notion_template", "product_id": self.product_id},
            operation_key="spec_api_create",
        )
        self.assertEqual(status, 201, created)
        item = created["data"]["specification"]
        status, listing = api.dispatch("GET", "/api/v1/workspace/product-specifications", self.bob)
        self.assertEqual(status, 200)
        self.assertEqual(listing["data"]["items"], [])
        status, _ = api.dispatch("GET", f"/api/v1/workspace/product-specifications/{item['id']}", self.bob)
        self.assertEqual(status, 404)
        status, current = api.dispatch("GET", f"/api/v1/workspace/product-specifications/{item['id']}", self.alice)
        self.assertEqual(status, 200)
        self.assertEqual(current["data"]["specification"]["id"], item["id"])
        status, unapproved_queue = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{item['id']}/factory-job",
            self.alice,
            {"revision_id": item["revision_id"], "content_hash": item["content_hash"]},
            operation_key="spec_api_queue_unapproved",
        )
        self.assertEqual(status, 400, unapproved_queue)
        status, approval = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{item['id']}/approve",
            self.alice,
            {"revision_id": item["revision_id"], "content_hash": item["content_hash"], "confirmed": True},
            operation_key="spec_api_approve",
        )
        self.assertEqual(status, 200, approval)
        # Generation requires the disclosed fit to be acknowledged first; the
        # route refuses otherwise (contracts §4).
        blocking_fit = _normalize_current_fit(
            to_acknowledgment_fit(api.product_specifications.fit_evaluation(self.alice, item["id"]))
        )
        if blocking_fit:
            status, acknowledged = api.dispatch(
                "POST",
                f"/api/v1/workspace/product-specifications/{item['id']}/fit/acknowledge",
                self.alice,
                {
                    "revision_id": item["revision_id"],
                    "content_hash": item["content_hash"],
                    "blocking_requirements": [
                        {"requirement_id": requirement_id, **entry}
                        for requirement_id, entry in blocking_fit.items()
                    ],
                    "confirmed": True,
                },
                operation_key="spec_api_fit_ack",
            )
            self.assertEqual(status, 201, acknowledged)
        status, queued = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{item['id']}/factory-job",
            self.alice,
            {"revision_id": item["revision_id"], "content_hash": item["content_hash"]},
            operation_key="spec_api_queue",
        )
        self.assertEqual(status, 201, queued)
        self.assertEqual(queued["data"]["job"]["stage"], "generation_queued")

        alice_export = export_user_data(self.alice, auth_db=self.auth_path, state_db=self.state_path)
        alice_revisions = alice_export["tables"]["product_specification_revisions"]
        self.assertEqual(alice_revisions["count"], 2)
        self.assertIn(item["content_hash"], {row["content_hash"] for row in alice_revisions["rows"]})
        self.assertEqual(alice_export["tables"]["product_specification_job_bindings"]["count"], 1)
        exported_events = alice_export["tables"]["product_specification_events"]["rows"]
        self.assertTrue(exported_events)
        self.assertTrue(all(event["request_hash"] == "[REDACTED]" for event in exported_events))
        bob_export = export_user_data(self.bob, auth_db=self.auth_path, state_db=self.state_path)
        self.assertEqual(bob_export["tables"]["product_specifications"]["count"], 0)

    def test_account_deletion_removes_specification_children_after_verified_backup(self) -> None:
        _engine, specification, job = self._queue_spec_for_deletion()
        self.assertEqual(job["stage"], "generation_queued")
        backup = self.private / "before-spec-delete.sqlite3"
        prepared = prepare_deletion_backup(
            self.alice,
            auth_db=self.auth_path,
            state_db=self.state_path,
            backup_path=backup,
        )
        result = confirm_deletion(
            self.alice,
            "StrongPass!1234",
            prepared["confirmation_phrase"],
            auth_db=self.auth_path,
            state_db=self.state_path,
            backup_path=backup,
        )
        self.assertGreater(result["deleted_counts"]["product_specifications"], 0)
        self.assertGreater(result["deleted_counts"]["product_specification_revisions"], 0)
        self.assertGreater(result["deleted_counts"]["product_specification_events"], 0)
        self.assertGreater(result["deleted_counts"]["product_specification_job_bindings"], 0)
        with self.state.transaction() as conn:
            for table in (
                "product_specifications",
                "product_specification_revisions",
                "product_specification_events",
                "product_specification_job_bindings",
                "product_jobs",
                "products",
            ):
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE owner_id=?", (prepared["owner_id"],)).fetchone()[0], 0)
            _check_integrity(conn)
        backup_state = StateStorage(backup)
        with backup_state.transaction() as conn:
            self.assertIsNotNone(conn.execute("SELECT 1 FROM product_specifications WHERE id=?", (specification["id"],)).fetchone())
            self.assertIsNotNone(conn.execute("SELECT 1 FROM product_jobs WHERE id=?", (job["id"],)).fetchone())
            _check_integrity(conn)

    def _queue_spec_for_deletion(self) -> tuple[ProductSpecificationEngine, dict, dict]:
        _engine, specification, job = self._queue_spec(operation_prefix="spec_delete_case")
        return _engine, specification, job

    def _queue_spec(self, *, operation_prefix: str) -> tuple[ProductSpecificationEngine, dict, dict]:
        return approved_factory_job(
            self.auth,
            self.state,
            self.alice,
            self.product_id,
            "website_asset",
            operation_prefix=operation_prefix,
            factory=self.factory,
        )

    def test_factory_job_requires_exact_current_approved_revision(self) -> None:
        spec = self._create(product_type="python_tool", key="spec_factory_gate_create")
        with self.assertRaises(ProductFactoryError):
            self.factory.create_job(
                self.alice,
                product_id=self.product_id,
                product_type="python_tool",
                specification_id=spec["id"],
                revision_id=spec["revision_id"],
                revision_hash=spec["content_hash"],
                operation_key="spec_factory_gate_unapproved",
            )
        approved = self._approve(spec, key="spec_factory_gate_approve")
        approved = self._acknowledge(approved, key="spec_factory_gate_ack")
        job = self.engine.queue_factory_job(
            self.alice,
            approved["id"],
            revision_id=approved["revision_id"],
            content_hash=approved["content_hash"],
            operation_key="spec_factory_gate_queue",
        )
        self.assertEqual(job["stage"], "generation_queued")
        self.assertEqual(self.factory.get_job(self.alice, job["id"])["stage"], "generation_queued")

        revised = self.engine.patch(
            self.alice,
            approved["id"],
            patch={"product_category": "A different category"},
            operation_key="spec_factory_gate_revision",
            expected_revision_id=approved["revision_id"],
            expected_hash=approved["content_hash"],
        )
        with self.assertRaises(ProductFactoryError):
            self.factory.run_job(self.alice, job["id"])
        self.assertEqual(self.factory.get_job(self.alice, job["id"])["attempts"], 0)
        self.assertEqual(revised["approval_status"], "pending")
        with self.state.transaction() as conn:
            _check_integrity(conn)


class ProviderConsentDashboardContractTests(unittest.TestCase):
    """The product-specification dashboard requires user action before disclosure or queue calls."""

    def test_dashboard_exposes_explicit_disclosure_confirmation_and_revocation(self) -> None:
        root = Path(__file__).resolve().parents[1]
        html = (root / "dashboard/app.html").read_text(encoding="utf-8")
        script = (root / "dashboard/product-specifications.js").read_text(encoding="utf-8")
        for element_id in (
            "specProviderDisclosureButton",
            "specProviderDisclosure",
            "specProviderConsentConfirm",
            "specProviderGenerateButton",
            "specProviderRevokeButton",
        ):
            self.assertIn(f'id="{element_id}"', html)
            self.assertIn(element_id, script)
        self.assertIn('addEventListener("click", async () => {', script)
        self.assertIn('apiJson(specUrl("generation"))', script)
        self.assertIn('provider_consent = {', script)
        self.assertIn('confirmed: true', script)
        self.assertIn('/consent/revoke', script)
        self.assertIn('No provider request has been made.', script)
        self.assertIn('provider output/build/QA are not yet verified.', script)


if __name__ == "__main__":
    unittest.main()
