"""Feature 004 M2 lifecycle contracts and end-to-end journeys."""
from __future__ import annotations

import hashlib
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests import private_temp_directory

from ai_earn.ai_assistant import AIProviderConfig
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.generation.artifacts import GeneratedArtifacts, GeneratedAttemptArtifacts
from ai_earn.generation.build import BuildOutcome, BuildResult
from ai_earn.lifecycle_states import STATES, TRANSITIONS, is_allowed
from ai_earn.product_fit import to_acknowledgment_fit
from ai_earn.product_lifecycle import (
    ProductLifecycleConflict,
    ProductLifecycleEvidenceError,
    ProductLifecycleNotFound,
    ProductLifecycleTransitionError,
)
from ai_earn.product_specifications import _normalize_current_fit
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, _check_integrity
from ai_earn.storage.artifact_store import InMemoryArtifactStore
from ai_earn.worker.cloud_worker import CloudWorker
from ai_earn.workspace_api import WorkspaceAPI


_PLAN = {
    "title": "Course Planner",
    "summary": "A small course planning web application.",
    "entities": [{"name": "course", "fields": [{"name": "title", "type": "text"}]}],
    "pages": [{"path": "/courses", "title": "Courses", "purpose": "List course plans"}],
    "api": [{"method": "GET", "path": "/api/courses", "purpose": "List course plans"}],
    "tests": ["Course listing is rendered"],
}
_FILES = {
    "files": [
        {
            "path": "app.py",
            "content": (
                "def application(environ, start_response):\n"
                "    start_response('200 OK', [('Content-Type', 'text/plain')])\n"
                "    return [b'course planner']\n"
            ),
        },
        {
            "path": "app/static/styles.css",
            "content": "body { margin: 0; }\n",
        },
        {
            "path": "tests/test_generated_application.py",
            "content": (
                "import unittest\n"
                "from app import application\n\n"
                "class ApplicationTests(unittest.TestCase):\n"
                "    def test_wsgi_response(self):\n"
                "        statuses = []\n"
                "        body = application({'PATH_INFO': '/'}, lambda status, headers: statuses.append(status))\n"
                "        self.assertEqual(statuses, ['200 OK'])\n"
                "        self.assertTrue(body)\n"
            ),
        },
    ]
}


class _FakeOllamaFixture:
    """Deterministic in-process Ollama-shaped output; never performs HTTP I/O."""

    def __init__(self) -> None:
        self.config = AIProviderConfig(
            provider="ollama",
            mode="sandbox",
            model="fixture-v1",
            base_url="http://127.0.0.1:11434",
        )

    def info(self) -> dict[str, str]:
        return {"provider": "ollama", "model": self.config.model}

    def is_available(self) -> bool:
        return True

    def generate(self, prompt: str) -> dict[str, str]:
        if "Repair one failed generated Python application" in prompt:
            output = json.dumps({
                "path": "app.py",
                "content": _FILES["files"][0]["content"] + "# deterministic fixture repair\n",
            })
        elif "You are generating the source files" in prompt:
            output = json.dumps(_FILES)
        else:
            output = json.dumps(_PLAN)
        return {"output": output}


class ProductLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        password_patch = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        password_patch.start()
        self.addCleanup(password_patch.stop)
        self.auth = AuthService(AuthStorage(self.root / "auth.sqlite3", create=True))
        self.auth.register("owner", "StrongPass!1234", "Owner")
        self.auth.register("other", "StrongPass!5678", "Other")
        self.token = self.auth.login("owner", "StrongPass!1234")
        self.other_token = self.auth.login("other", "StrongPass!5678")
        self.state = StateStorage(self.root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(
                self.root / f"before-v{version}.sqlite3", confirmed=True
            )
        self.artifacts = InMemoryArtifactStore()
        self.provider = _FakeOllamaFixture()
        self.api = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        self.lifecycle = self.api.product_lifecycle
        self.owner_id = str(self.auth.profile(self.token)["id"])
        self.idea_id = self.api.product_ideas.create(
            self.token,
            "Study Planning Toolkit",
            "A practical weekly study planner for learners and tutors.",
            operation_key="m2_lifecycle_idea_create",
        )

    def _create(self, *, key: str = "m2_lifecycle_create_01", max_repairs: int = 3) -> dict:
        return self.lifecycle.create(
            self.token,
            idea_id=self.idea_id,
            operation_key=key,
            max_repair_attempts=max_repairs,
        )

    def _specification(self, *, key: str, max_repairs: int = 3) -> dict:
        lifecycle = self._create(key=key + "_create", max_repairs=max_repairs)
        lifecycle = self.lifecycle.set_requirements(
            self.token,
            lifecycle["id"],
            requirements=["Weekly study plan", "Accessible progress view"],
            operation_key=key + "_req",
        )
        lifecycle = self.lifecycle.create_specification(
            self.token,
            lifecycle["id"],
            product_type="website_asset",
            operation_key=key + "_spec",
        )
        self.lifecycle.approve_specification(
            self.token,
            lifecycle["id"],
            revision_id=lifecycle["revision_id"],
            revision_hash=lifecycle["revision_hash"],
            confirmed=True,
            operation_key=key + "_approve",
        )
        return lifecycle

    def _blocking_fit(self, evaluation: dict) -> list[dict[str, str]]:
        current = _normalize_current_fit(to_acknowledgment_fit(evaluation))
        return [
            {"requirement_id": requirement_id, **details}
            for requirement_id, details in current.items()
        ]

    def _provider_consent(self, specification_id: str) -> dict[str, object]:
        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{specification_id}/generation",
            self.token,
        )
        self.assertEqual(status, 200, body)
        ready = body["data"]
        disclosure = ready["disclosure"]
        return {
            "confirmed": True,
            "provider": ready["provider"],
            "model": ready["model"],
            "mode": ready["mode"],
            "revision_id": ready["revision_id"],
            "revision_hash": ready["revision_hash"],
            "provider_config_sha256": disclosure["provider_config_sha256"],
            "disclosure_version": disclosure["version"],
            "disclosure_sha256": disclosure["sha256"],
        }

    def _acknowledged(self, *, key: str, max_repairs: int = 3) -> dict:
        record = self._specification(key=key, max_repairs=max_repairs)
        evaluated = self.lifecycle.evaluate_fit(
            self.token, record["id"], operation_key=key + "_fit_eval"
        )
        return self.lifecycle.acknowledge_fit(
            self.token,
            record["id"],
            revision_id=record["revision_id"],
            revision_hash=record["revision_hash"],
            blocking_requirements=self._blocking_fit(evaluated["fit_evaluation"]),
            confirmed=True,
            operation_key=key + "_fit_ack",
        )

    def _queue_ai(self, *, key: str, max_repairs: int = 3) -> tuple[dict, dict]:
        base = "/api/v1/workspace/product-lifecycles"
        status, body = self.api.dispatch(
            "POST",
            base,
            self.token,
            {"idea_id": self.idea_id, "max_repair_attempts": max_repairs},
            operation_key=key + "_create",
        )
        self.assertEqual(status, 201)
        lifecycle = body["data"]["lifecycle"]
        lifecycle_id = lifecycle["id"]

        status, body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/requirements",
            self.token,
            {"requirements": ["Weekly study plan", "Accessible progress view"]},
            operation_key=key + "_requirements",
        )
        self.assertEqual(status, 200)
        status, body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/specification",
            self.token,
            {"product_type": "website_asset"},
            operation_key=key + "_specification",
        )
        self.assertEqual(status, 201)
        lifecycle = body["data"]["lifecycle"]
        status, _body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/specification/approve",
            self.token,
            {
                "revision_id": lifecycle["revision_id"],
                "revision_hash": lifecycle["revision_hash"],
                "confirmed": True,
            },
            operation_key=key + "_spec_approve",
        )
        self.assertEqual(status, 200)
        status, body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/fit/evaluate",
            self.token,
            {},
            operation_key=key + "_fit_evaluate",
        )
        self.assertEqual(status, 200)
        evaluated = body["data"]["lifecycle"]
        status, body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/fit/acknowledge",
            self.token,
            {
                "revision_id": lifecycle["revision_id"],
                "revision_hash": lifecycle["revision_hash"],
                "blocking_requirements": self._blocking_fit(evaluated["fit_evaluation"]),
                "confirmed": True,
            },
            operation_key=key + "_fit_acknowledge",
        )
        self.assertEqual(status, 200)
        acknowledged = body["data"]["lifecycle"]
        status, body = self.api.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/generation/queue",
            self.token,
            {
                "engine": "ai",
                "provider_consent": self._provider_consent(lifecycle["specification_id"]),
            },
            operation_key=key + "_queue",
        )
        self.assertEqual(status, 202)
        return acknowledged, body["data"]["lifecycle"]

    def test_lifecycle_ai_queue_requires_consent_and_replay_rechecks_revocation(self) -> None:
        acknowledged = self._acknowledged(key="m2_lifecycle_consent_01", max_repairs=0)
        path = f"/api/v1/workspace/product-lifecycles/{acknowledged['id']}/generation/queue"
        operation_key = "m2_lifecycle_consent_queue_01"
        status, missing = self.api.dispatch(
            "POST", path, self.token, {"engine": "ai"}, operation_key=operation_key
        )
        self.assertEqual(status, 409)
        self.assertEqual(missing["error"]["code"], "provider_consent_required")
        with self.state.transaction() as conn:
            self.assertEqual(int(conn.execute("SELECT COUNT(*) FROM product_generations").fetchone()[0]), 0)

        consent = self._provider_consent(acknowledged["specification_id"])
        status, accepted = self.api.dispatch(
            "POST", path, self.token,
            {"engine": "ai", "provider_consent": consent},
            operation_key=operation_key,
        )
        self.assertEqual(status, 202, accepted)
        generation_id = accepted["data"]["lifecycle"]["generation"]["generation_id"]
        revoke_status, _ = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{generation_id}/consent/revoke",
            self.token,
            {},
            operation_key="m2_lifecycle_consent_revoke_01",
        )
        self.assertEqual(revoke_status, 200)
        replay_status, replay = self.api.dispatch(
            "POST", path,
            self.token,
            {"engine": "ai", "provider_consent": consent},
            operation_key=operation_key,
        )
        self.assertEqual(replay_status, 409)
        self.assertEqual(replay["error"]["code"], "provider_consent_required")

    def _worker(self) -> CloudWorker:
        return CloudWorker(
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            lease_seconds=30,
        )

    def _assert_integrity(self) -> None:
        with self.state.transaction() as conn:
            _check_integrity(conn)

    @staticmethod
    def _graph_updates(target_state: str) -> dict[str, str]:
        return {
            "SPECIFICATION": {
                "specification_id": "c" * 32,
                "revision_id": "d" * 32,
                "revision_hash": "e" * 64,
            },
            "FIT_EVALUATED": {"fit_evaluation_hash": "f" * 64},
            "GENERATION_QUEUED": {"generation_id": "a" * 32},
            "BUILT": {"artifact_sha256": "b" * 64},
        }.get(target_state, {})

    def _at_graph_state(
        self, target_state: str, *, key_prefix: str, max_repairs: int = 3
    ) -> dict:
        path_by_state = {
            "IDEA": [],
            "REQUIREMENTS": ["REQUIREMENTS"],
            "SPECIFICATION": ["REQUIREMENTS", "SPECIFICATION"],
            "FIT_EVALUATED": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED"],
            "FIT_ACKNOWLEDGED": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED"],
            "GENERATION_QUEUED": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED"],
            "GENERATING": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING"],
            "BUILT": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING", "BUILT"],
            "TESTED": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED"],
            "REPAIRING": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "REPAIRING"],
            "PREVIEW_READY": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "PREVIEW_READY"],
            "OWNER_RELEASE_APPROVED": ["REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "PREVIEW_READY", "OWNER_RELEASE_APPROVED"],
            "REJECTED": ["REJECTED"],
            "FAILED": ["FAILED"],
            "CANCELLED": ["CANCELLED"],
        }
        lifecycle = self._create(key=key_prefix + "_create", max_repairs=max_repairs)
        for index, next_state in enumerate(path_by_state[target_state]):
            source_state = lifecycle["state"]
            updates = self._graph_updates(next_state) or None
            lifecycle = self.lifecycle._advance(
                self.token,
                lifecycle["id"],
                source=source_state,
                target=next_state,
                action="graph_seed",
                operation_key=f"{key_prefix}_seed_{index:02d}",
                details={"seed": True},
                updates=updates,
                repair_number=(lifecycle["repair_attempts"] + 1) if next_state == "REPAIRING" else None,
            )
        self.assertEqual(lifecycle["state"], target_state)
        return lifecycle

    def test_create_is_idempotent_owner_scoped_and_append_only(self) -> None:
        first = self._create(key="m2_create_idempotent_01")
        replay = self._create(key="m2_create_idempotent_01")
        self.assertEqual(first["id"], replay["id"])
        self.assertEqual(first["events"], replay["events"])
        self.assertEqual(first["state"], "IDEA")
        self.assertEqual(len(first["events"]), 1)
        with self.assertRaises(ProductLifecycleConflict):
            self.lifecycle.create(
                self.token,
                idea_id=self.idea_id,
                operation_key="m2_create_idempotent_01",
                max_repair_attempts=1,
            )
        with self.assertRaises(ProductLifecycleNotFound):
            self.lifecycle.get(self.other_token, first["id"], recover=False)
        foreign_idea = self.api.product_ideas.create(
            self.other_token,
            "Foreign idea",
            "This idea belongs to a different owner.",
            operation_key="m2_foreign_idea_create_01",
        )
        with self.assertRaises(ProductLifecycleNotFound):
            self.lifecycle.create(
                self.token,
                idea_id=foreign_idea,
                operation_key="m2_foreign_idea_lifecycle_01",
            )
        self._assert_integrity()

    def test_restart_preserves_each_pre_generation_nonterminal_state(self) -> None:
        snapshots = []
        idea = self._create(key="m2_restart_idea_state_01")
        snapshots.append(idea)

        requirements = self.lifecycle.set_requirements(
            self.token,
            self._create(key="m2_restart_requirements_create_01")["id"],
            requirements=["A restart-safe requirements record"],
            operation_key="m2_restart_requirements_set_01",
        )
        snapshots.append(requirements)

        specification = self._specification(key="m2_restart_specification_01")
        snapshots.append(specification)

        evaluated = self._specification(key="m2_restart_fit_eval_01")
        evaluated = self.lifecycle.evaluate_fit(
            self.token, evaluated["id"], operation_key="m2_restart_fit_evaluate_01"
        )
        snapshots.append(evaluated)

        acknowledged = self._acknowledged(key="m2_restart_fit_ack_01")
        snapshots.append(acknowledged)

        expected_states = [
            "IDEA", "REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED"
        ]
        self.assertEqual([item["state"] for item in snapshots], expected_states)
        for index, before in enumerate(snapshots):
            with self.subTest(state=before["state"]):
                restarted = WorkspaceAPI(
                    self.auth,
                    self.state,
                    artifact_store=self.artifacts,
                    generation_provider=self.provider,
                    enable_preview=False,
                )
                recovered = restarted.product_lifecycle.get(self.token, before["id"])
                replay = restarted.product_lifecycle.get(self.token, before["id"])
                self.assertEqual(recovered["state"], expected_states[index])
                self.assertEqual(recovered["version"], before["version"])
                self.assertEqual(recovered["events"], before["events"])
                self.assertEqual(replay["events"], recovered["events"])
        self._assert_integrity()

    def test_restart_recovers_generation_queued_to_generating_without_inventing_success(self) -> None:
        acknowledged, queued = self._queue_ai(key="m2_restart_generating_01", max_repairs=1)
        lifecycle_id = acknowledged["id"]
        generation_id = queued["generation"]["generation_id"]
        with self.state.transaction() as conn:
            job = conn.execute(
                "SELECT job_id FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, self.owner_id),
            ).fetchone()
        self.assertIsNotNone(job)
        job_id = str(job["job_id"])
        jobs = self.api.generation_routes._jobs()
        from ai_earn.generation.jobs import claim_and_run

        def simulated_process_exit(_payload: dict) -> dict:
            raise RuntimeError("simulated process exit after durable generating transition")

        with self.assertRaisesRegex(RuntimeError, "simulated process exit"):
            claim_and_run(self.state, jobs, job_id, simulated_process_exit)

        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        generating = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(generating["state"], "GENERATING")
        self.assertEqual(generating["events"][-1]["to_state"], "GENERATING")
        self.assertEqual(len(generating["events"]), len(queued["events"]) + 1)
        repeated = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        ).product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(repeated["state"], "GENERATING")
        self.assertEqual(repeated["events"], generating["events"])
        with self.state.transaction() as conn:
            generation = conn.execute(
                "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, self.owner_id),
            ).fetchone()
            attempts = int(conn.execute(
                "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=? AND owner_id=?",
                (generation_id, self.owner_id),
            ).fetchone()[0])
        with jobs.transaction() as conn:
            worker_job = conn.execute(
                "SELECT status FROM worker_jobs WHERE id=? AND owner_id=?",
                (job_id, self.owner_id),
            ).fetchone()
        self.assertEqual(str(generation["status"]), "generating")
        self.assertEqual(str(worker_job["status"]), "leased")
        self.assertEqual(attempts, 0)
        self._assert_integrity()

    def test_concurrent_idempotent_replay_and_competing_transition_are_serialized(self) -> None:
        lifecycle = self._create(key="m2_concurrency_create_01")

        def set_requirements(values: list[str], key: str):
            try:
                return self.lifecycle.set_requirements(
                    self.token,
                    lifecycle["id"],
                    requirements=values,
                    operation_key=key,
                )
            except ProductLifecycleTransitionError:
                return None

        same_key_values = ["Weekly plan", "Accessible progress"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            identical = list(pool.map(
                lambda _index: set_requirements(same_key_values, "m2_concurrent_same_key_01"),
                range(4),
            ))
        self.assertTrue(all(result is not None for result in identical))
        self.assertEqual({result["version"] for result in identical if result is not None}, {2})

        competing_lifecycle = self._create(key="m2_concurrent_competing_01")

        def competing_transition(item: tuple[list[str], str]):
            try:
                return self.lifecycle.set_requirements(
                    self.token,
                    competing_lifecycle["id"],
                    requirements=item[0],
                    operation_key=item[1],
                )
            except ProductLifecycleTransitionError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            competing = list(pool.map(
                competing_transition,
                [
                    (["Owner choice A"], "m2_concurrent_choice_a_01"),
                    (["Owner choice B"], "m2_concurrent_choice_b_01"),
                ],
            ))
        self.assertEqual(sum(result is not None for result in competing), 1)
        final = self.lifecycle.get(self.token, competing_lifecycle["id"], recover=False)
        self.assertEqual(final["state"], "REQUIREMENTS")
        self.assertEqual(final["version"], 2)
        self.assertEqual(len(final["events"]), 2)
        self.assertIn(final["requirements"], [["Owner choice A"], ["Owner choice B"]])
        self._assert_integrity()

    def test_every_allowed_edge_succeeds_and_every_disallowed_edge_is_atomic(self) -> None:
        states = sorted(STATES)
        self.assertTrue(is_allowed(None, "IDEA"))
        for source in states:
            allowed = set(TRANSITIONS[source])
            self.assertEqual(
                {target for target in states if is_allowed(source, target)}, allowed
            )
            with self.subTest(source=source, kind="disallowed"):
                lifecycle = self._at_graph_state(source, key_prefix=f"m2_graph_bad_{source.lower()}_01")
                for target in states:
                    if target in allowed:
                        continue
                    before = lifecycle
                    with self.assertRaises(ProductLifecycleTransitionError):
                        self.lifecycle._advance(
                            self.token,
                            lifecycle["id"],
                            source=source,
                            target=target,
                            action="graph_probe",
                            operation_key=f"bad-{source.lower()}-{target.lower()}-01",
                            details={"source": source, "target": target},
                        )
                    after = self.lifecycle.get(self.token, lifecycle["id"], recover=False)
                    self.assertEqual(after["state"], before["state"])
                    self.assertEqual(after["version"], before["version"])
                    self.assertEqual(after["events"], before["events"])
            for target in sorted(allowed):
                with self.subTest(source=source, target=target, kind="allowed"):
                    lifecycle = self._at_graph_state(
                        source, key_prefix=f"m2_graph_edge_{source.lower()}_{target.lower()}_01"
                    )
                    result = self.lifecycle._advance(
                        self.token,
                        lifecycle["id"],
                        source=source,
                        target=target,
                        action="graph_probe",
                        operation_key=f"edge-{source.lower()}-{target.lower()}-01",
                        details={"source": source, "target": target},
                        updates=self._graph_updates(target) or None,
                        repair_number=(lifecycle["repair_attempts"] + 1) if target == "REPAIRING" else None,
                    )
                    self.assertEqual(result["state"], target)
                    self.assertEqual(result["version"], lifecycle["version"] + 1)
                    self.assertEqual(len(result["events"]), len(lifecycle["events"]) + 1)
                    self.assertEqual(result["events"][-1]["from_state"], source)
                    self.assertEqual(result["events"][-1]["to_state"], target)
        self._assert_integrity()

    def test_specification_fit_acknowledgment_binds_exact_revision(self) -> None:
        record = self._specification(key="m2_happy_prefix_01")
        evaluated = self.lifecycle.evaluate_fit(
            self.token, record["id"], operation_key="m2_happy_fit_eval_01"
        )
        blocking = self._blocking_fit(evaluated["fit_evaluation"])
        acknowledged = self.lifecycle.acknowledge_fit(
            self.token,
            record["id"],
            revision_id=record["revision_id"],
            revision_hash=record["revision_hash"],
            blocking_requirements=blocking,
            confirmed=True,
            operation_key="m2_happy_fit_ack_01",
        )
        self.assertEqual(acknowledged["state"], "FIT_ACKNOWLEDGED")
        ack = self.api.product_specifications.fit_acknowledgment(
            self.token, record["specification_id"], revision_id=record["revision_id"]
        )
        self.assertEqual(ack["revision_id"], record["revision_id"])
        self.assertEqual(ack["content_hash"], record["revision_hash"])
        self.assertEqual(acknowledged["events"][-1]["revision_hash"], record["revision_hash"])
        self._assert_integrity()

    def test_stale_fit_acknowledgment_is_refused_without_advancing(self) -> None:
        record = self._specification(key="m2_stale_fit_0001")
        evaluated = self.lifecycle.evaluate_fit(
            self.token, record["id"], operation_key="m2_stale_fit_eval_01"
        )
        blocking = self._blocking_fit(evaluated["fit_evaluation"])
        self.api.product_specifications.patch(
            self.token,
            record["specification_id"],
            patch={"description": "A revised owner-authored planning brief."},
            operation_key="m2_stale_spec_patch_01",
            expected_revision_id=record["revision_id"],
            expected_hash=record["revision_hash"],
        )
        before = self.lifecycle.get(self.token, record["id"], recover=False)
        with self.assertRaises(ProductLifecycleEvidenceError):
            self.lifecycle.acknowledge_fit(
                self.token,
                record["id"],
                revision_id=record["revision_id"],
                revision_hash=record["revision_hash"],
                blocking_requirements=blocking,
                confirmed=True,
                operation_key="m2_stale_fit_ack_01",
            )
        after = self.lifecycle.get(self.token, record["id"], recover=False)
        self.assertEqual(after["state"], "FIT_EVALUATED")
        self.assertEqual(after["version"], before["version"])
        self.assertEqual(after["events"], before["events"])

    def test_effectful_lifecycle_requests_replay_without_repeating_side_effects(self) -> None:
        created = self._create(key="m2_action_replay_create_01")
        requirements = self.lifecycle.set_requirements(
            self.token,
            created["id"],
            requirements=["A durable course planner"],
            operation_key="m2_action_replay_requirements_01",
        )
        specification = self.lifecycle.create_specification(
            self.token,
            requirements["id"],
            product_type="website_asset",
            operation_key="m2_action_replay_specification_01",
        )
        specification_replay = self.lifecycle.create_specification(
            self.token,
            requirements["id"],
            product_type="website_asset",
            operation_key="m2_action_replay_specification_01",
        )
        self.assertEqual(specification_replay["specification_id"], specification["specification_id"])
        self.assertEqual(specification_replay["events"], specification["events"])

        self.lifecycle.approve_specification(
            self.token,
            specification["id"],
            revision_id=specification["revision_id"],
            revision_hash=specification["revision_hash"],
            confirmed=True,
            operation_key="m2_action_replay_spec_approve_01",
        )
        evaluated = self.lifecycle.evaluate_fit(
            self.token, specification["id"], operation_key="m2_action_replay_fit_eval_01"
        )
        evaluated_replay = self.lifecycle.evaluate_fit(
            self.token, specification["id"], operation_key="m2_action_replay_fit_eval_01"
        )
        self.assertEqual(evaluated_replay["events"], evaluated["events"])
        self.assertEqual(evaluated_replay["fit_evaluation"], evaluated["fit_evaluation"])

        blocking = self._blocking_fit(evaluated["fit_evaluation"])
        acknowledged = self.lifecycle.acknowledge_fit(
            self.token,
            specification["id"],
            revision_id=specification["revision_id"],
            revision_hash=specification["revision_hash"],
            blocking_requirements=blocking,
            confirmed=True,
            operation_key="m2_action_replay_fit_ack_01",
        )
        acknowledged_replay = self.lifecycle.acknowledge_fit(
            self.token,
            specification["id"],
            revision_id=specification["revision_id"],
            revision_hash=specification["revision_hash"],
            blocking_requirements=blocking,
            confirmed=True,
            operation_key="m2_action_replay_fit_ack_01",
        )
        self.assertEqual(acknowledged_replay["events"], acknowledged["events"])

        consent = self._provider_consent(specification["specification_id"])
        queued = self.lifecycle.queue_generation(
            self.token,
            specification["id"],
            engine="ai",
            provider_consent=consent,
            operation_key="m2_action_replay_queue_01",
        )
        queued_replay = self.lifecycle.queue_generation(
            self.token,
            specification["id"],
            engine="ai",
            provider_consent=consent,
            operation_key="m2_action_replay_queue_01",
        )
        self.assertEqual(queued_replay["generation_id"], queued["generation_id"])
        self.assertEqual(queued_replay["events"], queued["events"])
        self.assertEqual(queued_replay["generation"]["accepted_status"], 200)
        with self.state.transaction() as conn:
            generation_count = int(conn.execute(
                "SELECT COUNT(*) FROM product_generations WHERE owner_id=?",
                (self.owner_id,),
            ).fetchone()[0])
        with self.api.generation_routes._jobs().transaction() as conn:
            job_count = int(conn.execute(
                "SELECT COUNT(*) FROM worker_jobs WHERE owner_id=? AND job_type='product_generation'",
                (self.owner_id,),
            ).fetchone()[0])
        self.assertEqual(generation_count, 1)
        self.assertEqual(job_count, 1)
        self._assert_integrity()

    def test_repair_counter_is_separate_and_cannot_advance_past_budget(self) -> None:
        lifecycle = self._at_graph_state(
            "TESTED", key_prefix="m2_repair_counter_01", max_repairs=1
        )
        lifecycle = self.lifecycle._advance(
            self.token,
            lifecycle["id"],
            source="TESTED",
            target="REPAIRING",
            action="repair_started",
            operation_key="m2_repair_first_0001",
            details={"repair_number": 1},
            repair_number=1,
        )
        lifecycle = self.lifecycle._advance(
            self.token,
            lifecycle["id"],
            source="REPAIRING",
            target="BUILT",
            action="repair_built",
            operation_key="m2_repair_built_0001",
            details={"repair_number": 1},
        )
        lifecycle = self.lifecycle._advance(
            self.token,
            lifecycle["id"],
            source="BUILT",
            target="TESTED",
            action="repair_tested",
            operation_key="m2_repair_tested_01",
            details={"repair_number": 1},
        )
        before = lifecycle
        with self.assertRaises(ProductLifecycleEvidenceError):
            self.lifecycle._advance(
                self.token,
                lifecycle["id"],
                source="TESTED",
                target="REPAIRING",
                action="repair_started",
                operation_key="m2_repair_exhausted_01",
                details={"repair_number": 2},
                repair_number=2,
            )
        after = self.lifecycle.get(self.token, lifecycle["id"], recover=False)
        self.assertEqual(after["state"], "TESTED")
        self.assertEqual(after["repair_attempts"], 1)
        self.assertEqual(after["version"], before["version"])
        self.assertEqual(after["events"], before["events"])

    def test_api_envelope_records_bounded_failure_and_hides_foreign_lifecycle(self) -> None:
        status, body = self.api.dispatch(
            "POST",
            "/api/v1/workspace/product-lifecycles",
            self.token,
            {"idea_id": self.idea_id, "operation_key": "m2_api_create_0001"},
        )
        self.assertEqual(status, 201)
        lifecycle_id = body["data"]["lifecycle"]["id"]
        before = body["data"]["lifecycle"]
        list_status, listed = self.api.dispatch(
            "GET", "/api/v1/workspace/product-lifecycles", self.token
        )
        detail_status, detail = self.api.dispatch(
            "GET", f"/api/v1/workspace/product-lifecycles/{lifecycle_id}", self.token
        )
        self.assertEqual(list_status, 200)
        self.assertEqual(detail_status, 200)
        self.assertEqual(listed["data"]["items"][0]["id"], lifecycle_id)
        self.assertEqual(detail["data"]["lifecycle"]["id"], lifecycle_id)
        before = detail["data"]["lifecycle"]
        status, failure = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-lifecycles/{lifecycle_id}/fit/evaluate",
            self.token,
            {"operation_key": "m2_api_bad_transition_01"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(failure["error"]["code"], "product_lifecycle_conflict")
        after = self.lifecycle.get(self.token, lifecycle_id, recover=False)
        self.assertEqual(after["state"], "IDEA")
        self.assertEqual(after["version"], before["version"])
        self.assertEqual(after["events"], before["events"])
        self.assertEqual(after["failure_code"], "ProductLifecycleTransitionError")
        self.assertLessEqual(len(after["failure_detail"]), 1000)
        own_status, _ = self.api.dispatch(
            "GET", f"/api/v1/workspace/product-lifecycles/{lifecycle_id}", self.other_token
        )
        missing_status, _ = self.api.dispatch(
            "GET", f"/api/v1/workspace/product-lifecycles/{'f' * 32}", self.other_token
        )
        self.assertEqual(own_status, 404)
        self.assertEqual(missing_status, 404)
        self._assert_integrity()

    def test_restart_reconciles_worker_attempts_repair_preview_and_owner_release(self) -> None:
        acknowledged, queued = self._queue_ai(key="m2_restart_journey_01", max_repairs=1)
        lifecycle_id = acknowledged["id"]
        generation_id = queued["generation"]["generation_id"]
        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        queued_first = restarted.product_lifecycle.get(self.token, lifecycle_id)
        queued_replay = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(queued_first["state"], "GENERATION_QUEUED")
        self.assertEqual(queued_replay["events"], queued_first["events"])
        worker = self._worker()
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        failed = BuildResult(
            outcome=BuildOutcome.FAILED,
            detail="The first isolated build exposed a responsive-layout issue.",
            executed=True,
            duration_ms=5,
            error_class="test_failure",
        )
        passed = BuildResult(
            outcome=BuildOutcome.PASSED,
            detail="The repaired project tests passed in the isolated build runner.",
            executed=True,
            duration_ms=7,
        )
        with patch("ai_earn.generation.build.build_project", side_effect=[failed, passed]) as build:
            worker_result = worker.execute_claimed_job(claimed)
        self.assertEqual(worker_result["result"]["status"], "ready")
        self.assertEqual(build.call_count, 2)

        # A new API/service facade after worker completion represents a process
        # restart. It reconstructs progress only from persisted jobs, attempts,
        # revision bindings, and immutable per-attempt artifacts.
        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        recovered = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(recovered["state"], "TESTED")
        self.assertEqual(recovered["repair_attempts"], 1)
        self.assertEqual(
            [event["to_state"] for event in recovered["events"]][-7:],
            ["GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "REPAIRING", "BUILT", "TESTED"],
        )
        repair_event = next(
            event for event in recovered["events"] if event["action"] == "generation_repair_started"
        )
        self.assertEqual(repair_event["repair_number"], 1)
        self.assertEqual(repair_event["details"]["attempt_number"], 2)
        attempt_events = [
            event for event in recovered["events"] if event["action"] == "generation_attempt_built"
        ]
        self.assertEqual(len(attempt_events), 2)
        self.assertNotEqual(
            attempt_events[0]["artifact_sha256"], attempt_events[1]["artifact_sha256"]
        )
        base = "/api/v1/workspace/product-lifecycles"
        preview_headers = {
            "X-Preview-Session": "a" * 32,
            "X-Preview-Isolation": "linux-user-net-mount-namespace",
            "Content-Security-Policy": "sandbox allow-same-origin; default-src 'none'; style-src 'self' 'unsafe-inline'",
        }
        with patch.object(
            restarted.generation_routes,
            "preview",
            return_value=(200, {"ok": True}, preview_headers),
        ):
            status, body = restarted.dispatch(
                "POST",
                f"{base}/{lifecycle_id}/preview-ready",
                self.token,
                {},
                operation_key="m2_restart_preview_01",
            )
        self.assertEqual(status, 200)
        preview_ready = body["data"]["lifecycle"]
        self.assertEqual(preview_ready["state"], "PREVIEW_READY")
        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        preview_ready = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(preview_ready["state"], "PREVIEW_READY")
        with patch.object(restarted.generation_routes, "preview") as preview:
            preview_replay = restarted.product_lifecycle.prepare_preview(
                self.token, lifecycle_id, operation_key="m2_restart_preview_01"
            )
        preview.assert_not_called()
        self.assertEqual(preview_replay["events"], preview_ready["events"])
        preview_event = preview_ready["events"][-1]
        preview_binding = preview_event["details"]["preview_binding"]
        self.assertEqual(preview_binding["revision_id"], preview_ready["revision_id"])
        self.assertEqual(preview_binding["revision_hash"], preview_ready["revision_hash"])
        self.assertEqual(preview_binding["artifact_sha256"], preview_ready["artifact_sha256"])
        self.assertEqual(preview_binding["preview"]["session_id"], "a" * 32)
        self.assertEqual(
            preview_event["details"]["preview_binding_sha256"],
            hashlib.sha256(
                json.dumps(preview_binding, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest(),
        )
        status, failure = restarted.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/release/approve",
            self.token,
            {
                "revision_id": recovered["revision_id"],
                "revision_hash": recovered["revision_hash"],
                "artifact_sha256": "0" * 64,
                "confirmed": True,
            },
            operation_key="m2_wrong_artifact_release_01",
        )
        self.assertEqual(status, 409)
        self.assertEqual(failure["error"]["code"], "product_lifecycle_conflict")
        still_preview = restarted.product_lifecycle.get(self.token, lifecycle_id, recover=False)
        self.assertEqual(still_preview["state"], "PREVIEW_READY")
        status, body = restarted.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/release/approve",
            self.token,
            {
                "revision_id": still_preview["revision_id"],
                "revision_hash": still_preview["revision_hash"],
                "artifact_sha256": still_preview["artifact_sha256"],
                "confirmed": True,
            },
            operation_key="m2_correct_release_01",
        )
        self.assertEqual(status, 200)
        approved = body["data"]["lifecycle"]
        self.assertEqual(approved["state"], "OWNER_RELEASE_APPROVED")
        self.assertEqual(approved["events"][-1]["artifact_sha256"], still_preview["artifact_sha256"])
        status, replay = restarted.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/release/approve",
            self.token,
            {
                "revision_id": still_preview["revision_id"],
                "revision_hash": still_preview["revision_hash"],
                "artifact_sha256": still_preview["artifact_sha256"],
                "confirmed": True,
            },
            operation_key="m2_correct_release_01",
        )
        self.assertEqual(status, 200)
        self.assertEqual(replay["data"]["lifecycle"]["events"], approved["events"])
        status, conflict = restarted.dispatch(
            "POST",
            f"{base}/{lifecycle_id}/release/approve",
            self.token,
            {
                "revision_id": still_preview["revision_id"],
                "revision_hash": still_preview["revision_hash"],
                "artifact_sha256": "f" * 64,
                "confirmed": True,
            },
            operation_key="m2_correct_release_01",
        )
        self.assertEqual(status, 409)
        self.assertEqual(conflict["error"]["code"], "product_lifecycle_conflict")
        after_conflict = restarted.product_lifecycle.get(self.token, lifecycle_id, recover=False)
        self.assertEqual(after_conflict["events"], approved["events"])
        self.assertEqual(queued["generation"]["generation_id"], generation_id)
        self._assert_integrity()

    def test_preview_readiness_requires_successful_preview_and_current_revision(self) -> None:
        acknowledged, queued = self._queue_ai(key="m2_preview_gate_journey_01", max_repairs=0)
        worker = self._worker()
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        passed = BuildResult(
            outcome=BuildOutcome.PASSED,
            detail="The project test suite passed before the preview gate checks.",
            executed=True,
            duration_ms=4,
        )
        with patch("ai_earn.generation.build.build_project", return_value=passed):
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "ready")

        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        lifecycle_id = acknowledged["id"]
        tested = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(tested["state"], "TESTED")
        before = tested
        with patch.object(
            restarted.generation_routes,
            "preview",
            return_value=(503, {"error": "preview unavailable"}, {}),
        ) as preview:
            with self.assertRaises(ProductLifecycleEvidenceError):
                restarted.product_lifecycle.prepare_preview(
                    self.token, lifecycle_id, operation_key="m2_preview_failed_status_01"
                )
        preview.assert_called_once()
        after_failed_preview = restarted.product_lifecycle.get(
            self.token, lifecycle_id, recover=False
        )
        self.assertEqual(after_failed_preview["state"], "TESTED")
        self.assertEqual(after_failed_preview["version"], before["version"])
        self.assertEqual(after_failed_preview["events"], before["events"])

        restarted.product_specifications.patch(
            self.token,
            tested["specification_id"],
            patch={"description": "A revised owner-authored brief after testing."},
            operation_key="m2_preview_stale_spec_patch_01",
            expected_revision_id=tested["revision_id"],
            expected_hash=tested["revision_hash"],
        )
        with patch.object(restarted.generation_routes, "preview") as preview:
            with self.assertRaises(ProductLifecycleEvidenceError):
                restarted.product_lifecycle.prepare_preview(
                    self.token, lifecycle_id, operation_key="m2_preview_stale_revision_01"
                )
        preview.assert_not_called()
        after_stale_revision = restarted.product_lifecycle.get(
            self.token, lifecycle_id, recover=False
        )
        self.assertEqual(after_stale_revision["state"], "TESTED")
        self.assertEqual(after_stale_revision["version"], before["version"])
        self.assertEqual(after_stale_revision["events"], before["events"])
        self.assertEqual(queued["generation"]["status"], "queued")
        self._assert_integrity()

    def test_factory_release_approval_crash_reconciles_and_replays_bound_evidence(self) -> None:
        acknowledged = self._acknowledged(key="m2_factory_release_recovery_01", max_repairs=0)
        queued = self.lifecycle.queue_generation(
            self.token,
            acknowledged["id"],
            engine="factory",
            operation_key="m2_factory_release_queue_01",
        )
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Factory package tests passed."),
        ):
            tested = self.lifecycle.run_factory_generation(
                self.token,
                acknowledged["id"],
                operation_key="m2_factory_release_run_01",
            )
        self.assertEqual(tested["state"], "TESTED")
        preview_ready = self.lifecycle.prepare_preview(
            self.token,
            acknowledged["id"],
            operation_key="m2_factory_release_preview_01",
        )
        passed_browser_checks = [
            {"id": "browser_console_errors", "status": "passed", "evidence": "No console errors."},
            {"id": "browser_interactions", "status": "passed", "evidence": "Form validation passed."},
            {"id": "browser_accessibility", "status": "passed", "evidence": "Keyboard access passed."},
            {"id": "browser_responsiveness", "status": "passed", "evidence": "Mobile layout passed."},
            {"id": "browser_navigation", "status": "passed", "evidence": "Local navigation passed."},
            {"id": "browser_performance", "status": "passed", "evidence": "Render timing passed."},
        ]
        self.api.product_factory.record_browser_qa(
            self.token, queued["factory_job_id"], checks=passed_browser_checks
        )
        release_values = {
            "revision_id": preview_ready["revision_id"],
            "revision_hash": preview_ready["revision_hash"],
            "artifact_sha256": preview_ready["artifact_sha256"],
            "confirmed": True,
        }
        with patch.object(
            self.lifecycle,
            "_advance",
            side_effect=RuntimeError("simulated process exit after factory approval audit"),
        ):
            with self.assertRaisesRegex(RuntimeError, "simulated process exit"):
                self.lifecycle.approve_release(
                    self.token,
                    acknowledged["id"],
                    **release_values,
                    operation_key="m2_factory_release_approve_01",
                )
        self.assertEqual(
            self.api.product_factory.get_job(self.token, queued["factory_job_id"])["stage"],
            "ready_to_sell",
        )

        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        recovered = restarted.product_lifecycle.approve_release(
            self.token,
            acknowledged["id"],
            **release_values,
            operation_key="m2_factory_release_approve_01",
        )
        self.assertEqual(recovered["state"], "OWNER_RELEASE_APPROVED")
        release_events = [
            event for event in recovered["events"]
            if event["action"] == "owner_release_approved"
        ]
        self.assertEqual(len(release_events), 1)
        release_event = release_events[0]
        self.assertEqual(release_event["revision_id"], release_values["revision_id"])
        self.assertEqual(release_event["revision_hash"], release_values["revision_hash"])
        self.assertEqual(release_event["artifact_sha256"], release_values["artifact_sha256"])
        replay = restarted.product_lifecycle.approve_release(
            self.token,
            acknowledged["id"],
            **release_values,
            operation_key="m2_factory_release_approve_01",
        )
        self.assertEqual(replay["events"], recovered["events"])
        with self.assertRaises(ProductLifecycleEvidenceError):
            restarted.product_lifecycle.approve_release(
                self.token,
                acknowledged["id"],
                **{**release_values, "artifact_sha256": "f" * 64},
                operation_key="m2_factory_release_approve_01",
            )
        self._assert_integrity()

    def test_factory_repair_uses_durable_lifecycle_number_not_qa_history(self) -> None:
        acknowledged = self._acknowledged(key="m2_factory_repair_01", max_repairs=1)
        queued = self.lifecycle.queue_generation(
            self.token,
            acknowledged["id"],
            engine="factory",
            operation_key="m2_factory_repair_queue_01",
        )
        self.assertTrue(queued["factory_job_id"])
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Lifecycle factory sandbox test stub."),
        ):
            tested = self.lifecycle.run_factory_generation(
                self.token,
                acknowledged["id"],
                operation_key="m2_factory_repair_run_01",
            )
        self.assertEqual(tested["state"], "TESTED")
        self.assertEqual(tested["repair_attempts"], 0)

        browser_checks = [
            {"id": "browser_console_errors", "status": "passed", "evidence": "No preview runtime errors were observed."},
            {"id": "browser_interactions", "status": "passed", "evidence": "Local form validation completed without network access."},
            {"id": "browser_accessibility", "status": "passed", "evidence": "Preview landmarks and keyboard focus passed."},
            {"id": "browser_responsiveness", "status": "failed", "evidence": "The mobile viewport showed horizontal overflow.", "failure_details": "Content exceeded the 390 pixel viewport."},
            {"id": "browser_navigation", "status": "passed", "evidence": "All configured local routes rendered."},
            {"id": "browser_performance", "status": "passed", "evidence": "Preview checks completed within the client budget."},
        ]
        self.api.product_factory.record_browser_qa(
            self.token, queued["factory_job_id"], checks=browser_checks
        )
        base = "/api/v1/workspace/product-lifecycles"
        status, proposal_body = self.api.dispatch(
            "POST",
            f"{base}/{acknowledged['id']}/repair/proposal",
            self.token,
            {"check_id": "responsive_layout"},
        )
        self.assertEqual(status, 200)
        proposal = proposal_body["data"]["repair"]
        self.assertEqual(proposal["repair_number"], 1)
        with patch.object(
            self.api.product_factory,
            "apply_safe_repair",
            side_effect=RuntimeError("simulated process exit before factory repair commit"),
        ):
            status, failure = self.api.dispatch(
                "POST",
                f"{base}/{acknowledged['id']}/repair/apply",
                self.token,
                {
                    "check_id": "responsive_layout",
                    "confirmed": True,
                    "confirmation_sha256": proposal["confirmation_sha256"],
                },
                operation_key="m2_factory_repair_apply_01",
            )
        self.assertEqual(status, 503)
        self.assertEqual(failure["error"]["code"], "workspace_unavailable")
        interrupted = self.lifecycle.get(self.token, acknowledged["id"], recover=True)
        self.assertEqual(interrupted["state"], "REPAIRING")
        self.assertEqual(interrupted["repair_attempts"], 1)
        with patch(
            "ai_earn.product_qa._test_suite",
            return_value=("passed", "", "Repaired factory package tests passed."),
        ):
            status, repaired_body = self.api.dispatch(
                "POST",
                f"{base}/{acknowledged['id']}/repair/apply",
                self.token,
                {
                    "check_id": "responsive_layout",
                    "confirmed": True,
                    "confirmation_sha256": proposal["confirmation_sha256"],
                },
                operation_key="m2_factory_repair_apply_01",
            )
        self.assertEqual(status, 200)
        repaired = repaired_body["data"]["lifecycle"]
        self.assertEqual(repaired["state"], "TESTED")
        self.assertEqual(repaired["repair_attempts"], 1)
        repair_event = next(
            event for event in repaired["events"] if event["action"] == "repair_started"
        )
        self.assertEqual(repair_event["repair_number"], 1)
        repaired_job = self.api.product_factory.get_job(self.token, queued["factory_job_id"])
        self.assertEqual(repaired_job["qa_report"]["repair_history"][-1]["repair_number"], 1)
        self.assertTrue(repaired_job["qa_report"]["server_passed"])
        replay_status, replay_body = self.api.dispatch(
            "POST",
            f"{base}/{acknowledged['id']}/repair/apply",
            self.token,
            {
                "check_id": "responsive_layout",
                "confirmed": True,
                "confirmation_sha256": proposal["confirmation_sha256"],
            },
            operation_key="m2_factory_repair_apply_01",
        )
        self.assertEqual(replay_status, 200)
        replay = replay_body["data"]["lifecycle"]
        self.assertEqual(replay["state"], "TESTED")
        self.assertEqual(replay["repair_attempts"], 1)
        self.assertEqual(replay["events"], repaired["events"])
        with self.assertRaises(ProductLifecycleEvidenceError):
            self.lifecycle.repair_proposal(
                self.token, acknowledged["id"], check_id="responsive_layout"
            )
        preview_ready = self.lifecycle.prepare_preview(
            self.token, acknowledged["id"], operation_key="m2_factory_preview_ready_01"
        )
        self.assertEqual(preview_ready["state"], "PREVIEW_READY")
        preview_binding = preview_ready["events"][-1]["details"]["preview_binding"]
        self.assertEqual(preview_binding["preview"]["kind"], "factory_package_preview")
        self.assertEqual(
            preview_binding["preview"]["mode"],
            "data_only_no_app_code_execution_no_persistence",
        )
        self._assert_integrity()

    def test_tampered_final_package_fails_recovery_before_preview_readiness(self) -> None:
        acknowledged, queued = self._queue_ai(key="m2_tamper_journey_01", max_repairs=0)
        worker = self._worker()
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        passed = BuildResult(
            outcome=BuildOutcome.PASSED,
            detail="The test suite passed before artifact substitution.",
            executed=True,
            duration_ms=5,
        )
        with patch("ai_earn.generation.build.build_project", return_value=passed):
            self.assertEqual(worker.execute_claimed_job(claimed)["result"]["status"], "ready")
        lifecycle_id = acknowledged["id"]
        generation_id = queued["generation"]["generation_id"]
        restarted = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.artifacts,
            generation_provider=self.provider,
            enable_preview=False,
        )
        tested = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(tested["state"], "TESTED")
        candidate, _digest = GeneratedAttemptArtifacts(self.artifacts).read_attempt(
            owner_id=self.owner_id, generation_id=generation_id, attempt_number=1
        )
        GeneratedArtifacts(self.artifacts).store_generation(
            owner_id=self.owner_id,
            generation_id=generation_id,
            files={**candidate, "app.py": b"def substituted(): return 'not tested'\\n"},
        )
        recovered = restarted.product_lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(recovered["state"], "FAILED")
        self.assertEqual(recovered["failure_code"], "generation_artifact_binding_mismatch")
        self.assertNotIn("PREVIEW_READY", [event["to_state"] for event in recovered["events"]])
        self._assert_integrity()

    def test_exhausted_repair_budget_and_not_executed_build_fail_closed(self) -> None:
        acknowledged, queued = self._queue_ai(key="m2_exhausted_journey_01", max_repairs=0)
        lifecycle_id = acknowledged["id"]
        worker = self._worker()
        claimed = worker.claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(claimed)
        failed = BuildResult(
            outcome=BuildOutcome.FAILED,
            detail="The generated tests failed.",
            executed=True,
            duration_ms=3,
            error_class="test_failure",
        )
        with patch("ai_earn.generation.build.build_project", return_value=failed) as build:
            result = worker.execute_claimed_job(claimed)
        self.assertEqual(result["result"]["status"], "failed")
        self.assertEqual(build.call_count, 1)
        failed_lifecycle = self.lifecycle.get(self.token, lifecycle_id)
        self.assertEqual(failed_lifecycle["state"], "FAILED")
        self.assertEqual(failed_lifecycle["repair_attempts"], 0)
        self.assertNotIn("REPAIRING", [event["to_state"] for event in failed_lifecycle["events"]])
        self.assertEqual(queued["generation"]["status"], "queued")

        second_ack, second_queued = self._queue_ai(key="m2_not_executed_journey_01", max_repairs=2)
        second_job = self._worker().claim_next_job(owner_id=self.owner_id)
        self.assertIsNotNone(second_job)
        not_executed = BuildResult(
            outcome=BuildOutcome.NOT_EXECUTED,
            detail="The OS sandbox was unavailable.",
            executed=False,
            duration_ms=1,
            error_class="sandbox_unavailable",
        )
        with patch("ai_earn.generation.build.build_project", return_value=not_executed) as build:
            second_result = self._worker().execute_claimed_job(second_job)
        self.assertEqual(second_result["result"]["status"], "not_executed")
        self.assertEqual(build.call_count, 1)
        not_run = self.lifecycle.get(self.token, second_ack["id"])
        self.assertEqual(not_run["state"], "FAILED")
        self.assertNotIn("BUILT", [event["to_state"] for event in not_run["events"]])
        self.assertNotIn("TESTED", [event["to_state"] for event in not_run["events"]])
        self.assertEqual(second_queued["generation"]["status"], "queued")
        self._assert_integrity()

    def test_owner_rejection_and_queued_cancellation_are_terminal(self) -> None:
        rejected = self._create(key="m2_owner_reject_0001")
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-lifecycles/{rejected['id']}/reject",
            self.token,
            {"reason": "The owner chose not to continue.", "confirmed": True},
            operation_key="m2_owner_reject_action_01",
        )
        self.assertEqual(status, 200)
        rejected = body["data"]["lifecycle"]
        self.assertEqual(rejected["state"], "REJECTED")
        reject_path = f"/api/v1/workspace/product-lifecycles/{rejected['id']}/reject"
        replay_status, replay_body = self.api.dispatch(
            "POST",
            reject_path,
            self.token,
            {"reason": "The owner chose not to continue.", "confirmed": True},
            operation_key="m2_owner_reject_action_01",
        )
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay_body["data"]["lifecycle"]["events"], rejected["events"])
        conflict_status, _conflict = self.api.dispatch(
            "POST",
            reject_path,
            self.token,
            {"reason": "A changed reason must not replay.", "confirmed": True},
            operation_key="m2_owner_reject_action_01",
        )
        self.assertEqual(conflict_status, 409)
        with self.assertRaises(ProductLifecycleTransitionError):
            self.lifecycle.set_requirements(
                self.token,
                rejected["id"],
                requirements=["No further work"],
                operation_key="m2_rejected_mutation_01",
            )

        acknowledged, _queued = self._queue_ai(key="m2_cancel_journey_01")
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-lifecycles/{acknowledged['id']}/cancel",
            self.token,
            {},
            operation_key="m2_owner_cancel_0001",
        )
        self.assertEqual(status, 200)
        cancelled = body["data"]["lifecycle"]
        self.assertEqual(cancelled["state"], "CANCELLED")
        cancel_path = f"/api/v1/workspace/product-lifecycles/{acknowledged['id']}/cancel"
        replay_status, replay_body = self.api.dispatch(
            "POST", cancel_path, self.token, {}, operation_key="m2_owner_cancel_0001"
        )
        self.assertEqual(replay_status, 200)
        self.assertEqual(replay_body["data"]["lifecycle"]["events"], cancelled["events"])
        generation_status = self.api.generation_routes.status(
            self.token, cancelled["generation_id"]
        )[1]["data"]["status"]
        self.assertEqual(generation_status, "cancelled")
        self._assert_integrity()


if __name__ == "__main__":
    unittest.main()
