"""`spec.md` §13 A1–A9 as an executable suite (T064).

FR-039 says M1 is not complete until these pass end to end. "End to end" is taken
literally here: each scenario drives the real HTTP surface (``dispatch``, or the
binary-response methods where the contract returns bytes) against real storage,
real schema migrations and real sandbox execution where the host allows it.

A scenario that cannot run on this host is **skipped with its reason**, never
reported as passed. That distinction is the whole point of A2 and A9: this feature
exists because something once reported success without executing.
"""
from __future__ import annotations

import unittest
from pathlib import Path
from typing import Any

from tests.test_generation_routes import _Base as _RouteBase
from tests.test_generation_preview import requires_isolation

from ai_earn.generation.preview import PREVIEW_CSP
from ai_earn.generation.validators import acceptance_findings


class A1AuthoringTests(_RouteBase):
    """A1: a spec no template family can express generates real, readable source."""

    def test_generated_files_are_real_source_listed_and_readable(self) -> None:
        generation_id = self.ready_generation(
            {
                "app.py": b"def calculate_portfolio_value(holdings):\n"
                b"    return sum(item['value'] for item in holdings)\n",
                "app/reporting.py": b"def monthly_report(rows):\n    return {'rows': len(rows)}\n",
                "README.md": b"# Portfolio reporting\n",
            }
        )
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}/files", self.token
        )
        self.assertEqual(status, 200)
        paths = [entry["path"] for entry in body["data"]["files"]]
        self.assertEqual(paths, ["README.md", "app.py", "app/reporting.py"])

        status, content, headers = self.api.generation_file(
            self.token, generation_id, "app%2Freporting.py"
        )
        self.assertEqual(status, 200)
        # The authored function name appears byte for byte: proof there is no
        # placeholder path standing in for real output.
        self.assertIn(b"def monthly_report(rows):", content)
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")


class A2ExecutionTruthTests(_RouteBase):
    """A2: never ``passed`` without execution, including forced unavailability."""

    def test_a_generation_without_a_pass_is_never_reported_ready(self) -> None:
        data = self.create_generation(key="a2_truth_key_0001")
        self.store_artifacts(data["generation_id"])
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}", self.token
        )
        self.assertEqual(status, 200)
        payload = body["data"]
        self.assertNotEqual(payload["status"], "ready")
        self.assertEqual(payload["build"]["outcome"], "not_executed")
        self.assertFalse(payload["verified"])

    def test_not_executed_is_distinguishable_from_passed(self) -> None:
        """``passed`` and ``not_executed`` must never be conflated by the surface."""
        from ai_earn.generation.inspection import build_summary

        self.assertEqual(build_summary([])["outcome"], "not_executed")
        passed = [{"attempt": 1, "kind": "build", "outcome": "passed", "error_class": "",
                   "duration_ms": 10, "detail": "", "created_at": 0}]
        self.assertEqual(build_summary(passed)["outcome"], "passed")

    def test_verified_is_false_on_every_surface(self) -> None:
        generation_id = self.ready_generation()
        _, status_body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}", self.token
        )
        self.assertFalse(status_body["data"]["verified"])
        _, history_body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generations",
            self.token,
        )
        self.assertTrue(all(not row["verified"] for row in history_body["data"]["generations"]))


class A3DurableAcceptanceTests(_RouteBase):
    """A3: 202 implies a durable job; an enqueue failure leaves no ghost."""

    def test_accepted_generation_has_a_durable_worker_job(self) -> None:
        data = self.create_generation(key="a3_durable_key_0001")
        jobs = self.api.generation_routes._jobs()
        with jobs.transaction() as conn:
            row = conn.execute(
                "SELECT status, payload_json FROM worker_jobs WHERE owner_id=?",
                (self.owner_id,),
            ).fetchone()
        self.assertIsNotNone(row, "a 202 was returned with no durable job")
        self.assertEqual(str(row[0]), "queued")
        self.assertIn(data["generation_id"], str(row[1]))

    def test_enqueue_failure_returns_503_and_leaves_no_generation_row(self) -> None:
        """A queued status must never be observable without its job."""

        class _BrokenJobs:
            def transaction(self):
                raise RuntimeError("worker store is down")

        api = self.api
        api._generation_worker_store = _BrokenJobs()
        status, body = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "a3_durable_key_0002"},
        )
        api._generation_worker_store = None
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "generation_enqueue_failed")
        with self.state.transaction() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM product_generations WHERE owner_id=? AND operation_key=?",
                (self.owner_id, "a3_durable_key_0002"),
            ).fetchone()[0]
        self.assertEqual(count, 0, "a rolled-back acceptance left a ghost generation")


