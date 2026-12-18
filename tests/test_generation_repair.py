"""T034-T037: bounded repair, with refusals that cannot be argued around.

Repair is where an agent is most tempted to "just make the test pass": add a
dependency, relax a check, reach the network. Every such move must be refused and
recorded as refused, not silently dropped.
"""
from __future__ import annotations

import unittest

from tests import private_temp_directory

from ai_earn.generation.attempts import MAX_ATTEMPTS, attempt_count
from ai_earn.generation.build import BuildOutcome
from ai_earn.generation.repair import (
    RepairRefused,
    RepairStrategy,
    apply_repair,
    bounded_repair,
    proposed_change_is_permitted,
)
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage

_OWNER = "a" * 32
_GEN = "b" * 32


def _project() -> dict[str, bytes]:
    return {
        "app.py": b"import json\n",
        "app/static/styles.css": b"body { margin: 0; }\n",
        "tests/test_generated_application.py": b"import unittest\n",
    }


class PermissionTests(unittest.TestCase):
    """T036 — refusals are explicit and named."""

    def test_dependency_addition_is_refused(self) -> None:
        for name in ("requirements.txt", "requirements.lock", "pyproject.toml"):
            with self.subTest(file=name):
                ok, reason = proposed_change_is_permitted(name, b"requests==2.0\n")
                self.assertFalse(ok)
                self.assertIn("dependenc", reason.lower())

    def test_widening_permissions_is_refused(self) -> None:
        ok, reason = proposed_change_is_permitted("app/server.py", b"os.system('chmod 777 /')\n")
        self.assertFalse(ok)
        self.assertIn("permission", reason.lower())

    def test_network_access_is_refused(self) -> None:
        for snippet in (b"import socket\n", b"urllib.request.urlopen(u)\n", b"subprocess.run(['curl'])\n"):
            with self.subTest(snippet=snippet[:20]):
                ok, _ = proposed_change_is_permitted("app/api.py", snippet)
                self.assertFalse(ok)

    def test_third_party_import_is_refused(self) -> None:
        ok, reason = proposed_change_is_permitted("app/api.py", b"import requests\n")
        self.assertFalse(ok)
        self.assertIn("requests", reason)

    def test_ordinary_css_change_is_permitted(self) -> None:
        ok, reason = proposed_change_is_permitted("app/static/styles.css", b"@media (max-width: 40rem) { body { margin: 1rem; } }\n")
        self.assertTrue(ok, reason)

    def test_path_outside_the_project_is_refused(self) -> None:
        ok, _ = proposed_change_is_permitted("../outside.py", b"x = 1\n")
        self.assertFalse(ok)


class BoundedLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = private_temp_directory(self) / "repair.sqlite3"
        self.state = StateStorage(self.path, create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(self.path.with_suffix(f".b{version}.sqlite3"), confirmed=True)

    def _always_fail(self, files: dict[str, bytes]) -> object:
        from ai_earn.generation.build import BuildResult

        return BuildResult(
            outcome=BuildOutcome.FAILED, detail="test failure", executed=True, error_class="test_failure"
        )

    # -- T034: the attempt bound ------------------------------------------

    def test_loop_stops_at_the_configured_cap(self) -> None:
        attempts: list[int] = []

        def build(files: dict[str, bytes]):
            attempts.append(1)
            return self._always_fail(files)

        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=build,
            max_repair_attempts=3,
        )
        self.assertFalse(result.passed)
        self.assertEqual(result.attempts_used, 3)
        self.assertEqual(len(attempts), 3, "the build must not run more often than the cap allows")
        with self.state.transaction() as conn:
            self.assertEqual(attempt_count(conn, _GEN), 3)

    def test_cap_of_one_means_no_repair(self) -> None:
        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=self._always_fail,
            max_repair_attempts=1,
        )
        self.assertEqual(result.attempts_used, 1)
        self.assertTrue(result.cap_reached)

    def test_invalid_cap_is_refused(self) -> None:
        for cap in (0, -1, MAX_ATTEMPTS + 1):
            with self.subTest(cap=cap):
                with self.assertRaises(ValueError):
                    bounded_repair(
                        self.state,
                        owner_id=_OWNER,
                        generation_id=_GEN,
                        files=_project(),
                        build=self._always_fail,
                        max_repair_attempts=cap,
                    )

    # -- success short-circuits -------------------------------------------

    def test_a_passing_build_stops_the_loop_immediately(self) -> None:
        from ai_earn.generation.build import BuildResult

        calls: list[int] = []

        def build(files: dict[str, bytes]):
            calls.append(1)
            return BuildResult(outcome=BuildOutcome.PASSED, detail="ok", executed=True)

        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=build,
            max_repair_attempts=3,
        )
        self.assertTrue(result.passed)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.attempts_used, 1)

    # -- refusals are recorded --------------------------------------------

    def test_refused_repair_is_recorded_not_applied(self) -> None:
        proposals = [
            RepairStrategy(path="app/api.py", content=b"import requests\n", summary="import requests"),
            RepairStrategy(path="requirements.txt", content=b"requests\n", summary="add requests"),
        ]

        def evil_strategy(files: dict[str, bytes], attempt: int) -> RepairStrategy:
            return proposals[min(attempt - 1, len(proposals) - 1)]

        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=self._always_fail,
            max_repair_attempts=2,
            strategy=evil_strategy,
        )
        # cap=2 means two builds, so exactly one repair proposal is evaluated.
        self.assertEqual(result.attempts_used, 2)
        self.assertEqual(result.refused_count, 1)
        # The refusal names the specific rule that fired. With the dependency
        # proposal first, that rule is the dependency gate.
        self.assertIn("dependenc", result.refusal_reasons[0].lower())
        # The refused change must not have been applied to the project.
        self.assertNotIn("requirements.txt", result.files)
        self.assertEqual(result.files["app.py"], _project()["app.py"])

    def test_every_executed_build_is_recorded_in_the_ledger(self) -> None:
        """Regression: builds must never outrun the attempt ledger.

        An earlier revision built first and allocated afterwards, then ignored the
        allocation result. With attempts already on the ledger, it executed four
        builds and recorded two -- so the ledger, which is the evidence that the
        bound held, understated the work. Allocation now happens before the build,
        and a refusal stops the loop.
        """
        from ai_earn.generation.attempts import attempt_count

        # Pre-consume two attempts, as an earlier phase of a real generation would.
        with self.state.transaction() as conn:
            for number in (1, 2):
                conn.execute(
                    "INSERT INTO product_generation_attempts(id,owner_id,generation_id,attempt_number,"
                    "kind,outcome,error_class,duration_ms,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (f"{number:032x}", _OWNER, _GEN, number, "initial", "failed", "test_failure", 5, "earlier", 0),
                )
        executed = []

        def build(files: dict[str, bytes]):
            executed.append(1)
            return self._always_fail(files)

        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=build,
            max_repair_attempts=4,
        )
        with self.state.transaction() as conn:
            recorded = attempt_count(conn, _GEN)
        self.assertEqual(len(executed), recorded - 2, "every executed build must have a ledger row")
        self.assertLessEqual(recorded, 4, "the ledger cap must not be exceeded")
        self.assertTrue(result.cap_reached)

    def test_a_full_ledger_refuses_without_executing_or_crashing(self) -> None:
        """Regression: the already-full ledger path raised AssertionError."""
        with self.state.transaction() as conn:
            for number in (1, 2, 3):
                conn.execute(
                    "INSERT INTO product_generation_attempts(id,owner_id,generation_id,attempt_number,"
                    "kind,outcome,error_class,duration_ms,detail,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (f"{number:032x}", _OWNER, _GEN, number, "initial", "failed", "test_failure", 5, "earlier", 0),
                )
        executed = []

        def build(files: dict[str, bytes]):
            executed.append(1)
            return self._always_fail(files)

        result = bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=build,
            max_repair_attempts=3,
        )
        self.assertEqual(executed, [], "no build may run once the ledger is full")
        self.assertTrue(result.cap_reached)
        self.assertEqual(result.final.outcome.value, "not_executed")
        self.assertFalse(result.passed)

    # -- T037: append-only ------------------------------------------------

    def test_prior_attempt_rows_are_never_modified(self) -> None:
        bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=self._always_fail,
            max_repair_attempts=3,
        )
        with self.state.transaction() as conn:
            before = [tuple(r) for r in conn.execute(
                "SELECT id,attempt_number,outcome,detail FROM product_generation_attempts "
                "WHERE generation_id=? ORDER BY attempt_number", (_GEN,))]
        bounded_repair(
            self.state,
            owner_id=_OWNER,
            generation_id=_GEN,
            files=_project(),
            build=self._always_fail,
            max_repair_attempts=1,  # further attempts are refused by the cap
        )
        with self.state.transaction() as conn:
            after = [tuple(r) for r in conn.execute(
                "SELECT id,attempt_number,outcome,detail FROM product_generation_attempts "
                "WHERE generation_id=? ORDER BY attempt_number", (_GEN,))]
        self.assertEqual(before, after, "existing attempt rows must be byte-identical")


class SafeRepairReuseTests(unittest.TestCase):
    """The existing allow-listed CSS repair stays available as one recipe."""

    def test_responsive_layout_recipe_is_reused(self) -> None:
        files = dict(_project())
        repaired, _meta = apply_repair(files, "responsive_layout")
        self.assertIn(b"@media", repaired["app/static/styles.css"])
        self.assertNotIn(b"@media", files["app/static/styles.css"], "input must not be mutated")

    def test_unknown_recipe_is_refused(self) -> None:
        with self.assertRaises(RepairRefused):
            apply_repair(_project(), "make_the_test_pass")


if __name__ == "__main__":
    unittest.main()
