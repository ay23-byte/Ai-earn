#!/usr/bin/env python3
"""Start one read-only generated project and local owner API in the test namespace."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.error import URLError
from urllib.request import urlopen

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.dashboard_metrics import DashboardMetrics
from ai_earn.local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer
from ai_earn.state_storage import StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore


RESULT_MARKER = "PRODUCT_FACTORY_JOB_CHROMIUM_RESULT="
PREREQUISITE_MARKER = "PRODUCT_FACTORY_JOB_CHROMIUM_PREREQUISITE_UNAVAILABLE="
BROWSER_DRIVER = Path(__file__).with_name("product_factory_job_chromium.mjs")


def _reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_health(url: str, process: subprocess.Popen[bytes], log_path: Path, *, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    last_error = "server has not responded yet"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            break
        try:
            with urlopen(url, timeout=0.5) as response:
                if response.status == 200:
                    return
                last_error = f"HTTP {response.status}"
        except (OSError, TimeoutError, URLError) as exc:
            last_error = type(exc).__name__
        time.sleep(0.05)
    try:
        log = log_path.read_text(encoding="utf-8", errors="replace")[-5000:]
    except OSError:
        log = ""
    raise RuntimeError(f"Generated website did not start ({last_error}). {log}")


def _read_contact_message(database_path: Path) -> tuple[bool, str]:
    with sqlite3.connect(database_path) as connection:
        rows = connection.execute(
            "SELECT name,email,message FROM contact_messages ORDER BY created_at DESC,id DESC LIMIT 3"
        ).fetchall()
    expected = (
        "Riley Chromium",
        "riley@example.test",
        "Please share the local bicycle repair service outline.",
    )
    return expected in rows, "The Chromium-submitted contact message was not present in the generated app's separate SQLite database."


def _stop_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main(config_path: Path) -> int:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    project_dir = Path(config["project_dir"]).resolve()
    auth_path = Path(config["auth_path"]).resolve()
    state_path = Path(config["state_path"]).resolve()
    artifacts_dir = Path(config["artifacts_dir"]).resolve()
    generated_database = Path(config["generated_database_path"]).resolve()
    workspace = config_path.parent

    try:
        probe = project_dir / ".read-only-namespace-probe"
        try:
            with probe.open("xb"):
                pass
        except OSError:
            pass
        else:
            probe.unlink(missing_ok=True)
            raise RuntimeError("The generated project directory was not mounted read-only.")

        auth = AuthService(AuthStorage(auth_path, create=False))
        state = StateStorage(state_path)
        metrics = DashboardMetrics(auth, state)
        api_server = EarnOSHTTPServer(
            ("127.0.0.1", 0),
            EarnOSHandler,
            auth,
            state,
            metrics,
            DASHBOARD_ROOT,
        )
        # Keep the API's service on the same disposable artifact namespace as the
        # verified job. Generated application code receives neither this path nor
        # any Ai-earn auth/state path.
        api_server.workspace_api.product_factory._artifact_store = LocalArtifactStore(artifacts_dir)
        api_thread = threading.Thread(target=api_server.serve_forever, daemon=True)
        api_thread.start()
        dashboard_url = f"http://127.0.0.1:{api_server.server_port}"

        app_port = _reserve_loopback_port()
        generated_database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        app_log = workspace / "generated-app-server.log"
        app_environment = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workspace / "home"),
            "TMPDIR": str(workspace / "tmp"),
            "LANG": "C.UTF-8",
            "APP_ENV": "test",
            "APP_HOST": "127.0.0.1",
            "APP_PORT": str(app_port),
            "DATABASE_PATH": str(generated_database),
            "ALLOW_SIGNUP": "false",
            "COOKIE_SECURE": "false",
            "SESSION_TTL_SECONDS": "28800",
            "LOG_LEVEL": "ERROR",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        with app_log.open("wb") as log_handle:
            app_process = subprocess.Popen(
                [sys.executable, "app.py", "serve", "--host", "127.0.0.1", "--port", str(app_port)],
                cwd=project_dir,
                env=app_environment,
                stdin=subprocess.DEVNULL,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
        try:
            _wait_for_health(f"http://127.0.0.1:{app_port}/api/health", app_process, app_log)
            driver_config = {
                key: config[key]
                for key in (
                    "job_id",
                    "specification_revision_id",
                    "specification_revision_hash",
                    "package_sha256",
                    "owner_session",
                    "other_session",
                    "owner_username",
                    "other_username",
                    "inject_failed_browser_case",
                    "template_id",
                    "site_title",
                    "pages",
                )
            }
            driver_config.update({
                "dashboard_url": dashboard_url,
                "generated_app_url": f"http://127.0.0.1:{app_port}",
            })
            driver_config_path = workspace / "browser-driver-config.json"
            driver_config_path.write_text(json.dumps(driver_config, separators=(",", ":")), encoding="utf-8")
            driver_config_path.chmod(0o600)
            node = shutil.which("node")
            if not node:
                print(PREREQUISITE_MARKER + "Node.js is not installed.", flush=True)
                return 77
            driver_environment = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(workspace / "home"),
                # @sparticuz/chromium's bundled fontconfig points at /tmp/fonts;
                # keep its extraction root at the package's supported /tmp path.
                "LANG": "C.UTF-8",
            }
            driver = subprocess.run(
                [node, str(BROWSER_DRIVER), str(driver_config_path)],
                cwd=Path(__file__).resolve().parents[2],
                env=driver_environment,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
            if driver.returncode == 77:
                reason = next(
                    (line.split("=", 1)[1] for line in driver.stdout.splitlines() if line.startswith(PREREQUISITE_MARKER)),
                    "The pinned Chromium binary could not launch in this isolated test environment.",
                )
                print(PREREQUISITE_MARKER + reason[:240], flush=True)
                return 77
            if driver.returncode != 0:
                print(driver.stdout, end="", flush=True)
                print(driver.stderr, file=sys.stderr, end="", flush=True)
                return 1
            result_lines = [line for line in driver.stdout.splitlines() if line.startswith(RESULT_MARKER)]
            if len(result_lines) != 1:
                print("Browser driver did not return exactly one structured result.", file=sys.stderr, flush=True)
                print(driver.stdout, end="", file=sys.stderr, flush=True)
                return 1
            browser_result = json.loads(result_lines[0][len(RESULT_MARKER):])
        finally:
            _stop_process(app_process)

        contact_persisted, contact_error = _read_contact_message(generated_database)
        if not contact_persisted:
            print(contact_error, file=sys.stderr, flush=True)
            return 1
        result = {
            **browser_result,
            "package_tree_read_only": True,
            "local_contact_message_persisted": contact_persisted,
        }
        print(RESULT_MARKER + json.dumps(result, separators=(",", ":"), sort_keys=True), flush=True)
        return 0
    finally:
        if "api_server" in locals():
            api_server.shutdown()
            api_server.server_close()
        if "api_thread" in locals():
            api_thread.join(timeout=5)


if __name__ == "__main__":
    try:
        raise SystemExit(main(Path(sys.argv[1]).resolve()))
    except Exception as exc:
        print(f"Generated-job isolated browser runner failed ({type(exc).__name__}): {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
