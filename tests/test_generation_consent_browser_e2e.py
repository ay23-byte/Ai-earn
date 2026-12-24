"""Feature 012 provider consent through the real dashboard in Chromium.

The provider is a loopback fixture, so the generated application is simulated:
this is not live-provider acceptance.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_earn.generation.artifacts import GeneratedAttemptArtifacts
from ai_earn.generation.jobs import recorded_failure_code
from ai_earn.generation.preview import isolation_available
from ai_earn.worker.cloud_worker import CloudWorker
from tests.test_generation_browser_e2e import BROWSER_NODE_MODULES, ROOT, _HTTPClient
from tests.test_generation_live_acceptance import HOST_EXECUTES, PLAN, _Endpoint, _LiveBase

DRIVER = ROOT / "tools" / "browser_qa" / "generation_consent_chromium.mjs"
MARKER = "FEATURE_012_CONSENT_CHROMIUM_RESULT="

#: An application rather than a page: state, a form that changes it, and a JSON route.
_APP = '''\
import html
import json
from urllib.parse import parse_qs

HOLDINGS = [{"name": "Example fund", "units": 3}]


def _page():
    rows = "".join(
        "<tr><td>" + html.escape(row["name"]) + "</td><td>" + str(row["units"]) + "</td></tr>" for row in HOLDINGS
    )
    return (
        "<!doctype html><html lang='en'><head><title>Holdings tracker</title></head><body>"
        "<h1>Holdings tracker</h1><table><tbody>" + rows + "</tbody></table>"
        "<form method='post' action='/holdings'><label>Name <input name='name'></label>"
        "<label>Units <input name='units'></label><button>Add</button></form>"
        "<img alt='remote' src='https://tracker.invalid/p.png'>"
        "<script>document.body.dataset.script = 'ran'</script></body></html>"
    )


def application(environ, start_response):
    path = environ.get("PATH_INFO", "/")
    if path == "/api/holdings":
        start_response("200 OK", [("Content-Type", "application/json")])
        return [json.dumps(HOLDINGS).encode()]
    if path == "/holdings" and environ.get("REQUEST_METHOD") == "POST":
        size = int(environ.get("CONTENT_LENGTH") or 0)
        form = parse_qs(environ["wsgi.input"].read(size).decode())
        HOLDINGS.append({"name": form["name"][0], "units": int(form["units"][0])})
        start_response("303 See Other", [("Location", "/")])
        return [b""]
    start_response("200 OK", [("Content-Type", "text/html; charset=utf-8")])
    return [_page().encode()]
'''
_APP_TEST = '''\
import io
import json
import unittest
from app import application


def call(path, method="GET", body=b""):
    seen = []
    environ = {"PATH_INFO": path, "REQUEST_METHOD": method, "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)}
    return b"".join(application(environ, lambda status, headers: seen.append(status))), seen[0]


class HoldingsTests(unittest.TestCase):
    def test_added_holding_is_listed_and_escaped(self):
        _body, status = call("/holdings", "POST", b"name=%3Cb%3EBond&units=5")
        self.assertEqual(status, "303 See Other")
        self.assertEqual(json.loads(call("/api/holdings")[0])[-1], {"name": "<b>Bond", "units": 5})
        self.assertIn(b"&lt;b&gt;Bond", call("/")[0])
'''


class _DashboardBrowser(_LiveBase):
    def setUp(self) -> None:
        if not (shutil.which("node") and BROWSER_NODE_MODULES.joinpath("@sparticuz", "chromium", "package.json").is_file()):
            self.skipTest("run npm ci --prefix tools/browser_qa to install pinned Chromium QA dependencies")
        super().setUp()
        self.start(self.runner)

    def start(self, runner) -> None:
        """Serve this runner's server, replacing any earlier one as a restart would."""
        server = runner._server
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.server = server
        self.stop = lambda: (server.shutdown(), thread.join(5), server.server_close())
        self.addCleanup(server.shutdown)
        self.client = _HTTPClient(server.server_address[1], self.username)
        with patch("tests.test_generation_browser_e2e.PASSWORD", self.password):
            self.client.login()

    def browse(self, phase: str, **extra) -> dict:
        with tempfile.TemporaryDirectory(prefix="feature012-consent-") as name:
            private = Path(name)
            path = private / "config.json"
            path.touch(mode=0o600)
            path.write_text(json.dumps({
                "phase": phase, "base_url": f"http://127.0.0.1:{self.client.port}",
                "session": self.client.session, "csrf": self.client.csrf,
                "specification_id": self.specification_id, **extra,
            }))
            done = subprocess.run(
                [shutil.which("node") or "node", str(DRIVER), str(path)], cwd=ROOT,
                env={"PATH": os.environ["PATH"], "HOME": name, "TMPDIR": name, "LANG": "C.UTF-8"},
                capture_output=True, text=True, timeout=240, check=False,
            )
        self.assertEqual(done.returncode, 0, f"{phase}:\n{done.stdout}\n{done.stderr}")
        return json.loads(done.stdout.split(MARKER, 1)[1])


