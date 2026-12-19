"""Real Chromium evidence from one authenticated, generated Product Factory job.

This test runs the generated website only in a disposable user/network/mount/PID
namespace, mounts its verified project tree read-only, and keeps its SQLite data
outside that tree. The local owner API and test-only Chromium runner share that
namespace. No live provider, external HTTP, or publication is used.
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.product_factory import ProductFactory, extract_package_files
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore
from tests.product_spec_test_utils import approved_specification


ROOT = Path(__file__).resolve().parents[1]
ISOLATED_RUNNER = ROOT / "tools" / "browser_qa" / "product_factory_job_runner.py"
BROWSER_DRIVER = ROOT / "tools" / "browser_qa" / "product_factory_job_chromium.mjs"
CHROMIUM_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "@sparticuz" / "chromium" / "package.json"
PUPPETEER_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "puppeteer-core" / "package.json"
OWNER_PASSWORD = "SyntheticBrowserOwner!234"
OTHER_PASSWORD = "SyntheticBrowserOther!234"
WEBSITE_IDEA = (
    "Create a simple service business website for a local bicycle repair shop "
    "with home, services, about, and contact pages. No accounts or payments."
)
EXPECTED_BROWSER_CHECKS = {
    "browser_console_errors",
    "browser_interactions",
    "browser_accessibility",
    "browser_responsiveness",
    "browser_navigation",
    "browser_performance",
}


def _namespace_preflight() -> tuple[bool, str]:
    unshare = shutil.which("unshare")
    if not unshare:
        return False, "The unshare executable is unavailable."
    try:
        result = subprocess.run(
            [
                unshare, "--user", "--map-root-user", "--net", "--mount", "--pid", "--fork",
                "/bin/sh", "-c",
                "set -eu; ip link set lo up; d=$(mktemp -d); mkdir \"$d/project\"; "
                "mount --bind \"$d/project\" \"$d/project\"; "
                "mount -o remount,ro,bind \"$d/project\"; "
                "if touch \"$d/project/probe\" 2>/dev/null; then exit 73; fi; "
                "umount \"$d/project\"; rmdir \"$d/project\"; rmdir \"$d\"",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"The disposable Linux namespace could not be checked: {type(exc).__name__}."
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "namespace setup was refused").strip().splitlines()[-1][:180]
        return False, f"The host does not permit the required isolated read-only namespace: {detail}"
    return True, ""


class ProductFactoryGeneratedJobChromiumTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ai-earn-generated-job-chromium-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.private = self.root / "private"
        self.private.mkdir(mode=0o700)
        (self.root / "home").mkdir(mode=0o700)
        (self.root / "tmp").mkdir(mode=0o700)

    def _materialize_verified_website(self, package_bytes: bytes, project_dir: Path) -> dict:
        files = extract_package_files(package_bytes)
        project_files = {
            name[len("website_app/"):]: payload
            for name, payload in files.items()
            if name.startswith("website_app/")
        }
        self.assertIn("app.py", project_files)
        self.assertIn("app/app_config.json", project_files)
        for relative, payload in project_files.items():
            pure = PurePosixPath(relative)
            self.assertFalse(pure.is_absolute(), relative)
            self.assertNotIn("..", pure.parts, relative)
            destination = project_dir.joinpath(*pure.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            destination.write_bytes(payload)
        config = json.loads((project_dir / "app" / "app_config.json").read_text(encoding="utf-8"))
        self.assertEqual(config.get("id"), "business_website")
        self.assertFalse(config.get("auth_enabled"))
        return config

    @unittest.skipUnless(
        shutil.which("node") and CHROMIUM_PACKAGE.is_file() and PUPPETEER_PACKAGE.is_file(),
        "Pinned Node/Chromium dependencies are not installed; no generated-app browser observation was made.",
    )
    def test_authenticated_chromium_observes_generated_factory_job_and_reads_bound_evidence(self) -> None:
        namespace_ok, namespace_reason = _namespace_preflight()
        if not namespace_ok:
            self.skipTest(namespace_reason + " Generated application code was not executed.")

        iterations = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        iterations.start()
        self.addCleanup(iterations.stop)
        auth_path = self.private / "auth.sqlite3"
        auth = AuthService(AuthStorage(auth_path))
        auth.register("chromium_owner", OWNER_PASSWORD, "Synthetic Chromium Owner")
        auth.register("chromium_other", OTHER_PASSWORD, "Synthetic Other Owner")
        owner_token = auth.login("chromium_owner", OWNER_PASSWORD)
        other_token = auth.login("chromium_other", OTHER_PASSWORD)

        state_path = self.private / "state.sqlite3"
        StateStorage(state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_path), f"migrate_to_v{version}")(
                self.private / f"before-v{version}.sqlite3",
                confirmed=True,
            )
        state = StateStorage(state_path)
        artifacts_dir = self.private / "artifacts"
        artifact_store = LocalArtifactStore(artifacts_dir)
        factory = ProductFactory(auth, state, artifact_store=artifact_store)
        product_id = Products(auth, state).create(
            owner_token,
            "Synthetic Bicycle Repair Website",
            "A disposable generated website for local Chromium evidence only.",
            "1.0.0",
            0,
            operation_key="generated_job_browser_product",
        )
        engine, specification = approved_specification(
            auth,
            state,
            owner_token,
            product_id,
            "website_asset",
            operation_prefix="generated_job_browser_spec",
            idea=WEBSITE_IDEA,
            factory=factory,
        )
        job = engine.queue_factory_job(
            owner_token,
            specification["id"],
            revision_id=specification["revision_id"],
            content_hash=specification["content_hash"],
            operation_key="generated_job_browser_queue",
        )
        built = factory.run_job(owner_token, job["id"])
        qa_report = built.get("qa_report", {})
        if built.get("stage") != "quality_review" or qa_report.get("server_passed") is not True:
            unverified = next(
                (item for item in qa_report.get("tests", [])
                 if isinstance(item, dict) and item.get("status") == "unverified"),
                None,
            )
            if unverified:
                self.skipTest(
                    "Existing Product QA sandbox could not verify this generated package: "
                    + str(unverified.get("evidence") or unverified.get("failure_details") or "unverified")
                )
            self.fail(f"The generated Product Factory job failed existing server QA: {built.get('error_detail')} {qa_report}")

        package_bytes, package_name = factory.read_package_bytes(owner_token, job["id"], verify=True)
        self.assertTrue(package_name.endswith(".zip"))
        binding = factory.preview_job(owner_token, job["id"])
        package_sha256 = qa_report["package_sha256"]
        self.assertEqual(binding["qa_report"]["package_sha256"], package_sha256)
        self.assertEqual(binding["specification_revision_id"], specification["revision_id"])
        self.assertEqual(binding["specification_revision_hash"], specification["content_hash"])

        project_dir = self.root / "verified-generated-website"
        project_dir.mkdir(mode=0o700)
        app_config = self._materialize_verified_website(package_bytes, project_dir)
        config_path = self.private / "generated-job-browser-config.json"
        config = {
            "auth_path": str(auth_path),
            "state_path": str(state_path),
            "artifacts_dir": str(artifacts_dir),
            "project_dir": str(project_dir),
            "generated_database_path": str(self.private / "generated-app.sqlite3"),
            "job_id": job["id"],
            "specification_revision_id": binding["specification_revision_id"],
            "specification_revision_hash": binding["specification_revision_hash"],
            "package_sha256": package_sha256,
            "owner_session": owner_token,
            "other_session": other_token,
            "owner_username": "chromium_owner",
            "other_username": "chromium_other",
            "inject_failed_browser_case": False,
            "template_id": app_config["id"],
            "site_title": app_config["site_title"],
            "pages": app_config["pages"],
        }
        config_path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
        config_path.chmod(0o600)

        namespace_command = [
            shutil.which("unshare") or "unshare",
            "--user", "--map-root-user", "--net", "--mount", "--pid", "--fork",
            "/bin/sh", "-c",
            "set -eu; ip link set lo up; mount --bind \"$1\" \"$1\"; "
            "mount -o remount,ro,bind \"$1\"; exec python3 \"$2\" \"$3\"",
            "generated-job-browser-evidence",
            str(project_dir),
            str(ISOLATED_RUNNER),
            str(config_path),
        ]
        runner_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "PYTHONPATH": str(ROOT),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(self.root / "home"),
            "TMPDIR": str(self.root / "tmp"),
            "LANG": "C.UTF-8",
        }
        completed = subprocess.run(
            namespace_command,
            cwd=ROOT,
            env=runner_env,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if completed.returncode == 77:
            marker = "PRODUCT_FACTORY_JOB_CHROMIUM_PREREQUISITE_UNAVAILABLE="
            reason = next((line[len(marker):] for line in completed.stdout.splitlines() if line.startswith(marker)), "Chromium could not launch in the isolated runner.")
            self.skipTest(reason + " No browser observation or evidence write was made.")
        self.assertEqual(
            completed.returncode,
            0,
            "Isolated generated-job Chromium/API regression failed. Generated code remained confined to the local namespace.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_FACTORY_JOB_CHROMIUM_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Browser result was not reported:\n{completed.stdout}")
        browser_result = json.loads(result_lines[0][len(marker):])

        self.assertTrue(browser_result["package_tree_read_only"])
        self.assertEqual(browser_result["job_id"], job["id"])
        self.assertEqual(browser_result["specification_revision_id"], binding["specification_revision_id"])
        self.assertEqual(browser_result["specification_revision_hash"], binding["specification_revision_hash"])
        self.assertEqual(browser_result["package_sha256"], package_sha256)
        self.assertEqual(browser_result["generated_template_id"], "business_website")
        self.assertEqual({item["id"] for item in browser_result["checks"]}, EXPECTED_BROWSER_CHECKS)
        self.assertTrue(all(item["status"] == "passed" and item["evidence"] for item in browser_result["checks"]))
        self.assertEqual(browser_result["browser_errors"], [])
        self.assertEqual(browser_result["failed_requests"], [])
        self.assertEqual(browser_result["external_requests"], [])
        self.assertTrue(browser_result["local_contact_message_persisted"])
        self.assertTrue(browser_result["owner_dashboard_studio_opened"])
        self.assertTrue(browser_result["dashboard_helper_readback_verified"])
        self.assertEqual(browser_result["observation_source"], "generated_application_chromium")
        self.assertEqual(browser_result["wrong_owner_get_status"], 404)
        self.assertEqual(browser_result["wrong_owner_post_status"], 404)
        self.assertEqual(browser_result["wrong_owner_get_error"], browser_result["wrong_owner_post_error"])
        self.assertEqual(browser_result["stale_package_status"], 400)
        self.assertIn("package digest changed", browser_result["stale_package_error"].lower())
        self.assertTrue(browser_result["stale_write_preserved_readback"])
        self.assertEqual(browser_result["persisted_binding"]["job_id"], job["id"])
        self.assertEqual(browser_result["persisted_binding"]["specification_revision_id"], binding["specification_revision_id"])
        self.assertEqual(browser_result["persisted_binding"]["specification_revision_hash"], binding["specification_revision_hash"])
        self.assertEqual(browser_result["persisted_binding"]["package_sha256"], package_sha256)
        self.assertEqual(browser_result["persisted_checks"], browser_result["checks"])
        self.assertIn("owner-claimed", browser_result["evidence_note"].lower())
        self.assertIn("does not independently attest", browser_result["evidence_note"].lower())
        print("PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE=" + json.dumps({
            "job_id": browser_result["job_id"],
            "specification_revision_id": browser_result["specification_revision_id"],
            "specification_revision_hash": browser_result["specification_revision_hash"],
            "package_sha256": browser_result["package_sha256"],
            "template_id": browser_result["generated_template_id"],
            "observation_source": browser_result["observation_source"],
            "check_ids": sorted(item["id"] for item in browser_result["checks"]),
            "wrong_owner_statuses": [browser_result["wrong_owner_get_status"], browser_result["wrong_owner_post_status"]],
            "stale_package_status": browser_result["stale_package_status"],
            "external_requests": len(browser_result["external_requests"]),
            "failed_requests": len(browser_result["failed_requests"]),
            "package_tree_read_only": browser_result["package_tree_read_only"],
            "local_contact_message_persisted": browser_result["local_contact_message_persisted"],
        }, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