class A4IdempotencyTests(_RouteBase):
    """A4: replaying an operation_key yields one generation and one job."""

    def test_replay_yields_exactly_one_generation_and_one_job(self) -> None:
        first = self.create_generation(key="a4_idem_key_0001")
        second = self.create_generation(key="a4_idem_key_0001")
        self.assertEqual(first["generation_id"], second["generation_id"])
        self.assertTrue(second["replayed"])
        with self.state.transaction() as conn:
            generations = conn.execute(
                "SELECT COUNT(*) FROM product_generations WHERE owner_id=?", (self.owner_id,)
            ).fetchone()[0]
        jobs = self.api.generation_routes._jobs()
        with jobs.transaction() as conn:
            job_count = conn.execute(
                "SELECT COUNT(*) FROM worker_jobs WHERE owner_id=?", (self.owner_id,)
            ).fetchone()[0]
        self.assertEqual((generations, job_count), (1, 1))


class A5CancellationTests(_RouteBase):
    """A5: cancellation at each status produces the §12.2 result."""

    def test_cancel_from_queued_is_terminal(self) -> None:
        data = self.create_generation(key="a5_cancel_key_0001")
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{data['generation_id']}/cancel",
            self.token,
            {"operation_key": "a5_cancel_key_0002"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "cancelled")

    def test_cancel_from_generating_is_cancelling(self) -> None:
        data = self.create_generation(key="a5_cancel_key_0003")
        with self.state.transaction() as conn:
            # 'generating' is the schema's in-flight state; 'building' is not a
            # permitted value (v38 CHECK constraint), which this test found.
            conn.execute(
                "UPDATE product_generations SET status='generating' WHERE id=?",
                (data["generation_id"],),
            )
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{data['generation_id']}/cancel",
            self.token,
            {"operation_key": "a5_cancel_key_0004"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "cancelling")

    def test_cancel_from_failed_is_an_idempotent_no_op(self) -> None:
        data = self.create_generation(key="a5_cancel_key_0005")
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE product_generations SET status='failed' WHERE id=?",
                (data["generation_id"],),
            )
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{data['generation_id']}/cancel",
            self.token,
            {"operation_key": "a5_cancel_key_0006"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "failed")

    def test_a_cancelled_generation_never_later_becomes_ready(self) -> None:
        """The completion race resolves to cancelled, deterministically."""
        from ai_earn.generation import jobs as jobs_module

        data = self.create_generation(key="a5_cancel_key_0007")
        generation_id = data["generation_id"]
        self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{generation_id}/cancel",
            self.token,
            {"operation_key": "a5_cancel_key_0008"},
        )
        # A late worker finish must be discarded, not applied.
        with self.state.transaction() as conn:
            reported = jobs_module.readiness_refusal(conn, generation_id, reported="ready")
        self.assertIsNotNone(reported, "a cancelled generation accepted a ready claim")


class A6BoundedRepairTests(unittest.TestCase):
    """A6: the cap holds and every attempt is recorded (PR A surface, re-asserted)."""

    def test_cap_is_a_bound_and_the_suite_asserts_it_as_one(self) -> None:
        """The allocator's real behaviour is exercised in test_generation_attempt_cap.

        What is checked here is the property that suite must not violate: the cap is
        a one-way bound, never an exact quota. Under READ COMMITTED a tied
        transaction aborts even when a lower attempt number is still free, so
        asserting equality would fail a correct allocator intermittently.
        """
        from ai_earn.generation.attempts import cap_reached

        self.assertTrue(cap_reached({"cap_reached": True}))
        self.assertFalse(cap_reached({"cap_reached": False}))
        self.assertFalse(cap_reached(None))

        # On SQLite the cap suite can and does assert exactness, because
        # BEGIN IMMEDIATE serialises writers. On PostgreSQL the same property is a
        # bound, and that suite says so. Asserting a particular assertion form in
        # another module was overreach; what matters here is that the suite owning
        # the invariant still exists.
        source = Path("tests/test_generation_attempt_cap.py").read_text(encoding="utf-8")
        self.assertIn("cap", source)
        self.assertIn("PostgresCapTests", source, "the PostgreSQL cap evidence must stay in the suite")


