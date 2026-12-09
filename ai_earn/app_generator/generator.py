"""Modular, allow-listed website/SaaS project generation."""
from __future__ import annotations

from dataclasses import dataclass
import ast
from typing import Any, Mapping

from .api import generate_api_files
from .backend import generate_backend_files
from .components import generate_component_files
from .configuration import generate_configuration_files
from .database import generate_database_files
from .documentation import generate_documentation_files
from .frontend import generate_frontend_files
from .packaging import package_project
from .selection import build_application_config
from .tests import generate_test_files


MAX_PROJECT_FILES = 64
MAX_PROJECT_BYTES = 2 * 1024 * 1024
_REQUIRED_FILES = frozenset({
    "README.md",
    "LICENSE",
    "ATTRIBUTION.md",
    ".env.example",
    "pyproject.toml",
    "requirements.txt",
    "requirements.lock",
    "product-manifest.json",
    "app.py",
    "app/api.py",
    "app/database.py",
    "app/security.py",
    "app/server.py",
    "app/frontend.py",
    "app/components.py",
    "app/settings.py",
    "app/app_config.json",
    "app/migrations/0001_initial.sql",
    "app/static/styles.css",
    "app/static/app.js",
    "tests/test_generated_application.py",
})


@dataclass(frozen=True)
class GeneratedApplication:
    config: dict[str, Any]
    files: dict[str, bytes]

    @property
    def template_id(self) -> str:
        return str(self.config["id"])

    @property
    def technology_profile(self) -> str:
        return str(self.config["technology"]["profile"])

    @property
    def total_bytes(self) -> int:
        return sum(len(content) for content in self.files.values())

    def to_zip(self) -> bytes:
        return package_project(self.files)


class ApplicationGenerator:
    """Create self-contained, stdlib-only projects from approved specification data."""

    def generate(self, specification: Mapping[str, Any]) -> GeneratedApplication:
        if not isinstance(specification, Mapping):
            raise ValueError("Application specification must be an object.")
        config = build_application_config(specification)
        files: dict[str, bytes] = {}
        generators = (
            generate_backend_files,
            generate_api_files,
            generate_component_files,
            generate_frontend_files,
        )
        for generate in generators:
            self._merge(files, generate())
        self._merge(files, generate_database_files(config))
        self._merge(files, generate_configuration_files(config))
        self._merge(files, generate_documentation_files(config))
        self._merge(files, generate_test_files())
        self._validate(files)
        return GeneratedApplication(config=config, files=files)

    @staticmethod
    def _merge(target: dict[str, bytes], generated: Mapping[str, bytes]) -> None:
        for path, payload in generated.items():
            if path in target:
                raise ValueError(f"Duplicate generated path: {path}")
            target[path] = payload

    @staticmethod
    def _validate(files: Mapping[str, bytes]) -> None:
        if len(files) > MAX_PROJECT_FILES or not _REQUIRED_FILES.issubset(files):
            missing = sorted(_REQUIRED_FILES - set(files))
            raise ValueError(f"Generated project is missing required files: {missing}")
        total = 0
        for path, payload in files.items():
            if path.startswith("/") or ".." in path.split("/") or "\\" in path or not isinstance(payload, bytes):
                raise ValueError("Generated project contains an unsafe path or file value.")
            total += len(payload)
            if total > MAX_PROJECT_BYTES:
                raise ValueError("Generated project exceeds the 2 MiB source limit.")
            if path.endswith(".py"):
                try:
                    ast.parse(payload.decode("utf-8"), filename=path)
                except (UnicodeDecodeError, SyntaxError) as exc:
                    raise ValueError(f"Generated Python source is invalid: {path}") from exc
        if not files.get("README.md") or not files.get("product-manifest.json"):
            raise ValueError("Generated project documentation or product manifest is empty.")
