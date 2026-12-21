"""Scenario D: a deliberately broken project is repaired within the configured cap.

The acceptance requirement is not "the repair engine exists" -- it is that a
*failing* generated project is detected, repaired, re-tested, and that the loop
stops at the cap instead of running forever. The existing repair suite proves the
loop's bookkeeping with synthetic callables. This drives the same loop against
**real sandbox execution** on source that arrived through the **real provider
path**, so the failure is a genuine test failure rather than a simulated one.

Two honest-repair properties are asserted here, because they are the ones an agent
drifts away from under pressure:

* a "repair" that deletes or weakens the failing assertion is **not** accepted as
  a fix -- the project must actually pass its own tests;
* when no permitted repair exists, the loop terminates at the cap and reports
  failure. It does not retry indefinitely and it does not report success.
"""
from __future__ import annotations

import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ai_earn.ai_assistant import LIVE_APPROVAL_ENV
from ai_earn.generation.build import BuildOutcome, build_project, sandbox_prerequisites_met
from ai_earn.generation.plan import GenerationPlan
from ai_earn.generation.provider_factory import (
    API_KEY_ENV,
    BASE_URL_ENV,
    MODEL_ENV,
    PROVIDER_ENV,
    generation_provider_from_env,
)
from ai_earn.generation.providers import ProviderAdapter
from ai_earn.generation.repair import RepairStrategy, bounded_repair
from ai_earn.generation.ai_generator import generate_source
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

_KEY = "sk-" + "b" * 40
_OWNER = "a" * 32
_GENERATION = "d" * 32

# A project whose tests FAIL: `add` subtracts, while the test expects a sum.
_BROKEN = {
    "app.py": b"def add(a, b):\n    return a - b\n",
    "tests/test_generated_application.py": (
        b"import unittest\n"
        b"from app import add\n\n\n"
        b"class AddTests(unittest.TestCase):\n"
        b"    def test_adds(self):\n"
        b"        self.assertEqual(add(2, 3), 5)\n\n\n"
        b"if __name__ == '__main__':\n"
        b"    unittest.main()\n"
    ),
}
# The genuine fix: make the implementation match its documented contract.
_FIXED = b"def add(a, b):\n    return a + b\n"


class _FixtureEvidence:
    """Transport-only loopback fixture; this is not durable consent evidence."""
    def start(self, **_kwargs):
        return "scenario-d-loopback-call"

    def finish(self, *_args, **_kwargs):
        return None


