"""Safe application configuration and dependency-manifest generator."""
from __future__ import annotations

import json
import re
from typing import Any, Mapping


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=True)


def _project_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return slug[:50] or "generated-web-app"


def generate_configuration_files(config: Mapping[str, Any]) -> dict[str, bytes]:
    slug = _project_slug(str(config.get("site_title", "generated-web-app")))
    description = str(config.get("site_description", "Generated web application"))[:180]
    pyproject = (
        "[project]\n"
        f"name = {_toml_string(slug)}\n"
        "version = \"1.0.0\"\n"
        f"description = {_toml_string(description)}\n"
        "requires-python = \">=3.11\"\n"
        "dependencies = []\n\n"
        "[tool.unittest]\n"
        "test-discovery = \"tests\"\n"
    )
    environment = """# Copy the variables you need into your process environment; no real secrets are included.
APP_ENV=development
APP_HOST=127.0.0.1
APP_PORT=8000
DATABASE_PATH=./data/application.sqlite3
ALLOW_SIGNUP=false
COOKIE_SECURE=false
SESSION_TTL_SECONDS=28800
LOG_LEVEL=INFO
# In production, set APP_ENV=production and COOKIE_SECURE=true.
# The bundled wsgiref server refuses production mode; deploy the WSGI callable behind TLS.
"""
    gitignore = "__pycache__/\n*.py[cod]\n.venv/\n.env\n*.sqlite3\n*.sqlite3-shm\n*.sqlite3-wal\n/data/\n.coverage\n"
    return {
        ".env.example": environment.encode("utf-8"),
        ".gitignore": gitignore.encode("utf-8"),
        "pyproject.toml": pyproject.encode("utf-8"),
        "requirements.txt": b"# This application uses only the Python 3.11+ standard library.\n",
        "requirements.lock": b"# No third-party runtime dependencies are required by the generated template.\n",
    }
