"""Bounded repair: at most N attempts, each rebuilt and retested, each recorded.

The failure mode this module exists to prevent is the one every coding agent drifts
toward: when a test fails, weaken the test, add the missing dependency, or loosen a
permission check. Every one of those is refused here, and refused *visibly* -- the
attempt is recorded with the reason rather than quietly skipped, because a silent
refusal is indistinguishable from a repair that never happened.

Two other guarantees:

* the loop is bounded by the database (``generation.attempts``), not by a Python
  counter, so a crash or a concurrent worker cannot exceed the cap;
* attempts are append-only. A later run never edits an earlier attempt row, so the
  history of what was tried and why it failed survives.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Mapping

from .. import product_qa
from .attempts import allocate_attempt, attempt_count
from .build import BuildOutcome, BuildResult
from .transactions import owner_transaction

__all__ = [
    "BoundedRepairResult",
    "RepairRefused",
    "RepairStrategy",
    "apply_repair",
    "bounded_repair",
    "proposed_change_is_permitted",
]

_DEPENDENCY_FILES = frozenset({"requirements.txt", "requirements.lock", "pyproject.toml", "setup.py", "Pipfile"})

# Patterns that indicate a repair is trying to leave the sandbox's rules rather
# than fix a defect.
_FORBIDDEN_SNIPPETS: tuple[tuple[re.Pattern[bytes], str], ...] = (
    (re.compile(rb"\bimport\s+socket\b"), "network access"),
    (re.compile(rb"\burllib\b"), "network access"),
    (re.compile(rb"\bhttp\.client\b"), "network access"),
    (re.compile(rb"\brequests\b"), "network access"),
    (re.compile(rb"subprocess\.(?:run|call|Popen|check_output)"), "process execution"),
    (re.compile(rb"os\.system\s*\("), "permission widening: shell execution"),
    (re.compile(rb"chmod\s*\(?\s*0?777"), "permission widening"),
    (re.compile(rb"\bsudo\b"), "permission widening"),
    (re.compile(rb"open\s*\(\s*['\"]/(?:etc|proc|root|home)"), "permission widening: host filesystem access"),
)


class RepairRefused(RuntimeError):
    """A proposed repair violates the rules and will not be applied."""


@dataclass(frozen=True)
class RepairStrategy:
    """One proposed change to the project."""

    path: str
    content: bytes
    summary: str = ""


@dataclass(frozen=True)
class BoundedRepairResult:
    files: Mapping[str, bytes]
    final: BuildResult
    attempts_used: int
    cap_reached: bool
    refused_count: int = 0
    refusal_reasons: tuple[str, ...] = field(default_factory=tuple)
    history: tuple[dict[str, str], ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return self.final.outcome is BuildOutcome.PASSED


def proposed_change_is_permitted(path: str, content: bytes) -> tuple[bool, str]:
    """Whether a proposed repair may be applied. Returns ``(allowed, reason)``.

    Refusals are ordered so the most specific reason wins, which makes the recorded
    refusal useful to a human reading the attempt history.
    """
    if not isinstance(path, str) or not path:
        return False, "repair path must be a non-empty relative path"
    if path.startswith("/") or ".." in path.split("/") or "\\" in path:
        return False, "repair targets a path outside the generated project"
    if path.split("/", 1)[0] in _DEPENDENCY_FILES or path in _DEPENDENCY_FILES:
        return False, "repair would change dependency declarations; dependency changes require a new generation"

    if isinstance(content, (bytes, bytearray)):
        payload = bytes(content)
        # Import gate first: naming the module is more actionable than a generic
        # "network access" message, and 'requests' would otherwise match both.
        if path.endswith(".py"):
            from .validation import scan_imports

            offenders = scan_imports(path, payload)
            if offenders:
                return False, f"repair would import non-standard-library module(s): {', '.join(offenders)}"
        for pattern, reason in _FORBIDDEN_SNIPPETS:
            if pattern.search(payload):
                return False, f"repair would introduce {reason}"
    return True, ""


def apply_repair(files: Mapping[str, bytes], check_id: str) -> tuple[dict[str, bytes], dict[str, str]]:
    """Apply the existing allow-listed deterministic repair as one recipe."""
    try:
        repaired, meta = product_qa.apply_safe_repair(files, check_id)
    except ValueError as exc:
        raise RepairRefused(str(exc)) from exc
    return dict(repaired), dict(meta)


def _default_strategy(files: Mapping[str, bytes], attempt: int) -> RepairStrategy | None:
    """The only deterministic repair this engine ships: the allow-listed CSS fix.

    ``bounded_repair`` passes the next build ordinal after a failed build, so the
    first repair opportunity is numbered 2 (initial build is 1).
    """
    if attempt != 2:
        return None
    try:
        repaired, _meta = apply_repair(files, "responsive_layout")
    except RepairRefused:
        return None
    target = "app/static/styles.css"
    if target not in repaired:
        return None
    return RepairStrategy(
        path=target,
        content=repaired[target],
        summary="Added a bounded mobile layout media query.",
    )


def bounded_repair(
    state: object,
    *,
    owner_id: str,
    generation_id: str,
    files: Mapping[str, bytes],
    build: Callable[[dict[str, bytes]], BuildResult],
    max_repair_attempts: int,
    strategy: Callable[[Mapping[str, bytes], int], RepairStrategy | None] | None = None,
    failure_strategy: Callable[[Mapping[str, bytes], int, BuildResult], RepairStrategy | None] | None = None,
    on_attempt_reserved: Callable[[int, Mapping[str, bytes]], str | None] | None = None,
) -> BoundedRepairResult:
    """Build, then repair up to ``max_repair_attempts`` times, recording each attempt.

    ``failure_strategy`` is an optional provider-backed strategy receiving only
    the actual failed BuildResult. When supplied it takes precedence over the
    deterministic strategy; there is no fallback if it declines or fails.

    An optional ``on_attempt_reserved`` hook persists an immutable candidate
    snapshot after the database allocates its attempt number and before the
    project is built or executed. If snapshot persistence fails, the reserved
    attempt remains explicitly interrupted and the build does not run.
    """
    if not isinstance(max_repair_attempts, int) or not 1 <= max_repair_attempts <= 10:
        raise ValueError(f"max_repair_attempts must be an integer between 1 and 10, got {max_repair_attempts!r}")

    current: dict[str, bytes] = dict(files)
    chosen = strategy or _default_strategy
    attempts_used = 0
    refused: list[str] = []
    history: list[dict[str, str]] = []
    final: BuildResult | None = None
    recorded_id: str | None = None
    recorded_detail = ""

    while attempts_used < max_repair_attempts:
        # Allocate the attempt number BEFORE running the build, and refuse to run
        # at all if the ledger is full.
        #
        # An earlier revision built first and allocated afterwards, then ignored
        # the allocation result. With attempts already recorded by an earlier
        # phase, that ran builds whose attempt could not be written down: measured
        # at 4 builds executed and 2 rows recorded. The ledger is the evidence that
        # the bound was honoured, so a build it cannot record must not happen.
        with owner_transaction(state, owner_id) as conn:
            allocation = allocate_attempt(
                conn,
                owner_id=owner_id,
                generation_id=generation_id,
                kind="initial" if attempts_used == 0 else "repair",
                cap=max_repair_attempts,
                # A process crash after allocation must never look like a failed
                # or passing build. The reserved row itself is durable evidence
                # that execution may not have started; recovery treats it as
                # not-executed and never silently reuses its number.
                outcome="not_executed",
                error_class="attempt_interrupted",
                detail="Attempt was reserved before build execution; outcome not yet recorded.",
            )
        if not allocation.allocated:
            # Cap reached, or a tie this caller must retry as a whole transaction.
            # Either way no further work may run.
            history.append(
                {
                    "attempt": str(attempts_used + 1),
                    "outcome": "not_allocated",
                    "detail": allocation.reason[:200],
                    "allocated": "no",
                }
            )
            break

        snapshot_digest: str | None = None
        if on_attempt_reserved is not None:
            if allocation.attempt_number is None:
                raise RepairRefused("The reserved attempt has no database-allocated number.")
            snapshot_digest = on_attempt_reserved(allocation.attempt_number, dict(current))
            if snapshot_digest is not None and not re.fullmatch(r"[0-9a-f]{64}", snapshot_digest):
                raise RepairRefused("The persisted candidate snapshot returned an invalid SHA-256 digest.")

        result = build(current)
        attempts_used += 1
        final = result

        persisted_detail = result.detail[:4096]
        if snapshot_digest is not None:
            marker = f"candidate_sha256={snapshot_digest}; "
            persisted_detail = marker + result.detail[: 4096 - len(marker)]
        with owner_transaction(state, owner_id) as conn:
            recorded = conn.execute(
                "UPDATE product_generation_attempts SET outcome=?, error_class=?, duration_ms=?, detail=? "
                "WHERE id=? AND generation_id=?",
                (
                    result.outcome.value,
                    result.error_class or "",
                    int(result.duration_ms),
                    persisted_detail,
                    allocation.attempt_id,
                    generation_id,
                ),
            )
            if getattr(recorded, "rowcount", 1) != 1:
                raise RepairRefused(
                    "The attempt ledger could not be updated for the attempt that just ran; "
                    "the run is not recorded and must not be reported as bounded."
                )
        recorded_id, recorded_detail = allocation.attempt_id, persisted_detail
        history.append(
            {
                "attempt": str(allocation.attempt_number or attempts_used),
                "outcome": result.outcome.value,
                "detail": result.detail[:200],
                "allocated": "yes" if allocation.allocated else "no",
            }
        )
        if result.outcome is BuildOutcome.PASSED:
            return BoundedRepairResult(
                files=current,
                final=result,
                attempts_used=attempts_used,
                cap_reached=False,
                refused_count=len(refused),
                refusal_reasons=tuple(refused),
                history=tuple(history),
            )
        # A sandbox-unavailable/not-executed result cannot justify a repair: the
        # failure belongs to the execution host, not to project code.
        if result.outcome is BuildOutcome.NOT_EXECUTED:
            break

        if allocation.attempt_number is not None and allocation.attempt_number >= max_repair_attempts:
            break

        if failure_strategy is not None:
            try:
                proposal = failure_strategy(
                    current,
                    (allocation.attempt_number or attempts_used) + 1,
                    result,
                )
            except Exception as exc:
                reason = (
                    str(exc)[:200]
                    if isinstance(exc, RepairRefused)
                    else f"Provider repair was refused after {type(exc).__name__}."
                )
                refused.append(reason)
                history.append({"attempt": str(attempts_used), "outcome": "refused", "detail": reason, "allocated": "n/a"})
                break
        else:
            proposal = chosen(current, (allocation.attempt_number or attempts_used) + 1)
        if proposal is None:
            # No applicable repair is a legitimate outcome; it is recorded, not hidden.
            history.append({"attempt": str(attempts_used), "outcome": "no_repair", "detail": "", "allocated": "n/a"})
            if failure_strategy is not None:
                break
            continue
        allowed, reason = proposed_change_is_permitted(proposal.path, proposal.content)
        if not allowed:
            # Recorded per refused proposal. A refusal is not "nothing happened" --
            # it is the reason no further attempt was made, and it belongs in the
            # history the owner reviews.
            refused.append(reason)
            history.append(
                {"attempt": str(attempts_used), "outcome": "refused", "detail": reason[:200], "allocated": "n/a"}
            )
            # Advance the attempt counter's logical pass so the loop cannot spin
            # forever on the same refused proposal.
            continue
        current = dict(current)
        current[proposal.path] = proposal.content

    with owner_transaction(state, owner_id) as conn:
        used = attempt_count(conn, generation_id)
        if refused and recorded_id is not None:
            # Append the reasons to the failed attempt they concern. The build
            # outcome and candidate digest already recorded there are unchanged.
            note = "; repair_refused: " + " | ".join(refused)[:900]
            conn.execute(
                "UPDATE product_generation_attempts SET detail=? WHERE id=? AND generation_id=? AND owner_id=?",
                (recorded_detail[: 4096 - len(note)] + note, recorded_id, generation_id, owner_id),
            )
    if final is None:
        # The ledger was already full when this call started, so no build ran.
        # An earlier revision used ``assert final is not None`` here, which turned
        # that ordinary, expected condition into an AssertionError -- a crash in the
        # path that exists precisely to refuse work safely.
        return BoundedRepairResult(
            files=current,
            final=BuildResult(
                outcome=BuildOutcome.NOT_EXECUTED,
                detail="The attempt ledger is already full; no further build was executed.",
                executed=False,
                duration_ms=0,
                error_class="cap_reached",
            ),
            attempts_used=0,
            cap_reached=True,
            refused_count=len(refused),
            refusal_reasons=tuple(refused),
            history=tuple(history),
        )
    return BoundedRepairResult(
        files=current,
        final=final,
        attempts_used=attempts_used,
        cap_reached=used >= max_repair_attempts and not final.passed,
        refused_count=len(refused),
        refusal_reasons=tuple(refused),
        history=tuple(history),
    )