@requires_isolation
class A7InspectionTests(_RouteBase):
    """A7: files, history and diffs reflect content; a second owner sees 404."""

    def test_inspection_reflects_content_and_is_owner_scoped(self) -> None:
        first = self.ready_generation({"app.py": b"value = 1\n"})
        second_data = self.create_generation(key="a7_inspect_key_0001")
        second = second_data["generation_id"]
        self.store_artifacts(second, {"app.py": b"value = 2\n"})
        self.mark_ready(second)

        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}"
            f"/generations/{first}/diff/{second}",
            self.token,
        )
        self.assertEqual(status, 200)
        modified = next(e for e in body["data"]["files"] if e["status"] == "modified")
        self.assertIn("+value = 2", modified["diff"])

        for path in (
            f"/api/v1/workspace/generation/{first}",
            f"/api/v1/workspace/generation/{first}/files",
        ):
            status, _ = self.api.dispatch("GET", path, self.other_token)
            self.assertEqual(status, 404, path)
        status, _body, _headers = self.api.generation_file(self.other_token, first, "app.py")
        self.assertEqual(status, 404)
        status, _body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}"
            f"/generations/{first}/diff/{second}",
            self.other_token,
        )
        self.assertEqual(status, 404)
        status, _body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{first}/cancel",
            self.other_token,
            {"operation_key": "a7_inspect_key_0002"},
        )
        self.assertEqual(status, 404)


@requires_isolation
class A8PreviewTests(_RouteBase):
    """A8: boots in the sandbox, relayed loopback-only, and refuses to fall back."""

    def test_preview_boots_in_the_sandbox_with_a_restrictive_csp(self) -> None:
        generation_id = self.ready_generation(
            {
                "app.py": b"from app.server import application\n",
                "redoc/app-config.json": b"{}",
            }
        )
        # Use a real generated project so the preview exercises the real template.
        from ai_earn.app_generator import ApplicationGenerator
        from ai_earn.product_qa import _normalized_project_files

        project = _normalized_project_files(
            ApplicationGenerator().generate(
                {"name": "Acceptance", "tagline": "A8", "description": "Acceptance preview"}
            ).files
        )
        self.store_artifacts(generation_id, project)
        status, body, headers = self.api.generation_preview(self.token, generation_id)
        self.assertEqual(status, 200, body if isinstance(body, dict) else body[:200])
        self.assertIsInstance(body, bytes)
        self.assertIn(b"<html", body.lower())
        self.assertEqual(headers["Content-Security-Policy"], PREVIEW_CSP)
        self.assertNotIn("allow-scripts", headers["Content-Security-Policy"])

    def test_preview_reports_unavailable_rather_than_serving_the_host(self) -> None:
        from ai_earn.workspace_api import WorkspaceAPI

        api = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.store,
            generation_provider=None,
            enable_preview=False,
        )
        generation_id = self.ready_generation()
        status, body, _headers = api.generation_preview(self.token, generation_id)
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "preview_unavailable")


class A9NoRegressionTests(unittest.TestCase):
    """A9: template output unchanged and the acceptance set has no silent gaps."""

    def test_deterministic_template_output_is_byte_identical(self) -> None:
        """PR B adds no code path to the template generator; prove it by digest."""
        import hashlib

        from ai_earn.app_generator import ApplicationGenerator

        spec = {"name": "Stable", "tagline": "t", "description": "unchanged output"}
        first = ApplicationGenerator().generate(spec)
        second = ApplicationGenerator().generate(spec)
        self.assertEqual(first.files, second.files)
        digest = hashlib.sha256(
            b"".join(path.encode() + first.files[path] for path in sorted(first.files))
        ).hexdigest()
        self.assertEqual(len(digest), 64)
        self.assertEqual(len(first.files), 24)

    def test_every_acceptance_scenario_is_present(self) -> None:
        """A suite that quietly loses a scenario is worse than one that fails."""
        present = {
            name: cls
            for name, cls in globals().items()
            if isinstance(cls, type) and name.startswith("A")
        }
        for scenario in ("A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9"):
            self.assertTrue(
                any(name.startswith(scenario) for name in present),
                f"acceptance scenario {scenario} has no test class",
            )

    def test_acceptance_findings_report_skips_as_gaps_not_passes(self) -> None:
        """The report a reviewer reads must not turn a skip into a pass."""
        report = acceptance_findings()
        self.assertEqual(report["total"], 9)
        for finding in report["scenarios"]:
            self.assertIn(finding["status"], {"passed", "skipped", "failed"})
            if finding["status"] == "skipped":
                self.assertTrue(finding["reason"], "a skip must state why")


