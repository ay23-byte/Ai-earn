"""Generator for generated JSON APIs and password/session security primitives."""
from __future__ import annotations

from pathlib import Path


_RUNTIME_DIR = Path(__file__).parent / "runtime"


def generate_api_files() -> dict[str, bytes]:
    return {
        "app/api.py": (_RUNTIME_DIR / "api.py").read_bytes(),
        "app/security.py": (_RUNTIME_DIR / "security.py").read_bytes(),
    }
