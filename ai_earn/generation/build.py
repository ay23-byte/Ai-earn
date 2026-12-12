"""Build execution: compile, then run the generated tests inside the real sandbox.

This module deliberately contains **no sandbox of its own**. It calls
``product_qa._compile_project`` and ``product_qa._test_suite`` unchanged, so the
generated project is executed under exactly the isolation the rest of the product
already relies on: user/PID/mount/network namespaces, chroot from tmpfs, read-only
system and interpreter mounts, rlimits, and no inherited secrets.

The one thing this module owns is the *vocabulary*. ``_test_suite`` returns
``passed`` / ``failed`` / ``unverified``. The engine exposes ``passed`` /
``failed`` / ``not_executed``:

    unverified  ->  not_executed

That mapping is one-directional on purpose. There is no branch anywhere in this
file that turns ``unverified`` into ``passed``, because "we could not run it" and
"it worked" are different facts and the whole feature is worthless if they merge.
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping

from .. import product_qa

__all__ = [
    "BuildOutcome",
    "BuildResult",
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_TIMEOUT_SECONDS",
    "build_project",
    "host_supports_sandbox",
    "map_qa_status",
]

# ``product_qa._test_suite`` enforces its own fixed ceiling
# (``_MAX_TEST_SECONDS = 75``) and accepts no per-call override. Rather than
# pretend otherwise, the engine only *accepts* a timeout that the underlying
# runner can honour. Widening this requires changing the QA runner first.
DEFAULT_TIMEOUT_SECONDS = 75
MAX_TIMEOUT_SECONDS = 75
MIN_TIMEOUT_SECONDS = 1


class BuildOutcome(str, Enum):
    """Three distinct facts. ``NOT_EXECUTED`` is neither success nor failure."""

    PASSED = "passed"
    FAILED = "failed"
    NOT_EXECUTED = "not_executed"


@dataclass(frozen=True)
class BuildResult:
    """The measured result of one build attempt.

    The constructor refuses inconsistent payloads so a caller cannot accidentally
    construct a "passed" result that carries a failure detail or admits it never
    executed.
    """

    outcome: BuildOutcome
    detail: str
    executed: bool
    duration_ms: int = 0
    error_class: str | None = None
    sandbox: str = ""
    output_tail: str = ""

    def __post_init__(self) -> None:
        if self.outcome is BuildOutcome.PASSED:
            if not self.executed:
                raise ValueError("A passed build must have executed.")
            if self.error_class:
                raise ValueError("A passed build cannot carry an error_class.")
        if self.outcome is BuildOutcome.NOT_EXECUTED and self.executed:
            raise ValueError("A not_executed build cannot claim it executed.")
        if not isinstance(self.detail, str):
            raise ValueError("Build detail must be a string.")

    @property
    def passed(self) -> bool:
        return self.outcome is BuildOutcome.PASSED


def host_supports_sandbox() -> bool:
    """Whether this host can actually provide the namespace sandbox.

    Mirrors exactly the preconditions ``product_qa._test_suite`` checks before it
    runs anything (``resource`` module, ``unshare`` on disk, POSIX/Linux). This
    reads those preconditions; it never probes by executing generated code.

    ``product_qa`` exposes no ``_sandbox_available`` helper -- an earlier revision
    of this module called one, and the fallback below silently absorbed the
    AttributeError. The preconditions are mirrored here so the behaviour is the
    same whether or not such a helper is ever added.
    """
    return bool(
        os.name == "posix"
        and sys.platform.startswith("linux")
        and product_qa.resource is not None
        and shutil.which("unshare") is not None
    )


def map_qa_status(status: str) -> BuildOutcome:
    """Map product_qa's vocabulary onto the engine's, refusing anything unknown."""
    normalized = (status or "").strip().lower()
    if normalized == "passed":
        return BuildOutcome.PASSED
    if normalized == "failed":
        return BuildOutcome.FAILED
    if normalized in {"unverified", "not_executed", "not_run", "skipped"}:
        return BuildOutcome.NOT_EXECUTED
    # An unknown status from QA is never optimistically treated as success.
    return BuildOutcome.NOT_EXECUTED


def _run_suite(files: Mapping[str, bytes], *, timeout_seconds: int) -> tuple[str, str, str]:
    """Call the existing QA test runner. Separated so tests can substitute it.

    ``timeout_seconds`` is validated by the caller against ``MAX_TIMEOUT_SECONDS``;
    the runner itself applies the ceiling. It is passed here only for signature
    clarity, and the mismatch is documented rather than hidden.
    """
    return product_qa._test_suite(
        files,
        required_test_path="tests/test_generated_application.py",
        project_label="AI-generated application",
    )


@dataclass
class BuildAttempt:
    """Mutable accumulator used while assembling a BuildResult."""

    started: float = field(default_factory=time.monotonic)


def build_project(
    files: Mapping[str, bytes],
    *,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> BuildResult:
    """Compile and execute a generated project, returning an honest outcome.

    Sources of truth, in order:
    1. structural validity -- a project that does not compile never executes;
    2. sandbox availability -- unavailable means ``not_executed``, never ``passed``;
    3. the QA runner's own verdict, mapped without optimism.
    """
    if not isinstance(timeout_seconds, int) or not MIN_TIMEOUT_SECONDS <= timeout_seconds <= MAX_TIMEOUT_SECONDS:
        raise ValueError(
            f"timeout_seconds must be an integer between {MIN_TIMEOUT_SECONDS} and {MAX_TIMEOUT_SECONDS}; "
            "the underlying QA runner enforces a fixed ceiling, so a larger value cannot be honoured."
        )
    if not isinstance(files, Mapping) or not files:
        raise ValueError("A non-empty project is required to build.")

    started = time.monotonic()

    # Step 1: compile. This is a pure-Python check and does not execute project code.
    try:
        compiled, compile_detail = product_qa._compile_project(files)
    except Exception as exc:  # pragma: no cover - defensive
        return BuildResult(
            outcome=BuildOutcome.FAILED,
            detail=f"The project could not be compiled: {type(exc).__name__}.",
            executed=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            error_class="compile_error",
        )
    if not compiled:
        return BuildResult(
            outcome=BuildOutcome.FAILED,
            detail=(compile_detail or "The project did not compile.")[:400],
            executed=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            error_class="compile_error",
        )

    # Step 2: can we actually isolate execution?
    if not host_supports_sandbox():
        return BuildResult(
            outcome=BuildOutcome.NOT_EXECUTED,
            detail=(
                "Execution isolation is not available on this host, so the generated tests were "
                "not run. The project compiled but is unverified."
            ),
            executed=False,
            duration_ms=int((time.monotonic() - started) * 1000),
            error_class="sandbox_unavailable",
            sandbox="unavailable",
        )

    # Step 3: execute inside the existing sandbox.
    status, summary, evidence = _run_suite(files, timeout_seconds=timeout_seconds)
    outcome = map_qa_status(status)
    duration_ms = int((time.monotonic() - started) * 1000)
    sandbox_note = "user,pid,mount,network namespace; read-only project/system/interpreter mounts"

    if outcome is BuildOutcome.PASSED:
        return BuildResult(
            outcome=outcome,
            detail=(evidence or summary or "Generated tests passed inside the sandbox.")[:400],
            executed=True,
            duration_ms=duration_ms,
            sandbox=sandbox_note,
        )
    if outcome is BuildOutcome.NOT_EXECUTED:
        return BuildResult(
            outcome=outcome,
            detail=(summary or "The generated tests were not executed.")[:400],
            executed=False,
            duration_ms=duration_ms,
            error_class="sandbox_unavailable",
            sandbox="unavailable",
        )
    return BuildResult(
        outcome=BuildOutcome.FAILED,
        detail=(summary or "The generated tests failed.")[:400],
        executed=True,
        duration_ms=duration_ms,
        error_class="test_failure",
        sandbox=sandbox_note,
        output_tail=(evidence or "")[:2000],
    )