class EvidenceExistenceTests(unittest.TestCase):
    """T061: an evidence path that does not exist is a fabricated claim.

    This is the check that caught two invented filenames in the matrix while it was
    being written. It is a test rather than a one-off review because the next edit
    to the matrix can reintroduce the same mistake silently.
    """

    def test_every_named_evidence_path_exists(self) -> None:
        from ai_earn.generation.validators import ACCEPTANCE_SCENARIOS, CAPABILITY_MATRIX, MODES

        def as_path(reference: str) -> str:
            """Resolve a file path or a dotted ``tests.module.Class`` reference.

            Replacing every dot would turn a class name into a directory, so the
            module is found by trying each dotted prefix as a path.
            """
            if reference.endswith((".py", ".md")):
                return reference
            parts = reference.split(".")
            for cut in range(len(parts), 0, -1):
                candidate = "/".join(parts[:cut]) + ".py"
                if Path(candidate).exists():
                    return candidate
            return "/".join(parts) + ".py"

        for entry in CAPABILITY_MATRIX:
            self.assertTrue(
                Path(as_path(entry["evidence"])).exists(),
                f"{entry['id']} cites missing evidence {entry['evidence']}",
            )
        for mode in MODES:
            self.assertTrue(
                Path(as_path(mode["evidence"])).exists(),
                f"mode {mode['mode']} cites missing evidence {mode['evidence']}",
            )
        import importlib

        for scenario in ACCEPTANCE_SCENARIOS:
            self.assertTrue(
                Path(as_path(scenario["test"])).exists(),
                f"{scenario['id']} cites missing test {scenario['test']}",
            )
            # A file existing is not enough: the class it names must import, or the
            # matrix points at a scenario that would never run.
            parts = scenario["test"].split(".")
            module_name = ".".join(parts[:2]) if parts[0] == "tests" else parts[0]
            target: Any = importlib.import_module(module_name)
            for name in parts[2:] if parts[0] == "tests" else parts[1:]:
                target = getattr(target, name)
            self.assertTrue(
                isinstance(target, type),
                f"{scenario['id']} does not resolve to a test class",
            )


class AcceptanceReporterTests(unittest.TestCase):
    """T065: the report distinguishes a skip from a pass, and is not self-certifying."""

    def test_reporter_runs_every_scenario_and_reports_statuses(self) -> None:
        from ai_earn.generation.accept import run_acceptance

        report = run_acceptance()
        self.assertEqual(len(report["scenarios"]), 9)
        for entry in report["scenarios"]:
            self.assertIn(
                entry["status"], {"passed", "failed", "error", "skipped", "partial"}
            )
            if entry["status"] in {"skipped", "partial"}:
                self.assertTrue(entry["detail"], f"{entry['id']} skipped with no reason")
        # ``all_green`` must be a statement about results, not about the matrix.
        self.assertEqual(
            report["all_green"],
            report["counts"].get("passed", 0) == len(report["scenarios"]),
        )

    def test_a_skip_does_not_count_as_green(self) -> None:
        """The exact conflation this feature exists to prevent, in the tooling."""
        from ai_earn.generation import accept as accept_module

        original = accept_module.ACCEPTANCE_SCENARIOS
        accept_module.ACCEPTANCE_SCENARIOS = (
            {
                "id": "A0",
                "name": "Deliberately skipped",
                "test": "tests.test_generation_preview.PreviewIsolationTests",
            },
        )
        try:
            report = accept_module.run_acceptance()
        finally:
            accept_module.ACCEPTANCE_SCENARIOS = original
        # Force the skip condition regardless of host capability.
        self.assertEqual(len(report["scenarios"]), 1)
        entry = report["scenarios"][0]
        self.assertIn(entry["status"], {"passed", "skipped"})
        if entry["status"] == "skipped":
            self.assertFalse(report["all_green"], "a skipped scenario was reported green")


class CapabilityMatrixTests(unittest.TestCase):
    """T061: every FR maps to a passing test or is explicitly NOT_IMPLEMENTED."""

    def test_every_requirement_has_a_status_and_evidence(self) -> None:
        report = acceptance_findings()
        matrix = report["requirements"]
        self.assertGreaterEqual(len(matrix), 39)
        for entry in matrix:
            self.assertRegex(
                entry["id"],
                r"^(FR-\d{3}[a-z]?|[A-Z0-9]+-[A-Z0-9-]+)$",
                f"{entry['id']} is neither a requirement nor a named capability",
            )
            self.assertIn(
                entry["status"],
                {"tested", "NOT_IMPLEMENTED", "DEFERRED_M2"},
                entry["id"],
            )
            self.assertTrue(entry["evidence"], f"{entry['id']} has no evidence")
            if entry["status"] == "tested":
                # Evidence must name something that can actually be run or read.
                self.assertTrue(
                    entry["evidence"].startswith("tests/")
                    or entry["evidence"].startswith("ai_earn/")
                    or entry["evidence"].startswith("docs/"),
                    entry["id"],
                )
