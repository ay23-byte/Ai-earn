"""Authenticated Spec Studio, Product Factory, and owner-review browser/API regressions.

The suite includes one UI-created, exact-revision journey through fit acknowledgment,
approval, queue, dashboard build, and QA Studio, then continues the same job/revision/package
through the existing isolated generated-app Chromium runner and owner-review/export driver.
The injected failure is labeled as test-only; provider and owner-review provenance remain
explicit and no live provider or external browser HTTP(S) is used.
"""
from __future__ import annotations

import hashlib
import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tempfile
import threading
import unittest
import zipfile
from unittest.mock import patch
from urllib.parse import quote

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.product_factory import extract_package_files
from ai_earn.product_fit import FitEvaluationUnavailable
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage


ROOT = Path(__file__).resolve().parent.parent
BROWSER_DRIVER = ROOT / "tools" / "browser_qa" / "product_spec_fit.mjs"
BROWSER_CHROMIUM_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "@sparticuz" / "chromium" / "package.json"
PUPPETEER_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "puppeteer-core" / "package.json"
GENERATED_JOB_RUNNER = ROOT / "tools" / "browser_qa" / "product_factory_job_runner.py"
REVIEW_EXPORT_DRIVER = ROOT / "tools" / "browser_qa" / "product_factory_review_export.mjs"
IDEA = (
    "Create a service business website for independent tutors with booking, payment checkout, "
    "and automatic payout settlement. No accounts or customer portal."
)


