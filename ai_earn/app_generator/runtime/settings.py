"""Configuration for a generated application; no secret values are shipped."""
from __future__ import annotations

import json
import os
from pathlib import Path


APP_DIR = Path(__file__).resolve().parent
PROJECT_DIR = APP_DIR.parent
APP = json.loads((APP_DIR / "app_config.json").read_text(encoding="utf-8"))
APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
if APP_ENV not in {"development", "test", "production"}:
    raise RuntimeError("APP_ENV must be development, test, or production.")

DATABASE_PATH = Path(os.environ.get("DATABASE_PATH", str(PROJECT_DIR / "data" / "application.sqlite3"))).expanduser()
ALLOW_SIGNUP = os.environ.get("ALLOW_SIGNUP", "false").strip().lower() in {"1", "true", "yes", "on"}
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "true" if APP_ENV == "production" else "false").strip().lower() in {"1", "true", "yes", "on"}
SESSION_TTL_SECONDS = int(os.environ.get("SESSION_TTL_SECONDS", "28800"))
MAX_REQUEST_BYTES = 16 * 1024
HOST = os.environ.get("APP_HOST", "127.0.0.1").strip()
PORT = int(os.environ.get("APP_PORT", "8000"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

if not 900 <= SESSION_TTL_SECONDS <= 604800:
    raise RuntimeError("SESSION_TTL_SECONDS must be between 900 and 604800.")
if not 1 <= PORT <= 65535:
    raise RuntimeError("APP_PORT must be between 1 and 65535.")
if not HOST or any(char.isspace() for char in HOST):
    raise RuntimeError("APP_HOST is invalid.")
if APP_ENV == "production" and not COOKIE_SECURE:
    raise RuntimeError("COOKIE_SECURE must be enabled in production.")
if not APP["auth_enabled"] and ALLOW_SIGNUP:
    # Public brochure sites have no account API; fail closed instead of implying otherwise.
    ALLOW_SIGNUP = False
APP["allow_signup"] = ALLOW_SIGNUP
