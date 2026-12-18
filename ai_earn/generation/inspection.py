"""Owner-scoped inspection: status, history, and revision diff (T045–T047).

All reads here are scoped by ``owner_id`` **in the SQL predicate**, not filtered in
Python after the fact. A generation that belongs to someone else is reported as
``None`` exactly as a nonexistent one is, so the two are indistinguishable to a
caller (contracts §10.7). That equivalence is deliberate: a distinguishable "403"
would confirm the id exists.
"""
from __future__ import annotations

import difflib
from typing import Any

from .artifacts import (
    ArtifactManifest,
    GeneratedArtifactStoreError,
    GeneratedArtifacts,
)
from .build import BuildOutcome

__all__ = [
    "DIFF_MAX_BYTES",
    "GenerationNotFound",
    "build_summary",
    "diff_generations",
    "diff_summary",
    "generation_row",
    "history",
]

#: Bound on the unified-diff text returned for one file.
DIFF_MAX_BYTES = 32 * 1024

_TERMINAL_WITH_ARTIFACTS = {"ready", "failed", "not_executed", "cancelled"}


class GenerationNotFound(LookupError):
    """No such generation for this owner. Indistinguishable from nonexistent."""


def generation_row(conn: Any, owner_id: str, generation_id: str) -> dict[str, Any]:
    """Fetch one generation, or raise ``GenerationNotFound``."""
    row = conn.execute(
        "SELECT id, owner_id, specification_id, revision_id, revision_hash, job_id, status, "
        "mode, provider, model, generation_mode, verified, max_repair_attempts, "
        "cancellation_requested_at, created_at, updated_at "
        "FROM product_generations WHERE id=? AND owner_id=?",
        (generation_id, owner_id),
    ).fetchone()
    if row is None:
        raise GenerationNotFound("Generation not found.")
    return {
        "generation_id": str(row[0]),
        "owner_id": str(row[1]),
        "specification_id": str(row[2]),
        "revision_id": str(row[3]),
        "revision_hash": str(row[4]),
        "job_id": str(row[5]) if row[5] else None,
        "status": str(row[6]),
        "mode": str(row[7]),
        "provider": str(row[8]),
        "model": str(row[9]) if row[9] else None,
        "generation_mode": str(row[10]),
        "verified": bool(row[11]),
        "max_repair_attempts": int(row[12]),
        "cancellation_requested_at": int(row[13]) if row[13] else None,
        "created_at": int(row[14]),
        "updated_at": int(row[15]),
    }


def attempts(conn: Any, generation_id: str) -> list[dict[str, Any]]:
    """Attempt ledger rows, oldest first. Read-only; never mutated here."""
    rows = conn.execute(
        "SELECT attempt_number, kind, outcome, error_class, duration_ms, detail, created_at "
        "FROM product_generation_attempts WHERE generation_id=? ORDER BY attempt_number",
        (generation_id,),
    ).fetchall()
    return [
        {
            "attempt": int(row[0]),
            "kind": str(row[1]),
            "outcome": str(row[2]),
            "error_class": str(row[3]),
            "duration_ms": int(row[4]),
            "detail": str(row[5]),
            "created_at": int(row[6]),
        }
        for row in rows
    ]