class _Provider(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        return

    def _send(self, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):  # noqa: N802
        self._send({"object": "list", "data": [{"id": "repair-model"}]})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        manifest = {
            "files": [
                {"path": path, "content": blob.decode()} for path, blob in _BROKEN.items()
            ]
        }
        self._send({"choices": [{"message": {"role": "assistant", "content": json.dumps(manifest)}}]})


def _migrated(case, root) -> StateStorage:
    path = root / "repair.sqlite3"
    StateStorage(path, create=True, confirmed=True)
    for version in range(2, LATEST_SCHEMA_VERSION + 1):
        getattr(StateStorage(path), f"migrate_to_v{version}")(root / f"v{version}.sqlite3", confirmed=True)
    store = StateStorage(path)
    with store.transaction() as conn:
        conn.execute(
            "INSERT INTO product_generations(id,owner_id,specification_id,revision_id,revision_hash,"
            "operation_key,request_hash,job_id,status,mode,provider,model,generation_mode,verified,"
            "max_repair_attempts,created_at,updated_at) VALUES(?,?,?,?,?,?,?,NULL,'queued','ai','','m',"
            "'external',0,3,0,0)",
            (_GENERATION, _OWNER, "1" * 32, "2" * 32, "3" * 64, "scenario-d-key-1", b"\x00" * 32),
        )
    return store


@unittest.skipUnless(sandbox_prerequisites_met(), "the Linux namespace sandbox is unavailable on this host")
class ScenarioDRepairTests(unittest.TestCase):
    """These assert on real sandbox outcomes, so they require a sandbox that runs.

    ``sandbox_prerequisites_met()`` only checks that ``unshare`` exists. A host can
    have the binary and still refuse the user namespace -- GitHub's ubuntu-latest
    does -- in which case every build is honestly NOT_EXECUTED. Asserting FAILED or
    PASSED there would be asserting on a build that never ran, so the premise test
    turns that into a skip with the reason attached rather than a false verdict.
    """

    def _require_execution(self, built) -> None:
        if built.outcome is BuildOutcome.NOT_EXECUTED:
            self.skipTest(f"host refused the sandbox namespace: {built.detail}")
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Provider)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self) -> None:
        self._saved = {
            name: os.environ.get(name)
            for name in (PROVIDER_ENV, MODEL_ENV, BASE_URL_ENV, API_KEY_ENV, LIVE_APPROVAL_ENV)
        }
        os.environ.update(
            {
                PROVIDER_ENV: "openai",
                LIVE_APPROVAL_ENV: "1",
                API_KEY_ENV: _KEY,
                BASE_URL_ENV: self.base,
                MODEL_ENV: "repair-model",
            }
        )
        self.addCleanup(self._restore_env)
        from tests import private_temp_directory

        self.store = _migrated(self, private_temp_directory(self))

    def _restore_env(self) -> None:
        for name, value in self._saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def _plan(self) -> GenerationPlan:
        return GenerationPlan(
            title="Adder",
            summary="a small adder tool",
            entities=(),
            pages=(),
            api=(),
            tests=("tests/test_generated_application.py",),
        )

    def test_provider_output_really_fails_the_sandbox(self) -> None:
        """The premise: the generated project must fail for a real reason."""
        result = generate_source(ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence()), self._plan())
        built = build_project(result.files)
        self._require_execution(built)
        self.assertEqual(
            built.outcome,
            BuildOutcome.FAILED,
            "the deliberately broken project must fail in the real sandbox",
        )
        self.assertIn("FAIL", built.detail.upper())

    def test_a_genuine_repair_fixes_the_project(self) -> None:
        result = generate_source(ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence()), self._plan())

        def strategy(files, attempt):
            # `attempt` is the number of the attempt about to run, so the first
            # repair is attempt 2. Drive off the file state rather than the counter:
            # offer the fix only while the defect is still present.
            if files.get("app.py") == _BROKEN["app.py"]:
                return RepairStrategy(
                    path="app.py", content=_FIXED, summary="Corrected add() to sum its arguments."
                )
            return None

        outcome = bounded_repair(
            self.store,
            owner_id=_OWNER,
            generation_id=_GENERATION,
            files=result.files,
            build=build_project,
            max_repair_attempts=3,
            strategy=strategy,
        )
        self._require_execution(outcome.final)
        self.assertEqual(outcome.final.outcome, BuildOutcome.PASSED, outcome.final.detail)
        self.assertEqual(outcome.attempts_used, 2, "one failing build, one repaired build")

    def test_repair_that_weakens_the_test_is_refused(self) -> None:
        """Deleting the assertion must not be accepted as a repair."""
        result = generate_source(ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence()), self._plan())

        weakened = (
            b"import unittest\n"
            b"from app import add\n\n\n"
            b"class AddTests(unittest.TestCase):\n"
            b"    def test_adds(self):\n"
            b"        pass\n\n\n"
            b"if __name__ == '__main__':\n"
            b"    unittest.main()\n"
        )
        # Test files are outside the permitted repair surface; the strategy cannot
        # even offer this as a candidate.
        outcome = bounded_repair(
            self.store,
            owner_id=_OWNER,
            generation_id=_GENERATION,
            files=result.files,
            build=build_project,
            max_repair_attempts=2,
            strategy=lambda files, attempt: RepairStrategy(
                path="tests/test_generated_application.py",
                content=weakened,
                summary="weakened the assertion",
            ),
        )
        permitted, reason = __import__(
            "ai_earn.generation.repair", fromlist=["proposed_change_is_permitted"]
        ).proposed_change_is_permitted("tests/test_generated_application.py", weakened)
        self.assertFalse(permitted, "a test file must never be a repair target")
        self.assertTrue(reason, "the refusal must carry a reason")
        self._require_execution(outcome.final)
        self.assertEqual(outcome.final.outcome, BuildOutcome.FAILED)

    def test_the_loop_is_bounded_and_stops_without_a_fix(self) -> None:
        result = generate_source(ProviderAdapter(generation_provider_from_env(), evidence=_FixtureEvidence()), self._plan())
        outcome = bounded_repair(
            self.store,
            owner_id=_OWNER,
            generation_id=_GENERATION,
            files=result.files,
            build=build_project,
            max_repair_attempts=2,
            strategy=lambda files, attempt: None,  # no permitted repair available
        )
        self._require_execution(outcome.final)
        self.assertEqual(outcome.final.outcome, BuildOutcome.FAILED)
        self.assertLessEqual(
            outcome.attempts_used, 2, "the loop must never exceed the configured cap"
        )

        # The ledger is the evidence that the bound was honoured.
        with self.store.transaction() as conn:
            recorded = conn.execute(
                "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
                (_GENERATION,),
            ).fetchone()[0]
        self.assertEqual(int(recorded), outcome.attempts_used)


if __name__ == "__main__":
    unittest.main()
