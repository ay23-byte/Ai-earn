"""Shared, deterministic brand and visual templates for product artifacts."""
from __future__ import annotations

from typing import Any


DESIGN_TEMPLATES: dict[str, dict[str, str]] = {
    "editorial": {
        "name": "Editorial",
        "description": "Book-like hierarchy, serif-inspired titles, generous margins.",
        "primary": "#1F2937",
        "accent": "#B45309",
        "paper": "#FFFBEB",
        "surface": "#FFFFFF",
        "ink": "#111827",
    },
    "modern": {
        "name": "Modern Studio",
        "description": "Clean product-led layouts with a calm, high-contrast palette.",
        "primary": "#12304A",
        "accent": "#0E7490",
        "paper": "#F1F5F9",
        "surface": "#FFFFFF",
        "ink": "#102033",
    },
    "workbook": {
        "name": "Business Workbook",
        "description": "Structured tables, clear input/output cues, and practical callouts.",
        "primary": "#14532D",
        "accent": "#0F766E",
        "paper": "#F0FDF4",
        "surface": "#FFFFFF",
        "ink": "#123326",
    },
    "classroom": {
        "name": "Classroom",
        "description": "Learning-focused sections, clear lesson cues, and warm highlights.",
        "primary": "#312E81",
        "accent": "#D97706",
        "paper": "#F5F3FF",
        "surface": "#FFFFFF",
        "ink": "#1F1B50",
    },
    "minimal": {
        "name": "Minimal",
        "description": "Simple typography, quiet surfaces, and restrained color.",
        "primary": "#334155",
        "accent": "#0284C7",
        "paper": "#F8FAFC",
        "surface": "#FFFFFF",
        "ink": "#0F172A",
    },
}

DEFAULT_TEMPLATE_BY_TYPE = {
    "pdf_ebook": "editorial",
    "spreadsheet_xlsx": "workbook",
    "notion_template": "minimal",
    "python_tool": "modern",
    "website_asset": "modern",
}


def default_design_template(product_type: str, *, educational: bool = False) -> str:
    """Select a deterministic, reviewable starter style without changing product formats."""
    if educational:
        return "classroom"
    return DEFAULT_TEMPLATE_BY_TYPE.get(product_type, "modern")


def get_design_template(template_id: str) -> dict[str, str]:
    """Return a copy of a known design preset; reject unknown styles fail-closed."""
    value = DESIGN_TEMPLATES.get(template_id)
    if value is None:
        raise ValueError("Unsupported product design template.")
    return {"id": template_id, **value}


def design_template_catalog() -> list[dict[str, str]]:
    """Return safe metadata for the owner preview and product manifest."""
    return [get_design_template(key) for key in DESIGN_TEMPLATES]


def normalize_brand_identity(
    value: Any,
    *,
    product_title: str,
    template_id: str,
) -> dict[str, str]:
    """Validate factory-facing brand metadata, keeping arbitrary HTML out of themes."""
    template = get_design_template(template_id)
    raw = value if isinstance(value, dict) else {}
    allowed = {"brand_name", "creator_name", "tagline", "primary_color", "accent_color", "license_note"}
    if set(raw) - allowed:
        raise ValueError("Brand identity contains unsupported fields.")

    def clean(field: str, fallback: str, maximum: int) -> str:
        item = raw.get(field, fallback)
        if not isinstance(item, str):
            raise ValueError(f"Brand identity {field} must be text.")
        if any(ord(char) < 32 or ord(char) == 127 for char in item):
            raise ValueError(f"Brand identity {field} contains unsupported control characters.")
        item = item.strip()
        if not item or len(item) > maximum:
            raise ValueError(f"Brand identity {field} is empty or too long.")
        return item

    def color(field: str, fallback: str) -> str:
        item = clean(field, fallback, 7)
        if len(item) != 7 or item[0] != "#" or any(char not in "0123456789abcdefABCDEF" for char in item[1:]):
            raise ValueError(f"Brand identity {field} must be a six-digit hexadecimal color.")
        return item.upper()

    return {
        "brand_name": clean("brand_name", product_title[:120] or "Creator Studio", 120),
        "creator_name": clean("creator_name", "Creator not supplied", 120),
        "tagline": clean("tagline", "A practical, editable product draft", 240),
        "primary_color": color("primary_color", template["primary"]),
        "accent_color": color("accent_color", template["accent"]),
        "license_note": clean(
            "license_note",
            "No license is granted by default. Add and review creator-approved licensing terms before distribution.",
            1000,
        ),
    }


def contrast_text_color(background: str) -> str:
    """Choose the higher-contrast of near-black and white for a validated hex color."""
    value = background.lstrip("#")
    if len(value) != 6 or any(char not in "0123456789abcdefABCDEF" for char in value):
        raise ValueError("A six-digit hexadecimal color is required.")

    def channel(component: int) -> float:
        normalized = component / 255
        return normalized / 12.92 if normalized <= 0.04045 else ((normalized + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * channel(int(value[0:2], 16)) + 0.7152 * channel(int(value[2:4], 16)) + 0.0722 * channel(int(value[4:6], 16))
    white_ratio = 1.05 / (luminance + 0.05)
    dark_luminance = 0.009
    dark_ratio = (luminance + 0.05) / (dark_luminance + 0.05)
    return "#FFFFFF" if white_ratio >= dark_ratio else "#111827"


def css_color_variables(template_id: str, brand: dict[str, str]) -> dict[str, str]:
    """Return shared theme variables with readable text colors for brand surfaces."""
    theme = get_design_template(template_id)
    primary = brand["primary_color"]
    accent = brand["accent_color"]
    return {
        "--brand": primary,
        "--brand-dark": primary,
        "--brand-text": contrast_text_color(primary),
        "--accent": accent,
        "--accent-text": contrast_text_color(accent),
        "--paper": theme["paper"],
        "--ink": theme["ink"],
        "--panel": theme["surface"],
    }