def build_summary(ledger: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarise the build outcome from the ledger, not from a status literal.

    ``outcome`` is the *latest* attempt's outcome, because a repair loop ends on
    its last attempt. When there is no ledger at all the outcome is
    ``not_executed`` with ``attempts: 0`` -- never ``passed``, because nothing ran.
    """
    if not ledger:
        return {"outcome": BuildOutcome.NOT_EXECUTED.value, "attempts": 0, "duration_ms": None,
                "sandbox": "unavailable"}
    last = ledger[-1]
    outcome = str(last["outcome"])
    if outcome not in {item.value for item in BuildOutcome}:
        # An unrecognised stored value must not be read as success.
        outcome = BuildOutcome.NOT_EXECUTED.value
    return {
        "outcome": outcome,
        "attempts": len(ledger),
        "duration_ms": int(last["duration_ms"]),
        "sandbox": "user,pid,mount,network namespace; read-only mounts"
        if outcome == BuildOutcome.PASSED.value
        else "unavailable"
        if outcome == BuildOutcome.NOT_EXECUTED.value
        else "user,pid,mount,network namespace; read-only mounts",
    }


def failure_body(ledger: list[dict[str, Any]]) -> dict[str, str] | None:
    """The ``failure`` object, present only when the last attempt did not pass."""
    if not ledger:
        return {
            "code": "not_executed",
            "message": "No build attempt has been recorded for this generation.",
        }
    last = ledger[-1]
    if str(last["outcome"]) == BuildOutcome.PASSED.value:
        return None
    code = str(last["error_class"]) or str(last["outcome"])
    return {"code": code, "message": str(last["detail"])[:400] or "The build did not pass."}


def history(conn: Any, owner_id: str, specification_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """Generations for one specification, newest first, owner-scoped."""
    rows = conn.execute(
        "SELECT id, revision_id, revision_hash, status, mode, provider, model, verified, created_at "
        "FROM product_generations WHERE owner_id=? AND specification_id=? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (owner_id, specification_id, int(limit)),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        generation_id = str(row[0])
        ledger = attempts(conn, generation_id)
        out.append(
            {
                "generation_id": generation_id,
                "revision_id": str(row[1]),
                "revision_hash": str(row[2]),
                "status": str(row[3]),
                "mode": str(row[4]),
                "provider": str(row[5]),
                "model": str(row[6]) if row[6] else None,
                "verified": bool(row[7]),
                "build_outcome": build_summary(ledger)["outcome"],
                "created_at": _iso(int(row[8])),
            }
        )
    return out


def diff_summary(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts = {"added": 0, "removed": 0, "modified": 0, "unchanged": 0}
    for entry in entries:
        counts[str(entry["status"])] += 1
    return counts


def diff_generations(
    *,
    left: ArtifactManifest,
    right: ArtifactManifest,
    read_left,
    read_right,
    include_text: bool = True,
) -> dict[str, Any]:
    """Hash-based diff of two generation manifests.

    A file whose sha256 matches is ``unchanged`` and is never read, so the cost is
    proportional to what actually differs. Text is produced only for ``modified``
    files and is bounded by ``DIFF_MAX_BYTES``; when the bound is hit the entry
    carries ``diff_truncated: True`` rather than pretending the text is complete.
    """
    left_by_path = {record.path: record for record in left.records}
    right_by_path = {record.path: record for record in right.records}
    paths = sorted(set(left_by_path) | set(right_by_path))

    entries: list[dict[str, Any]] = []
    for path in paths:
        old = left_by_path.get(path)
        new = right_by_path.get(path)
        if old is None and new is not None:
            entries.append({"path": path, "status": "added", "old_sha256": None,
                            "new_sha256": new.sha256, "added_lines": None, "removed_lines": None})
            continue
        if new is None and old is not None:
            entries.append({"path": path, "status": "removed", "old_sha256": old.sha256,
                            "new_sha256": None, "added_lines": None, "removed_lines": None})
            continue
        assert old is not None and new is not None
        if old.sha256 == new.sha256:
            entries.append({"path": path, "status": "unchanged", "old_sha256": old.sha256,
                            "new_sha256": new.sha256, "added_lines": 0, "removed_lines": 0})
            continue
        entry: dict[str, Any] = {
            "path": path,
            "status": "modified",
            "old_sha256": old.sha256,
            "new_sha256": new.sha256,
            "added_lines": None,
            "removed_lines": None,
        }
        if include_text:
            try:
                before = read_left(path).decode("utf-8", errors="replace").splitlines(keepends=True)
                after = read_right(path).decode("utf-8", errors="replace").splitlines(keepends=True)
            except GeneratedArtifactStoreError:
                entry["diff_error"] = "unavailable"
            else:
                text = "".join(
                    difflib.unified_diff(
                        before, after, fromfile=f"a/{path}", tofile=f"b/{path}", n=3
                    )
                )
                encoded = text.encode("utf-8")
                truncated = len(encoded) > DIFF_MAX_BYTES
                entry["diff"] = encoded[:DIFF_MAX_BYTES].decode("utf-8", errors="ignore")
                entry["diff_truncated"] = truncated
                entry["added_lines"] = sum(
                    1 for line in encoded.splitlines() if line.startswith(b"+") and not line.startswith(b"+++")
                )
                entry["removed_lines"] = sum(
                    1 for line in encoded.splitlines() if line.startswith(b"-") and not line.startswith(b"---")
                )
        entries.append(entry)
    return {"summary": diff_summary(entries), "files": entries}


def _iso(timestamp: int) -> str:
    import datetime

    return datetime.datetime.fromtimestamp(timestamp, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def reader_for(artifacts: GeneratedArtifacts, owner_id: str, generation_id: str):
    """Bind a ``path -> bytes`` reader for one generation, for diffing."""

    def read(path: str) -> bytes:
        return artifacts.read_file(owner_id=owner_id, generation_id=generation_id, path=path)[0]

    return read
