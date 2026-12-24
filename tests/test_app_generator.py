"""Build, package, launch, and exercise generated website/SaaS projects."""
from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile

from ai_earn.app_generator import ApplicationGenerator, TEMPLATES
from ai_earn.app_generator.selection import build_application_config
from ai_earn.product_factory import ProductFactory


_TEMPLATE_CASES = {
    "business_website": {"product_category": "Business website"},
    "professional_portfolio": {"product_category": "Professional portfolio"},
    "saas_landing_page": {"product_category": "SaaS landing page"},
    "admin_dashboard": {"product_category": "Admin dashboard"},
    "online_course_platform": {"product_category": "Online course platform"},
    "ecommerce_storefront": {"product_category": "E-commerce storefront"},
    "customer_portal": {"product_category": "Customer portal"},
    "subscription_saas": {"product_category": "Subscription SaaS"},
}


def _spec(template_id: str) -> dict:
    return {
        "template_id": template_id,
        "title": f"Generated {template_id.replace('_', ' ').title()}",
        "description": "A functional generated application for a realistic first-release customer workflow.",
        "customer_problem": "People need a dependable way to complete and review their work.",
        "target_customers": ["Independent teams"],
        "features": [
            {"name": "Task workspace", "description": "Save and review task records with clear validation.", "included": True},
            {"name": "Accessible navigation", "description": "Navigate the application by keyboard or touch.", "included": True},
        ],
        "technology_recommendations": {
            "frontend": "HTML and CSS",
            "backend": "Python WSGI",
            "database": "SQLite",
            "hosting": "Local staging",
        },
    }


