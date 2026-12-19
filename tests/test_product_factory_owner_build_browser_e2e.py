"""Authenticated Chromium regression for starting a queued factory build in the dashboard."""
from __future__ import annotations

import http.client
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from tests.product_spec_test_utils import approved_specification


ROOT = Path(__file__).resolve().parents[1]
BROWSER_DRIVER = ROOT / "tools" / "browser_qa" / "product_factory_owner_build.mjs"
CHROMIUM_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "@sparticuz" / "chromium" / "package.json"
PUPPETEER_PACKAGE = ROOT / "tools" / "browser_qa" / "node_modules" / "puppeteer-core" / "package.json"
OWNER = "factory_build_owner"
PASSWORD = "SyntheticFactoryBuildOwner!234"
IDEA = (
    "Create a simple service business website for a local bicycle repair shop "
    "with home, services, about, and contact pages. No accounts or payments."
)


class _OwnerHTTPClient:
    def __init__(self, port: int):
        self.port = port
        self.host = f"127.0.0.1:{port}"
        self.session = ""
        self.csrf = ""
        self.counter = 0

    @staticmethod
    def _cookie(headers, name: str) -> str:
        jar = SimpleCookie()
        for key, value in headers:
            if key.lower() == "set-cookie":
                jar.load(value)
        return jar[name].value if name in jar else ""

    def request(self, method: str, path: str, payload=None):
        headers = {"Host": self.host}
        cookies = []
        if self.session:
            cookies.append(f"ai_earn_session={self.session}")
        if self.csrf:
            cookies.append(f"ai_earn_csrf={self.csrf}")
        if cookies:
            headers["Cookie"] = "; ".join(cookies)
        body = None
        if payload is not None:
            body = json.dumps(payload)
            self.counter += 1
            headers.update({
                "Content-Type": "application/json",
                "Origin": "http://" + self.host,
                "X-CSRF-Token": self.csrf,
                "Idempotency-Key": f"factory-build-owner-{self.counter:04d}",
            })
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            response_headers = response.getheaders()
            content_type = response.getheader("Content-Type", "")
            decoded = json.loads(raw) if raw and content_type.startswith("application/json") else raw
            if method == "GET" and path == "/api/v1/csrf":
                self.csrf = self._cookie(response_headers, "ai_earn_csrf")
            if method == "POST" and path == "/api/v1/auth/login" and response.status == 200:
                self.session = self._cookie(response_headers, "ai_earn_session")
            if response.status != 200:
                raise AssertionError(f"HTTP {response.status} for {method} {path}: {decoded}")
            return decoded
        finally:
            connection.close()

    def login(self) -> None:
        self.request("GET", "/api/v1/csrf")
        self.request("POST", "/api/v1/auth/login", {"username": OWNER, "password": PASSWORD})
        if not self.session or not self.csrf:
            raise AssertionError("Local test login did not return its session and CSRF cookies.")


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


class ProductFactoryOwnerBuildBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ai-earn-owner-build-browser-")
        self.addCleanup(self.temp.cleanup)
        self.private = Path(self.temp.name) / "private"
        self.private.mkdir(mode=0o700)

        iterations = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        iterations.start()
        self.addCleanup(iterations.stop)
        self.auth = AuthService(AuthStorage(self.private / "auth.sqlite3"))
        self.auth.register(OWNER, PASSWORD, "Synthetic Factory Build Owner")

        state_path = self.private / "state.sqlite3"
        StateStorage(state_path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_path), f"migrate_to_v{version}")(
                self.private / f"before-v{version}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(state_path)
        self.metrics = DashboardMetrics(self.auth, self.state)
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

        self.owner = _OwnerHTTPClient(self.port)
        self.owner.login()
        product_id = Products(self.auth, self.state).create(
            self.owner.session,
            "Synthetic Bicycle Repair Website",
            "A disposable owner-approved website used to exercise the dashboard build action.",
            "1.0.0",
            0,
            operation_key="owner_build_browser_product",
        )
        self.factory = self.server.workspace_api.product_factory
        engine, self.specification = approved_specification(
            self.auth,
            self.state,
            self.owner.session,
            product_id,
            "website_asset",
            operation_prefix="owner_build_browser",
            idea=IDEA,
            factory=self.factory,
        )
        self.job = engine.queue_factory_job(
            self.owner.session,
            self.specification["id"],
            revision_id=self.specification["revision_id"],
            content_hash=self.specification["content_hash"],
            operation_key="owner_build_browser_queue",
        )

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    @unittest.skipUnless(
        os.name == "posix" and shutil.which("node") and CHROMIUM_PACKAGE.is_file() and PUPPETEER_PACKAGE.is_file(),
        "Pinned Node/Chromium tooling is installed only in the Linux browser-QA environment.",
    )
    def test_owner_confirms_queued_build_from_dashboard_then_opens_review_studio(self) -> None:
        sandbox_ok, reason = _sandbox_preflight()
        if not sandbox_ok:
            self.skipTest(reason + " No successful build is claimed.")

        queued = self.factory.get_job(self.owner.session, self.job["id"])
        self.assertEqual(queued["stage"], "generation_queued")
        self.assertEqual(queued["status"], "queued")
        self.assertFalse(queued["has_package"])

        env = os.environ.copy()
        env.update({
            "AI_EARN_DASHBOARD_TEST_URL": self.base_url,
            "AI_EARN_DASHBOARD_SESSION": self.owner.session,
            "AI_EARN_DASHBOARD_CSRF": self.owner.csrf,
            "AI_EARN_FACTORY_BUILD_JOB_ID": self.job["id"],
            "AI_EARN_FACTORY_BUILD_REVISION_ID": self.specification["revision_id"],
            "AI_EARN_FACTORY_BUILD_REVISION_HASH": self.specification["content_hash"],
        })
        completed = subprocess.run(
            ["node", str(BROWSER_DRIVER)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            "Authenticated dashboard build regression failed.\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}",
        )
        marker = "PRODUCT_FACTORY_OWNER_BUILD_RESULT="
        lines = [line for line in completed.stdout.splitlines() if line.startswith(marker)]
        self.assertEqual(len(lines), 1, f"Browser build result was not reported:\n{completed.stdout}")
        result = json.loads(lines[0][len(marker):])
        print("PRODUCT_FACTORY_OWNER_BUILD_EVIDENCE=" + json.dumps(result, sort_keys=True))

        job = self.factory.get_job(self.owner.session, self.job["id"])
        if result["stage"] == "failed" and job["qa_report"].get("server_passed") is not True:
            unverified = next(
                (item for item in job["qa_report"].get("tests", [])
                 if isinstance(item, dict) and item.get("status") == "unverified"),
                None,
            )
            if unverified:
                self.skipTest(
                    "The owner UI reached the real run endpoint, but the existing server QA sandbox "
                    "could not verify the generated package: "
                    + str(unverified.get("evidence") or unverified.get("failure_details") or "unverified")
                )

        self.assertEqual(result["job_id"], self.job["id"])
        self.assertEqual(result["cancelled_run_requests"], 0)
        self.assertEqual(result["accepted_run_requests"], 1)
        self.assertEqual(result["run_status"], 200)
        self.assertEqual(result["stage"], "quality_review")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["server_qa_passed"], True)
        self.assertEqual(result["package_sha256"], job["qa_report"]["package_sha256"])
        self.assertTrue(result["preview_studio_opened"])
        self.assertTrue(result["preview_is_data_only"])
        self.assertEqual(result["external_requests"], [])
        self.assertEqual(result["page_errors"], [])
        self.assertTrue(job["has_package"])
        self.assertTrue(job["qa_report"]["server_passed"])
        self.assertEqual(job["qa_report"].get("status"), "pending_review")
        self.assertEqual(job["qa_report"].get("browser_gate", {}).get("status"), "not_run")
        self.assertNotEqual(job["stage"], "approved")

        package_bytes, _package_name = self.factory.read_package_bytes(self.owner.session, self.job["id"], verify=True)
        self.assertGreater(len(package_bytes), 0)


if __name__ == "__main__":
    unittest.main()
