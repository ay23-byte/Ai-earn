"""T014-T016: build execution must be honest about what actually ran.

The central claim of Feature 004 is that "passed" means generated code executed
inside the sandbox and its tests succeeded. These tests attack that claim directly:
they force the sandbox to be unavailable and assert the outcome is *not* passed,
and they force a hang and assert the build terminates rather than wedging.

Note the vocabulary mapping: ``product_qa._test_suite`` reports ``unverified``.
The engine exposes ``not_executed``. That mapping is asserted explicitly here so a
future rename cannot silently turn "never ran" into "fine".
"""
from __future__ import annotations

import unittest
from unittest import mock

from ai_earn.generation.build import (
    BuildOutcome,
    BuildResult,
    MAX_TIMEOUT_SECONDS,
    build_project,
    host_supports_sandbox,
)


def _project(source: str) -> dict[str, bytes]:
    return {
        "app.py": source.encode(),
        "tests/test_generated_application.py": (
            "import unittest\n"
            "\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self) -> None:\n"
            "        self.assertTrue(True)\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ).encode(),
    }


_GOOD = "import json\n\ndef application(environ, start_response):\n    start_response('200 OK', [])\n    return [b'ok']\n"


class OutcomeVocabularyTests(unittest.TestCase):
    def test_three_outcomes_are_distinct_values(self) -> None:
        self.assertEqual(BuildOutcome.PASSED.value, "passed")
        self.assertEqual(BuildOutcome.FAILED.value, "failed")
        self.assertEqual(BuildOutcome.NOT_EXECUTED.value, "not_executed")
        self.assertEqual(len({o.value for o in BuildOutcome}), 3)

    def test_not_executed_is_not_a_failure_alias(self) -> None:
        # A caller must be able to tell "we tried and it broke" from "we never ran it".
        self.assertNotEqual(BuildOutcome.NOT_EXECUTED, BuildOutcome.FAILED)

    def test_result_requires_consistent_payload(self) -> None:
        with self.assertRaises(ValueError):
            BuildResult(outcome=BuildOutcome.PASSED, detail="looks fine", executed=True, error_class="test_failure")
        with self.assertRaises(ValueError):
            BuildResult(outcome=BuildOutcome.NOT_EXECUTED, detail="not run", executed=True)


class SandboxHonestyTests(unittest.TestCase):
    """T014 — forced unavailability must never yield 'passed'."""

    def test_unavailable_sandbox_yields_not_executed(self) -> None:
        with mock.patch("ai_earn.generation.build.host_supports_sandbox", return_value=False):
            result = build_project(_project(_GOOD))
        self.assertEqual(result.outcome, BuildOutcome.NOT_EXECUTED)
        self.assertFalse(result.executed)
        self.assertIn("not", result.detail.lower())

    def test_unverified_from_qa_maps_to_not_executed_not_passed(self) -> None:
        # Direct mapping test: if _test_suite says unverified, the engine may not
        # upgrade that to passed.
        with mock.patch("ai_earn.generation.build.host_supports_sandbox", return_value=True), mock.patch(
            "ai_earn.generation.build._run_suite",
            return_value=("unverified", "no namespace", "not run"),
        ):
            result = build_project(_project(_GOOD))
        self.assertEqual(result.outcome, BuildOutcome.NOT_EXECUTED)

    def test_real_sandbox_passes_for_a_correct_project(self) -> None:
        if not host_supports_sandbox():
            self.skipTest("no usable namespace sandbox on this host")
        result = build_project(_project(_GOOD))
        self.assertIn(result.outcome, {BuildOutcome.PASSED, BuildOutcome.NOT_EXECUTED})
        if result.outcome is BuildOutcome.PASSED:
            self.assertTrue(result.executed)
            self.assertIn("passed", result.detail)
        else:
            # Refusing to run is acceptable; claiming success is not.
            self.assertFalse(result.executed)

    def test_failing_project_is_failed_when_sandbox_runs(self) -> None:
        if not host_supports_sandbox():
            self.skipTest("no usable namespace sandbox on this host")
        bad = _project(_GOOD)
        bad["tests/test_generated_application.py"] = (
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_fails(self) -> None:\n"
            "        self.assertEqual(1, 2)\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ).encode()
        result = build_project(bad)
        self.assertEqual(result.outcome, BuildOutcome.FAILED)
        self.assertTrue(result.executed)


class TimeoutTests(unittest.TestCase):
    """T016 — a hanging project must terminate, not wedge the worker."""

    def test_infinite_loop_is_bounded(self) -> None:
        if not host_supports_sandbox():
            self.skipTest("no usable namespace sandbox on this host")
        hang = _project(_GOOD)
        hang["tests/test_generated_application.py"] = (
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_hang(self) -> None:\n"
            "        while True:\n"
            "            pass\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ).encode()
        result = build_project(hang, timeout_seconds=5)
        self.assertEqual(result.outcome, BuildOutcome.FAILED)
        self.assertLess(result.duration_ms, 120_000)

    def test_unbounded_timeout_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            build_project(_project(_GOOD), timeout_seconds=0)
        # 10_000 is refused because the QA runner's ceiling is 75s -- claiming to
        # honour a larger timeout would be dishonest.
        with self.assertRaises(ValueError):
            build_project(_project(_GOOD), timeout_seconds=10_000)
        with self.assertRaises(ValueError):
            build_project(_project(_GOOD), timeout_seconds=MAX_TIMEOUT_SECONDS + 1)

    def test_compile_failure_is_reported_before_execution(self) -> None:
        broken = _project(_GOOD)
        broken["app.py"] = "def broken(:\n".encode()
        result = build_project(broken)
        self.assertEqual(result.outcome, BuildOutcome.FAILED)
        self.assertFalse(result.executed)


if __name__ == "__main__":
    unittest.main()
