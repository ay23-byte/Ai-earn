"""PR 3 tests: Product Factory generation, QA, manifest/archive integrity, retries, and Research freshness."""

from __future__ import annotations

import hashlib
import http.client
from http.cookies import SimpleCookie
import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request
import zipfile
from pathlib import Path

from ai_earn.auth import AccessDenied, AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.product_factory import ProductFactory, ProductFactoryError, validate_xlsx_bytes
from ai_earn.product_research import ProductResearchEngine, ProductResearchError
from ai_earn.product_specifications import ProductSpecificationEngine
from ai_earn.product_workspace import ProductIdeas
from ai_earn.products import Products
from tests.product_spec_test_utils import (
    acknowledge_disclosed_fit,
    approved_factory_job,
    approved_specification,
)
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, _check_integrity


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200) -> None:
        self._body = body
        self._status = status

    def getcode(self) -> int:
        return self._status

    def read(self, _limit: int = -1) -> bytes:
        return self._body

    def close(self) -> None:
        return None


class PR3ProductFactoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        priv = Path(self._tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory
            create_private_directory(priv)
        else:
            priv.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._old_artifacts = os.environ.get("AI_EARN_ARTIFACTS_DIR")
        os.environ["AI_EARN_ARTIFACTS_DIR"] = str(priv / "artifacts")
        self.addCleanup(self._restore_env)

        auth_db = priv / "auth.sqlite3"
        state_db = priv / "state.sqlite3"
        self.auth = AuthService(AuthStorage(auth_db))
        StateStorage(state_db, create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(state_db), f"migrate_to_v{ver}")(
                priv / f"before-v{ver}.sqlite3",
                confirmed=True,
            )
        self.state = StateStorage(state_db)
        self.auth.register("owner1", "StrongPass!1234", "Owner One")
        self.auth.register("owner2", "StrongPass!5678", "Owner Two")

        metrics = DashboardMetrics(self.auth, self.state)
        self.server = EarnOSHTTPServer(
            ("127.0.0.1", 0),
            EarnOSHandler,
            self.auth,
            self.state,
            metrics,
            DASHBOARD_ROOT,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.host = f"127.0.0.1:{self.server.server_port}"

    def _restore_env(self) -> None:
        if self._old_artifacts is None:
            os.environ.pop("AI_EARN_ARTIFACTS_DIR", None)
        else:
            os.environ["AI_EARN_ARTIFACTS_DIR"] = self._old_artifacts

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _http_raw(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        session: str = "",
        csrf: str = "",
    ) -> tuple[int, bytes, list[tuple[str, str]]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            headers: dict[str, str] = {"Host": self.host}
            cookies: list[str] = []
            if session:
                cookies.append(f"ai_earn_session={session}")
            if csrf:
                cookies.append(f"ai_earn_csrf={csrf}")
                headers["X-CSRF-Token"] = csrf
                headers["Origin"] = f"http://{self.host}"
            if cookies:
                headers["Cookie"] = "; ".join(cookies)
            raw = None
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read(), resp.getheaders()
        finally:
            conn.close()

    def _http(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        session: str = "",
        csrf: str = "",
    ) -> tuple[int, dict]:
        status, raw, hdrs = self._http_raw(method, path, body, session=session, csrf=csrf)
        data = json.loads(raw.decode("utf-8"))
        if path == "/api/v1/csrf":
            jar = SimpleCookie()
            for k, v in hdrs:
                if k.lower() == "set-cookie":
                    jar.load(v)
            if "ai_earn_csrf" in jar:
                data.setdefault("_cookies", {})["csrf"] = jar["ai_earn_csrf"].value
        if path == "/api/v1/auth/login":
            jar = SimpleCookie()
            for k, v in hdrs:
                if k.lower() == "set-cookie":
                    jar.load(v)
            if "ai_earn_session" in jar:
                data.setdefault("_cookies", {})["session"] = jar["ai_earn_session"].value
        return status, data

    def _login(self, username: str, password: str) -> tuple[str, str]:
        st, csrf_res = self._http("GET", "/api/v1/csrf")
        self.assertEqual(st, 200)
        csrf = csrf_res["_cookies"]["csrf"]
        st, login_res = self._http(
            "POST",
            "/api/v1/auth/login",
            {"username": username, "password": password},
            csrf=csrf,
        )
        self.assertEqual(st, 200)
        return login_res["_cookies"]["session"], csrf

    def test_factory_all_formats_manifest_verify_and_http_lifecycle(self) -> None:
        s1, c1 = self._login("owner1", "StrongPass!1234")
        s2, c2 = self._login("owner2", "StrongPass!5678")

        st, prod_res = self._http(
            "POST",
            "/api/v1/workspace/products",
            {
                "title": "Consultant Margin Playbook",
                "description": "Operational workbook and toolkit for independent consultants.",
                "version": "1.0.0",
                "price_paise": 149900,
            },
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 201)
        pid = prod_res["data"]["id"]

        # The legacy direct factory route cannot bypass Spec Studio approval.
        st, blocked = self._http(
            "POST",
            "/api/v1/workspace/factory/jobs",
            {"product_id": pid, "product_type": "pdf_ebook", "spec": {"target_customer": "Solo Consultants"}},
            session=s1,
            csrf=c1,
        )
        self.assertEqual(st, 400)
        self.assertIn("unsupported fields", blocked["error"]["message"].lower())

        for ptype in ("pdf_ebook", "spreadsheet_xlsx", "notion_template", "python_tool", "website_asset"):
            with self.subTest(product_type=ptype):
                idea = (
                    "A student management SaaS for schools where students submit coursework and administrators review student submissions."
                    if ptype == "website_asset"
                    else f"A useful {ptype.replace('_', ' ')} for independent consultants to manage recurring client work."
                )
                st, spec_res = self._http(
                    "POST",
                    "/api/v1/workspace/product-specifications",
                    {
                        "idea": idea,
                        "product_type": ptype,
                        "product_id": pid,
                    },
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 201)
                specification = spec_res["data"]["specification"]
                if ptype == "website_asset":
                    self.assertEqual(specification["content"]["product_category"], "Education technology")
                    self.assertEqual(specification["generation"]["verification"], "draft_unverified")
                    self.assertEqual(specification["approval_status"], "pending")
                    self.assertIn("student", specification["content"]["product_name"].casefold())
                    st, edit_res = self._http(
                        "PATCH",
                        f"/api/v1/workspace/product-specifications/{specification['id']}",
                        {
                            "patch": {"description": "Owner-edited student management SaaS specification for coursework review."},
                            "expected_revision_id": specification["revision_id"],
                            "expected_hash": specification["content_hash"],
                        },
                        session=s1,
                        csrf=c1,
                    )
                    self.assertEqual(st, 200, edit_res)
                    specification = edit_res["data"]["specification"]
                    self.assertEqual(specification["content"]["description"], "Owner-edited student management SaaS specification for coursework review.")
                    self.assertEqual(specification["generation"]["mode"], "owner_edit")
                st, approval_res = self._http(
                    "POST",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/approve",
                    {"revision_id": specification["revision_id"], "content_hash": specification["content_hash"], "confirmed": True},
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 200, approval_res)
                # Generation is gated on the owner confirming the disclosed fit.
                st, fit_res = self._http(
                    "GET",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/fit",
                    None,
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 200, fit_res)
                blocking = [
                    {
                        "requirement_id": item["requirement_id"],
                        "status": item["status"],
                        "missing": item["missing"],
                    }
                    for item in fit_res["data"]["fit"]["requirements"]
                    if item["status"] in ("partially_supported", "unsupported")
                ]
                if blocking:
                    st, ack_res = self._http(
                        "POST",
                        f"/api/v1/workspace/product-specifications/{specification['id']}/fit/acknowledge",
                        {
                            "revision_id": fit_res["data"]["fit"]["revision_id"],
                            "content_hash": fit_res["data"]["fit"]["revision_hash"],
                            "blocking_requirements": blocking,
                            "confirmed": True,
                        },
                        session=s1,
                        csrf=c1,
                    )
                    self.assertEqual(st, 201, ack_res)
                st, job_res = self._http(
                    "POST",
                    f"/api/v1/workspace/product-specifications/{specification['id']}/factory-job",
                    {"revision_id": specification["revision_id"], "content_hash": specification["content_hash"]},
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 201, job_res)
                jid = job_res["data"]["id"]

                st, ran_res = self._http(
                    "POST",
                    f"/api/v1/workspace/factory/jobs/{jid}/run",
                    {},
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 200, ran_res)
                qa = ran_res["data"]["job"]["qa_report"]
                if ptype == "python_tool":
                    python_profile = next(
                        item for item in qa["tests"]
                        if item.get("id") == "python_security_profile"
                    )
                    if python_profile["status"] == "unverified":
                        self.assertFalse(qa["server_passed"], qa)
                        self.assertEqual(qa["status"], "failed")
                        st, blocked_approval = self._http(
                            "POST",
                            f"/api/v1/workspace/factory/jobs/{jid}/approve",
                            {},
                            session=s1,
                            csrf=c1,
                        )
                        self.assertEqual(st, 400, blocked_approval)
                        continue
                self.assertEqual(len(qa["checks"]), 6)
                self.assertTrue(all(chk["passed"] for chk in qa["checks"]), qa)
                if ptype == "website_asset":
                    generated_tests = next(
                        item for item in qa["tests"]
                        if item.get("id") == "generated_unit_tests"
                    )
                    if generated_tests["status"] == "unverified":
                        self.assertFalse(qa["server_passed"])
                        self.assertEqual(qa["status"], "failed")
                        st, blocked_approval = self._http(
                            "POST",
                            f"/api/v1/workspace/factory/jobs/{jid}/approve",
                            {},
                            session=s1,
                            csrf=c1,
                        )
                        self.assertEqual(st, 400, blocked_approval)
                        continue
                    self.assertFalse(qa["passed"])
                    self.assertEqual(qa["status"], "pending_browser")
                    st, blocked_approval = self._http(
                        "POST",
                        f"/api/v1/workspace/factory/jobs/{jid}/approve",
                        {},
                        session=s1,
                        csrf=c1,
                    )
                    self.assertEqual(st, 400, blocked_approval)
                    browser_checks = [
                        {"id": "browser_console_errors", "status": "passed", "evidence": "No uncaught preview runtime errors were observed."},
                        {"id": "browser_interactions", "status": "passed", "evidence": "Local required-field and email validation worked; submit made no request."},
                        {"id": "browser_accessibility", "status": "passed", "evidence": "Preview landmarks, heading, labels, keyboard controls, and focus styling passed."},
                        {"id": "browser_responsiveness", "status": "passed", "evidence": "Desktop, tablet, and mobile preview widths had no horizontal overflow."},
                        {"id": "browser_navigation", "status": "passed", "evidence": "All configured data-only preview routes rendered successfully."},
                        {"id": "browser_performance", "status": "passed", "evidence": "Data-only preview checks completed within the 1500 ms client budget."},
                    ]
                    st, browser_res = self._http(
                        "POST",
                        f"/api/v1/workspace/factory/jobs/{jid}/browser-qa",
                        {
                            "checks": browser_checks,
                            "screenshots": [],
                            "observation_source": "sandboxed_data_preview",
                            "specification_revision_id": qa["specification_revision_id"],
                            "specification_revision_hash": qa["specification_revision_hash"],
                            "package_sha256": qa["package_sha256"],
                        },
                        session=s1,
                        csrf=c1,
                    )
                    self.assertEqual(st, 200, browser_res)
                    qa = browser_res["data"]["job"]["qa_report"]
                    browser_qa_path = f"/api/v1/workspace/factory/jobs/{jid}/browser-qa"
                    st, evidence_res = self._http("GET", browser_qa_path, session=s1)
                    self.assertEqual(st, 200, evidence_res)
                    browser_evidence = evidence_res["data"]["evidence"]
                    self.assertEqual(browser_evidence["job_id"], jid)
                    self.assertEqual(browser_evidence["specification_revision_id"], specification["revision_id"])
                    self.assertEqual(browser_evidence["specification_revision_hash"], specification["content_hash"])
                    self.assertEqual(browser_evidence["package_sha256"], qa["package_sha256"])
                    self.assertEqual(
                        [item["id"] for item in browser_evidence["checks"]],
                        [item["id"] for item in browser_checks],
                    )
                    st, foreign_browser_evidence = self._http("GET", browser_qa_path, session=s2)
                    self.assertEqual(st, 404, foreign_browser_evidence)
                self.assertTrue(qa["passed"])
                st, preview_res = self._http(
                    "GET",
                    f"/api/v1/workspace/factory/jobs/{jid}/preview",
                    session=s1,
                )
                self.assertEqual(st, 200, preview_res)
                preview = preview_res["data"]["preview"]
                if ptype == "website_asset":
                    self.assertTrue(preview["product"]["routes"])
                else:
                    static_preview = preview["static_preview_html"]
                    self.assertIn("script-src 'none'", static_preview)
                    self.assertIn("connect-src 'none'", static_preview)
                    self.assertNotRegex(static_preview, r"<(?:script|iframe|object|embed|form)\b")
                    st, foreign_preview = self._http(
                        "GET",
                        f"/api/v1/workspace/factory/jobs/{jid}/preview",
                        session=s2,
                    )
                    self.assertEqual(st, 404, foreign_preview)

                st, ver_res = self._http(
                    "POST",
                    f"/api/v1/workspace/factory/jobs/{jid}/verify",
                    {},
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 200)
                self.assertTrue(ver_res["data"]["verification"]["verified"])

                # Cross-owner verify/approve/download rejected with 404
                st, _ = self._http(
                    "POST",
                    f"/api/v1/workspace/factory/jobs/{jid}/verify",
                    {},
                    session=s2,
                    csrf=c2,
                )
                self.assertEqual(st, 404)
                st, _ = self._http(
                    "POST",
                    f"/api/v1/workspace/factory/jobs/{jid}/approve",
                    {},
                    session=s2,
                    csrf=c2,
                )
                self.assertEqual(st, 404)
                st, _, _ = self._http_raw(
                    "GET",
                    f"/api/v1/workspace/factory/jobs/{jid}/download",
                    session=s2,
                )
                self.assertEqual(st, 404)

                st, app_res = self._http(
                    "POST",
                    f"/api/v1/workspace/factory/jobs/{jid}/approve",
                    {},
                    session=s1,
                    csrf=c1,
                )
                self.assertEqual(st, 200)
                self.assertEqual(app_res["data"]["job"]["stage"], "ready_to_sell")

                st, zip_bytes, _ = self._http_raw(
                    "GET",
                    f"/api/v1/workspace/factory/jobs/{jid}/download",
                    session=s1,
                )
                self.assertEqual(st, 200)
                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                    self.assertIsNone(zf.testzip())
                    archived_names = set(zf.namelist())
                    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
                    self.assertEqual(manifest["manifest_schema_version"], 2)
                    self.assertEqual(manifest["product_type"], ptype)
                    self.assertEqual(manifest["specification_revision"]["sha256"], specification["content_hash"])
                    for required_asset in (
                        "preview.html", "preview.svg", "VERSION_HISTORY.json", "QA_REPORT.md",
                        "QA_REPORT.json", "documentation/PRODUCT_DOCUMENTATION.md", "ATTRIBUTION.md",
                        "LICENSE", "design/brand_tokens.json", "brand/brand_guidelines.md",
                        "business_kit/offer_brief.md", "business_kit/price_and_cost_inputs.csv",
                        "marketing/listing_copy.md", "marketing/seo_metadata.json",
                    ):
                        self.assertIn(required_asset, archived_names)
                    history = json.loads(zf.read("VERSION_HISTORY.json").decode("utf-8"))
                    self.assertEqual(history["current_version"], "1.0.0")
                    if ptype == "pdf_ebook":
                        self.assertIn("deliverables/consultant_margin_playbook_source.md", archived_names)
                    elif ptype == "spreadsheet_xlsx":
                        self.assertIn("deliverables/consultant_margin_playbook.xlsx", archived_names)
                    elif ptype == "notion_template":
                        self.assertIn("deliverables/tasks_database.csv", archived_names)
                    elif ptype == "python_tool":
                        self.assertIn("deliverables/requirements.txt", archived_names)
                        self.assertIn("deliverables/requirements-dev.txt", archived_names)
                        self.assertIn("deliverables/tests/test_tool.py", archived_names)
                    elif ptype == "website_asset":
                        self.assertIn("website_app/app/app_config.json", archived_names)
                        self.assertIn("website_app/app/migrations/0001_initial.sql", archived_names)
                        self.assertIn("website_app/tests/test_generated_application.py", archived_names)
                        app_config = json.loads(zf.read("website_app/app/app_config.json"))
                        self.assertEqual(app_config["id"], "online_course_platform")
                        self.assertEqual(app_config["default_role"], "student")
                        self.assertIn("admin", app_config["roles"])
                        self.assertIn("coursework", app_config["record_kinds"])
                        self.assertIn("/coursework", {page["path"] for page in app_config["pages"]})
                        generated_tests = zf.read("website_app/tests/test_generated_application.py").decode("utf-8")
                        self.assertIn("test_student_management_coursework_is_private_and_admin_reviewable", generated_tests)
                        migration_sql = zf.read("website_app/app/migrations/0001_initial.sql").decode("utf-8")
                        self.assertIn("'coursework'", migration_sql)
                        self.assertIn(b"owner_display_name", zf.read("website_app/app/api.py"))
                        self.assertIn(b"Owner: ", zf.read("website_app/app/static/app.js"))
                    for fname, expected_sha in manifest["files"].items():
                        self.assertEqual(hashlib.sha256(zf.read(fname)).hexdigest(), expected_sha)

    def test_educational_course_payload_flows_into_pdf_and_course_workbook(self) -> None:
        token = self.auth.login("owner1", "StrongPass!1234")
        factory = ProductFactory(self.auth, self.state)
        course_idea = (
            "Create a beginner learning course with structured lessons, practical exercises, "
            "a quiz, answer key, and instructor review for independent consultants."
        )
        for index, product_type in enumerate(("pdf_ebook", "spreadsheet_xlsx"), start=1):
            with self.subTest(product_type=product_type):
                product_id = Products(self.auth, self.state).create(
                    token,
                    f"Course Companion {index}",
                    "An editable learning resource for practical skills.",
                    "1.0.0",
                    0,
                    operation_key=f"pr3_course_product_{index}",
                )
                engine, specification = approved_specification(
                    self.auth,
                    self.state,
                    token,
                    product_id,
                    product_type,
                    operation_prefix=f"pr3_course_spec_{index}",
                    idea=course_idea,
                    factory=factory,
                )
                job = engine.queue_factory_job(
                    token,
                    specification["id"],
                    revision_id=specification["revision_id"],
                    content_hash=specification["content_hash"],
                    operation_key=f"pr3_course_queue_{index}",
                )
                serialized_payload = json.dumps(job["spec"], ensure_ascii=True, separators=(",", ":"))
                self.assertLessEqual(len(serialized_payload), 8000)
                course = job["spec"].get("course")
                self.assertIsInstance(course, dict)
                self.assertTrue(course["enabled"])
                self.assertTrue(course["modules"])
                self.assertEqual(job["spec"]["design_template"], "classroom")

                built = factory.run_job(token, job["id"])
                self.assertEqual(built["stage"], "quality_review", built["error_detail"])
                self.assertTrue(built["qa_report"]["server_passed"], built["qa_report"])
                package_bytes, _package_name = factory.read_package_bytes(token, job["id"], verify=True)
                with zipfile.ZipFile(io.BytesIO(package_bytes), "r") as archive:
                    names = set(archive.namelist())
                    for course_asset in (
                        "deliverables/course/course_outline_and_lesson_plans.md",
                        "deliverables/course/lesson_plans.csv",
                        "deliverables/course/quiz_bank.csv",
                        "deliverables/course/answer_key.md",
                        "deliverables/course/source_and_assumptions.md",
                    ):
                        self.assertIn(course_asset, names)
                    lesson_plan = archive.read("deliverables/course/course_outline_and_lesson_plans.md").decode("utf-8")
                    answer_key = archive.read("deliverables/course/answer_key.md").decode("utf-8")
                    self.assertIn("Draft lesson sequence", lesson_plan)
                    self.assertIn("Knowledge check", lesson_plan)
                    self.assertIn("Correct option", answer_key)
                    if product_type == "pdf_ebook":
                        pdf_name = next(path for path in names if path.endswith(".pdf"))
                        pdf_text = archive.read(pdf_name)
                        self.assertIn(b"Course outline", pdf_text)
                        self.assertIn(b"Knowledge checks", pdf_text)
                        self.assertIn(b"No academic references were generated", pdf_text)
                    else:
                        xlsx_name = next(path for path in names if path.endswith(".xlsx"))
                        workbook_bytes = archive.read(xlsx_name)
                        report = validate_xlsx_bytes(workbook_bytes)
                        self.assertEqual(report["sheets"], 3)
                        with zipfile.ZipFile(io.BytesIO(workbook_bytes), "r") as workbook:
                            self.assertIn(b"Lesson_Tracker", workbook.read("xl/workbook.xml"))
                            self.assertIn(b"Progress_Summary", workbook.read("xl/workbook.xml"))

    def test_python_tool_without_isolated_runner_fails_closed(self) -> None:
        token = self.auth.login("owner1", "StrongPass!1234")
        product_id = Products(self.auth, self.state).create(
            token,
            "Sandbox-Required Utility",
            "A generated Python utility whose tests require isolated execution.",
            "1.0.0",
            0,
            operation_key="pr3_python_unverified_product",
        )
        factory = ProductFactory(self.auth, self.state)
        _engine, specification = approved_specification(
            self.auth,
            self.state,
            token,
            product_id,
            "python_tool",
            operation_prefix="pr3_python_unverified_spec",
            factory=factory,
        )
        job = factory.create_job(
            token,
            product_id=product_id,
            product_type="python_tool",
            specification_id=specification["id"],
            revision_id=specification["revision_id"],
            revision_hash=specification["content_hash"],
            operation_key="pr3_python_unverified_queue",
        )
        import ai_earn.product_qa as product_qa

        original_which = product_qa.shutil.which

        def without_unshare(command: str, *args, **kwargs):
            if command == "unshare":
                return None
            return original_which(command, *args, **kwargs)

        with patch("ai_earn.product_qa.shutil.which", side_effect=without_unshare):
            built = factory.run_job(token, job["id"])
        profile = next(
            item for item in built["qa_report"]["tests"]
            if item.get("id") == "python_security_profile"
        )
        self.assertEqual(profile["status"], "unverified")
        self.assertEqual(built["stage"], "failed")
        self.assertFalse(built["qa_report"]["server_passed"])
        with self.assertRaises(ProductFactoryError):
            factory.approve_job(token, job["id"])
        package_bytes, _package_name = factory.read_package_bytes(token, job["id"])
        with zipfile.ZipFile(io.BytesIO(package_bytes), "r") as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn("deliverables/tests/test_tool.py", archive.namelist())

    def test_retry_uses_approved_generation_metadata_and_keeps_bound_payload(self) -> None:
        token = self.auth.login("owner1", "StrongPass!1234")
        product_id = Products(self.auth, self.state).create(
            token,
            "Generated Planning Guide",
            "An owner-reviewed guide with repeatable work steps.",
            "1.0.0",
            0,
            operation_key="pr3_retry_metadata_product",
        )
        factory = ProductFactory(self.auth, self.state)
        engine = ProductSpecificationEngine(self.auth, self.state, product_factory=factory)
        engine.set_fit_evaluator_from_module()
        engine.set_draft_generator(lambda _token, _prompt: {
            "output": json.dumps({"description": "AI-assisted planning draft; verify each factual statement before use."}),
            "provider_info": {"provider": "unit-test-provider", "model": "unit-test-model"},
        })
        spec = engine.create(
            token,
            idea="Create a practical PDF guide for independent consultants with reviewable workflow examples.",
            product_type="pdf_ebook",
            product_id=product_id,
            operation_key="pr3_retry_metadata_create",
        )
        approved = engine.approve(
            token,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            confirmed=True,
            operation_key="pr3_retry_metadata_approve",
        )
        # The gate requires the disclosed fit to be acknowledged before generating.
        approved = acknowledge_disclosed_fit(
            engine, token, approved, operation_prefix="pr3_retry_metadata"
        )
        job = engine.queue_factory_job(
            token,
            approved["id"],
            revision_id=approved["revision_id"],
            content_hash=approved["content_hash"],
            operation_key="pr3_retry_metadata_queue",
        )
        self.assertEqual(job["spec"]["generation_method"], "model_structured")
        self.assertIn("AI-assisted planning draft", job["spec"]["content_origin"])
        with patch.object(factory, "_build_and_qa_package", side_effect=RuntimeError("transient test failure")):
            with self.assertRaises(ProductFactoryError):
                factory.run_job(token, job["id"])
        self.assertEqual(factory.get_job(token, job["id"])["stage"], "failed")
        recovered = factory.retry_job(token, job["id"])
        self.assertEqual(recovered["stage"], "quality_review")
        self.assertEqual(recovered["spec"], job["spec"])
        self.assertEqual(recovered["attempts"], 2)
        self.assertIn("AI-assisted planning draft", recovered["spec"]["content_origin"])

    def test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package(self) -> None:
        token = self.auth.login("owner1", "StrongPass!1234")
        product_id = Products(self.auth, self.state).create(
            token,
            "Responsive Review Site",
            "A practical website package for independent operators.",
            "1.0.0",
            0,
            operation_key="pr3_repair_product",
        )
        factory = ProductFactory(self.auth, self.state)
        _spec_engine, _specification, job = approved_factory_job(
            self.auth,
            self.state,
            token,
            product_id,
            "website_asset",
            operation_prefix="pr3_repair_factory",
            factory=factory,
        )
        # This test covers repair/retest binding; the OS sandbox itself is integration-tested separately.
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Unit test stub for the generated-app sandbox."),
        ):
            built = factory.run_job(token, job["id"])
        self.assertTrue(built["qa_report"]["server_passed"], built["qa_report"])
        checks = [
            {"id": "browser_console_errors", "status": "passed", "evidence": "No preview runtime errors were observed."},
            {"id": "browser_interactions", "status": "passed", "evidence": "Local form validation completed without network access."},
            {"id": "browser_accessibility", "status": "passed", "evidence": "Preview landmarks, controls, keyboard focus, and focus styling passed."},
            {"id": "browser_responsiveness", "status": "failed", "evidence": "The mobile preview viewport showed horizontal overflow.", "failure_details": "Content exceeded the 390 pixel preview viewport."},
            {"id": "browser_navigation", "status": "passed", "evidence": "All configured data-only preview routes rendered."},
            {"id": "browser_performance", "status": "passed", "evidence": "Preview renderer checks completed within the 1500 ms client budget."},
        ]
        factory.record_browser_qa(token, job["id"], checks=checks)
        proposal = factory.preview_safe_repair(token, job["id"], "responsive_layout")
        self.assertTrue(proposal["allowlisted_recipe"])
        self.assertFalse(proposal["model_output_executed"])
        self.assertIn("@media (max-width: 640px)", proposal["diff"])
        with self.assertRaisesRegex(ProductFactoryError, "diff changed"):
            factory.apply_safe_repair(
                token,
                job["id"],
                check_id="responsive_layout",
                confirmed=True,
                confirmation_sha256="0" * 64,
            )
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Unit test stub for the generated-app sandbox."),
        ):
            repaired = factory.apply_safe_repair(
                token,
                job["id"],
                check_id="responsive_layout",
                confirmed=True,
                confirmation_sha256=proposal["confirmation_sha256"],
            )
        self.assertNotEqual(repaired["qa_report"]["package_sha256"], built["qa_report"]["package_sha256"])
        self.assertTrue(repaired["qa_report"]["server_passed"])
        self.assertFalse(repaired["qa_report"]["passed"])
        self.assertEqual(repaired["qa_report"]["browser_gate"], {"status": "not_run", "passed": None})
        self.assertEqual(repaired["qa_report"]["last_repair"]["retest_status"], "passed")
        self.assertTrue(factory.verify_package(token, job["id"])["verified"])

    def test_specification_edit_accepts_large_patch_body(self) -> None:
        session, csrf = self._login("owner1", "StrongPass!1234")
        status, product_response = self._http(
            "POST",
            "/api/v1/workspace/products",
            {
                "title": "Large Specification Product",
                "description": "A product used to exercise large structured specification patches.",
                "version": "1.0.0",
                "price_paise": 0,
            },
            session=session,
            csrf=csrf,
        )
        self.assertEqual(status, 201, product_response)
        status, create_response = self._http(
            "POST",
            "/api/v1/workspace/product-specifications",
            {
                "idea": "Create a practical planning tool for independent consultants with reports and reusable workflows.",
                "product_type": "website_asset",
                "product_id": product_response["data"]["id"],
            },
            session=session,
            csrf=csrf,
        )
        self.assertEqual(status, 201, create_response)
        specification = create_response["data"]["specification"]
        features = [
            {
                "name": f"Detailed workflow {index}",
                "description": (f"A practical owner-reviewed workflow {index}. " + "x" * 700),
                "priority": "should",
                "requirements": [f"A user completes the testable workflow step {step}. " + "r" * 350 for step in range(5)],
                "included": True,
            }
            for index in range(8)
        ]
        request_body = {
            "patch": {"features": features},
            "expected_revision_id": specification["revision_id"],
            "expected_hash": specification["content_hash"],
        }
        self.assertGreater(len(json.dumps(request_body).encode("utf-8")), 16 * 1024)
        status, patch_response = self._http(
            "PATCH",
            f"/api/v1/workspace/product-specifications/{specification['id']}",
            request_body,
            session=session,
            csrf=csrf,
        )
        self.assertEqual(status, 200, patch_response)
        self.assertEqual(patch_response["data"]["specification"]["revision_number"], 2)
        self.assertEqual(len(patch_response["data"]["specification"]["content"]["features"]), 8)

    def test_factory_failure_modes_corrupt_manifest_mismatch_and_retry(self) -> None:
        tok = self.auth.login("owner1", "StrongPass!1234")
        tok2 = self.auth.login("owner2", "StrongPass!5678")
        prods = Products(self.auth, self.state)
        factory = ProductFactory(self.auth, self.state)
        pid = prods.create(tok, "Ops Toolkit", "Clean practical toolkit.", "1.0.0", 99900, operation_key="pr3_ops_1")

        # 1. Invalid / empty specs rejected cleanly
        with self.assertRaises(ProductFactoryError):
            factory.create_job(tok, product_id=pid, product_type="unknown_fmt", spec={})
        with self.assertRaises(ProductFactoryError):
            factory.create_job(tok, product_id=pid, product_type="pdf_ebook", spec={"chapters": []})
        with self.assertRaises(ProductFactoryError):
            factory.create_job(tok, product_id=pid, product_type="spreadsheet_xlsx", spec={"rows": []})
        with self.assertRaises(ProductFactoryError):
            factory.create_job(tok, product_id=pid, product_type="python_tool", spec={"notes": "x" * 8100})

        # 2. Placeholder leak in PDF chapters & XLSX rows fails QA & marks job failed, then retry recovers
        _spec_engine, _bad_spec, bad_pdf_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "pdf_ebook",
            operation_prefix="pr3_bad_pdf",
            patch={"features": [{
                "name": "Introduction",
                "description": "TODO replace this section before shipping",
                "priority": "must",
                "requirements": ["A user can identify and complete the introductory workflow."],
                "included": True,
            }]},
            factory=factory,
        )
        with self.assertRaises(ProductFactoryError):
            factory.run_job(tok, bad_pdf_job["id"])
        failed = factory.get_job(tok, bad_pdf_job["id"])
        self.assertEqual(failed["stage"], "failed")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("Placeholder", failed["error_detail"])

        # Retries cannot replace the approved content. Correct the specification,
        # approve a new immutable revision, and queue a separate job instead.
        with self.assertRaises(ProductFactoryError):
            factory.retry_job(
                tok,
                bad_pdf_job["id"],
                spec={"chapters": [{"heading": "1. Operating Checklist", "body": "Concrete verified steps for weekly margin tracking."}]},
            )
        _clean_engine, _clean_spec, clean_pdf_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "pdf_ebook",
            operation_prefix="pr3_clean_pdf",
            factory=factory,
        )
        recovered = factory.run_job(tok, clean_pdf_job["id"])
        self.assertEqual(recovered["stage"], "quality_review")
        self.assertEqual(recovered["attempts"], 1)
        self.assertTrue(recovered["qa_report"]["passed"])

        # A malicious secret-shaped owner value must still be caught by package QA.
        fake_secret = "sk-" + "1234567890" * 3
        _secret_engine, _secret_spec, secret_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "website_asset",
            operation_prefix="pr3_secret_target",
            patch={"target_customers": [fake_secret]},
            factory=factory,
        )
        with self.assertRaises(ProductFactoryError):
            factory.run_job(tok, secret_job["id"])
        self.assertEqual(factory.get_job(tok, secret_job["id"])["stage"], "failed")

        # Bounded retry limit prevents infinite retries
        for _ in range(4):
            with self.assertRaises(ProductFactoryError):
                factory.retry_job(tok, secret_job["id"])
        with self.assertRaises(ProductFactoryError) as max_exc:
            factory.retry_job(tok, secret_job["id"])
        self.assertIn("Maximum retry attempts", str(max_exc.exception))

        # 3. Archive / Manifest integrity failure modes
        _clean_engine, _clean_spec, clean_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "notion_template",
            operation_prefix="pr3_manifest_clean",
            factory=factory,
        )
        ran = factory.run_job(tok, clean_job["id"])
        pkg_path = Path(ran["package_path"])
        orig_bytes = pkg_path.read_bytes()

        # Cross-owner verify blocked
        with self.assertRaises(AccessDenied):
            factory.verify_package(tok2, clean_job["id"])

        # Tamper 1: extra unlisted file added inside ZIP -> package_sha256 & manifest mismatch caught
        buf_extra = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(orig_bytes), "r") as zin, zipfile.ZipFile(buf_extra, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("unexpected_extra.txt", b"surprise")
        pkg_path.write_bytes(buf_extra.getvalue())
        with self.assertRaises(ProductFactoryError):
            factory.verify_package(tok, clean_job["id"])
        with self.assertRaises(ProductFactoryError):
            factory.approve_job(tok, clean_job["id"])
        with self.assertRaises(ProductFactoryError):
            factory.read_package_bytes(tok, clean_job["id"])

        # Tamper 2: manifest checksum mismatch even when package_sha256 in DB matches
        buf_mismatch = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(orig_bytes), "r") as zin, zipfile.ZipFile(buf_mismatch, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "README.md":
                    data = b"Tampered README content"
                zout.writestr(item, data)
        tampered_bytes = buf_mismatch.getvalue()
        pkg_path.write_bytes(tampered_bytes)
        with self.state.transaction() as conn:
            qa_mod = dict(ran["qa_report"])
            qa_mod["package_sha256"] = hashlib.sha256(tampered_bytes).hexdigest()
            conn.execute("UPDATE product_jobs SET qa_report_json=? WHERE id=?", (json.dumps(qa_mod), clean_job["id"]))
        with self.assertRaises(ProductFactoryError) as mm_exc:
            factory.verify_package(tok, clean_job["id"])
        self.assertIn("Checksum mismatch", str(mm_exc.exception))

        # Tamper 3: duplicate ZIP entry
        buf_dup = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(orig_bytes), "r") as zin, zipfile.ZipFile(buf_dup, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("README.md", zin.read("README.md"))
        dup_bytes = buf_dup.getvalue()
        pkg_path.write_bytes(dup_bytes)
        with self.state.transaction() as conn:
            qa_mod = dict(ran["qa_report"])
            qa_mod["package_sha256"] = hashlib.sha256(dup_bytes).hexdigest()
            conn.execute("UPDATE product_jobs SET qa_report_json=? WHERE id=?", (json.dumps(qa_mod), clean_job["id"]))
        with self.assertRaises(ProductFactoryError) as dup_exc:
            factory.verify_package(tok, clean_job["id"])
        self.assertIn("duplicate", str(dup_exc.exception))

        # Tamper 4: corrupt non-ZIP bytes & missing file on disk
        pkg_path.write_bytes(b"NOT_A_ZIP_FILE")
        with self.state.transaction() as conn:
            qa_mod = dict(ran["qa_report"])
            qa_mod["package_sha256"] = hashlib.sha256(b"NOT_A_ZIP_FILE").hexdigest()
            conn.execute("UPDATE product_jobs SET qa_report_json=? WHERE id=?", (json.dumps(qa_mod), clean_job["id"]))
        with self.assertRaises(ProductFactoryError):
            factory.verify_package(tok, clean_job["id"])

        pkg_path.unlink()
        with self.assertRaises(ProductFactoryError):
            factory.verify_package(tok, clean_job["id"])

        # Restore original clean archive and verify approval succeeds
        pkg_path.write_bytes(orig_bytes)
        with self.state.transaction() as conn:
            conn.execute("UPDATE product_jobs SET qa_report_json=? WHERE id=?", (json.dumps(ran["qa_report"]), clean_job["id"]))
        approved = factory.approve_job(tok, clean_job["id"])
        self.assertEqual(approved["stage"], "ready_to_sell")

        with self.state.transaction() as conn:
            _check_integrity(conn)

    def test_research_freshness_malformed_responses_and_http_routes(self) -> None:
        tok = self.auth.login("owner1", "StrongPass!1234")
        ideas = ProductIdeas(self.auth, self.state)
        idea_id = ideas.create(tok, "Invoice Reconciliation Pack", "Automated SQLite & CSV export pack", operation_key="pr3_idea_1")

        # Malformed HTTP responses (binary garbage, non-JSON GitHub response, HTTP 500)
        def flaky_opener(req: urllib.request.Request, timeout: int = 10) -> _FakeResp:
            url = req.full_url
            if "api.github.com" in url:
                return _FakeResp(b"<html>502 Bad Gateway</html>", 200)
            if "broken.example" in url:
                return _FakeResp(b"error", 500)
            if "empty.example" in url:
                return _FakeResp(b"", 200)
            return _FakeResp(b"\xff\xfe<title>Valid Demand Signal</title>", 200)

        pr = ProductResearchEngine(self.auth, self.state, opener=flaky_opener)
        rep = pr.create_report(
            tok,
            idea_id=idea_id,
            customer_problem="Consultants lose hours reconciling bank CSVs",
            target_buyer="Independent consultants",
            evidence_urls=["https://good.example/thread", "https://broken.example/500", "https://empty.example/empty"],
            competitor_query="csv bank reconciliation",
        )
        self.assertEqual(rep["verification"], "evidence_checked")
        self.assertEqual(rep["freshness_status"], "fresh")
        self.assertFalse(rep["stale_evidence"])
        self.assertIsNotNone(rep["evidence_age_seconds"])
        self.assertEqual(len(rep["score_breakdown"]["competitor_signals"]), 0)

        # Freshness helper & factory require_fresh_research gate
        fresh_check = pr.check_freshness(tok, rep["id"])
        self.assertTrue(fresh_check["fresh"])
        self.assertEqual(fresh_check["freshness_status"], "fresh")

        # Simulate evidence older than 14 days
        old_ts = int(time.time()) - (15 * 86400)
        bd = dict(rep["score_breakdown"])
        for chk in bd["evidence_checks"]:
            chk["checked_at"] = old_ts
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE product_research_reports SET score_breakdown_json=? WHERE id=?",
                (json.dumps(bd), rep["id"]),
            )
        stale_rep = pr.get_report(tok, rep["id"])
        self.assertTrue(stale_rep["stale_evidence"])
        self.assertEqual(stale_rep["freshness_status"], "stale")
        self.assertFalse(pr.check_freshness(tok, rep["id"])["fresh"])

        # Stale evidence remains explicitly visible and must not be represented
        # as a current market fact in the linked specification.
        prods = Products(self.auth, self.state)
        pid = prods.create(tok, "Freshness Gated Pack", "Backed by source observations", "1.0.0", 79900, operation_key="pr3_fresh_prod")
        factory = ProductFactory(self.auth, self.state)
        _stale_engine, stale_spec, _stale_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "pdf_ebook",
            operation_prefix="pr3_stale_evidence",
            idea_id=idea_id,
            research_report_id=rep["id"],
            research_engine=pr,
            factory=factory,
        )
        self.assertTrue(any("older than 14 days" in warning for warning in stale_spec["validation"]["warnings"]))
        self.assertTrue(stale_spec["validation"]["can_approve"])
        self.assertEqual(stale_spec["content"]["market_research"]["verified_facts"][0]["checked_at"], old_ts)

        # Refreshing the report produces a new approved specification with fresh observations.
        refreshed = pr.verify_report_evidence(tok, rep["id"])
        self.assertEqual(refreshed["freshness_status"], "fresh")
        _fresh_engine, fresh_spec, fresh_job = approved_factory_job(
            self.auth,
            self.state,
            tok,
            pid,
            "pdf_ebook",
            operation_prefix="pr3_fresh_evidence",
            idea_id=idea_id,
            research_report_id=rep["id"],
            research_engine=pr,
            factory=factory,
        )
        self.assertEqual(fresh_job["idea_id"], idea_id)
        self.assertFalse(any("older than 14 days" in warning for warning in fresh_spec["validation"]["warnings"]))

        # HTTP routes: idea_id filter, freshness endpoint, audit events, and dashboard JS wiring
        s1, _ = self._login("owner1", "StrongPass!1234")
        s2, _ = self._login("owner2", "StrongPass!5678")

        st, filtered = self._http("GET", f"/api/v1/workspace/product-research?idea_id={idea_id}", session=s1)
        self.assertEqual(st, 200)
        self.assertEqual(len(filtered["data"]["items"]), 1)

        st, fresh_http = self._http("GET", f"/api/v1/workspace/product-research/{rep['id']}/freshness", session=s1)
        self.assertEqual(st, 200)
        self.assertTrue(fresh_http["data"]["freshness"]["fresh"])

        st, _ = self._http("GET", f"/api/v1/workspace/product-research/{rep['id']}/freshness", session=s2)
        self.assertEqual(st, 404)

        with self.assertRaises(ProductResearchError):
            pr.check_freshness(tok, rep["id"], max_age_seconds=0)

        st, audit_res = self._http("GET", "/api/v1/workspace/audit?limit=100", session=s1)
        self.assertEqual(st, 200)
        events = {item["event"] for item in audit_res["data"]["items"]}
        self.assertIn("product_research_created", events)
        self.assertIn("product_research_verified", events)
        self.assertIn("factory_job_created", events)

        app_js = (Path(__file__).resolve().parents[1] / "dashboard" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Verify ZIP", app_js)
        self.assertIn("freshness_status", app_js)
        self.assertIn('data-job-act="run"', app_js)
        self.assertIn('j.stage === "generation_queued" && j.status === "queued" && j.has_package === false', app_js)
        self.assertIn("window.confirm(confirmation)", app_js)
        self.assertIn('encodeURIComponent(jobId) + "/run"', app_js)
        self.assertIn("PREVIEW BROWSER QA NOT RUN", app_js)
        self.assertNotIn('data-job-act="retry"', app_js)
        spec_js = (Path(__file__).resolve().parents[1] / "dashboard" / "product-specifications.js").read_text(encoding="utf-8")
        self.assertIn("specFactoryQueueButton", spec_js)
        self.assertIn('"factory-job"', spec_js)
        self.assertIn("design_template:", spec_js)
        self.assertIn('brand_identity:', spec_js)
        self.assertIn("specDesignTemplate", spec_js)
        self.assertIn('setAttribute("sandbox", "")', app_js)
        app_html = (Path(__file__).resolve().parents[1] / "dashboard" / "app.html").read_text(encoding="utf-8")
        for field_id in ("specBrandName", "specCreatorName", "specBrandPrimary", "specBrandAccent", "specBrandLicense"):
            self.assertIn(f'id="{field_id}"', app_html)

    def test_workspace_confirmation_and_research_flags_require_json_booleans(self) -> None:
        session, csrf = self._login("owner1", "StrongPass!1234")
        invalid_values = ("false", 0, None)

        with patch.object(self.server.workspace_api.product_research, "create_report") as create_report:
            for value in invalid_values:
                status, body = self._http(
                    "POST",
                    "/api/v1/workspace/product-research",
                    {
                        "customer_problem": "Schools need to review coursework submissions.",
                        "target_buyer": "Schools",
                        "verify_evidence": value,
                    },
                    session=session,
                    csrf=csrf,
                )
                self.assertEqual(status, 400, body)
                self.assertIn("verify_evidence must be a boolean", body["error"]["message"])
            create_report.assert_not_called()

        listing_id = "b" * 32
        with patch.object(self.server.workspace_api.marketplace, "approve_and_publish") as publish:
            for field, value in (("confirm_publish", "false"), ("publish_active", "false"), ("confirm_publish", 1)):
                status, body = self._http(
                    "POST",
                    f"/api/v1/workspace/marketplace/listings/{listing_id}/publish",
                    {field: value},
                    session=session,
                    csrf=csrf,
                )
                self.assertEqual(status, 400, body)
                self.assertIn("must be a boolean", body["error"]["message"])
            publish.assert_not_called()

        with patch.object(self.server.workspace_api.marketplace, "record_manual_publication") as confirm_manual:
            for value in invalid_values:
                status, body = self._http(
                    "POST",
                    f"/api/v1/workspace/marketplace/listings/{listing_id}/confirm-manual",
                    {"external_url": "https://example.test/listing", "verify_url": value},
                    session=session,
                    csrf=csrf,
                )
                self.assertEqual(status, 400, body)
                self.assertIn("verify_url must be a boolean", body["error"]["message"])
            confirm_manual.assert_not_called()

        with patch.object(self.server.workspace_api.intel, "import_manual_url") as import_url:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/intel/import-url",
                {"title": "Synthetic opportunity", "source_url": "https://example.test/item", "allow_title_duplicate": "false"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("allow_title_duplicate must be a boolean", body["error"]["message"])
            import_url.assert_not_called()

        with patch.object(self.server.workspace_api.opp_agent, "prepare_application_draft") as prepare_draft:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/opp-agent/draft",
                {"opportunity_id": "a" * 32, "allow_multiple": "false"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("allow_multiple must be a boolean", body["error"]["message"])
            prepare_draft.assert_not_called()

        with patch.object(self.server.workspace_api.settlement, "reconcile_statement") as reconcile:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/settlement/reconcile",
                {"csv_text": "", "allow_fx_adjustment": "false"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("allow_fx_adjustment must be a boolean", body["error"]["message"])
            reconcile.assert_not_called()

        with patch.object(self.server.workspace_api.orchestrator, "run_scheduled_cycle") as cycle:
            for field in ("sync_sources", "force_sync"):
                status, body = self._http(
                    "POST",
                    "/api/v1/workspace/agents/cycle",
                    {field: "false"},
                    session=session,
                    csrf=csrf,
                )
                self.assertEqual(status, 400, body)
                self.assertIn(f"{field} must be a boolean", body["error"]["message"])
            cycle.assert_not_called()

        with patch.object(self.server.workspace_api.orchestrator, "set_emergency_stop") as emergency_stop:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/agents/emergency-stop",
                {"paused": "false"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("paused must be a boolean", body["error"]["message"])
            emergency_stop.assert_not_called()

        with patch.object(self.server.workspace_api.orchestrator, "retry_run") as retry_run:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/agents/runs/" + "c" * 32 + "/retry",
                {"allow_permanent": "false"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("allow_permanent must be a boolean", body["error"]["message"])
            retry_run.assert_not_called()

        with patch.object(self.server.workspace_api.product_specifications, "approve") as approve_spec:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/product-specifications/" + "d" * 32 + "/approve",
                {"revision_id": "e" * 32, "content_hash": "f" * 64, "confirmed": "true"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("confirmed must be a boolean", body["error"]["message"])
            approve_spec.assert_not_called()

        with patch.object(self.server.workspace_api.deployments, "approve_release") as approve_release:
            status, body = self._http(
                "POST",
                "/api/v1/workspace/deployments/releases/" + "1" * 32 + "/approve",
                {"confirmed": "true"},
                session=session,
                csrf=csrf,
            )
            self.assertEqual(status, 400, body)
            self.assertIn("confirmed must be a boolean", body["error"]["message"])
            approve_release.assert_not_called()

    def test_factory_browser_qa_persists_exact_job_revision_and_package_binding(self) -> None:
        owner, _owner_csrf = self._login("owner1", "StrongPass!1234")
        other_owner, _other_csrf = self._login("owner2", "StrongPass!5678")
        api = self.server.workspace_api
        factory = api.product_factory
        product_id = api.products.create(
            owner,
            "Synthetic Browser Evidence Site",
            "A disposable product used only to verify browser evidence binding.",
            "1.0.0",
            0,
            operation_key="pr3_browser_evidence_product",
        )
        _engine, _specification, job = approved_factory_job(
            self.auth,
            self.state,
            owner,
            product_id,
            "website_asset",
            operation_prefix="pr3_browser_evidence",
            factory=factory,
        )
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Synthetic local test-suite result; no generated app was run."),
        ):
            built = factory.run_job(owner, job["id"])
        self.assertTrue(built["qa_report"]["server_passed"], built["qa_report"])
        preview = factory.preview_job(owner, job["id"])
        binding = {
            "specification_revision_id": preview["specification_revision_id"],
            "specification_revision_hash": preview["specification_revision_hash"],
            "package_sha256": preview["qa_report"]["package_sha256"],
        }
        download_status, downloaded_bytes, _download_name = api.factory_package_zip(owner, job["id"])
        self.assertEqual(download_status, 200, downloaded_bytes)
        self.assertIsInstance(downloaded_bytes, bytes)
        self.assertEqual(hashlib.sha256(downloaded_bytes).hexdigest(), binding["package_sha256"])
        with zipfile.ZipFile(io.BytesIO(downloaded_bytes), "r") as archive:
            manifest = json.loads(archive.read("MANIFEST.json").decode("utf-8"))
        self.assertEqual(manifest["specification_revision"], {
            "id": binding["specification_revision_id"],
            "sha256": binding["specification_revision_hash"],
        })
        with patch.object(factory._artifact_store, "get_bytes", side_effect=[downloaded_bytes, downloaded_bytes + b"tampered"]):
            with self.assertRaisesRegex(ProductFactoryError, "Returned package bytes.*SHA-256"):
                factory.read_package_bytes(owner, job["id"], verify=True)

        with self.state.transaction() as conn:
            qa_row = conn.execute(
                "SELECT qa_report_json FROM product_jobs WHERE id=? AND owner_id=?",
                (job["id"], self.auth.profile(owner)["id"]),
            ).fetchone()
        self.assertIsNotNone(qa_row)
        original_qa_json = qa_row["qa_report_json"]
        original_qa = json.loads(original_qa_json)
        for field in ("specification_revision_id", "specification_revision_hash"):
            stale_value = "0" * len(str(original_qa[field]))
            if stale_value == original_qa[field]:
                stale_value = "1" * len(stale_value)
            with self.subTest(stale_package_export_binding=field):
                with self.state.transaction() as conn:
                    conn.execute(
                        "UPDATE product_jobs SET qa_report_json=? WHERE id=? AND owner_id=?",
                        (json.dumps({**original_qa, field: stale_value}, separators=(",", ":")), job["id"], self.auth.profile(owner)["id"]),
                    )
                try:
                    stale_status, stale_body, _stale_name = api.factory_package_zip(owner, job["id"])
                finally:
                    with self.state.transaction() as conn:
                        conn.execute(
                            "UPDATE product_jobs SET qa_report_json=? WHERE id=? AND owner_id=?",
                            (original_qa_json, job["id"], self.auth.profile(owner)["id"]),
                        )
                self.assertEqual(stale_status, 400, stale_body)
                self.assertEqual(stale_body.get("error", {}).get("code"), "domain_validation")
                self.assertIn("revision", stale_body.get("error", {}).get("message", "").lower())
                self.assertIn("binding", stale_body.get("error", {}).get("message", "").lower())

        checks = [
            {"id": "browser_console_errors", "status": "passed", "evidence": "Synthetic fixture: no console errors."},
            {"id": "browser_interactions", "status": "passed", "evidence": "Synthetic fixture: local form state checks passed."},
            {"id": "browser_accessibility", "status": "passed", "evidence": "Synthetic fixture: preview labels and keyboard focus passed."},
            {"id": "browser_responsiveness", "status": "passed", "evidence": "Synthetic fixture: configured viewport widths had no overflow."},
            {"id": "browser_navigation", "status": "passed", "evidence": "Synthetic fixture: configured local routes rendered."},
            {"id": "browser_performance", "status": "passed", "evidence": "Synthetic fixture: preview timing remained within budget."},
        ]
        path = f"/api/v1/workspace/factory/jobs/{job['id']}/browser-qa"
        status, empty = api.dispatch("GET", path, owner)
        self.assertEqual(status, 200, empty)
        self.assertIsNone(empty["data"]["evidence"])

        status, missing_binding = api.dispatch(
            "POST",
            path,
            owner,
            {"checks": checks},
            operation_key="pr3_browser_evidence_missing",
        )
        self.assertEqual(status, 400, missing_binding)
        self.assertIn("package digest are required", missing_binding["error"]["message"])

        status, missing_source = api.dispatch(
            "POST",
            path,
            owner,
            {"checks": checks, **binding},
            operation_key="pr3_browser_evidence_missing_source",
        )
        self.assertEqual(status, 400, missing_source)
        self.assertIn("observation_source", missing_source["error"]["message"])
        status, unknown_source = api.dispatch(
            "POST",
            path,
            owner,
            {"checks": checks, **binding, "observation_source": "external_browser_attestation"},
            operation_key="pr3_browser_evidence_unknown_source",
        )
        self.assertEqual(status, 400, unknown_source)
        status, mismatched_source = api.dispatch(
            "POST",
            path,
            owner,
            {"checks": checks, **binding, "observation_source": "manual_owner_review"},
            operation_key="pr3_browser_evidence_mismatched_source",
        )
        self.assertEqual(status, 400, mismatched_source)

        stale_values = {}
        for field in ("specification_revision_id", "specification_revision_hash", "package_sha256"):
            candidate = "0" * len(binding[field])
            stale_values[field] = candidate if candidate != binding[field] else "1" * len(binding[field])
        for field, stale_value in stale_values.items():
            with self.subTest(stale_binding=field):
                stale_binding = {**binding, field: stale_value}
                status, stale = api.dispatch(
                    "POST",
                    path,
                    owner,
                    {"checks": checks, **stale_binding, "observation_source": "sandboxed_data_preview"},
                    operation_key=f"pr3_browser_evidence_stale_{field}",
                )
                self.assertEqual(status, 400, stale)
                status, still_empty = api.dispatch("GET", path, owner)
                self.assertEqual(status, 200, still_empty)
                self.assertIsNone(still_empty["data"]["evidence"])
        stale_digest = stale_values["package_sha256"]

        status, saved = api.dispatch(
            "POST",
            path,
            owner,
            {"checks": checks, **binding, "observation_source": "sandboxed_data_preview"},
            operation_key="pr3_browser_evidence_write",
        )
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["data"]["job"]["id"], job["id"])

        # A fresh API/service instance reads the JSON persisted on the job row.
        restarted_api = type(api)(self.auth, self.state)
        status, readback = restarted_api.dispatch("GET", path, owner)
        self.assertEqual(status, 200, readback)
        evidence = readback["data"]["evidence"]
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["job_id"], job["id"])
        self.assertEqual(evidence["specification_revision_id"], binding["specification_revision_id"])
        self.assertEqual(evidence["specification_revision_hash"], binding["specification_revision_hash"])
        self.assertEqual(evidence["package_sha256"], binding["package_sha256"])
        self.assertEqual(evidence["browser_review"]["job_id"], job["id"])
        self.assertEqual(
            evidence["browser_review"]["specification_revision_id"],
            binding["specification_revision_id"],
        )
        self.assertEqual(
            evidence["browser_review"]["specification_revision_hash"],
            binding["specification_revision_hash"],
        )
        self.assertEqual(evidence["browser_review"]["package_sha256"], binding["package_sha256"])
        self.assertEqual(evidence["browser_review"]["observation_source"], "sandboxed_data_preview")
        self.assertIn("owner-claimed", evidence["browser_review"]["evidence_note"].lower())
        self.assertIn("does not independently attest", evidence["browser_review"]["evidence_note"].lower())
        self.assertEqual(
            [
                (item["id"], item["status"], item["evidence"], item.get("failure_details", ""))
                for item in evidence["checks"]
            ],
            [
                (item["id"], item["status"], item["evidence"], item.get("failure_details", ""))
                for item in checks
            ],
        )
        stale_replacement = {
            "checks": [{**checks[0], "evidence": "Synthetic stale digest must not replace this saved observation."}],
            **binding,
            "package_sha256": stale_digest,
            "observation_source": "sandboxed_data_preview",
        }
        status, stale_update = restarted_api.dispatch(
            "POST",
            path,
            owner,
            stale_replacement,
            operation_key="pr3_browser_evidence_stale_update",
        )
        self.assertEqual(status, 400, stale_update)
        status, after_stale_update = restarted_api.dispatch("GET", path, owner)
        self.assertEqual(status, 200, after_stale_update)
        self.assertEqual(after_stale_update["data"]["evidence"], evidence)

        status, foreign_read = restarted_api.dispatch("GET", path, other_owner)
        self.assertEqual(status, 404, foreign_read)
        status, foreign_write = restarted_api.dispatch(
            "POST",
            path,
            other_owner,
            {"checks": checks, **binding, "observation_source": "sandboxed_data_preview"},
            operation_key="pr3_browser_evidence_foreign",
        )
        self.assertEqual(status, 404, foreign_write)
        status, final_readback = restarted_api.dispatch("GET", path, owner)
        self.assertEqual(status, 200, final_readback)
        self.assertEqual(final_readback["data"]["evidence"], evidence)
