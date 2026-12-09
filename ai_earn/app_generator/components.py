"""Generator for reusable, escaped UI components in generated applications."""
from __future__ import annotations

from pathlib import Path


_RUNTIME_DIR = Path(__file__).parent / "runtime"


def generate_component_files() -> dict[str, bytes]:
    return {"app/components.py": (_RUNTIME_DIR / "components.py").read_bytes()}
