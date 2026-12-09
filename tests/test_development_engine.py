"""Security and lifecycle tests for the isolated AI development engine."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from ai_earn.development_engine import (
    BuildJobState,
    CommandProfile,
    DevelopmentEngine,
    DevelopmentToolAdapter,
    DevelopmentWorker,
    DockerSandboxRunner,
    ExecutionLimits,
    InputPolicyError,
    WorkspaceFileChange,
    WorkspaceSecurityError,
)
from ai_earn.development_engine.diagnostics import redact_output
from ai_earn.development_engine.models import SandboxError, SandboxResult
from ai_earn.development_engine.policy import command_argv


@unittest.skipUnless(os.name == "posix", "the secure workspace requires POSIX openat and flock")
class DevelopmentEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="ai-earn-dev-engine-")
        self.base = Path(self.temp.name)
        self.engine = DevelopmentEngine(self.base / "workspace-root", self.base / "state" / "engine.sqlite3")
        self.project = self.engine.create_project("tenant-one", "human:owner", project_id="project-one")
        self.tenant_id = self.project["tenant_id"]
        self.project_id = self.project["project_id"]

    def tearDown(self) -> None:
        self.engine.close()
        self.temp.cleanup()

    def _build(self, key: str = "build-request-0001") -> dict:
        return self.engine.submit_build(
            self.tenant_id,
            self.project_id,
            "ai:assistant-1",
            idempotency_key=key,
        )

    def test_create_edit_compare_and_swap_history_and_audit(self) -> None:
        created = self.engine.create_file(
            self.tenant_id,
            self.project_id,
            "src/app.py",
            "VALUE = 1\n",
            "ai:assistant-1",
        )
        self.assertEqual(created["added"], ["src/app.py"])
        first = self.engine.read_file(self.tenant_id, self.project_id, "src/app.py", "ai:assistant-1")
        edited = self.engine.edit_file(
            self.tenant_id,
            self.project_id,
            "src/app.py",
            "VALUE = 2\n",
            first["sha256"],
            "ai:assistant-1",
        )
        self.assertEqual(edited["modified"], ["src/app.py"])
        with self.assertRaises(InputPolicyError):
            self.engine.edit_file(
                self.tenant_id,
                self.project_id,
                "src/app.py",
                "VALUE = 3\n",
                first["sha256"],
                "ai:assistant-1",
            )
        history = self.engine.version_history(self.tenant_id, self.project_id)
        self.assertEqual(history[0]["revision"], edited["revision"])
        self.assertEqual(history[0]["summary"]["modified"], ["src/app.py"])
        actions = [event["action"] for event in self.engine.audit_history(self.tenant_id, self.project_id)]
        self.assertIn("workspace_version_created", actions)
        self.assertIn("file_read", actions)

    def test_path_traversal_and_sensitive_paths_are_rejected(self) -> None:
        outside = self.base / "outside.txt"
        outside.write_text("do not read", encoding="utf-8")
        for path in ("../outside.txt", "/etc/passwd", "..\\outside.txt", "a/../../outside.txt"):
            with self.subTest(path=path), self.assertRaises(InputPolicyError):
                self.engine.read_file(self.tenant_id, self.project_id, path, "ai:assistant-1")
        for path in (".env", ".git/config", ".aws/credentials", "secrets/prod.json"):
            with self.subTest(path=path), self.assertRaises(WorkspaceSecurityError):
                self.engine.create_file(self.tenant_id, self.project_id, path, "secret", "ai:assistant-1")
        self.assertEqual(outside.read_text(encoding="utf-8"), "do not read")

    def test_symlink_is_never_followed_or_mounted(self) -> None:
        external = self.base / "outside.txt"
        external.write_text("outside sentinel", encoding="utf-8")
        project_root = self.base / "workspace-root" / "tenants" / self.tenant_id / self.project_id
        (project_root / "escape.txt").symlink_to(external)
        with self.assertRaises(WorkspaceSecurityError):
            self.engine.read_file(self.tenant_id, self.project_id, "escape.txt", "ai:assistant-1")
        tree = self.engine.inspect_project(self.tenant_id, self.project_id, "ai:assistant-1")
        self.assertIn({"path": "escape.txt", "kind": "blocked_symlink"}, tree["entries"])
        with self.assertRaises(WorkspaceSecurityError):
            self._build()
        self.assertEqual(external.read_text(encoding="utf-8"), "outside sentinel")

    def test_tenant_scoped_access_and_idempotency(self) -> None:
        self.engine.create_file(self.tenant_id, self.project_id, "readme.txt", "ok", "ai:assistant-1")
        job = self._build()
        same = self._build()
        self.assertEqual(job["id"], same["id"])
        with self.assertRaises(Exception):
            self.engine.get_build("tenant-two", job["id"])
        with self.assertRaises(Exception):
            self.engine.read_file("tenant-two", self.project_id, "readme.txt", "ai:assistant-2")
        with self.assertRaises(Exception):
            self.engine.submit_build(
                self.tenant_id,
                self.project_id,
                "ai:assistant-1",
                idempotency_key="build-request-0001",
                profiles=[CommandProfile.PYTHON_COMPILE, CommandProfile.PYTHON_LINT, CommandProfile.PYTHON_TESTS],
            )

    def test_ai_tool_adapter_binds_tenant_and_never_exposes_approval(self) -> None:
        tools = DevelopmentToolAdapter(self.engine)
        project = tools.call("development.create_project", {}, tenant_id="tenant-two", actor_id="ai:assistant-2")
        self.assertNotIn("tenant_id", project)
        names = {schema["name"] for schema in tools.schemas}
        self.assertNotIn("development.approve_proposal", names)
        with self.assertRaises(InputPolicyError):
            tools.call(
                "development.read_file",
                {"tenant_id": self.tenant_id, "project_id": self.project_id, "path": "secret.txt"},
                tenant_id=self.tenant_id,
                actor_id="ai:assistant-1",
            )

    def test_delete_requires_policy_review_and_distinct_approval(self) -> None:
        self.engine.create_file(self.tenant_id, self.project_id, "old.txt", "keep?", "ai:assistant-1")
        current = self.engine.read_file(self.tenant_id, self.project_id, "old.txt", "ai:assistant-1")
        proposal = self.engine.request_file_deletion(
            self.tenant_id,
            self.project_id,
            "old.txt",
            current["sha256"],
            "ai:assistant-1",
        )
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(self.engine.read_file(self.tenant_id, self.project_id, "old.txt", "ai:assistant-1")["content"], "keep?")
        with self.assertRaises(Exception):
            self.engine.approve_proposal(self.tenant_id, proposal["id"], "ai:assistant-1")
        approved = self.engine.approve_proposal(self.tenant_id, proposal["id"], "human:reviewer")
        self.assertEqual(approved["proposal"]["status"], "approved")
        self.assertEqual(approved["change_summary"]["deleted"], ["old.txt"])
        with self.assertRaises(Exception):
            self.engine.read_file(self.tenant_id, self.project_id, "old.txt", "ai:assistant-1")

    def test_build_runs_fixed_profiles_in_a_disposable_snapshot(self) -> None:
        class SuccessfulRunner:
            def __init__(self) -> None:
                self.calls: list[tuple[str, int, CommandProfile, bytes]] = []

            def run(self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                self.calls.append((job_id, attempt, profile, (Path(workspace) / "tests/test_ok.py").read_bytes()))
                return SandboxResult(profile, 0, "OK\n", 0.01)

            def terminate_attempt(self, job_id, attempt):
                return True

        self.engine.create_file(
            self.tenant_id,
            self.project_id,
            "tests/test_ok.py",
            "def test_ok():\n    assert True\n",
            "ai:assistant-1",
        )
        job = self._build()
        runner = SuccessfulRunner()
        worker = DevelopmentWorker(self.engine, runner, worker_id="worker:tests")
        self.assertTrue(worker.run_once())
        completed = self.engine.get_build(self.tenant_id, job["id"])
        self.assertEqual(completed["state"], BuildJobState.COMPLETED.value)
        self.assertEqual([call[2] for call in runner.calls], [CommandProfile.PYTHON_COMPILE, CommandProfile.PYTHON_TESTS])
        self.assertTrue(all(call[3].startswith(b"def test_ok") for call in runner.calls))
        self.assertEqual(self.engine.read_file(self.tenant_id, self.project_id, "tests/test_ok.py", "ai:assistant-1")["content"], "def test_ok():\n    assert True\n")

    def test_failed_build_diagnosis_repair_approval_and_rerun(self) -> None:
        class RepairRunner:
            def __init__(self) -> None:
                self.fail_once = True
                self.calls = 0

            def run(self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                self.calls += 1
                if self.fail_once:
                    self.fail_once = False
                    return SandboxResult(
                        profile,
                        1,
                        '  File "/workspace/app.py", line 1\nSyntaxError: invalid syntax\n',
                        0.02,
                    )
                return SandboxResult(profile, 0, "OK\n", 0.01)

            def terminate_attempt(self, job_id, attempt):
                return True

        self.engine.create_file(self.tenant_id, self.project_id, "app.py", "invalid python !\n", "ai:assistant-1")
        job = self._build("repairable-job-0001")
        runner = RepairRunner()
        worker = DevelopmentWorker(self.engine, runner, worker_id="worker:repair")
        worker.run_once()
        failed = self.engine.get_build(self.tenant_id, job["id"])
        self.assertEqual(failed["state"], BuildJobState.REPAIR_REQUIRED.value)
        self.assertEqual(failed["diagnostics"][0]["code"], "source_location")
        read = self.engine.read_file(self.tenant_id, self.project_id, "app.py", "ai:assistant-1")
        proposal = self.engine.propose_repair(
            self.tenant_id,
            job["id"],
            "ai:assistant-1",
            [WorkspaceFileChange("edit", "app.py", "VALUE = 1\n", read["sha256"])],
            "Replace invalid syntax with valid Python.",
        )
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(self.engine.get_build(self.tenant_id, job["id"])["state"], BuildJobState.AWAITING_APPROVAL.value)
        with self.assertRaises(Exception):
            self.engine.approve_proposal(self.tenant_id, proposal["id"], "ai:assistant-1")
        approved = self.engine.approve_proposal(self.tenant_id, proposal["id"], "human:reviewer")
        self.assertEqual(approved["job"]["state"], BuildJobState.QUEUED.value)
        self.assertEqual(approved["job"]["workspace_revision"], read["revision"] + 1)
        worker.run_once()
        completed = self.engine.get_build(self.tenant_id, job["id"])
        self.assertEqual(completed["state"], BuildJobState.COMPLETED.value)
        self.assertEqual(runner.calls, 3)

    def test_running_and_queued_cancellation_and_emergency_stop(self) -> None:
        class CancellingRunner:
            def run(inner_self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                self.engine.cancel_build(self.tenant_id, job_id, "human:operator")
                return SandboxResult(profile, None, "", 0.01, cancelled=True)

            def terminate_attempt(self, job_id, attempt):
                return True

        queued = self._build("cancel-queued-0001")
        self.engine.cancel_build(self.tenant_id, queued["id"], "human:operator")
        self.assertEqual(self.engine.get_build(self.tenant_id, queued["id"])["state"], BuildJobState.CANCELLED.value)
        active = self._build("cancel-active-0001")
        worker = DevelopmentWorker(self.engine, CancellingRunner(), worker_id="worker:cancel")
        worker.run_once()
        self.assertEqual(self.engine.get_build(self.tenant_id, active["id"])["state"], BuildJobState.CANCELLED.value)
        emergency = self._build("emergency-stop-0001")
        self.engine.emergency_stop("human:operator")
        self.assertTrue(self.engine.store.emergency_stopped())
        self.assertEqual(self.engine.get_build(self.tenant_id, emergency["id"])["state"], BuildJobState.CANCELLED.value)
        self.engine.resume_workers("human:operator")
        self.assertFalse(self.engine.store.emergency_stopped())

    def test_worker_shutdown_requests_cancellation_before_stopping(self) -> None:
        stop_event = threading.Event()

        class ShutdownRunner:
            worker: DevelopmentWorker

            def run(inner_self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                stop_event.set()
                inner_self.worker.cancel_active_on_shutdown()
                self.assertTrue(cancellation_check())
                return SandboxResult(profile, None, "", 0.01, cancelled=True)

            def terminate_attempt(self, job_id, attempt):
                return True

        job = self._build("shutdown-cancel-0001")
        runner = ShutdownRunner()
        worker = DevelopmentWorker(self.engine, runner, worker_id="worker:shutdown")
        runner.worker = worker
        worker.run_forever(stop_event, poll_seconds=0.1)
        self.assertEqual(self.engine.get_build(self.tenant_id, job["id"])["state"], BuildJobState.CANCELLED.value)

    def test_unverified_sandbox_termination_keeps_copy_for_recovery(self) -> None:
        class UncertainRunner:
            def __init__(inner_self) -> None:
                inner_self.termination_checks = 0

            def run(inner_self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                self.engine.cancel_build(self.tenant_id, job_id, "human:operator")
                return SandboxResult(profile, None, "", 0.01, cancelled=True)

            def terminate_attempt(inner_self, job_id, attempt):
                inner_self.termination_checks += 1
                return inner_self.termination_checks > 1

        job = self._build("uncertain-termination-0001")
        runner = UncertainRunner()
        worker = DevelopmentWorker(self.engine, runner, worker_id="worker:uncertain")
        worker.run_once()
        self.assertEqual(self.engine.get_build(self.tenant_id, job["id"])["state"], BuildJobState.CANCELLED.value)
        leftovers = self.engine.workspace.sandbox_attempt_copies()
        self.assertEqual(len(leftovers), 1)
        self.assertEqual(runner.termination_checks, 1)
        self.assertFalse(worker.run_once())
        self.assertEqual(self.engine.workspace.sandbox_attempt_copies(), [])
        self.assertEqual(runner.termination_checks, 2)

    def test_expired_worker_lease_recovers_and_terminates_orphan_attempt(self) -> None:
        class Runner:
            def __init__(self) -> None:
                self.terminated: list[tuple[str, int]] = []

            def run(self, *, workspace, job_id, attempt, profile, cancellation_check, timeout_seconds=None):
                return SandboxResult(profile, 0, "OK", 0.01)

            def terminate_attempt(self, job_id, attempt):
                self.terminated.append((job_id, attempt))
                return True

        self.engine.create_file(self.tenant_id, self.project_id, "tests/test_ok.py", "def test_ok(): pass\n", "ai:assistant-1")
        job = self._build("recover-job-0001")
        stale = self.engine.store.claim_next("worker:crashed", now=100, lease_seconds=5)
        self.assertEqual(stale["id"], job["id"])
        runner = Runner()
        worker = DevelopmentWorker(self.engine, runner, worker_id="worker:recovery", clock=lambda: 200)
        self.assertTrue(worker.run_once())
        self.assertEqual(runner.terminated, [(job["id"], 1), (job["id"], 2)])
        recovered = self.engine.get_build(self.tenant_id, job["id"])
        self.assertEqual(recovered["state"], BuildJobState.COMPLETED.value)
        self.assertEqual(recovered["attempts"], 2)

    def test_resource_limits_secret_scanning_and_output_redaction(self) -> None:
        with self.assertRaises(InputPolicyError):
            ExecutionLimits(timeout_seconds=301)
        with self.assertRaises(InputPolicyError):
            ExecutionLimits(memory_mb=4096)
        with self.assertRaises(WorkspaceSecurityError):
            self.engine.create_file(
                self.tenant_id,
                self.project_id,
                "bad.txt",
                "api_key=sk-proj-12345678901234567890",
                "ai:assistant-1",
            )
        redacted = redact_output("api_key=very-secret " + "AKIA" + "1234567890ABCDEF")
        self.assertNotIn("very-secret", redacted)
        self.assertNotIn("AKIA" + "1234567890ABCDEF", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_docker_command_is_offline_constrained_and_never_forwards_host_secrets(self) -> None:
        job_id = "a" * 32
        sandbox = self.engine.workspace.create_sandbox_copy(job_id, 1, {"main.py": b"print('ok')\n"})
        runner = DockerSandboxRunner(
            self.engine.workspace.sandbox_root,
            image=f"ai-earn-dev-sandbox@sha256:{'a' * 64}",
            docker_host=f"unix:///run/user/{os.geteuid()}/docker.sock",
        )
        try:
            argv = runner.command_argv(sandbox, job_id, 1, CommandProfile.PYTHON_COMPILE)
            self.assertIn("--network=none", argv)
            self.assertIn("--read-only", argv)
            self.assertIn("--cap-drop=ALL", argv)
            self.assertIn("--security-opt=no-new-privileges:true", argv)
            self.assertIn("--pids-limit", argv)
            self.assertIn("10001:10001", argv)
            mounts = [value for value in argv if value.startswith("type=bind,")]
            self.assertEqual(len(mounts), 1)
            self.assertIn(str(sandbox.resolve()), mounts[0])
            self.assertNotIn("/var/run/docker.sock", " ".join(argv))
            self.assertNotIn("--privileged", argv)
            self.assertEqual(argv[-3:], list(command_argv(CommandProfile.PYTHON_COMPILE)))
            with patch.dict(
                os.environ,
                {
                    "AWS_SECRET_ACCESS_KEY": "host-secret-canary",
                    "OPENAI_API_KEY": "provider-secret",
                    "DOCKER_HOST": "tcp://attacker.example:2375",
                },
            ):
                env = runner._minimal_env("/usr/bin/docker")
            self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertNotIn("host-secret-canary", repr(env))
            self.assertEqual(env["DOCKER_HOST"], f"unix:///run/user/{os.geteuid()}/docker.sock")
            self.assertNotIn("attacker.example", repr(env))
            with self.assertRaises(SandboxError):
                runner.command_argv(sandbox, job_id, 1, "python -c 'import os; os.system(\"id\")'")
        finally:
            self.engine.workspace.remove_sandbox_copy(sandbox)

    def test_docker_runner_rejects_mutable_images_and_non_rootless_hosts(self) -> None:
        from ai_earn.development_engine import sandbox as sandbox_module

        with patch.object(sandbox_module.os, "geteuid", return_value=1001):
            with self.assertRaises(SandboxError):
                DockerSandboxRunner(
                    self.engine.workspace.sandbox_root,
                    image="python:3.12-slim",
                    docker_host="unix:///run/user/1001/docker.sock",
                )
            with self.assertRaises(SandboxError):
                DockerSandboxRunner(
                    self.engine.workspace.sandbox_root,
                    image=f"ai-earn-dev-sandbox@sha256:{'a' * 64}",
                    docker_host="tcp://127.0.0.1:2375",
                )

    def test_only_fixed_non_deployment_non_financial_commands_are_allowed(self) -> None:
        for command in (
            "sh -c id",
            "python -c 'import os; os.system(\"id\")'",
            "npm run deploy",
            "payment.capture",
            "marketplace.publish",
        ):
            with self.subTest(command=command), self.assertRaises(InputPolicyError):
                command_argv(command)
        with self.assertRaises(InputPolicyError):
            self.engine.submit_build(
                self.tenant_id,
                self.project_id,
                "ai:assistant-1",
                idempotency_key="invalid-command-0001",
                profiles=["python_compile", "shell", "python_tests"],
            )

    def test_sensitive_host_files_never_enter_history_or_build_copy(self) -> None:
        project_root = self.base / "workspace-root" / "tenants" / self.tenant_id / self.project_id
        (project_root / ".env").write_text("PRODUCTION_TOKEN=do-not-copy", encoding="utf-8")
        (project_root / ".git").mkdir()
        (project_root / ".git" / "config").write_text("credential = do-not-copy", encoding="utf-8")
        job_id = "b" * 32
        with self.engine.workspace.project(self.tenant_id, self.project_id) as project:
            snapshot = project.snapshot()
        self.assertNotIn(".env", snapshot.files)
        self.assertNotIn(".git/config", snapshot.files)
        sandbox = self.engine.workspace.create_sandbox_copy(job_id, 1, snapshot.files)
        try:
            self.assertFalse((sandbox / ".env").exists())
            self.assertFalse((sandbox / ".git" / "config").exists())
        finally:
            self.engine.workspace.remove_sandbox_copy(sandbox)


if __name__ == "__main__":
    unittest.main()