class ConsentBrowserTests(_DashboardBrowser):
    def generations(self) -> list[str]:
        with self.state.transaction() as conn:
            return [str(row[0]) for row in conn.execute("SELECT id FROM product_generations")]

    def run_worker(self) -> str:
        worker = CloudWorker(
            self.state, artifact_store=self.runner._store, generation_provider=self.server.generation_provider
        )
        return worker.execute_claimed_job(worker.claim_next_job(owner_id=self.owner_id))["result"]["status"]

    def disclosed(self) -> list[str]:
        return [str(self.server.generation_provider.config.base_url), "fixture-model"]

    def test_consent_refusal_restart_and_revocation_send_no_provider_request(self) -> None:
        accepted = self.browse(
            "authorize", edit_specification_id=self.spec["id"], disclosure_contains=self.disclosed(), tamper=True
        )
        # Loading, editing, saving, disclosing, a refused request and queueing send nothing.
        self.assertEqual(_Endpoint.requests, [])
        self.assertEqual(self.generations(), [accepted["generation_id"]])

        self.stop()
        self.start(self.make_runner(self.token))
        self.browse("revoke", generation_id=accepted["generation_id"])
        self.assertEqual(self.run_worker(), "failed")
        self.assertEqual(_Endpoint.requests, [])
        with self.state.transaction() as conn:
            self.assertEqual(
                recorded_failure_code(conn, self.owner_id, accepted["generation_id"]), "provider_consent_invalid"
            )

    def test_an_application_consented_in_the_dashboard_is_built_and_rendered(self) -> None:
        if not HOST_EXECUTES or not isolation_available()[0]:
            self.skipTest("this host refuses the isolation needed to run generated code")
        _Endpoint.script = {"plan": PLAN, "source": {"files": [
            {"path": "app.py", "content": _APP},
            {"path": "tests/test_generated_application.py", "content": _APP_TEST},
        ]}}
        generation_id = self.browse("authorize", disclosure_contains=self.disclosed())["generation_id"]
        self.assertEqual(self.run_worker(), "ready")
        seen = self.browse("preview", generation_id=generation_id)
        _files, digest = GeneratedAttemptArtifacts(self.runner._store).read_attempt(
            owner_id=self.owner_id, generation_id=generation_id, attempt_number=1
        )
        self.assertEqual(seen["artifact_sha256"], digest)
        self.assertEqual((seen["heading"], seen["rows"], seen["form_fields"]), ("Holdings tracker", 1, ["name", "units"]))
        self.assertFalse(seen["script_ran"], "generated scripts must stay blocked in the preview")
        self.assertEqual([item["stage"] for item in _Endpoint.requests], ["plan", "source"])


if __name__ == "__main__":
    unittest.main()
