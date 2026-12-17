"""Generated-project validation: paths, imports, and bounds.

These tests exist because AI-authored file names and imports are attacker-controlled
input. The engine may not write a byte, or execute a line, before these hold.

Written before the validator exists (T001/T003/T005): every rejection case below
fails today with ImportError, not with a passing assertion.
"""
from __future__ import annotations

import unittest

from ai_earn.generation.validation import (
    GenerationValidationError,
    ImportViolation,
    InvalidPath,
    ProjectLimits,
    validate_project,
    validate_path,
)


class PathRejectionTests(unittest.TestCase):
    """T001 — traversal, absolute paths, and abnormal segments."""

    def test_parent_traversal_is_rejected(self) -> None:
        for candidate in ("../etc/passwd", "app/../../secret", "a/../../b", "..", "./.."):
            with self.subTest(path=candidate):
                with self.assertRaises(InvalidPath):
                    validate_path(candidate)

    def test_absolute_paths_are_rejected(self) -> None:
        for candidate in ("/etc/passwd", "/", "//etc/passwd", "/tmp/x.py"):
            with self.subTest(path=candidate):
                with self.assertRaises(InvalidPath):
                    validate_path(candidate)

    def test_windows_drive_and_separator_forms_are_rejected(self) -> None:
        # A provider may well emit a Windows path; accepting it would make the
        # on-disk location platform-dependent, which is worse than refusing.
        for candidate in ("C:\\x.py", "C:/x.py", "app\\api.py", "app\\\\api.py"):
            with self.subTest(path=candidate):
                with self.assertRaises(InvalidPath):
                    validate_path(candidate)

    def test_empty_and_dot_segments_are_rejected(self) -> None:
        for candidate in ("", " ", "app//api.py", "./app/api.py", "app/./api.py", "app/api.py/"):
            with self.subTest(path=candidate):
                with self.assertRaises(InvalidPath):
                    validate_path(candidate)

    def test_control_characters_are_rejected(self) -> None:
        for candidate in ("app/ap\x00i.py", "app\napi.py", "app\tapi.py"):
            with self.subTest(path=repr(candidate)):
                with self.assertRaises(InvalidPath):
                    validate_path(candidate)

    def test_rejection_names_the_offending_path(self) -> None:
        # Diagnostics matter: an owner reading "invalid path" alone cannot act.
        with self.assertRaises(InvalidPath) as ctx:
            validate_path("../etc/passwd")
        self.assertIn("etc/passwd", str(ctx.exception))

    def test_ordinary_project_paths_are_accepted(self) -> None:
        for candidate in ("app.py", "app/api.py", "app/static/styles.css", "tests/test_x.py", "README.md"):
            with self.subTest(path=candidate):
                self.assertEqual(validate_path(candidate), candidate)


class ImportGateTests(unittest.TestCase):
    """T003 — third-party imports must be refused with the module named."""

    def _project(self, source: str) -> dict[str, bytes]:
        return {"app.py": source.encode(), "tests/test_generated_application.py": b"import unittest\n"}

    def test_third_party_imports_are_rejected_and_named(self) -> None:
        cases = {
            "import requests": "requests",
            "import numpy as np": "numpy",
            "from flask import Flask": "flask",
            "import boto3.s3": "boto3",
            "from sqlalchemy import create_engine": "sqlalchemy",
        }
        for source, module in cases.items():
            with self.subTest(source=source):
                with self.assertRaises(ImportViolation) as ctx:
                    validate_project(self._project(source))
                self.assertIn(module, str(ctx.exception))

    def test_stdlib_imports_are_accepted(self) -> None:
        source = (
            "import json\n"
            "import sqlite3\n"
            "import http.server\n"
            "from http import cookies\n"
            "from pathlib import Path\n"
            "import unittest\n"
        )
        result = validate_project(self._project(source))
        self.assertEqual(result.paths, ("app.py", "tests/test_generated_application.py"))

    def test_relative_imports_are_accepted(self) -> None:
        result = validate_project(
            {
                "app/__init__.py": b"",
                "app/api.py": b"from .database import connect\nfrom . import security\n",
                "tests/test_generated_application.py": b"import unittest\n",
            }
        )
        self.assertIn("app/api.py", result.paths)

    def test_syntax_error_is_reported_as_validation_error(self) -> None:
        with self.assertRaises(GenerationValidationError):
            validate_project(self._project("def broken(:\n"))


class BoundsTests(unittest.TestCase):
    """T005 — bounds must fail before a single byte is written."""

    def _minimal(self) -> dict[str, bytes]:
        return {"app.py": b"import json\n", "tests/test_generated_application.py": b"import unittest\n"}

    def test_too_many_files_is_rejected(self) -> None:
        files = dict(self._minimal())
        for index in range(ProjectLimits.MAX_FILES + 1):
            files[f"generated/module_{index}.py"] = b"import json\n"
        with self.assertRaises(GenerationValidationError) as ctx:
            validate_project(files)
        self.assertIn("file", str(ctx.exception).lower())

    def test_oversized_single_file_is_rejected(self) -> None:
        files = dict(self._minimal())
        files["app/huge.py"] = b"#" * (ProjectLimits.MAX_FILE_BYTES + 1)
        with self.assertRaises(GenerationValidationError) as ctx:
            validate_project(files)
        self.assertIn("app/huge.py", str(ctx.exception))

    def test_oversized_total_is_rejected(self) -> None:
        files = dict(self._minimal())
        chunk = b"#" * (ProjectLimits.MAX_FILE_BYTES - 1)
        per_file = ProjectLimits.MAX_FILE_BYTES - 1
        needed = (ProjectLimits.MAX_TOTAL_BYTES // per_file) + 2
        for index in range(needed):
            files[f"generated/big_{index}.py"] = chunk
        with self.assertRaises(GenerationValidationError):
            validate_project(files)

    def test_empty_project_is_rejected(self) -> None:
        with self.assertRaises(GenerationValidationError):
            validate_project({})

    def test_non_bytes_payload_is_rejected(self) -> None:
        with self.assertRaises(GenerationValidationError):
            validate_project({"app.py": "import json\n"})  # type: ignore[dict-item]


class SecretAndPlaceholderTests(unittest.TestCase):
    """Secrets must never reach a generated project (T005 companion)."""

    def test_secret_like_content_is_rejected(self) -> None:
        # Assembled at runtime: a literal key-shaped string in a test file trips this
        # repository's own secret scanner (which is correct behaviour, and did fire
        # on an earlier revision of this file).
        fake_key = "sk-" + "a1b2c3d4e5f6g7h8i9j0k1l2"
        files = {
            "app.py": f"API_KEY = '{fake_key}'\n".encode(),
            "tests/test_generated_application.py": b"import unittest\n",
        }
        with self.assertRaises(GenerationValidationError):
            validate_project(files)

    def test_private_key_block_is_rejected(self) -> None:
        # Assembled at runtime for the same reason as the key above.
        marker = "-----BEGIN " + "PRIVATE KEY-----"
        files = {
            "app.py": f"KEY = '''{marker}\\nabc\\n'''\\n".encode(),
            "tests/test_generated_application.py": b"import unittest\\n",
        }
        with self.assertRaises(GenerationValidationError):
            validate_project(files)

if __name__ == "__main__":
    unittest.main()
