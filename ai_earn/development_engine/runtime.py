"""Configuration helpers shared by the API process and the separate worker."""

from __future__ import annotations

import os
from collections.abc import Mapping

from .engine import DevelopmentEngine
from .models import InputPolicyError


_WORKSPACE_ENV = "AI_EARN_DEV_WORKSPACE_ROOT"
_DATABASE_ENV = "AI_EARN_DEV_STATE_DB"


def configured_engine(
    environ: Mapping[str, str] | None = None,
    *,
    required: bool = False,
) -> DevelopmentEngine | None:
    """Create the tenant-scoped engine only when both isolated paths are configured."""
    values = os.environ if environ is None else environ
    workspace_root = str(values.get(_WORKSPACE_ENV, "")).strip()
    database_path = str(values.get(_DATABASE_ENV, "")).strip()
    if not workspace_root and not database_path:
        if required:
            raise InputPolicyError(f"{_WORKSPACE_ENV} and {_DATABASE_ENV} must be configured.")
        return None
    if not workspace_root or not database_path:
        raise InputPolicyError(f"Both {_WORKSPACE_ENV} and {_DATABASE_ENV} must be configured together.")
    return DevelopmentEngine(workspace_root, database_path)
