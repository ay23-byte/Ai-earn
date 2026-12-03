"""ASGI factory entrypoint for uvicorn/gunicorn container deployment."""

from __future__ import annotations

import os
from typing import Any

from .runtime import build_cloud_app_from_env


def app_factory() -> Any:
    """Create the FastAPI ASGI app from the active container environment."""
    return build_cloud_app_from_env(os.environ)
