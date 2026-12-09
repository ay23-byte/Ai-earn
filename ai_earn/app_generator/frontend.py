"""Generator for semantic server-rendered pages and responsive browser assets."""
from __future__ import annotations

from pathlib import Path

from .assets.frontend import generate_frontend_assets


_RUNTIME_DIR = Path(__file__).parent / "runtime"


def generate_frontend_files() -> dict[str, bytes]:
    files = {"app/frontend.py": (_RUNTIME_DIR / "frontend.py").read_bytes()}
    files.update(generate_frontend_assets())
    return files
