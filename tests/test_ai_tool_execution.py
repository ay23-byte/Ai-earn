"""Prompt 6 execution, approval, retry, isolation, and recovery regression tests."""

from __future__ import annotations

import os
from pathlib import Path
import queue
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from ai_earn.ai_api import AIWorkspaceAPI
from ai_earn.ai_assistant import AIAssistant, ToolError
from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.development_engine import DevelopmentEngine
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError, _check_integrity


@unittest.skipUnless(os.name == "posix", "the isolated development engine requires POSIX no-follow primitives")
class AIToolExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ai-earn-ai-execution-")
        self.addCleanup(self.temp.cleanup)
        self.private = Path(self.temp.name) / "private"
        self.private.mkdir(mode=0o700)
        password_patch = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        password_patch.start()
        self.addCleanup(password_patch.stop)
        self.auth = AuthService(AuthStorage(self.private / "auth.sqlite3"))
        self.auth.register("alice", "disposable test password")
        self.auth.register("bob", "disposable test password")
        self.alice = self.auth.login("alice", "disposable test password")
        self.bob = self.auth.login("bob", "disposable test password")

        self.state = StateStorage(self.private / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(
                self.private / f"before-v{version}.sqlite3", confirmed=True
            )
        self.engine = DevelopmentEngine(
            self.private / "dev-workspaces",
            self.private / "dev-state.sqlite3",
        )
        self.assistant = AIAssistant(self.auth, self.state, development_engine=self.engine)
        self.api = AIWorkspaceAPI(
            self.auth,
            self.state,
            assistant=self.assistant,
            development_engine=self.engine,
        )

    def tearDown(self) -> None:
        self.engine.close()

    def _post(
        self,
        token: str,
        route: str,
        payload: dict,
        key: str | None = None,
    ) -> tuple[int, dict]:
        return self.api.dispatch("POST", route, token, payload, operation_key=key)

    def _execute(self, token: str, tool: str, args: dict, key: str) -> tuple[int, dict]:
        return self._post(
            token,
            "/api/v1/ai/development/tools",
            {"tool_name": tool, "args": args},
            key,
        )

    def _create_project(self, token: str, key: str = "project-create-0001") -> str:
        status, body = self._execute(token, "development.create_project", {}, key)
        self.assertEqual(status, 200, body)
        return body["data"]["execution"]["result"]["project_id"]

    def _create_file(self, project_id: str, path: str, content: str, key: str) -> dict:
        status, body = self._execute(
            self.alice,
            "development.create_file",
            {"project_id": project_id, "path": path, "content": content},
            key,
        )
        self.assertEqual(status, 200, body)
        return body["data"]["execution"]["result"]

    def _read_file(self, project_id: str, path: str, key: str) -> dict:
        status, body = self._execute(
            self.alice,
            "development.read_file",
            {"project_id": project_id, "path": path},
            key,
        )
        self.assertEqual(status, 200, body)
        return body["data"]["execution"]["result"]

    def test_catalog_and_dispatch_fail_closed_for_unimplemented_business_handlers(self) -> None:
        status, body = self.api.dispatch("GET", "/api/v1/ai/status", self.alice)
        self.assertEqual(status, 200, body)
        data = body["data"]
        self.assertEqual(data["schema_version"], 35)
        self.assertFalse(data["tool_execution_enabled"])
        self.assertFalse(data["business_approval_execution_enabled"])
        self.assertFalse(data["production_payment_execution_enabled"])
        self.assertEqual(data["generic_approval_semantics"], "consent_only")
        self.assertTrue(data["development_tool_execution_enabled"])
        self.assertTrue(data["authenticated_tool_execution_enabled"])
        exposed = {tool["name"] for tool in data["tools"]}
        self.assertIn("development.create_file", exposed)
        self.assertNotIn("publish_service", exposed)
        self.assertNotIn("initiate_payment", exposed)
        create_file = next(tool for tool in data["tools"] if tool["name"] == "development.create_file")
        self.assertFalse(create_file["parameters"]["additionalProperties"])
        self.assertIn("content", create_file["parameters"]["required"])

        status, body = self._execute(
            self.alice,
            "development.create_project",
            {"owner_id": "forged"},
            "strict-schema-key-001",
        )
        self.assertEqual(status, 400, body)
        status, body = self._execute(
            self.alice,
            "initiate_payment",
            {"payment_id": "a" * 32},
            "payment-tool-key-001",
        )
        self.assertEqual(status, 400, body)
        status, body = self._post(
            self.alice,
            "/api/v1/ai/previews",
            {"tool_name": "publish_service", "args": {"service_id": "b" * 32}},
        )
        self.assertEqual(status, 400, body)

        calls: list[dict] = []
        from ai_earn.ai_assistant import ToolDefinition

        self.assistant.registry.register(
            ToolDefinition(
                name="custom_no_handler",
                description="Registered placeholder that must never dispatch.",
                scope="draft",
                handler=lambda args, *_: calls.append(args) or {"should_not": "run"},
            )
        )
        with self.assertRaisesRegex(ToolError, "no action was taken"):
            self.assistant.registry.execute(
                self.alice,
                "custom_no_handler",
                {},
                self.auth,
                self.state,
            )
        self.assertEqual(calls, [])
        with self.state.transaction() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_tool_executions").fetchone()[0], 0)

    def test_exact_idempotency_replay_conflict_and_owner_scoped_history(self) -> None:
        key = "create-project-retry-001"
        first_status, first = self._execute(self.alice, "development.create_project", {}, key)
        self.assertEqual(first_status, 200, first)
        first_execution = first["data"]["execution"]
        replay_status, replay = self._execute(self.alice, "development.create_project", {}, key)
        self.assertEqual(replay_status, 200, replay)
        replay_execution = replay["data"]["execution"]
        self.assertEqual(replay_execution["execution_id"], first_execution["execution_id"])
        self.assertTrue(replay_execution["replayed"])
        self.assertEqual(replay_execution["result"], first_execution["result"])

        changed_status, changed = self._execute(
            self.alice,
            "development.inspect_project",
            {"project_id": first_execution["result"]["project_id"]},
            key,
        )
        self.assertEqual(changed_status, 409, changed)
        self.assertEqual(changed["error"]["code"], "idempotency_conflict")

        status, body = self.api.dispatch(
            "GET", "/api/v1/ai/executions", self.alice, query="limit=10"
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["count"], 1)
        listed = body["data"]["items"][0]
        self.assertEqual(listed["execution_id"], first_execution["execution_id"])
        self.assertNotIn("args", listed)
        status, detail = self.api.dispatch(
            "GET", f"/api/v1/ai/executions/{first_execution['execution_id']}", self.alice
        )
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["data"]["execution"]["args"], {})

        status, denied = self.api.dispatch(
            "GET", f"/api/v1/ai/executions/{first_execution['execution_id']}", self.bob
        )
        self.assertEqual(status, 404, denied)
        status, denied = self._execute(
            self.bob,
            "development.inspect_project",
            {"project_id": first_execution["result"]["project_id"]},
            "tenant-bound-tool-0001",
        )
        self.assertEqual(status, 200, denied)
        denied_execution = denied["data"]["execution"]
        self.assertEqual(denied_execution["status"], "failed")
        self.assertEqual(denied_execution["error"]["code"], "development_policy")
        self.assertEqual(denied_execution["error"]["message"], "Project not found.")
        status, denied = self.api.dispatch(
            "GET", "/api/v1/ai/executions", self.bob, query="limit=10"
        )
        self.assertEqual(status, 200, denied)
        self.assertEqual(denied["data"]["count"], 1)
        self.assertEqual(denied["data"]["items"][0]["status"], "failed")
        self.assertEqual(denied["data"]["items"][0]["execution_id"], denied_execution["execution_id"])

    def test_header_body_key_mismatch_and_missing_dispatch_key_are_rejected(self) -> None:
        status, body = self._post(
            self.alice,
            "/api/v1/ai/development/tools",
            {"tool_name": "development.create_project", "args": {}},
        )
        self.assertEqual(status, 400, body)
        status, body = self.api.dispatch(
            "POST",
            "/api/v1/ai/development/tools",
            self.alice,
            {
                "tool_name": "development.create_project",
                "args": {},
                "operation_key": "body-key-0001",
            },
            operation_key="header-key-0001",
        )
        self.assertEqual(status, 400, body)
        self.assertIn("must match", body["error"]["message"])

        status, body = self.api.dispatch(
            "POST",
            "/api/v1/ai/development/tools",
            self.alice,
            {
                "tool_name": "development.create_project",
                "args": {},
                "operation_key": "body-key-0002",
            },
        )
        self.assertEqual(status, 200, body)

    def test_inflight_duplicate_replay_and_cancellation_are_audited(self) -> None:
        adapter = self.assistant.registry._development_adapters["development.create_project"]
        original_call = adapter.call
        entered = threading.Event()
        release = threading.Event()
        outcomes: queue.Queue = queue.Queue()

        def blocked_call(*args, **kwargs):
            entered.set()
            if not release.wait(timeout=10):
                raise TimeoutError("test adapter release timed out")
            return original_call(*args, **kwargs)

        def dispatch_once() -> None:
            try:
                outcomes.put(self._execute(self.alice, "development.create_project", {}, "inflight-key-001"))
            except BaseException as exc:  # captured for assertion in the test thread
                outcomes.put(exc)

        with patch.object(adapter, "call", side_effect=blocked_call) as call:
            thread = threading.Thread(target=dispatch_once, daemon=True)
            thread.start()
            self.assertTrue(entered.wait(timeout=5), "first request did not enter the handler")

            replay_status, replay = self._execute(
                self.alice, "development.create_project", {}, "inflight-key-001"
            )
            self.assertEqual(replay_status, 202, replay)
            running = replay["data"]["execution"]
            self.assertEqual(running["status"], "running")
            self.assertTrue(running["replayed"])
            self.assertEqual(call.call_count, 1)

            conflict_status, conflict = self._execute(
                self.alice,
                "development.inspect_project",
                {"project_id": "c" * 32},
                "inflight-key-001",
            )
            self.assertEqual(conflict_status, 409, conflict)

            cancel_status, cancellation = self._post(
                self.alice,
                f"/api/v1/ai/executions/{running['execution_id']}/cancel",
                {},
                "cancel-inflight-key-001",
            )
            self.assertEqual(cancel_status, 200, cancellation)
            self.assertEqual(cancellation["data"]["execution"]["status"], "cancel_requested")
            release.set()
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive(), "execution thread did not finish")
            first_result = outcomes.get_nowait()
            self.assertFalse(isinstance(first_result, BaseException), first_result)
            result_status, result = first_result
            self.assertEqual(result_status, 200, result)
            completed = result["data"]["execution"]
            self.assertEqual(completed["status"], "succeeded")
            self.assertTrue(completed["cancel_requested"])
        release.set()
        with self.state.transaction() as connection:
            _check_integrity(connection)
            events = connection.execute(
                "SELECT event FROM state_audit WHERE resource_type='ai_tool_execution' "
                "AND resource_id=? ORDER BY id",
                (completed["execution_id"],),
            ).fetchall()
        self.assertEqual([row[0] for row in events], [
            "ai_tool_execution_started",
            "ai_tool_execution_cancel_requested",
            "ai_tool_execution_succeeded",
        ])

    def test_worker_crash_recovery_marks_uncertain_dispatch_timed_out_without_replay(self) -> None:
        adapter = self.assistant.registry._development_adapters["development.create_project"]
        key = "worker-crash-key-001"
        with patch.object(adapter, "call", side_effect=SystemExit("simulated worker crash")) as crashed:
            with self.assertRaises(SystemExit):
                self.assistant.execute_tool(
                    self.alice,
                    "development.create_project",
                    {},
                    operation_key=key,
                )
        self.assertEqual(crashed.call_count, 1)
        with self.state.transaction() as connection:
            row = connection.execute(
                "SELECT id,status,started_at,timeout_seconds FROM ai_tool_executions WHERE operation_key=?",
                (key,),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "running")
            connection.execute(
                "UPDATE ai_tool_executions SET created_at=?,started_at=? WHERE id=?",
                (
                    int(time.time()) - int(row["timeout_seconds"]) - 1,
                    int(time.time()) - int(row["timeout_seconds"]) - 1,
                    row["id"],
                ),
            )

        with patch.object(adapter, "call", side_effect=AssertionError("expired work must not run again")) as never_replayed:
            result = self.assistant.execute_tool(
                self.alice,
                "development.create_project",
                {},
                operation_key=key,
            )
        never_replayed.assert_not_called()
        self.assertEqual(result["execution_id"], row["id"])
        self.assertEqual(result["status"], "timed_out")
        self.assertTrue(result["replayed"])
        self.assertEqual(result["error"]["code"], "execution_timeout")
        with self.state.transaction() as connection:
            _check_integrity(connection)

    def test_build_history_detail_cancellation_and_cancel_replay(self) -> None:
        project_id = self._create_project(self.alice, "project-for-build-0001")
        status, body = self._execute(
            self.alice,
            "development.submit_build",
            {"project_id": project_id, "idempotency_key": "engine-build-key-0001"},
            "ai-build-dispatch-key-001",
        )
        self.assertEqual(status, 200, body)
        execution = body["data"]["execution"]
        self.assertEqual(execution["status"], "succeeded")
        self.assertEqual(execution["result"]["state"], "queued")

        status, detail = self.api.dispatch(
            "GET", f"/api/v1/ai/executions/{execution['execution_id']}", self.alice
        )
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["data"]["execution"]["args"]["project_id"], project_id)

        cancel_route = f"/api/v1/ai/executions/{execution['execution_id']}/cancel"
        cancel_key = "build-cancel-operation-001"
        status, cancelled = self._post(self.alice, cancel_route, {}, cancel_key)
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["data"]["execution"]["status"], "cancelled")
        self.assertEqual(cancelled["data"]["execution"]["job_state"], "cancelled")
        status, replay = self._post(self.alice, cancel_route, {}, cancel_key)
        self.assertEqual(status, 200, replay)
        self.assertTrue(replay["data"]["execution"]["replayed"])

        status, history = self.api.dispatch("GET", "/api/v1/ai/executions", self.alice, query="limit=50")
        self.assertEqual(status, 200, history)
        build_row = next(item for item in history["data"]["items"] if item["execution_id"] == execution["execution_id"])
        self.assertEqual(build_row["job_state"], "cancelled")
        self.assertTrue(build_row["cancel_requested"])
        self.assertIsNone(build_row["result"])
        with self.state.transaction() as connection:
            _check_integrity(connection)

    def test_integrity_checks_execution_and_cancellation_request_bindings(self) -> None:
        project_id = self._create_project(self.alice, "project-integrity-bindings-001")
        status, submitted = self._execute(
            self.alice,
            "development.submit_build",
            {"project_id": project_id, "idempotency_key": "integrity-build-key-001"},
            "integrity-build-dispatch-001",
        )
        self.assertEqual(status, 200, submitted)
        execution_id = submitted["data"]["execution"]["execution_id"]
        status, cancelled = self._post(
            self.alice,
            f"/api/v1/ai/executions/{execution_id}/cancel",
            {},
            "integrity-build-cancel-001",
        )
        self.assertEqual(status, 200, cancelled)

        with self.state.transaction() as connection:
            execution_hash = connection.execute(
                "SELECT request_hash FROM ai_tool_executions WHERE id=?", (execution_id,)
            ).fetchone()[0]
            connection.execute(
                "UPDATE ai_tool_executions SET request_hash=? WHERE id=?", (b"x" * 32, execution_id)
            )
            with self.assertRaisesRegex(StateStorageError, "request binding"):
                _check_integrity(connection)
            connection.execute(
                "UPDATE ai_tool_executions SET request_hash=? WHERE id=?", (execution_hash, execution_id)
            )

            cancel_hash = connection.execute(
                "SELECT request_hash FROM state_operations WHERE operation_key=?",
                ("integrity-build-cancel-001",),
            ).fetchone()[0]
            connection.execute(
                "UPDATE state_operations SET request_hash=? WHERE operation_key=?",
                (b"y" * 32, "integrity-build-cancel-001"),
            )
            with self.assertRaisesRegex(StateStorageError, "cancellation request binding"):
                _check_integrity(connection)
            connection.execute(
                "UPDATE state_operations SET request_hash=? WHERE operation_key=?",
                (cancel_hash, "integrity-build-cancel-001"),
            )
            _check_integrity(connection)

    def test_development_approval_binds_stored_change_set_and_is_replay_safe(self) -> None:
        project_id = self._create_project(self.alice, "project-for-delete-0001")
        created = self._create_file(project_id, "notes.txt", "keep until approval", "create-note-file-001")
        read = self._read_file(project_id, "notes.txt", "read-note-file-0001")
        delete_args = {
            "project_id": project_id,
            "path": "notes.txt",
            "expected_sha256": read["sha256"],
        }
        status, proposal_execution = self._execute(
            self.alice,
            "development.request_file_deletion",
            delete_args,
            "request-delete-proposal-001",
        )
        self.assertEqual(status, 200, proposal_execution)
        proposal = proposal_execution["data"]["execution"]["result"]
        proposal_id = proposal["id"]
        self.assertEqual(proposal["effective_status"], "pending")
        self.assertEqual(proposal["expected_changes"][0]["path"], "notes.txt")
        self.assertEqual(proposal["expected_changes"][0]["expected_sha256"], read["sha256"])
        self.assertEqual(created["revision"], read["revision"])

        status, proposals = self.api.dispatch(
            "GET", "/api/v1/ai/development/proposals", self.alice, query="limit=50"
        )
        self.assertEqual(status, 200, proposals)
        self.assertEqual(proposals["data"]["items"][0]["id"], proposal_id)

        changed_args_status, changed_args = self._execute(
            self.alice,
            "development.request_file_deletion",
            {**delete_args, "path": "another.txt"},
            "request-delete-proposal-001",
        )
        self.assertEqual(changed_args_status, 409, changed_args)

        decision_route = f"/api/v1/ai/development/proposals/{proposal_id}/decision"
        decision_key = "approve-delete-proposal-001"
        status, decision = self.api.dispatch(
            "POST",
            decision_route,
            self.alice,
            {"decision": "approved", "confirmed": True, "operation_key": decision_key},
        )
        self.assertEqual(status, 200, decision)
        self.assertEqual(decision["data"]["result"]["status"], "approved")
        approved_revision = decision["data"]["result"]["applied_revision"]

        status, replay = self.api.dispatch(
            "POST",
            decision_route,
            self.alice,
            {"decision": "approved", "confirmed": True, "operation_key": decision_key},
        )
        self.assertEqual(status, 200, replay)
        self.assertEqual(replay["data"]["result"]["applied_revision"], approved_revision)
        changed_decision_status, changed_decision = self.api.dispatch(
            "POST",
            decision_route,
            self.alice,
            {"decision": "rejected", "confirmed": True, "operation_key": decision_key},
        )
        self.assertEqual(changed_decision_status, 409, changed_decision)
        self.assertEqual(changed_decision["error"]["code"], "idempotency_conflict")

        status, project = self._execute(
            self.alice,
            "development.inspect_project",
            {"project_id": project_id},
            "inspect-after-delete-001",
        )
        self.assertEqual(status, 200, project)
        self.assertNotIn("notes.txt", {entry["path"] for entry in project["data"]["execution"]["result"]["entries"]})
        status, detail = self.api.dispatch(
            "GET", f"/api/v1/ai/development/proposals/{proposal_id}", self.bob
        )
        self.assertEqual(status, 404, detail)
        with self.state.transaction() as connection:
            _check_integrity(connection)

    def test_expired_and_revoked_proposals_cannot_apply_changes(self) -> None:
        project_id = self._create_project(self.alice, "project-expiry-revoke-001")
        self._create_file(project_id, "expired.txt", "keep", "create-expired-file-001")
        expired_digest = self._read_file(project_id, "expired.txt", "read-expired-file-001")["sha256"]
        status, expired_request = self._execute(
            self.alice,
            "development.request_file_deletion",
            {"project_id": project_id, "path": "expired.txt", "expected_sha256": expired_digest},
            "request-expired-proposal-001",
        )
        self.assertEqual(status, 200, expired_request)
        expired_id = expired_request["data"]["execution"]["result"]["id"]
        created_at = expired_request["data"]["execution"]["result"]["created_at"]
        with patch("ai_earn.development_engine.store.time.time", return_value=created_at + 901):
            status, expired_list = self.api.dispatch(
                "GET", "/api/v1/ai/development/proposals", self.alice, query="limit=50"
            )
            self.assertEqual(status, 200, expired_list)
            expired = next(item for item in expired_list["data"]["items"] if item["id"] == expired_id)
            self.assertEqual(expired["effective_status"], "expired")
            decision_status, decision = self._post(
                self.alice,
                f"/api/v1/ai/development/proposals/{expired_id}/decision",
                {"decision": "approved", "confirmed": True},
                "approve-expired-proposal-001",
            )
            self.assertEqual(decision_status, 409, decision)
            revoke_status, revoked = self._post(
                self.alice,
                f"/api/v1/ai/development/proposals/{expired_id}/decision",
                {"decision": "revoked", "confirmed": True},
                "revoke-expired-proposal-001",
            )
            self.assertEqual(revoke_status, 200, revoked)
            self.assertEqual(revoked["data"]["result"]["effective_status"], "revoked")
            decision_status, decision = self._post(
                self.alice,
                f"/api/v1/ai/development/proposals/{expired_id}/decision",
                {"decision": "approved", "confirmed": True},
                "approve-revoked-proposal-001",
            )
            self.assertEqual(decision_status, 409, decision)

        status, intact = self._execute(
            self.alice,
            "development.read_file",
            {"project_id": project_id, "path": "expired.txt"},
            "read-expired-file-after-001",
        )
        self.assertEqual(status, 200, intact)
        self.assertEqual(intact["data"]["execution"]["result"]["content"], "keep")

    def test_generic_business_approval_is_a_consent_record_not_execution(self) -> None:
        business_id = "d" * 32
        status, proposed = self._post(
            self.alice,
            "/api/v1/ai/proposals",
            {"tool_name": "initiate_payment", "args": {"payment_id": business_id, "amount_paise": 2500}},
            "payment-consent-request-001",
        )
        self.assertEqual(status, 201, proposed)
        approval_id = proposed["data"]["proposal"]["approval_id"]
        self.assertFalse(proposed["data"]["proposal"]["execution_available"])
        self.assertIn("consent only", proposed["data"]["proposal"]["note"])

        status, decision = self._post(
            self.alice,
            f"/api/v1/ai/approvals/{approval_id}/decision",
            {"decision": "approved", "confirmed": True},
            "payment-consent-decision-001",
        )
        self.assertEqual(status, 200, decision)
        with self.assertRaisesRegex(ToolError, "consent only"):
            self.assistant.registry.execute(
                self.alice,
                "initiate_payment",
                {"payment_id": business_id, "amount_paise": 2500},
                self.auth,
                self.state,
                approval_id=approval_id,
            )
        with self.state.transaction() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_tool_executions").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM payment_provider_orders").fetchone()[0], 0)
            _check_integrity(connection)


if __name__ == "__main__":
    unittest.main()
