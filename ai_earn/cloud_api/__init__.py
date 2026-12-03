"""Secure Cloud API package (FastAPI modular monolith — Phase 5 PR #106)."""

from .app import CloudAPIUnavailable, create_cloud_app
from .runtime import build_cloud_app_from_env, require_postgres_backend, run_cloud_migrations
from .security import (
    CSRF_COOKIE,
    MAX_BODY,
    MAX_IMPORT_BODY,
    SECURITY_HEADERS,
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    CloudSecurityConfig,
    CloudSecurityError,
    load_cloud_security_config,
)

__all__ = [
    "CSRF_COOKIE",
    "CloudAPIUnavailable",
    "CloudSecurityConfig",
    "CloudSecurityError",
    "MAX_BODY",
    "MAX_IMPORT_BODY",
    "SECURITY_HEADERS",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "build_cloud_app_from_env",
    "create_cloud_app",
    "load_cloud_security_config",
    "require_postgres_backend",
    "run_cloud_migrations",
]
