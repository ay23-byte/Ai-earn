"""Real-Chromium tests for generated website/SaaS apps and a browser-observed repair."""
from __future__ import annotations

from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import URLError
from urllib.request import urlopen


REPO_ROOT = Path(__file__).resolve().parents[2]
SUITE_ROOT = Path(__file__).resolve().parent
BROWSER_SCRIPT = SUITE_ROOT / "browser.mjs"
NODE_MODULES = SUITE_ROOT / "node_modules"

# npm test is commonly launched from this suite directory; keep product imports
# explicit and rooted in the checkout rather than depending on PYTHONPATH.
sys.path.insert(0, str(REPO_ROOT))

from ai_earn.app_generator import ApplicationGenerator, TEMPLATES  # noqa: E402
from ai_earn.generation.repair import apply_repair, proposed_change_is_permitted  # noqa: E402

BROWSER_TEMPLATE_IDS = tuple(sorted(TEMPLATES))


class GeneratedServer:
    """One generated project served by its bundled WSGI development server."""

    def __init__(self, project_dir: Path, work_dir: Path, *, allow_signup: bool) -> None:
        self.project_dir = project_dir
        self.work_dir = work_dir
        self.allow_signup = allow_signup
        self.port = self._reserve_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.log_path = work_dir / f"server-{self.port}.log"
        self.process: subprocess.Popen[bytes] | None = None
        self._log_handle = None

    @staticmethod
    def _reserve_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            return int(listener.getsockname()[1])

    def __enter__(self) -> "GeneratedServer":
        environment = os.environ.copy()
        environment.update({
            "APP_ENV": "test",
            "APP_HOST": "127.0.0.1",
            "APP_PORT": str(self.port),
            "ALLOW_SIGNUP": "true" if self.allow_signup else "false",
            "COOKIE_SECURE": "false",
            "DATABASE_PATH": str(self.work_dir / f"app-{self.port}.sqlite3"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LOG_LEVEL": "ERROR",
        })
        self._log_handle = self.log_path.open("wb")
        self.process = subprocess.Popen(
            [sys.executable, "app.py", "serve", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=self.project_dir,
            env=environment,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 12
        last_error = "server has not responded yet"
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            try:
                with urlopen(self.base_url + "/api/health", timeout=0.5) as response:
                    if response.status == 200:
                        return self
            except (OSError, TimeoutError, URLError) as exc:
                last_error = str(exc)
            time.sleep(0.05)
        self.__exit__(None, None, None)
        raise AssertionError(
            f"Generated app did not start at {self.base_url}: {last_error}\n{self.read_log()}"
        )

    def read_log(self) -> str:
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def __exit__(self, _type, _value, _traceback) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        if self._log_handle is not None:
            self._log_handle.close()
            self._log_handle = None


def _write_project(project_dir: Path, files: dict[str, bytes]) -> None:
    for relative_path, payload in files.items():
        target = project_dir.joinpath(*relative_path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _remove_mobile_breakpoint(stylesheet: str) -> tuple[str, str]:
    match = re.search(r"@media\s*\(max-width:\s*760px\)\s*\{", stylesheet)
    if match is None:
        raise AssertionError("Expected generated SaaS mobile breakpoint was not found")
    depth = 0
    for index in range(match.end() - 1, len(stylesheet)):
        if stylesheet[index] == "{":
            depth += 1
        elif stylesheet[index] == "}":
            depth -= 1
            if depth == 0:
                block = stylesheet[match.start():index + 1]
                return stylesheet[:match.start()] + stylesheet[index + 1:], block
    raise AssertionError("Generated SaaS mobile breakpoint is not brace-balanced")


def _run_browser(*arguments: str) -> dict[str, object]:
    node = shutil.which("node")
    if node is None:
        raise AssertionError("Node.js is required. Install Node 20 or newer before running this suite.")
    if not (NODE_MODULES / "puppeteer-core").is_dir() or not (NODE_MODULES / "@sparticuz" / "chromium").is_dir():
        raise AssertionError("Browser dependencies are missing. Run `npm ci` in tools/generated_app_browser_qa first.")
    result = subprocess.run(
        [node, str(BROWSER_SCRIPT), *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"Chromium scenario {arguments[0]!r} failed (exit {result.returncode}).\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    try:
        summary = json.loads(result.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as exc:
        raise AssertionError(f"Browser runner returned no JSON summary:\n{result.stdout}\n{result.stderr}") from exc
    if not isinstance(summary, dict) or summary.get("status") != "passed":
        raise AssertionError(f"Unexpected browser-runner summary: {summary!r}")
    return summary


def _website_specification() -> dict[str, object]:
    return {
        "template_id": "business_website",
        "title": "Northstar Service Studio",
        "description": "Practical service design for independent teams.",
        "customer_problem": "Teams need a clear way to discuss a service engagement.",
        "target_customers": ["Independent consultants", "Small teams"],
        "features": [
            {"name": "Clear delivery plans", "description": "Start with a scoped, reviewable plan."},
            {"name": "Human follow-up", "description": "Send a bounded message to the local site operator."},
        ],
    }


def _saas_specification() -> dict[str, object]:
    return {
        "template_id": "subscription_saas",
        "title": "Orbit Team Workspace",
        "description": "A private, role-aware workspace for small project teams.",
        "customer_problem": "Teams need a dependable place to track small operational tasks.",
        "target_customers": ["Small project teams"],
        "features": [
            {"name": "Private records", "description": "Keep each member's workspace items scoped to the account."},
            {"name": "Plan preference", "description": "Save a local preference without collecting payment details."},
        ],
    }


def _template_smoke_specification(template_id: str) -> dict[str, object]:
    return {
        "template_id": template_id,
        "title": f"Template Smoke {template_id}",
        "description": "Synthetic browser-only homepage validation for an allow-listed template.",
        "customer_problem": "A developer needs to confirm that each supported project renders in Chromium.",
        "target_customers": ["Automated tests only"],
        "features": [
            {"name": "Rendered homepage", "description": "Serve the generated homepage and local assets."},
        ],
    }


class GeneratedApplicationBrowserTests(unittest.TestCase):
    """Exercise only fixed, allow-listed generated templates against real Chromium."""

    def test_all_allow_listed_templates_render_in_chromium(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ai-earn-template-render-browser-") as temporary:
            root = Path(temporary)
            cases: list[dict[str, str]] = []
            with ExitStack() as servers:
                for template_id in BROWSER_TEMPLATE_IDS:
                    project_dir = root / template_id
                    generated = ApplicationGenerator().generate(_template_smoke_specification(template_id))
                    self.assertEqual(generated.template_id, template_id)
                    _write_project(project_dir, generated.files)

                    server = servers.enter_context(
                        GeneratedServer(project_dir, root, allow_signup=False)
                    )
                    home_page = TEMPLATES[template_id].pages[0]
                    cases.append({
                        "template_id": template_id,
                        "base_url": server.base_url,
                        "expected_title": f"{home_page.title} · Template Smoke {template_id}",
                        "expected_heading": f"Template Smoke {template_id}",
                    })

                summary = _run_browser("render-templates", json.dumps(cases, separators=(",", ":")))

        self.assertEqual(
            summary.get("scenarios"),
            [f"render_{template_id}" for template_id in BROWSER_TEMPLATE_IDS],
        )
        self.assertGreaterEqual(int(summary.get("browser_assertions", 0)), len(BROWSER_TEMPLATE_IDS) * 5)
        self.assertEqual(summary.get("browserErrors"), [], summary)
        self.assertEqual(summary.get("failedRequests"), [], summary)
        self.assertEqual(summary.get("unexpectedExternalRequests"), [], summary)

    def test_website_and_saas_journeys_against_running_generated_apps(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ai-earn-generated-browser-") as temporary:
            root = Path(temporary)
            website_project = root / "website"
            saas_project = root / "saas"
            website = ApplicationGenerator().generate(_website_specification())
            saas = ApplicationGenerator().generate(_saas_specification())
            self.assertEqual(website.template_id, "business_website")
            self.assertEqual(saas.template_id, "subscription_saas")
            _write_project(website_project, website.files)
            _write_project(saas_project, saas.files)

            with GeneratedServer(website_project, root, allow_signup=False) as website_server:
                with GeneratedServer(saas_project, root, allow_signup=True) as saas_server:
                    try:
                        summary = _run_browser(
                            "journeys",
                            website_server.base_url,
                            saas_server.base_url,
                        )
                    except AssertionError as exc:
                        raise AssertionError(
                            f"{exc}\\nwebsite server log:\\n{website_server.read_log()}\\n"
                            f"saas server log:\\n{saas_server.read_log()}"
                        ) from exc

            self.assertEqual(
                summary.get("scenarios"),
                ["business_website_contact", "subscription_saas_account_and_workspace"],
            )
            self.assertGreaterEqual(int(summary.get("browser_assertions", 0)), 18)
            self.assertEqual(summary.get("unexpectedExternalRequests"), [])
            self.assertEqual(summary.get("browserErrors"), [])

    def test_browser_observed_mobile_overflow_is_fixed_by_bounded_repair(self) -> None:
        with tempfile.TemporaryDirectory(prefix="ai-earn-generated-repair-browser-") as temporary:
            root = Path(temporary)
            project_dir = root / "saas-defect"
            generated = ApplicationGenerator().generate(_saas_specification())
            files = dict(generated.files)
            css_path = "app/static/styles.css"
            stylesheet = files[css_path].decode("utf-8")

            # Reproduce a real responsive regression: the generated stylesheet
            # lost its small-screen breakpoint, so the full SaaS navigation stays
            # in one desktop-width row. This fixture is served as generated code;
            # Chromium must observe overflow before any repair runs.
            broken_stylesheet, breakpoint = _remove_mobile_breakpoint(stylesheet)
            self.assertIn(".primary-nav", breakpoint)
            files[css_path] = broken_stylesheet.encode("utf-8")
            _write_project(project_dir, files)

            with GeneratedServer(project_dir, root, allow_signup=True) as server:
                before = _run_browser("assert-overflow", server.base_url)
                self.assertGreater(
                    int(before["document_width"]),
                    int(before["viewport_width"]),
                    "The intentionally broken app did not reproduce browser-measured horizontal overflow",
                )

                repaired_files, repair = apply_repair(files, "responsive_layout")
                self.assertEqual(repair["path"], css_path)
                self.assertIn("QA Studio safe repair", repair["new_code"])
                allowed, reason = proposed_change_is_permitted(repair["path"], repaired_files[css_path])
                self.assertTrue(allowed, reason)
                self.assertNotEqual(repaired_files[css_path], files[css_path])
                (project_dir / "app" / "static" / "styles.css").write_bytes(repaired_files[css_path])

                after = _run_browser("assert-responsive", server.base_url)

            self.assertLessEqual(
                int(after["document_width"]),
                int(after["viewport_width"]),
                "The actual browser still reports horizontal overflow after the allow-listed repair",
            )
            self.assertEqual(after.get("repair_marker_present"), True)
            self.assertEqual(after.get("unexpectedExternalRequests"), [])
            self.assertEqual(after.get("browserErrors"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
