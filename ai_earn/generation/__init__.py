"""Provider-independent product generation (Feature 004, M1, PR A).

This package holds the generation *engine*: structural validation, provider
adapters, plan models, AI source generation, sandboxed builds, bounded repair,
and durable job/cancellation semantics.

It deliberately exposes no HTTP surface. The workspace API routes for
generation live in PR B, so this package can be reviewed for execution safety
without any new public entry point existing yet.
"""
from __future__ import annotations

from .validation import (
    GenerationValidationError,
    ImportViolation,
    InvalidPath,
    ProjectLimits,
    ValidatedProject,
    validate_path,
    validate_project,
)

__all__ = [
    "GenerationValidationError",
    "ImportViolation",
    "InvalidPath",
    "ProjectLimits",
    "ValidatedProject",
    "validate_path",
    "validate_project",
]
