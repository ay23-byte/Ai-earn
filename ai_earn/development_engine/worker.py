"""Separate durable worker loop for isolated development build jobs."""

from __future__ import annotations

from collections.abc import Callable
import os
import secrets
import signal
import threading
import time
from pathlib import Path
from typing import Any

from .diagnostics import diagnose_failure, redact_output
from .engine import DevelopmentEngine
from .models import BuildJobState, CommandProfile, DevelopmentEngineError, SandboxError
from .policy import validate_actor_id
from .runtime import configured_engine
from .sandbox import DockerSandboxRunner, SandboxRunner


class DevelopmentWorker:
    """Claim durable jobs, prepare disposable snapshots, and run fixed profiles."""

    def __init__(
        self,
        engine: DevelopmentEngine,
        runner: SandboxRunner,
        *,
        worker_id: str | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.engine = engine
        self.store = engine.store
        self.runner = runner
        self.worker_id = validate_actor_id(worker_id or f"worker:{secrets.token_hex(8)}")
        self.clock = clock
        self._active_job: tuple[str, str] | None = None
        self._stop_event: threading.Event | None = None

    def run_once(self) -> bool:
        """Recover expired leases and process at most one queued job."""
        now = int(self.clock())
        recovered = self.store.recover_expired(now=now)
        orphan_attempts = {(item["job_id"], item["attempt"]) for item in recovered}
        active_attempts = self.store.active_attempts()
        for job_id, attempt, sandbox_copy in self.engine.workspace.sandbox_attempt_copies():
            identity = (job_id, attempt)
            if identity in active_attempts:
                continue
            try:
                terminated = self.runner.terminate_attempt(job_id, attempt)
            except SandboxError:
                terminated = False
            if terminated is True:
                try:
                    self.engine.workspace.remove_sandbox_copy(sandbox_copy)
                except Exception:
                    pass
            orphan_attempts.discard(identity)
        for job_id, attempt in orphan_attempts:
            try:
                self.runner.terminate_attempt(job_id, attempt)
            except SandboxError:
                pass
        lease_seconds = min(1800, self.engine.limits.job_timeout_seconds + 60)
        job = self.store.claim_next(self.worker_id, now=now, lease_seconds=lease_seconds)
        if job is None:
            return False
        self._active_job = (job["tenant_id"], job["id"])
        if self._stop_event is not None and self._stop_event.is_set():
            self.cancel_active_on_shutdown()
        try:
            self._process(job)
        finally:
            self._active_job = None
        return True

    def cancel_active_on_shutdown(self) -> None:
        """Request cancellation for this worker's current build during SIGTERM."""
        if self._active_job is None:
            return
        tenant_id, job_id = self._active_job
        try:
            self.store.request_cancel(tenant_id, job_id, "engine:worker-shutdown", now=int(self.clock()))
        except Exception:
            # The normal lease/timeout recovery path remains the fallback.
            return

    def run_forever(self, stop_event: threading.Event, *, poll_seconds: float = 1.0) -> None:
        if isinstance(poll_seconds, bool) or not 0.1 <= float(poll_seconds) <= 60:
            raise ValueError("poll_seconds must be between 0.1 and 60.")
        self._stop_event = stop_event
        try:
            while not stop_event.is_set():
                did_work = self.run_once()
                if not did_work:
                    stop_event.wait(poll_seconds)
        finally:
            self._stop_event = None

    def _process(self, job: dict[str, Any]) -> None:
        tenant_id = job["tenant_id"]
        project_id = job["project_id"]
        job_id = job["id"]
        attempt = int(job["attempts"])
        sandbox_copy: Path | None = None
        results: list[dict[str, Any]] = []
        all_diagnostics: list[dict[str, Any]] = []
        output_budget = max(1024, self.engine.limits.max_output_bytes // 4)
        total_output = 0
        current_state = BuildJobState.PREPARING
        started = time.monotonic()
        try:
            if self._cancelled(job_id):
                self._transition(
                    tenant_id,
                    job_id,
                    BuildJobState.CANCELLED,
                    details={"phase": "preparing"},
                )
                return
            with self.engine.workspace.project(tenant_id, project_id) as project:
                snapshot = project.snapshot()
                revision = self.engine._verify_snapshot(tenant_id, project_id, snapshot)
                if revision != int(job["workspace_revision"]):
                    raise DevelopmentEngineError("Build was queued against a stale project revision.")
            sandbox_copy = self.engine.workspace.create_sandbox_copy(job_id, attempt, snapshot.files)
            self._transition(tenant_id, job_id, BuildJobState.BUILDING, details={"workspace_revision": revision})
            current_state = BuildJobState.BUILDING
            deadline = started + self.engine.limits.job_timeout_seconds
            profiles = [CommandProfile(profile) for profile in job["profiles"]]
            for profile in profiles:
                if self._cancelled(job_id):
                    self._transition(
                        tenant_id,
                        job_id,
                        BuildJobState.CANCELLED,
                        details={"phase": profile.value},
                    )
                    return
                if profile is CommandProfile.PYTHON_TESTS and current_state is BuildJobState.BUILDING:
                    self._transition(tenant_id, job_id, BuildJobState.TESTING, details={"phase": "unit_tests"})
                    current_state = BuildJobState.TESTING
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    diagnostic = diagnose_failure(profile, "", timed_out=True)
                    self._finish_repair_required(
                        tenant_id,
                        job_id,
                        current_state,
                        results,
                        diagnostic,
                        started=started,
                        error_code="job_timeout",
                    )
                    return
                step = self.runner.run(
                    workspace=sandbox_copy,
                    job_id=job_id,
                    attempt=attempt,
                    profile=profile,
                    cancellation_check=lambda: self._cancelled(job_id),
                    timeout_seconds=min(self.engine.limits.timeout_seconds, remaining),
                )
                if step.cancelled or self._cancelled(job_id):
                    self._transition(
                        tenant_id,
                        job_id,
                        BuildJobState.CANCELLED,
                        details={"phase": profile.value},
                    )
                    return
                output = redact_output(step.output, maximum=self.engine.limits.max_output_bytes)
                remaining_output = max(0, output_budget - total_output)
                stored_output = output[:remaining_output]
                total_output += len(stored_output)
                result_dict = step.as_dict()
                result_dict["output"] = stored_output
                if len(stored_output) < len(output):
                    result_dict["output_truncated"] = True
                results.append(result_dict)
                failed = step.infrastructure_error or step.timed_out or step.resource_exhausted or step.exit_code != 0
                if failed:
                    new_diagnostics = diagnose_failure(
                        profile,
                        output,
                        timed_out=step.timed_out,
                        resource_exhausted=step.resource_exhausted,
                        infrastructure_error=step.infrastructure_error,
                    )
                    all_diagnostics.extend(new_diagnostics)
                    if step.infrastructure_error:
                        self._transition(
                            tenant_id,
                            job_id,
                            BuildJobState.FAILED,
                            result=self._job_result(results, started),
                            diagnostics=all_diagnostics,
                            error_code="sandbox_unavailable",
                            details={"phase": profile.value},
                        )
                    else:
                        self._finish_repair_required(
                            tenant_id,
                            job_id,
                            current_state,
                            results,
                            all_diagnostics,
                            started=started,
                            error_code=new_diagnostics[-1]["code"],
                        )
                    return
            if self._cancelled(job_id):
                self._transition(tenant_id, job_id, BuildJobState.CANCELLED, details={"phase": "finalize"})
                return
            with self.engine.workspace.project(tenant_id, project_id) as project:
                final_snapshot = project.snapshot()
                final_revision = self.engine._verify_snapshot(tenant_id, project_id, final_snapshot)
            if final_revision != revision:
                all_diagnostics.append(
                    {"code": "workspace_changed", "message": "Project changed while its build was running."}
                )
                self._finish_repair_required(
                    tenant_id,
                    job_id,
                    current_state,
                    results,
                    all_diagnostics,
                    started=started,
                    error_code="workspace_changed",
                )
                return
            self._transition(
                tenant_id,
                job_id,
                BuildJobState.COMPLETED,
                result=self._job_result(results, started),
                diagnostics=[],
                details={"workspace_revision": revision},
            )
        except SandboxError:
            self._fail_if_active(tenant_id, job_id, "sandbox_unavailable", results)
        except DevelopmentEngineError:
            self._fail_if_active(tenant_id, job_id, "workspace_or_job_policy", results)
        except Exception:
            # Do not persist exception strings or tracebacks; they can contain untrusted data.
            self._fail_if_active(tenant_id, job_id, "worker_internal_error", results)
        finally:
            if sandbox_copy is not None:
                try:
                    # Never unlink a bind-mounted workspace until the runner has
                    # verified that the matching container is gone. If termination
                    # cannot be confirmed, leave the orphan for startup recovery.
                    if self.runner.terminate_attempt(job_id, attempt) is True:
                        self.engine.workspace.remove_sandbox_copy(sandbox_copy)
                except Exception:
                    pass

    def _cancelled(self, job_id: str) -> bool:
        return self.store.cancellation_requested(job_id, self.worker_id)

    def _transition(
        self,
        tenant_id: str,
        job_id: str,
        state: BuildJobState,
        *,
        result: dict[str, Any] | None = None,
        diagnostics: list[dict[str, Any]] | None = None,
        error_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.store.transition_job(
            tenant_id,
            job_id,
            state,
            actor_id=self.worker_id,
            worker_id=self.worker_id,
            result=result,
            diagnostics=diagnostics,
            error_code=error_code,
            details=details,
            now=int(self.clock()),
        )

    def _finish_repair_required(
        self,
        tenant_id: str,
        job_id: str,
        current_state: BuildJobState,
        results: list[dict[str, Any]],
        diagnostics: list[dict[str, Any]],
        *,
        started: float,
        error_code: str,
    ) -> None:
        if current_state not in {BuildJobState.BUILDING, BuildJobState.TESTING}:
            self._fail_if_active(tenant_id, job_id, error_code, results, diagnostics)
            return
        self._transition(
            tenant_id,
            job_id,
            BuildJobState.REPAIR_REQUIRED,
            result=self._job_result(results, started),
            diagnostics=diagnostics,
            error_code=error_code,
            details={"repair_required": True},
        )

    def _job_result(self, results: list[dict[str, Any]], started: float) -> dict[str, Any]:
        return {
            "steps": results,
            "duration_seconds": round(max(0.0, time.monotonic() - started), 3) if started else 0.0,
            "sandbox": "docker_no_network",
        }

    def _fail_if_active(
        self,
        tenant_id: str,
        job_id: str,
        error_code: str,
        results: list[dict[str, Any]],
        diagnostics: list[dict[str, Any]] | None = None,
    ) -> None:
        try:
            current = self.store.get_job(tenant_id, job_id)
            state = BuildJobState(current["state"])
            if state not in {BuildJobState.PREPARING, BuildJobState.BUILDING, BuildJobState.TESTING}:
                return
            self._transition(
                tenant_id,
                job_id,
                BuildJobState.FAILED,
                result=self._job_result(results, 0.0),
                diagnostics=diagnostics or [{"code": error_code, "message": "The worker could not complete this job."}],
                error_code=error_code,
                details={"failure_class": "worker_or_policy"},
            )
        except Exception:
            return


def _worker_from_environment() -> DevelopmentWorker:
    engine = configured_engine(required=True)
    assert engine is not None
    try:
        runner = DockerSandboxRunner(
            engine.workspace.sandbox_root,
            limits=engine.limits,
            image=os.environ.get("AI_EARN_DEV_SANDBOX_IMAGE"),
            docker_host=os.environ.get("AI_EARN_DEV_DOCKER_HOST"),
        )
    except Exception:
        engine.close()
        raise
    return DevelopmentWorker(engine, runner)


def main() -> int:
    worker = _worker_from_environment()
    stop_event = threading.Event()

    def request_shutdown(_signum: int, _frame: Any) -> None:
        stop_event.set()
        worker.cancel_active_on_shutdown()

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)
    try:
        worker.run_forever(stop_event, poll_seconds=float(os.environ.get("AI_EARN_DEV_POLL_SECONDS", "1")))
    except KeyboardInterrupt:
        request_shutdown(signal.SIGINT, None)
    finally:
        close_runner = getattr(worker.runner, "close", None)
        if callable(close_runner):
            close_runner()
        worker.engine.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI smoke is tested separately
    raise SystemExit(main())