def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class ApplicationGeneratorTests(unittest.TestCase):
    def test_all_allowlisted_templates_build_complete_projects(self):
        self.assertEqual(set(TEMPLATES), set(_TEMPLATE_CASES))
        generator = ApplicationGenerator()
        for template_id in TEMPLATES:
            with self.subTest(template=template_id):
                project = generator.generate(_spec(template_id))
                self.assertEqual(project.template_id, template_id)
                self.assertLessEqual(project.total_bytes, 2 * 1024 * 1024)
                self.assertIn("app/migrations/0001_initial.sql", project.files)
                self.assertIn("app/api.py", project.files)
                self.assertIn("app/security.py", project.files)
                self.assertIn("app/static/app.js", project.files)
                self.assertIn("tests/test_generated_application.py", project.files)
                self.assertIn(b"python -m unittest discover", project.files["README.md"])
                self.assertNotIn(b"sk-", project.files[".env.example"])
                manifest = json.loads(project.files["product-manifest.json"])
                self.assertEqual(manifest["template_id"], template_id)
                with zipfile.ZipFile(__import__("io").BytesIO(project.to_zip())) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertIn("README.md", archive.namelist())
                    self.assertIn("app/server.py", archive.namelist())

    def test_template_selection_uses_supported_categories_and_rejects_unknown_id(self):
        for template_id, category in _TEMPLATE_CASES.items():
            with self.subTest(template=template_id):
                config = build_application_config({**_spec(template_id), "template_id": "unsupported", **category})
                self.assertEqual(config["id"], template_id)
        fallback = ApplicationGenerator().generate({"template_id": "../../execute", "title": "Unsafe"})
        self.assertEqual(fallback.template_id, "business_website")
        owner_scoped = ApplicationGenerator().generate({
            "title": "Private Owner Workspace",
            "acceptance_criteria": ["A signed-in owner cannot access another owner's private records."],
        })
        self.assertEqual(owner_scoped.template_id, "customer_portal")

    def test_student_management_brief_selects_coursework_saas_template(self):
        specification = {
            "title": "Student Management SaaS",
            "description": "A platform where students submit coursework and administrators manage student accounts.",
            "customer_problem": "Schools need to manage student records and review coursework.",
            "product_category": "Education platform",
            "target_customers": ["Schools"],
            "features": [
                {"name": "Coursework submissions", "description": "Students submit work for administrator review.", "included": True},
            ],
            "user_roles": [
                {"name": "student", "description": "Submit and review own coursework."},
                {"name": "admin", "description": "Review coursework and manage student accounts."},
            ],
            "acceptance_criteria": [
                "Students can access only their own private records.",
                "Administrators can review student coursework submissions.",
            ],
        }
        config = build_application_config(specification)
        self.assertEqual(config["id"], "online_course_platform")
        natural_language_spec = {**specification, "product_category": "General SaaS"}
        self.assertEqual(build_application_config(natural_language_spec)["id"], "online_course_platform")
        school_portal_brief = {
            "title": "School Portal",
            "product_category": "General SaaS",
            "description": "A private campus workspace for learners and teachers.",
            "user_roles": [{"name": "student"}, {"name": "teacher"}],
            "features": [{"name": "Coursework submissions", "description": "Learners submit work for review."}],
        }
        self.assertEqual(build_application_config(school_portal_brief)["id"], "online_course_platform")
        self.assertEqual(build_application_config({"product_category": "Education technology"})["id"], "online_course_platform")
        self.assertEqual(config["default_role"], "student")
        self.assertIn("student", config["roles"])
        self.assertIn("admin", config["roles"])
        self.assertIn("coursework", config["record_kinds"])
        self.assertIn("/coursework", {page["path"] for page in config["pages"]})

        project = ApplicationGenerator().generate(specification)
        manifest = json.loads(project.files["product-manifest.json"])
        self.assertEqual(manifest["template_id"], "online_course_platform")
        self.assertIn(b"coursework", project.files["app/app_config.json"])
        self.assertIn(b"test_student_management_coursework_is_private_and_admin_reviewable", project.files["tests/test_generated_application.py"])
        with zipfile.ZipFile(__import__("io").BytesIO(project.to_zip())) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn("app/migrations/0001_initial.sql", archive.namelist())
            self.assertIn("tests/test_generated_application.py", archive.namelist())

    def test_generated_projects_build_launch_and_run_behavior_tests(self):
        for template_id in TEMPLATES:
            with self.subTest(template=template_id), tempfile.TemporaryDirectory(prefix="ai-earn-generated-") as tmp:
                project = ApplicationGenerator().generate(_spec(template_id))
                archive_path = Path(tmp) / "project.zip"
                archive_path.write_bytes(project.to_zip())
                project_dir = Path(tmp) / "project"
                project_dir.mkdir()
                with zipfile.ZipFile(archive_path) as archive:
                    archive.extractall(project_dir)

                env = os.environ.copy()
                env.update({
                    "APP_ENV": "test",
                    "APP_HOST": "127.0.0.1",
                    "APP_PORT": "8000",
                    "ALLOW_SIGNUP": "true",
                    "COOKIE_SECURE": "false",
                    "DATABASE_PATH": str(Path(tmp) / "application.sqlite3"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                })
                build = subprocess.run(
                    [sys.executable, "-m", "compileall", "-q", "app.py", "app", "tests"],
                    cwd=project_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
                generated_tests = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                    cwd=project_dir,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertEqual(generated_tests.returncode, 0, generated_tests.stdout + generated_tests.stderr)
                self.assertIn("OK", generated_tests.stderr + generated_tests.stdout)

                port = _reserve_port()
                env["APP_PORT"] = str(port)
                env["ALLOW_SIGNUP"] = "false"
                env["DATABASE_PATH"] = str(Path(tmp) / "launched.sqlite3")
                log_path = Path(tmp) / "server.log"
                with log_path.open("wb") as log:
                    process = subprocess.Popen(
                        [sys.executable, "app.py", "serve", "--host", "127.0.0.1", "--port", str(port)],
                        cwd=project_dir,
                        env=env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
                    try:
                        deadline = time.monotonic() + 8
                        response = None
                        while time.monotonic() < deadline:
                            if process.poll() is not None:
                                break
                            try:
                                response = urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.5)
                                break
                            except (urllib.error.URLError, TimeoutError, ConnectionError):
                                time.sleep(0.05)
                        self.assertIsNotNone(response, log_path.read_text(encoding="utf-8", errors="replace"))
                        assert response is not None
                        health = json.loads(response.read())
                        self.assertEqual(health["health"]["status"], "ok")
                        self.assertEqual(health["template"], template_id)
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=60) as home:
                            self.assertEqual(home.status, 200)
                            self.assertIn(b"<!doctype html>", home.read().lower())
                            home_headers = {key.lower(): value for key, value in home.headers.items()}
                            self.assertEqual(home_headers.get("x-frame-options"), "DENY")
                            generated_csp = home_headers.get("content-security-policy", "")
                            self.assertIn("default-src 'self'", generated_csp)
                            self.assertIn("frame-ancestors 'none'", generated_csp)
                            self.assertNotIn("'unsafe-inline'", generated_csp.split("script-src")[1].split(";")[0])
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/static/app.js", timeout=60) as script:
                            self.assertEqual(script.status, 200)
                            self.assertIn(b"data-record-panel", script.read())
                        if project.config["auth_enabled"]:
                            with urllib.request.urlopen(f"http://127.0.0.1:{port}/register", timeout=60) as register:
                                self.assertEqual(register.status, 200)
                                self.assertIn(b"Account creation is disabled", register.read())
                    finally:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)

    def test_product_factory_packages_runnable_generated_application(self):
        specification_payload = {
            "target_customer": "Small retailers",
            "problem": "Retail teams need an accessible product catalog and a private cart workflow.",
            "focus": "Storefront",
            "title": "Approved Retail Store",
            "description": "A storefront with an owner-managed catalog and a customer-scoped cart.",
            "product_category": "E-commerce storefront",
            "target_customers": ["Small retailers"],
            "features": [{"name": "Product catalog", "description": "Display reviewed catalog items safely.", "included": True}],
            "user_roles": [{"name": "Customer", "description": "Browse a catalog and save items."}],
            "user_journeys": [{"name": "Browse and save items"}],
            "technology_recommendations": {"frontend": "HTML and CSS", "backend": "Python WSGI", "database": "SQLite", "hosting": "Local staging"},
        }
        package, main_name, mime_type, report = ProductFactory._build_and_qa_package(
            None,
            product={"title": "Approved Retail Store", "version": "1.0.0", "description": "An approved first release.", "owner_id": "a" * 32, "id": "b" * 32},
            product_type="website_asset",
            spec=specification_payload,
        )
        self.assertEqual(main_name, "website_app/app.py")
        self.assertEqual(mime_type, "text/x-python")
        self.assertTrue(report["format_checks"]["website_asset"]["generated_application"])
        with zipfile.ZipFile(__import__("io").BytesIO(package)) as archive:
            self.assertIsNone(archive.testzip())
            names = set(archive.namelist())
            self.assertIn("website_app/README.md", names)
            self.assertIn("website_app/app/migrations/0001_initial.sql", names)
            config = json.loads(archive.read("website_app/app/app_config.json"))
            self.assertEqual(config["id"], "ecommerce_storefront")
            self.assertEqual(config["site_title"], "Approved Retail Store")
            self.assertFalse(report["format_checks"]["website_asset"]["payments_enabled"])


if __name__ == "__main__":
    unittest.main()
