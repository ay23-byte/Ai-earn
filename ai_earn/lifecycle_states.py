"""Closed Feature 004 M2 product lifecycle vocabulary and transition graph.

Kept separate from the service so migration integrity checks, the API engine, and
recovery all validate the same allow-list without importing business services.
"""
from __future__ import annotations

from typing import Final


STATES: Final[frozenset[str]] = frozenset({
    "IDEA",
    "REQUIREMENTS",
    "SPECIFICATION",
    "FIT_EVALUATED",
    "FIT_ACKNOWLEDGED",
    "GENERATION_QUEUED",
    "GENERATING",
    "BUILT",
    "TESTED",
    "REPAIRING",
    "PREVIEW_READY",
    "OWNER_RELEASE_APPROVED",
    "REJECTED",
    "FAILED",
    "CANCELLED",
})

TERMINAL_STATES: Final[frozenset[str]] = frozenset({
    "OWNER_RELEASE_APPROVED",
    "REJECTED",
    "FAILED",
    "CANCELLED",
})

TRANSITIONS: Final[dict[str | None, frozenset[str]]] = {
    None: frozenset({"IDEA"}),
    "IDEA": frozenset({"REQUIREMENTS", "REJECTED", "FAILED", "CANCELLED"}),
    "REQUIREMENTS": frozenset({"SPECIFICATION", "REJECTED", "FAILED", "CANCELLED"}),
    "SPECIFICATION": frozenset({"FIT_EVALUATED", "REJECTED", "FAILED", "CANCELLED"}),
    "FIT_EVALUATED": frozenset({"FIT_ACKNOWLEDGED", "REJECTED", "FAILED", "CANCELLED"}),
    "FIT_ACKNOWLEDGED": frozenset({"GENERATION_QUEUED", "REJECTED", "FAILED", "CANCELLED"}),
    "GENERATION_QUEUED": frozenset({"GENERATING", "FAILED", "CANCELLED"}),
    "GENERATING": frozenset({"BUILT", "FAILED", "CANCELLED"}),
    "BUILT": frozenset({"TESTED", "FAILED", "CANCELLED"}),
    "TESTED": frozenset({"REPAIRING", "PREVIEW_READY", "FAILED", "CANCELLED"}),
    "REPAIRING": frozenset({"BUILT", "FAILED", "CANCELLED"}),
    "PREVIEW_READY": frozenset({"OWNER_RELEASE_APPROVED", "FAILED", "CANCELLED"}),
    "OWNER_RELEASE_APPROVED": frozenset(),
    "REJECTED": frozenset(),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
}


def is_allowed(source: str | None, target: str) -> bool:
    """Whether one edge is valid in the persisted lifecycle graph."""
    return target in TRANSITIONS.get(source, frozenset())
