"""Specification-driven template and technology selection with strict allow-lists."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .templates import get_template, select_template


_SUPPORTED_TECH = {
    "frontend": "Semantic HTML5, responsive CSS, and dependency-free browser JavaScript",
    "backend": "Python 3.11+ standard-library WSGI application",
    "database": "SQLite 3 with versioned SQL migrations",
    "runtime": "CPython 3.11+; no third-party runtime dependencies",
}


def _text(value: Any, default: str, maximum: int) -> str:
    if not isinstance(value, str):
        return default
    value = value.encode("utf-8", "replace").decode("utf-8")
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", value).strip()
    return value[:maximum] or default


def _string_list(value: Any, *, max_items: int, max_chars: int) -> list[str]:
    if not isinstance(value, list):
        return []
    output: list[str] = []
    seen: set[str] = set()
    for item in value[:max_items * 3]:
        text = _text(item, "", max_chars)
        if text and text.casefold() not in seen:
            output.append(text)
            seen.add(text.casefold())
        if len(output) >= max_items:
            break
    return output


def build_application_config(specification: Mapping[str, Any]) -> dict[str, Any]:
    """Select a supported app family and emit data-only runtime configuration."""
    requested_template = specification.get("template_id")
    if isinstance(requested_template, str) and requested_template in {
        "business_website",
        "professional_portfolio",
        "saas_landing_page",
        "admin_dashboard",
        "online_course_platform",
        "ecommerce_storefront",
        "customer_portal",
        "subscription_saas",
    }:
        template_id = requested_template
    else:
        template_id = select_template(specification)
    template = get_template(template_id)

    feature_data = specification.get("features")
    features: list[dict[str, str]] = []
    if isinstance(feature_data, list):
        for item in feature_data[:8]:
            if isinstance(item, Mapping) and item.get("included", True) is not False:
                name = _text(item.get("name"), "Useful capability", 100)
                description = _text(item.get("description"), "A reviewed capability from the product specification.", 240)
                features.append({"name": name, "description": description})
    if not features:
        features = [
            {"name": "Clear onboarding", "description": "Explain the first step and what users can expect."},
            {"name": "Validated workflows", "description": "Keep forms bounded and provide visible success and error feedback."},
            {"name": "Accessible navigation", "description": "Support keyboard, touch, and narrow-screen layouts."},
        ]

    target_audience = _string_list(specification.get("target_customers"), max_items=4, max_chars=160)
    if not target_audience:
        target_audience = ["People described in the approved product specification"]

    recommendations = specification.get("technology_recommendations")
    if not isinstance(recommendations, Mapping):
        recommendations = {}
    requested_stack = {
        key: _text(recommendations.get(key), "", 120)
        for key in ("frontend", "backend", "database", "hosting")
    }
    unsupported = {
        key: value
        for key, value in requested_stack.items()
        if value and not any(token in value.casefold() for token in {
            "html", "css", "javascript", "vanilla", "python", "stdlib", "sqlite", "local", "static", "wsgi"
        })
    }
    needs_auth = template.auth_enabled
    profile_id = "python_stdlib_wsgi_sqlite_saas" if needs_auth else "python_stdlib_wsgi_sqlite_website"
    selection_reason = (
        "This template includes private user workflows and role checks, so it uses the supported WSGI + SQLite full-stack profile."
        if needs_auth
        else "This informational template uses the supported WSGI + SQLite contact workflow profile without user accounts."
    )
    if unsupported:
        selection_reason += " Requested framework/database hints are not in the supported generator set; they are recorded for review but never executed."

    config = template.to_dict()
    landing_paths = {
        "admin_dashboard": "/app",
        "online_course_platform": "/learn",
        "ecommerce_storefront": "/shop",
        "customer_portal": "/portal",
        "subscription_saas": "/app",
    }
    config.update({
        "template_name": template.name,
        "home_after_login": landing_paths.get(template.id, "/"),
        "site_title": _text(specification.get("title") or specification.get("product_name"), "New web application", 120),
        "site_description": _text(specification.get("description"), template.summary, 500),
        "customer_problem": _text(specification.get("customer_problem"), "", 500),
        "target_audience": target_audience,
        "features": features,
        "technology": {
            "profile": profile_id,
            "selected": dict(_SUPPORTED_TECH),
            "requested": requested_stack,
            "unsupported_recommendations": unsupported,
            "selection_reason": selection_reason,
        },
        "support_email": _text(specification.get("support_email"), "", 160),
        "allow_signup_default": False,
    })
    return config
