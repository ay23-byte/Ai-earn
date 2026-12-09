"""Front-end asset generator for the dependency-free generated web runtime."""
from __future__ import annotations

from pathlib import Path


_ASSET_DIR = Path(__file__).parent


def generate_frontend_assets() -> dict[str, bytes]:
    """Return reviewed static assets; product-specification strings never become code."""
    return {
        "app/static/styles.css": (_ASSET_DIR / "styles.css").read_bytes(),
        "app/static/app.js": (_ASSET_DIR / "app.js").read_bytes(),
    }
