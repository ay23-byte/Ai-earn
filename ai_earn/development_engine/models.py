"""Typed policy and result models for the isolated development engine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class BuildJobState(str, Enum):
    QUEUED = "queued"
    PREPARING = "preparing"
    BUILDING = "building"
    TESTING = "testing"
    REPAIR_REQUIRED = "repair_required"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CommandProfile(str, Enum):
    """Names of fixed commands; callers can never supply argv or shell text."""

    PYTHON_COMPILE = "python_compile"
    PYTHON_LINT = "python_lint"
    PYTHON_TESTS = "python_tests"


JOB_TRANSITIONS: dict[BuildJobState, frozenset[BuildJobState]] = {
    BuildJobState.QUEUED: frozenset({BuildJobState.PREPARING, BuildJobState.CANCELLED}),
    BuildJobState.PREPARING: frozenset(
        {BuildJobState.BUILDING, BuildJobState.FAILED, BuildJobState.CANCELLED, BuildJobState.QUEUED}
    ),
    BuildJobState.BUILDING: frozenset(
        {
            BuildJobState.TESTING,
            BuildJobState.REPAIR_REQUIRED,
            BuildJobState.FAILED,
            BuildJobState.CANCELLED,
            BuildJobState.QUEUED,
        }
    ),
    BuildJobState.TESTING: frozenset(
        {
            BuildJobState.COMPLETED,
            BuildJobState.REPAIR_REQUIRED,
            BuildJobState.FAILED,
            BuildJobState.CANCELLED,
            BuildJobState.QUEUED,
        }
    ),
    BuildJobState.REPAIR_REQUIRED: frozenset(
        {BuildJobState.AWAITING_APPROVAL, BuildJobState.FAILED, BuildJobState.CANCELLED}
    ),
    BuildJobState.AWAITING_APPROVAL: frozenset(
        {BuildJobState.QUEUED, BuildJobState.REPAIR_REQUIRED, BuildJobState.CANCELLED}
    ),
    BuildJobState.FAILED: frozenset({BuildJobState.QUEUED}),
    BuildJobState.COMPLETED: frozenset(),
    BuildJobState.CANCELLED: frozenset(),
}


class DevelopmentEngineError(RuntimeError):
    """Base error raised by the isolated development engine."""


class InputPolicyError(DevelopmentEngineError):
    """An input was rejected by the engine's allow-list or resource policy."""


class WorkspaceSecurityError(DevelopmentEngineError):
    """A workspace path or filesystem object violated the safe-boundary policy."""


class ProjectNotFoundError(DevelopmentEngineError):
    """The tenant-scoped project or job does not exist."""


class IdempotencyConflictError(DevelopmentEngineError):
    """An idempotency key was reused with a different request."""


class InvalidTransitionError(DevelopmentEngineError):
    """A build job state transition is not permitted."""


class ApprovalRequiredError(DevelopmentEngineError):
    """The requested mutation has not received a separate human approval."""


class SandboxError(DevelopmentEngineError):
    """The sandbox control plane could not safely start or stop a container."""


@dataclass(frozen=True)
class ExecutionLimits:
    """Hard upper bounds; workers may use lower limits but cannot raise these."""

    timeout_seconds: int = 120
    job_timeout_seconds: int = 300
    memory_mb: int = 512
    cpu_count: float = 1.0
    pids_limit: int = 128
    max_output_bytes: int = 65_536
    max_workspace_bytes: int = 10 * 1024 * 1024
    max_file_bytes: int = 1 * 1024 * 1024
    max_files: int = 500
    max_tree_depth: int = 24
    max_repair_changes: int = 50
    max_repair_bytes: int = 1 * 1024 * 1024

    def __post_init__(self) -> None:
        bounded_ints = {
            "timeout_seconds": (self.timeout_seconds, 1, 300),
            "job_timeout_seconds": (self.job_timeout_seconds, 1, 900),
            "memory_mb": (self.memory_mb, 128, 2048),
            "pids_limit": (self.pids_limit, 16, 512),
            "max_output_bytes": (self.max_output_bytes, 1024, 262_144),
            "max_workspace_bytes": (self.max_workspace_bytes, 1024, 64 * 1024 * 1024),
            "max_file_bytes": (self.max_file_bytes, 1, 5 * 1024 * 1024),
            "max_files": (self.max_files, 1, 5000),
            "max_tree_depth": (self.max_tree_depth, 1, 64),
            "max_repair_changes": (self.max_repair_changes, 1, 200),
            "max_repair_bytes": (self.max_repair_bytes, 1024, 4 * 1024 * 1024),
        }
        for name, (value, minimum, maximum) in bounded_ints.items():
            if type(value) is not int or not minimum <= value <= maximum:
                raise InputPolicyError(f"{name} is outside the allowed resource bounds.")
        if self.job_timeout_seconds < self.timeout_seconds:
            raise InputPolicyError("job_timeout_seconds cannot be shorter than timeout_seconds.")
        if isinstance(self.cpu_count, bool) or not isinstance(self.cpu_count, (int, float)):
            raise InputPolicyError("cpu_count is outside the allowed resource bounds.")
        if not 0.1 <= float(self.cpu_count) <= 2.0:
            raise InputPolicyError("cpu_count is outside the allowed resource bounds.")


@dataclass(frozen=True)
class WorkspaceFileChange:
    """One compare-and-swap change. Deletes require a separately approved proposal."""

    operation: str  # create | edit | delete
    path: str
    content: str | None = None
    expected_sha256: str | None = None


@dataclass(frozen=True)
class SandboxResult:
    profile: CommandProfile
    exit_code: int | None
    output: str
    duration_seconds: float
    timed_out: bool = False
    cancelled: bool = False
    output_truncated: bool = False
    resource_exhausted: bool = False
    infrastructure_error: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "profile": self.profile.value,
            "exit_code": self.exit_code,
            "output": self.output,
            "duration_seconds": round(max(0.0, self.duration_seconds), 3),
            "timed_out": self.timed_out,
            "cancelled": self.cancelled,
            "output_truncated": self.output_truncated,
            "resource_exhausted": self.resource_exhausted,
            "infrastructure_error": self.infrastructure_error,
        }
