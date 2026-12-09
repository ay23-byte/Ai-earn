"""Generator for the generated application's WSGI backend and entry point."""
from __future__ import annotations

from pathlib import Path
from typing import Any


_RUNTIME_DIR = Path(__file__).parent / "runtime"


def generate_backend_files() -> dict[str, bytes]:
    files = {
        "app/server.py": (_RUNTIME_DIR / "server.py").read_bytes(),
        "app/entrypoint.py": (_RUNTIME_DIR / "entrypoint.py").read_bytes(),
        "app/settings.py": (_RUNTIME_DIR / "settings.py").read_bytes(),
        "app/__init__.py": (_RUNTIME_DIR / "__init__.py").read_bytes(),
        "app.py": (
            '"""Generated application command and WSGI entry point."""\n'
            "from app.entrypoint import main\n"
            "from app.server import application\n\n"
            "if __name__ == \"__main__\":\n"
            "    raise SystemExit(main())\n"
        ).encode("utf-8"),
    }
    return files