def _sandbox_preflight() -> tuple[bool, str]:
    unshare = shutil.which("unshare")
    if not unshare:
        return False, "The unshare executable is unavailable; server-side generated-code QA cannot be claimed."
    try:
        result = subprocess.run(
            [
                unshare,
                "--user", "--map-root-user", "--net", "--mount", "--pid", "--fork",
                "/bin/sh", "-c", "set -eu; ip link set lo up; test -r /proc/self/status",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"The isolated Product QA namespace could not be checked ({type(exc).__name__})."
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "namespace setup was refused").strip().splitlines()[-1][:180]
        return False, f"The host refused the isolated Product QA namespace: {detail}"
    return True, ""


class _HTTPClient:
    def __init__(self, port: int, username: str, password: str):
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.username = username
        self.password = password
        self.csrf = ""
        self.session = ""
        self._counter = 0

    @staticmethod
    def _cookie(headers, name: str) -> str:
        jar = SimpleCookie()
        for key, value in headers:
            if key.lower() == "set-cookie":
                jar.load(value)
        return jar[name].value if name in jar else ""

    def request(self, method: str, path: str, payload=None, *, expected: int = 200):
        headers = {"Host": self.host}
        if self.session:
            headers["Cookie"] = f"ai_earn_session={self.session}"
        if self.csrf:
            cookie = headers.get("Cookie", "")
            headers["Cookie"] = (cookie + "; " if cookie else "") + f"ai_earn_csrf={self.csrf}"
        body = None
        if payload is not None:
            body = json.dumps(payload)
            headers.update({
                "Content-Type": "application/json",
                "Origin": "http://" + self.host,
                "X-CSRF-Token": self.csrf,
            })
            self._counter += 1
            headers["Idempotency-Key"] = f"spec-fit-{self.username}-{self._counter:04d}"
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read()
            response_headers = response.getheaders()
            content_type = response.getheader("Content-Type", "")
            decoded = json.loads(raw) if raw and content_type.startswith("application/json") else raw
            if method == "GET" and path == "/api/v1/csrf":
                self.csrf = self._cookie(response_headers, "ai_earn_csrf")
            if method == "POST" and path == "/api/v1/auth/login" and response.status == 200:
                self.session = self._cookie(response_headers, "ai_earn_session")
            if response.status != expected:
                raise AssertionError(
                    f"HTTP {response.status}, expected {expected} for {method} {path}: {decoded}"
                )
            return decoded
        finally:
            conn.close()

    def login(self):
        self.request("GET", "/api/v1/csrf", expected=200)
        self.request(
            "POST",
            "/api/v1/auth/login",
            {"username": self.username, "password": self.password},
            expected=200,
        )

    def get(self, path: str, *, expected: int = 200):
        return self.request("GET", path, expected=expected)

    def post(self, path: str, payload: dict, *, expected: int = 200):
        return self.request("POST", path, payload, expected=expected)

    def patch(self, path: str, payload: dict, *, expected: int = 200):
        return self.request("PATCH", path, payload, expected=expected)


class ProductSpecificationFitBrowserE2ETests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.private_dir = Path(self.temp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(self.private_dir)
        else:
            self.private_dir.mkdir(mode=0o700)

        iterations = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        iterations.start()
        self.addCleanup(iterations.stop)
        self.auth = AuthService(AuthStorage(self.private_dir / "auth.sqlite3"))
        self.auth.register("fit_owner", "synthetic browser password")
        self.auth.register("other_owner", "synthetic browser password")

        state_path = self.private_dir / "state.sqlite3"
        StateStorage(state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_path), f"migrate_to_v{version}")(
                self.private_dir / f"before-v{version}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(state_path)
        self.metrics = DashboardMetrics(self.auth, self.state)
        with patch.dict(os.environ, {
            "AI_EARN_GENERATION_PROVIDER": "",
            "AI_EARN_LIVE_AI_APPROVED": "",
        }):
            self.server = EarnOSHTTPServer(
                ("127.0.0.1", 0),
                EarnOSHandler,
                auth=self.auth,
                state=self.state,
                metrics=self.metrics,
                dashboard_root=DASHBOARD_ROOT,
            )
        self.port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

        self.owner = _HTTPClient(self.port, "fit_owner", "synthetic browser password")
        self.other = _HTTPClient(self.port, "other_owner", "synthetic browser password")
        self.owner.login()
        self.other.login()

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _run_generated_job_browser(self, job_id: str, revision_id: str, revision_hash: str, package_sha256: str) -> dict:
        """Run Feature 009's isolated browser driver against this UI-created job only."""
        factory = self.server.workspace_api.product_factory
        package_bytes, _package_name = factory.read_package_bytes(self.owner.session, job_id, verify=True)
        package_files = extract_package_files(package_bytes)
        project_files = {
            name[len("website_app/"):]: payload
            for name, payload in package_files.items()
            if name.startswith("website_app/")
        }
        self.assertIn("app.py", project_files)
        self.assertIn("app/app_config.json", project_files)
        project_dir = self.private_dir / ("owner-job-" + job_id)
        project_dir.mkdir(mode=0o700)
        for relative, payload in project_files.items():
            pure = PurePosixPath(relative)
            self.assertFalse(pure.is_absolute(), relative)
            self.assertNotIn("..", pure.parts, relative)
            destination = project_dir.joinpath(*pure.parts)
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            destination.write_bytes(payload)
        app_config = json.loads((project_dir / "app" / "app_config.json").read_text(encoding="utf-8"))
        self.assertEqual(app_config.get("id"), "business_website")
        self.assertFalse(app_config.get("auth_enabled"))

        home = self.private_dir / "home"
        tmp = self.private_dir / "tmp"
        home.mkdir(mode=0o700, exist_ok=True)
        tmp.mkdir(mode=0o700, exist_ok=True)
        artifact_store = factory._artifact_store
        artifacts_dir = artifact_store.root_dir()
        config_path = self.private_dir / ("owner-job-browser-" + job_id + ".json")
        config = {
            "auth_path": str(self.private_dir / "auth.sqlite3"),
            "state_path": str(self.private_dir / "state.sqlite3"),
            "artifacts_dir": str(artifacts_dir),
            "project_dir": str(project_dir),
            "generated_database_path": str(self.private_dir / ("generated-app-" + job_id + ".sqlite3")),
            "job_id": job_id,
            "specification_revision_id": revision_id,
            "specification_revision_hash": revision_hash,
            "package_sha256": package_sha256,
            "owner_session": self.owner.session,
            "other_session": self.other.session,
            "owner_username": self.owner.username,
            "other_username": self.other.username,
            "template_id": app_config["id"],
            "site_title": app_config["site_title"],
            "pages": app_config["pages"],
            "inject_failed_browser_case": True,
        }
        config_path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
        config_path.chmod(0o600)
        namespace_command = [
            shutil.which("unshare") or "unshare",
            "--user", "--map-root-user", "--net", "--mount", "--pid", "--fork",
            "/bin/sh", "-c",
            "set -eu; ip link set lo up; mount --bind \"$1\" \"$1\"; "
            "mount -o remount,ro,bind \"$1\"; exec python3 \"$2\" \"$3\"",
            "owner-created-job-browser-evidence",
            str(project_dir),
            str(GENERATED_JOB_RUNNER),
            str(config_path),
        ]
        runner_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "PYTHONPATH": str(ROOT),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(home),
            "TMPDIR": str(tmp),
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
            self.skipTest(reason + " No owner-job Chromium observation or evidence write was made.")
        self.assertEqual(
            completed.returncode,
            0,
            "Exact UI-created job Chromium regression failed in the isolated runner.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_FACTORY_JOB_CHROMIUM_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Generated-job browser result was not reported:\n{completed.stdout}")
        return json.loads(result_lines[0][len(marker):])

    def _run_owner_review_export_browser(
        self,
        *,
        job_id: str,
        specification_id: str,
        revision_id: str,
        revision_hash: str,
        package_sha256: str,
    ) -> tuple[dict, Path]:
        """Continue the already built UI-created job in dashboard-only Chromium."""
        download_dir = self.private_dir / ("downloads-" + job_id)
        download_dir.mkdir(mode=0o700)
        config_path = self.private_dir / ("owner-review-export-" + job_id + ".json")
        config = {
            "base_url": self.base_url,
            "owner_session": self.owner.session,
            "csrf": self.owner.csrf,
            "job_id": job_id,
            "specification_id": specification_id,
            "revision_id": revision_id,
            "revision_hash": revision_hash,
            "package_sha256": package_sha256,
            "download_dir": str(download_dir),
        }
        config_path.write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
        config_path.chmod(0o600)
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node.js is required for the pinned owner-review Chromium regression")
        browser_env = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(self.private_dir / "home"),
            "TMPDIR": str(self.private_dir / "tmp"),
            "LANG": "C.UTF-8",
        }
        completed = subprocess.run(
            [node, str(REVIEW_EXPORT_DRIVER), str(config_path)],
            cwd=ROOT,
            env=browser_env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if completed.returncode == 77:
            marker = "PRODUCT_FACTORY_REVIEW_EXPORT_PREREQUISITE_UNAVAILABLE="
            reason = next(
                (line[len(marker):] for line in completed.stdout.splitlines() if line.startswith(marker)),
                "Chromium could not launch in the owner-review runner.",
            )
            self.skipTest(reason + " No owner-review or export browser observation was made.")
        self.assertEqual(
            completed.returncode,
            0,
            "Authenticated Product QA owner-review/export Chromium regression failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_FACTORY_REVIEW_EXPORT_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Owner-review/export browser result was not reported:\n{completed.stdout}")
        return json.loads(result_lines[0][len(marker):]), download_dir

    def _package_download_response(self, job_id: str) -> tuple[int, bytes, dict[str, str]]:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            connection.request(
                "GET",
                f"/api/v1/workspace/factory/jobs/{quote(job_id)}/download",
                headers={
                    "Host": self.owner.host,
                    "Cookie": f"ai_earn_session={self.owner.session}",
                },
            )
            response = connection.getresponse()
            payload = response.read()
            headers = {key.lower(): value for key, value in response.getheaders()}
            return response.status, payload, headers
        finally:
            connection.close()

    def _assert_download_manifest(
        self,
        downloaded_path: Path,
        *,
        job_id: str,
        revision_id: str,
        revision_hash: str,
        package_sha256: str,
    ) -> None:
        downloaded_bytes = downloaded_path.read_bytes()
        self.assertEqual(hashlib.sha256(downloaded_bytes).hexdigest(), package_sha256)
        with zipfile.ZipFile(downloaded_path, "r") as archive:
            self.assertIsNone(archive.testzip(), "Downloaded package ZIP integrity failed")
            names = [item.filename for item in archive.infolist()]
            self.assertEqual(len(names), len(set(names)), "Downloaded package contains duplicate ZIP paths")
            manifest = json.loads(archive.read("MANIFEST.json").decode("utf-8"))
            self.assertEqual(manifest.get("specification_revision"), {
                "id": revision_id,
                "sha256": revision_hash,
            })
            self.assertEqual(set(manifest.get("files", {})) | {"MANIFEST.json"}, set(names))
            self.assertGreater(len(manifest.get("files", {})), 0)
            for name, expected_hash in manifest["files"].items():
                self.assertEqual(
                    hashlib.sha256(archive.read(name)).hexdigest(),
                    expected_hash,
                    f"Downloaded manifest checksum mismatch for {name}",
                )
        self.assertRegex(job_id, r"^[0-9a-f]{32}$")

    def _assert_stale_download_binding_refused(self, job_id: str) -> None:
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT qa_report_json FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, self.auth.profile(self.owner.session)["id"]),
            ).fetchone()
        self.assertIsNotNone(row, "The UI-created job disappeared before stale-binding verification")
        original_json = row["qa_report_json"]
        original_qa = json.loads(original_json)
        for field in ("specification_revision_id", "specification_revision_hash"):
            current = str(original_qa.get(field) or "")
            self.assertTrue(current, f"The QA report has no {field} binding to challenge")
            stale_value = "0" * len(current)
            if stale_value == current:
                stale_value = "1" * len(current)
            stale_qa = {**original_qa, field: stale_value}
            with self.subTest(stale_export_binding=field):
                with self.state.transaction() as conn:
                    conn.execute(
                        "UPDATE product_jobs SET qa_report_json=? WHERE id=? AND owner_id=?",
                        (json.dumps(stale_qa, ensure_ascii=True, separators=(",", ":")), job_id, self.auth.profile(self.owner.session)["id"]),
                    )
                try:
                    status, body, _headers = self._package_download_response(job_id)
                finally:
                    with self.state.transaction() as conn:
                        conn.execute(
                            "UPDATE product_jobs SET qa_report_json=? WHERE id=? AND owner_id=?",
                            (original_json, job_id, self.auth.profile(self.owner.session)["id"]),
                        )
                self.assertEqual(status, 400, f"Stale QA {field} must refuse export; received {body[:200]!r}")
                response = json.loads(body.decode("utf-8"))
                self.assertEqual(response.get("error", {}).get("code"), "domain_validation")
                message = response.get("error", {}).get("message", "").lower()
                self.assertIn("revision", message)
                self.assertIn("binding", message)

    def _create_specification(self, client: _HTTPClient | None = None) -> dict:
        actor = client or self.owner
        result = actor.post(
            "/api/v1/workspace/product-specifications",
            {"idea": IDEA, "product_type": "website_asset"},
            expected=201,
        )
        return result["data"]["specification"]

    def test_fit_ack_lookup_is_owner_scoped_and_stale_acknowledgment_is_refused(self):
        specification = self._create_specification()
        specification_id = specification["id"]
        revision_id = specification["revision_id"]
        revision_hash = specification["content_hash"]
        fit_path = f"/api/v1/workspace/product-specifications/{specification_id}/fit?revision_id={revision_id}"
        fit = self.owner.get(fit_path)["data"]["fit"]
        self.assertTrue(fit["blocking"])
        blockers = [
            {
                "requirement_id": item["requirement_id"],
                "status": item["status"],
                "missing": item["missing"],
            }
            for item in fit["requirements"]
            if item["status"] in {"partially_supported", "unsupported"}
        ]
        self.assertTrue(blockers)

        acknowledgment_path = (
            f"/api/v1/workspace/product-specifications/{specification_id}/fit/acknowledgment"
            f"?revision_id={revision_id}"
        )
        looked_up = self.owner.get(acknowledgment_path)
        self.assertTrue(looked_up["ok"])
        self.assertIsNone(looked_up["data"]["fit_acknowledgment"])
        current_lookup = self.owner.get(
            f"/api/v1/workspace/product-specifications/{specification_id}/fit/acknowledgment"
        )
        self.assertIsNone(current_lookup["data"]["fit_acknowledgment"])
        self.other.get(acknowledgment_path, expected=404)
        self.other.get(fit_path, expected=404)

        saved = self.owner.patch(
            f"/api/v1/workspace/product-specifications/{specification_id}",
            {
                "patch": {"description": specification["content"]["description"] + " Revised owner draft."},
                "expected_revision_id": revision_id,
                "expected_hash": revision_hash,
            },
            expected=200,
        )
        self.assertNotEqual(saved["data"]["specification"]["revision_id"], revision_id)
        stale = self.owner.post(
            f"/api/v1/workspace/product-specifications/{specification_id}/fit/acknowledge",
            {
                "revision_id": revision_id,
                "content_hash": revision_hash,
                "blocking_requirements": blockers,
                "confirmed": True,
            },
            expected=409,
        )
        self.assertEqual(stale["error"]["code"], "fit_revision_stale")
        old_ack = self.owner.get(acknowledgment_path)
        self.assertIsNone(old_ack["data"]["fit_acknowledgment"])

    @unittest.skipUnless(
        BROWSER_CHROMIUM_PACKAGE.is_file() and shutil.which("node"),
        "Pinned Chromium QA tooling is installed only in the Linux browser-QA job.",
    )
    def test_authenticated_spec_studio_discloses_and_acknowledges_exact_fit_in_chromium(self):
        env = os.environ.copy()
        env.update({
            "AI_EARN_DASHBOARD_TEST_URL": self.base_url,
            "AI_EARN_DASHBOARD_SESSION": self.owner.session,
            "AI_EARN_DASHBOARD_CSRF": self.owner.csrf,
        })
        completed = subprocess.run(
            ["node", str(BROWSER_DRIVER)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Authenticated Spec Studio fit browser regression failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_SPEC_FIT_BROWSER_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Browser result was not reported:\n{completed.stdout}")
        browser_result = json.loads(result_lines[0][len(marker):])
        self.assertEqual(browser_result["create_status"], 201)
        self.assertEqual(browser_result["acknowledgment_status"], 201)
        self.assertTrue(browser_result["fit_blocking"])
        self.assertGreater(browser_result["blocking_count"], 0)
        self.assertEqual(browser_result["draft_verification"], "draft_unverified")
        self.assertTrue(browser_result["acknowledgment_persisted_after_reload"])
        self.assertEqual(browser_result["external_requests"], [])
        self.assertEqual(browser_result["failed_requests"], [])
        self.assertTrue(all(
            item["method"] == "GET" and item["url"].endswith("/api/v1/pilot/policy") and item["status"] == 404
            for item in browser_result["expected_optional_policy_fallbacks"]
        ), f"Unexpected optional dashboard fallback response: {browser_result['expected_optional_policy_fallbacks']}")
        self.assertEqual(
            len(browser_result["expected_optional_policy_console_errors"]),
            len(browser_result["expected_optional_policy_fallbacks"]),
            "A dashboard 404 console message did not correspond one-for-one with the optional policy fallback",
        )
        self.assertEqual(browser_result["page_errors"], [])

        specification_id = browser_result["specification_id"]
        revision_id = browser_result["revision_id"]
        acknowledgment = self.owner.get(
            f"/api/v1/workspace/product-specifications/{specification_id}/fit/acknowledgment"
            f"?revision_id={quote(revision_id)}"
        )["data"]["fit_acknowledgment"]
        self.assertIsNotNone(acknowledgment)
        self.assertEqual(acknowledgment["revision_id"], revision_id)
        self.assertEqual(acknowledgment["content_hash"], browser_result["revision_hash"])
        self.assertTrue(acknowledgment["details"]["confirmed"])
        self.assertEqual(len(acknowledgment["details"]["acknowledged"]), browser_result["blocking_count"])

    @unittest.skipUnless(
        os.name == "posix"
        and BROWSER_CHROMIUM_PACKAGE.is_file()
        and PUPPETEER_PACKAGE.is_file()
        and GENERATED_JOB_RUNNER.is_file()
        and REVIEW_EXPORT_DRIVER.is_file()
        and shutil.which("node"),
        "Pinned Node/Chromium QA tooling is installed only in the Linux browser-QA job.",
    )
    def test_ui_created_fit_acknowledged_spec_is_approved_queued_built_and_opened_in_qa_studio(self):
        sandbox_ok, reason = _sandbox_preflight()
        if not sandbox_ok:
            self.skipTest(reason + " No successful build is claimed.")

        product_id = Products(self.auth, self.state).create(
            self.owner.session,
            "Synthetic Tutor Membership Website",
            "A disposable owner-scoped product linked by the Spec Studio create form.",
            "1.0.0",
            0,
            operation_key="spec_factory_journey_product",
        )
        factory = self.server.workspace_api.product_factory
        self.assertEqual(factory.list_jobs(self.owner.session), [], "The browser journey must create its own factory job")

        env = os.environ.copy()
        env.update({
            "AI_EARN_DASHBOARD_TEST_URL": self.base_url,
            "AI_EARN_DASHBOARD_SESSION": self.owner.session,
            "AI_EARN_DASHBOARD_CSRF": self.owner.csrf,
            "AI_EARN_DASHBOARD_FULL_FACTORY_JOURNEY": "1",
            "AI_EARN_DASHBOARD_PRODUCT_ID": product_id,
        })
        completed = subprocess.run(
            ["node", str(BROWSER_DRIVER)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=360,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Authenticated Spec Studio-to-Factory Chromium journey failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_SPEC_FACTORY_JOURNEY_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Full browser journey result was not reported:\n{completed.stdout}")
        browser_result = json.loads(result_lines[0][len(marker):])
        print("PRODUCT_SPEC_FACTORY_JOURNEY_EVIDENCE=" + json.dumps(browser_result, sort_keys=True))

        self.assertEqual(browser_result["product_id"], product_id)
        self.assertEqual(browser_result["create_status"], 201)
        self.assertEqual(browser_result["acknowledgment_status"], 201)
        self.assertTrue(browser_result["acknowledgment_persisted_after_reload"])
        self.assertEqual(browser_result["approval_status"], 200)
        self.assertTrue(browser_result["approved"])
        self.assertEqual(browser_result["approved_revision_id"], browser_result["revision_id"])
        self.assertEqual(browser_result["approved_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(browser_result["queue_status"], 201)
        self.assertEqual(browser_result["queued_stage"], "generation_queued")
        self.assertEqual(browser_result["queued_status"], "queued")
        self.assertFalse(browser_result["queued_has_package"])
        self.assertEqual(browser_result["cancelled_run_requests"], 0)
        self.assertEqual(browser_result["queued_after_cancel"], {
            "http_status": 200,
            "stage": "generation_queued",
            "status": "queued",
            "has_package": False,
        })
        self.assertEqual(browser_result["accepted_run_requests"], 1)
        self.assertEqual(browser_result["run_status"], 200)

        job_id = browser_result["job_id"]
        self.assertRegex(job_id, r"^[0-9a-f]{32}$")
        job = factory.get_job(self.owner.session, job_id)
        if browser_result["stage"] == "failed" and not browser_result["server_qa_passed"]:
            unverified = next(
                (item for item in job["qa_report"].get("tests", [])
                 if isinstance(item, dict) and item.get("status") == "unverified"),
                None,
            )
            if unverified:
                self.skipTest(
                    "The owner UI completed the same-job run request, but the existing server QA sandbox "
                    "could not verify the generated package: "
                    + str(unverified.get("evidence") or unverified.get("failure_details") or "unverified")
                )

        self.assertEqual(browser_result["stage"], "quality_review")
        self.assertEqual(browser_result["status"], "completed")
        self.assertTrue(browser_result["server_qa_passed"])
        self.assertIn(browser_result["qa_status"], {"pending_review", "pending_browser"})
        self.assertIn(browser_result["browser_gate_status"], {"not_run", "pending"})
        self.assertIn("Preview browser: " + browser_result["browser_gate_status"], browser_result["qa_studio_summary"])
        self.assertIn("Overall: " + browser_result["qa_status"], browser_result["qa_studio_summary"])
        self.assertTrue(browser_result["preview_studio_opened"])
        self.assertTrue(browser_result["preview_is_data_only"])
        self.assertEqual(browser_result["qa_studio_job_id"], job_id)
        self.assertEqual(browser_result["qa_studio_revision_id"], browser_result["revision_id"])
        self.assertEqual(browser_result["qa_studio_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(browser_result["preview_call_status"], 200)
        self.assertEqual(browser_result["external_requests"], [])
        self.assertEqual(browser_result["failed_requests"], [])
        self.assertEqual(browser_result["page_errors"], [])
        self.assertTrue(all(
            item["method"] == "GET" and item["url"].endswith("/api/v1/pilot/policy") and item["status"] == 404
            for item in browser_result["expected_optional_policy_fallbacks"]
        ), f"Unexpected optional dashboard fallback response: {browser_result['expected_optional_policy_fallbacks']}")
        self.assertEqual(
            len(browser_result["expected_optional_policy_console_errors"]),
            len(browser_result["expected_optional_policy_fallbacks"]),
            "A dashboard 404 console message did not correspond one-for-one with the optional policy fallback",
        )

        specification = self.owner.get(
            f"/api/v1/workspace/product-specifications/{browser_result['specification_id']}"
        )["data"]["specification"]
        self.assertEqual(specification["product_id"], product_id)
        self.assertTrue(specification["approved"])
        self.assertEqual(specification["revision_id"], browser_result["revision_id"])
        self.assertEqual(specification["content_hash"], browser_result["revision_hash"])
        acknowledgment = self.owner.get(
            f"/api/v1/workspace/product-specifications/{browser_result['specification_id']}/fit/acknowledgment"
            f"?revision_id={quote(browser_result['revision_id'])}"
        )["data"]["fit_acknowledgment"]
        self.assertIsNotNone(acknowledgment)
        self.assertEqual(acknowledgment["content_hash"], browser_result["revision_hash"])
        self.assertTrue(acknowledgment["details"]["confirmed"])

        self.assertEqual(job["stage"], "quality_review")
        self.assertEqual(job["status"], "completed")
        self.assertTrue(job["has_package"])
        self.assertEqual(job["qa_report"]["package_sha256"], browser_result["package_sha256"])
        self.assertTrue(job["qa_report"]["server_passed"])
        self.assertEqual(job["qa_report"]["status"], browser_result["qa_status"])
        self.assertEqual(job["qa_report"]["browser_gate"]["status"], browser_result["browser_gate_status"])
        self.assertEqual(factory.list_jobs(self.owner.session), [job])
        preview = factory.preview_job(self.owner.session, job_id)
        self.assertEqual(preview["job_id"], job_id)
        self.assertEqual(preview["specification_revision_id"], browser_result["revision_id"])
        self.assertEqual(preview["specification_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(preview["qa_report"]["status"], browser_result["qa_status"])
        self.assertEqual(preview["qa_report"]["browser_gate"]["status"], browser_result["browser_gate_status"])

        # Continue the already UI-created job. This reuses its exact owner,
        # specification revision, approved queue item, artifact, and QA digest.
        generated_browser_result = self._run_generated_job_browser(
            job_id,
            browser_result["revision_id"],
            browser_result["revision_hash"],
            browser_result["package_sha256"],
        )
        injected = generated_browser_result.get("injected_failure")
        self.assertIsInstance(injected, dict)
        self.assertIn("TEST-INJECTED CASE", injected["label"])
        self.assertEqual(injected["job_id"], job_id)
        self.assertEqual(injected["specification_revision_id"], browser_result["revision_id"])
        self.assertEqual(injected["specification_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(injected["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(injected["check_id"], "browser_interactions")
        self.assertEqual(injected["failed_status"], "failed")
        self.assertEqual(injected["readback_status"], 200)
        self.assertEqual(injected["browser_gate_after_injection"], "failed")
        self.assertEqual(injected["approval_refusal_status"], 400)
        self.assertEqual(injected["stage_after_refusal"], "quality_review")
        self.assertEqual(injected["recovered_browser_gate"], "passed")
        self.assertEqual(injected["recovered_check_status"], "passed")
        self.assertEqual(generated_browser_result["external_requests"], [])
        self.assertEqual(generated_browser_result["failed_requests"], [])
        self.assertTrue(generated_browser_result["package_tree_read_only"])

        job_after_browser = factory.get_job(self.owner.session, job_id)
        self.assertEqual(job_after_browser["stage"], "quality_review")
        self.assertEqual(job_after_browser["qa_report"]["specification_revision_id"], browser_result["revision_id"])
        self.assertEqual(job_after_browser["qa_report"]["specification_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(job_after_browser["qa_report"]["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(job_after_browser["qa_report"]["browser_gate"]["status"], "passed")
        self.assertEqual(job_after_browser["qa_report"]["browser_gate"]["passed"], True)

        review_export_result, download_dir = self._run_owner_review_export_browser(
            job_id=job_id,
            specification_id=browser_result["specification_id"],
            revision_id=browser_result["revision_id"],
            revision_hash=browser_result["revision_hash"],
            package_sha256=browser_result["package_sha256"],
        )
        self.assertEqual(review_export_result["job_id"], job_id)
        self.assertEqual(review_export_result["specification_id"], browser_result["specification_id"])
        self.assertEqual(review_export_result["revision_id"], browser_result["revision_id"])
        self.assertEqual(review_export_result["revision_hash"], browser_result["revision_hash"])
        self.assertEqual(review_export_result["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["provider_unavailable"]["status"], 409)
        self.assertEqual(review_export_result["provider_unavailable"]["code"], "generation_provider_unavailable")
        self.assertTrue(review_export_result["provider_unavailable"]["no_generation_created"])
        self.assertEqual(review_export_result["provider_unavailable"]["draft_verification"], "draft_unverified")
        self.assertEqual(review_export_result["provider_unavailable"]["draft_provider"], "local_template")
        self.assertEqual(review_export_result["provider_unavailable"]["exact_job_id"], job_id)
        self.assertEqual(review_export_result["provider_unavailable"]["exact_revision_id"], browser_result["revision_id"])
        self.assertEqual(review_export_result["provider_unavailable"]["exact_revision_hash"], browser_result["revision_hash"])
        self.assertEqual(review_export_result["provider_unavailable"]["exact_package_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["failed_review_request"]["status"], 503)
        self.assertTrue(review_export_result["failed_review_request"]["no_false_signoff"])
        self.assertTrue(review_export_result["failed_review_request"]["persisted_evidence_unchanged"])
        self.assertEqual(review_export_result["failed_review_request"]["retry_readback_status"], 200)
        self.assertEqual(review_export_result["manual_review"]["readback_status"], 200)
        self.assertEqual(review_export_result["manual_review"]["job_id"], job_id)
        self.assertEqual(review_export_result["manual_review"]["revision_id"], browser_result["revision_id"])
        self.assertEqual(review_export_result["manual_review"]["revision_hash"], browser_result["revision_hash"])
        self.assertEqual(review_export_result["manual_review"]["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["manual_review"]["observation_source"], "manual_owner_review")
        self.assertEqual(review_export_result["manual_review"]["review_status"], "passed")
        self.assertEqual(review_export_result["export"]["download_status"], 200)
        self.assertGreater(review_export_result["export"]["response_byte_count"], 0)
        self.assertEqual(review_export_result["export"]["response_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["export"]["job_id"], job_id)
        self.assertEqual(review_export_result["export"]["revision_id"], browser_result["revision_id"])
        self.assertEqual(review_export_result["export"]["revision_hash"], browser_result["revision_hash"])
        self.assertEqual(review_export_result["export"]["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["export"]["downloaded_sha256"], browser_result["package_sha256"])
        self.assertEqual(review_export_result["export"]["stage"], "quality_review", "Owner review/export must not approve the job for sale")
        self.assertEqual(review_export_result["external_requests"], [])
        self.assertEqual(review_export_result["unexpected_failed_requests"], [])
        self.assertEqual(review_export_result["page_errors"], [])
        downloaded_path = download_dir / review_export_result["export"]["filename"]
        self.assertTrue(downloaded_path.is_file())
        self._assert_download_manifest(
            downloaded_path,
            job_id=job_id,
            revision_id=browser_result["revision_id"],
            revision_hash=browser_result["revision_hash"],
            package_sha256=browser_result["package_sha256"],
        )

        # Exercise the authenticated download route with stale QA revision ID and
        # hash independently; restore the same report before each subcase.
        self._assert_stale_download_binding_refused(job_id)
        final_job = factory.get_job(self.owner.session, job_id)
        self.assertEqual(final_job["stage"], "quality_review")
        self.assertEqual(final_job["qa_report"]["package_sha256"], browser_result["package_sha256"])
        self.assertEqual(final_job["qa_report"]["browser_gate"]["status"], "passed")
        print("PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE=" + json.dumps({
            "job_id": job_id,
            "specification_id": browser_result["specification_id"],
            "revision_id": browser_result["revision_id"],
            "revision_hash": browser_result["revision_hash"],
            "package_sha256": browser_result["package_sha256"],
            "injected_browser_failure": injected,
            "provider_unavailable": review_export_result["provider_unavailable"],
            "failed_review_write": review_export_result["failed_review_request"],
            "manual_review": review_export_result["manual_review"],
            "export": review_export_result["export"],
            "stale_revision_binding_refused": True,
            "stage_after_review_export": final_job["stage"],
        }, sort_keys=True))

    @unittest.skipUnless(
        BROWSER_CHROMIUM_PACKAGE.is_file() and shutil.which("node"),

        "Pinned Chromium QA tooling is installed only in the Linux browser-QA job.",
    )
    def test_unavailable_fit_fails_closed_in_authenticated_spec_studio_chromium(self):
        specification = self._create_specification()
        engine = self.server.workspace_api.product_specifications
        env = os.environ.copy()
        env.update({
            "AI_EARN_DASHBOARD_TEST_URL": self.base_url,
            "AI_EARN_DASHBOARD_SESSION": self.owner.session,
            "AI_EARN_DASHBOARD_CSRF": self.owner.csrf,
            "AI_EARN_DASHBOARD_EXPECT_FIT_UNAVAILABLE": "1",
            "AI_EARN_DASHBOARD_SPECIFICATION_ID": specification["id"],
        })
        with patch.object(
            engine,
            "fit_evaluation",
            side_effect=FitEvaluationUnavailable("Synthetic evaluator outage for the fail-closed regression."),
        ):
            completed = subprocess.run(
                ["node", str(BROWSER_DRIVER)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        self.assertEqual(
            completed.returncode,
            0,
            "Unavailable-fit Chromium regression failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_SPEC_FIT_UNAVAILABLE_RESULT="
        result_lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(result_lines), 1, f"Browser result was not reported:\n{completed.stdout}")
        browser_result = json.loads(result_lines[0][len(marker):])
        self.assertEqual(browser_result["specification_id"], specification["id"])
        self.assertEqual(browser_result["fit_unavailable_status"], 409)
        self.assertEqual(browser_result["fit_unavailable_code"], "fit_evaluation_unavailable")
        self.assertGreater(browser_result["acknowledgment_lookup_count"], 0)
        self.assertEqual(browser_result["acknowledgment_write_count"], 0)
        self.assertTrue(browser_result["checkbox_disabled"])
        self.assertTrue(browser_result["button_disabled"])
        self.assertTrue(browser_result["acknowledgment_form_hidden"])
        self.assertEqual(browser_result["external_requests"], [])
        self.assertEqual(browser_result["page_errors"], [])


if __name__ == "__main__":
    unittest.main()
