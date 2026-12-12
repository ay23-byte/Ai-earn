"""Honest product-fit evaluation for a specification revision against a template.

Fit is *derived*, never stored as authoritative state: it is computed from the
configuration the generator actually emits, so an evaluation cannot describe a
generator that no longer exists (FR-008, SC-003).

The module provides three things:

* ``template_capability`` — what a template provably delivers, read from
  ``ApplicationTemplate`` and the emitted configuration.
* ``evaluate_fit`` — one classification per requirement in the revision.
* ``to_acknowledgment_fit`` — the thin projection into the flat
  ``list[dict]`` shape that ``product_specifications._normalize_current_fit``
  consumes. The adapter never re-implements that validator and never repairs
  malformed input; it fails closed.

Only ``partially_supported`` and ``unsupported`` requirements block generation,
and every blocking requirement must name the functionality that cannot be
delivered (FR-002, FR-004).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping, Sequence

from .app_generator.selection import build_application_config
from .app_generator.templates import get_template
from .product_specifications import ProductSpecificationError

class FitEvaluationError(ProductSpecificationError):
    """Base for fit-specific failures. Subclasses are mapped explicitly in the API."""


class FitEvaluationUnavailable(FitEvaluationError):
    """No fit can be produced: no evaluator, or nothing classifiable in the revision."""


class FitEvaluationMalformed(FitEvaluationError):
    """An evaluation was produced but does not satisfy the documented contract."""


class FitRevisionStale(FitEvaluationError):
    """The submitted revision or content hash is not the current revision."""


# The three permitted classifications. Order matters only for rendering.
FIT_STATUSES = ("supported", "partially_supported", "unsupported")
BLOCKING_STATUSES = frozenset({"partially_supported", "unsupported"})

# Requirement sources inside a revision. Every one of these is classified.
_REQUIREMENT_FIELDS = (
    "database_requirements",
    "api_requirements",
    "security_requirements",
    "accessibility_requirements",
    "infrastructure_requirements",
)

# Capability tokens the emitted configuration can prove. A requirement that
# mentions one of these is provably delivered when the template emits the
# matching surface, and is blocking when it does not.
_CAPABILITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "auth": ("login", "log in", "sign in", "signin", "sign up", "signup", "account", "authentication", "password", "session"),
    "roles": ("role", "admin", "member", "instructor", "student", "permission"),
    "records": ("record", "workspace item", "track", "store", "crud", "save item"),
    "catalog": ("catalog", "course list", "browse", "listing", "products"),
    "pricing": ("pricing", "plan", "subscription", "tier", "billing page"),
    "coursework": ("coursework", "assignment", "submission", "grade", "quiz"),
    "contact": ("contact", "enquiry", "inquiry", "message us"),
}

# Capabilities that no supported template emits at all. A requirement naming one
# of these is unsupported regardless of template, with an explicit gap (SC-003).
_NEVER_EMITTED_KEYWORDS: dict[str, str] = {
    "payment": "payment collection, checkout and settlement",
    "payout": "payout settlement to third parties",
    "card": "card capture and storage",
    "refund": "refund processing",
    "invoice": "invoice generation and delivery",
    "checkout": "checkout and order completion",
    "email": "transactional email delivery",
    "sms": "SMS delivery",
    "notification push": "push notification delivery",
    "marketplace": "marketplace listing and syndication",
    "deploy": "production deployment and hosting",
    "cdn": "CDN and hosting infrastructure",
    "search engine": "external search indexing",
}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _fold(value: str) -> str:
    return value.casefold()


def template_capability(template_id: str) -> dict[str, Any]:
    """Return the capabilities one template provably emits.

    Everything here is read from ``ApplicationTemplate`` or from the
    configuration ``build_application_config`` really produces. There is no
    hand-maintained capability list (FR-008, SC-003).
    """
    template = get_template(template_id)
    # The emitted config is the authoritative surface; build it the same way the
    # generator does so the two cannot diverge.
    emitted = build_application_config(
        {
            "product_name": "Capability probe",
            "description": "Capability probe for fit evaluation.",
            "features": [],
            "target_customers": [],
            "template_id": template_id,
        }
    )
    pages = tuple(_text(page.get("path")) for page in emitted.get("pages", ()) if isinstance(page, Mapping))
    features = tuple(
        _fold(_text(item.get("name"))) for item in emitted.get("features", ()) if isinstance(item, Mapping)
    )
    return {
        "template_id": template.id,
        "template_name": template.name,
        "summary": template.summary,
        "auth_enabled": bool(template.auth_enabled),
        "roles": tuple(template.roles),
        "pages": pages,
        "record_kinds": tuple(emitted.get("record_kinds", ()) or template.record_kinds),
        "features": features,
        "profile": _text(emitted.get("profile")),
        "emitted_keys": tuple(sorted(emitted.keys())),
    }


def _capability_tokens(capability: Mapping[str, Any]) -> set[str]:
    """The capability vocabulary this template provably supports."""
    tokens: set[str] = set()
    if capability["auth_enabled"]:
        tokens.add("auth")
    if len(capability["roles"]) > 1 or (capability["roles"] and capability["roles"][0] != "visitor"):
        tokens.add("roles")
    if capability["record_kinds"]:
        tokens.add("records")
    page_text = " ".join(capability["pages"]).casefold()
    feature_text = " ".join(capability["features"])
    combined = page_text + " " + feature_text + " " + " ".join(_fold(r) for r in capability["roles"])
    if "catalog" in combined or "course" in combined:
        tokens.add("catalog")
    if "pricing" in combined or "plan" in combined:
        tokens.add("pricing")
    if "coursework" in combined or "grade" in combined:
        tokens.add("coursework")
    if "contact" in combined:
        tokens.add("contact")
    return tokens


def _requirement_texts(model: Any) -> list[tuple[str, str]]:
    """Collect every requirement in the revision as (requirement_id, text)."""
    items: list[tuple[str, str]] = []
    for field in _REQUIREMENT_FIELDS:
        values = getattr(model, field, ()) or ()
        for index, value in enumerate(values):
            text = _text(value).strip()
            if text:
                items.append((f"{field}:{index + 1}", text))
    features = getattr(model, "features", ()) or ()
    for f_index, feature in enumerate(features):
        if getattr(feature, "included", True) is False:
            continue
        requirements = getattr(feature, "requirements", ()) or ()
        for r_index, value in enumerate(requirements):
            text = _text(value).strip()
            if text:
                items.append((f"feature:{f_index + 1}:{r_index + 1}", text))
    return items


def _evidence_for(tokens: Iterable[str], capability: Mapping[str, Any]) -> list[str]:
    """Concrete emitted surfaces backing a classification.

    Every entry names something the template really emits, so a claim can be
    traced back to configuration rather than to a second description (FR-008).
    """
    evidence: list[str] = []
    for token in sorted(tokens):
        if token == "auth" and capability["auth_enabled"]:
            evidence.append("auth_enabled:true")
        elif token == "roles":
            evidence.extend(f"role:{role}" for role in capability["roles"])
        elif token == "records":
            evidence.extend(f"record_kind:{kind}" for kind in capability["record_kinds"])
        elif token == "catalog":
            evidence.extend(f"page:{path}" for path in capability["pages"] if "course" in path or "catalog" in path)
        elif token == "pricing":
            evidence.extend(f"page:{path}" for path in capability["pages"] if "pricing" in path)
        elif token == "coursework":
            evidence.extend(f"record_kind:{kind}" for kind in capability["record_kinds"] if kind in {"coursework", "course"})
        elif token == "contact":
            evidence.extend(f"page:{path}" for path in capability["pages"] if "contact" in path)
    return evidence


def _classify(text: str, capability: Mapping[str, Any], tokens: set[str]) -> tuple[str, str, list[str]]:
    """Classify one requirement: (status, reason, evidence)."""
    folded = _fold(text)
    for keyword, gap in _NEVER_EMITTED_KEYWORDS.items():
        if keyword in folded:
            return (
                "unsupported",
                f"No supported template emits {gap}.",
                [],
            )
    matches = [
        token
        for token, words in _CAPABILITY_KEYWORDS.items()
        if any(word in folded for word in words)
    ]
    supported = [token for token in matches if token in tokens]
    unsupported = [token for token in matches if token not in tokens]
    evidence = _evidence_for(supported, capability)
    if supported and not unsupported:
        return (
            "supported",
            "Mapped to capability the selected template emits.",
            evidence,
        )
    if supported and unsupported:
        gaps = ", ".join(sorted(unsupported))
        return (
            "partially_supported",
            "Only part of this requirement is emitted by the selected template.",
            _evidence_for(supported, capability),
        )
    return (
        "unsupported",
        "The selected template does not emit the capability this requirement needs.",
        [],
    )


def _missing_text(status: str, text: str, capability: Mapping[str, Any], tokens: set[str]) -> str:
    """The functionality that will be absent — never a restatement of `reason`."""
    if status == "supported":
        return ""
    folded = _fold(text)
    for keyword, gap in _NEVER_EMITTED_KEYWORDS.items():
        if keyword in folded:
            return f"This template does not deliver {gap}."
    wanted = sorted(
        token
        for token, words in _CAPABILITY_KEYWORDS.items()
        if any(word in folded for word in words) and token not in tokens
    )
    if wanted:
        absent = ", ".join(wanted)
        return (
            f"The selected template ({capability['template_id']}) does not emit "
            f"{absent} functionality that this requirement depends on."
        )
    return (
        f"The selected template ({capability['template_id']}) emits no functionality that "
        "satisfies this requirement; it will be absent from the generated product."
    )


def _as_mapping(item: Any) -> dict[str, Any]:
    """Render one model sub-object the way the selector expects to read it."""
    if isinstance(item, Mapping):
        return dict(item)
    to_dict = getattr(item, "to_dict", None)
    return to_dict() if callable(to_dict) else {}


def _selection_probe(model: Any, requested: str | None) -> dict[str, Any]:
    """Build the inputs ``select_template`` actually reads.

    Passing a stripped-down dict silently degrades selection to the fallback
    template, which would make every requirement look unsupported. The probe
    therefore carries the same fields the real selection path consults.
    """
    return {
        "product_name": getattr(model, "product_name", "Product"),
        "description": getattr(model, "description", ""),
        "customer_problem": getattr(model, "customer_problem", ""),
        "product_category": getattr(model, "product_category", ""),
        "target_customers": list(getattr(model, "target_customers", ()) or ()),
        "user_roles": [_as_mapping(item) for item in (getattr(model, "user_roles", ()) or ())],
        "user_journeys": [_as_mapping(item) for item in (getattr(model, "user_journeys", ()) or ())],
        "acceptance_criteria": list(getattr(model, "acceptance_criteria", ()) or ()),
        "page_navigation": [_as_mapping(item) for item in (getattr(model, "page_navigation", ()) or ())],
        "features": [_as_mapping(item) for item in (getattr(model, "features", ()) or ())],
        "template_id": requested,
    }


def evaluate_fit(
    model: Any,
    *,
    template_id: str | None = None,
    revision_id: str = "",
    revision_hash: str = "",
) -> dict[str, Any]:
    """Evaluate one revision against the template the generator would select.

    Deterministic and read-only: evaluating the same revision twice yields the
    same result and nothing outside this function changes (FR-009, SC-008).
    """
    requested = template_id or getattr(model, "design_template", None)
    if not isinstance(requested, str) or not requested:
        requested = None
    # Resolve through the real selection logic so the evaluation describes the
    # template that would actually be used.
    probe = build_application_config(_selection_probe(model, requested))
    selected = _text(probe.get("id")) or (requested or "")
    capability = template_capability(selected)
    tokens = _capability_tokens(capability)

    requirements: list[dict[str, Any]] = []
    for requirement_id, text in _requirement_texts(model):
        status, reason, evidence = _classify(text, capability, tokens)
        requirements.append(
            {
                "requirement_id": requirement_id,
                "text": text,
                "status": status,
                "reason": reason,
                "missing": _missing_text(status, text, capability, tokens),
                "evidence": evidence if status != "unsupported" else [],
            }
        )

    blocking = any(item["status"] in BLOCKING_STATUSES for item in requirements)
    provenance = getattr(model, "provenance", {}) or {}
    assumptions: list[str] = []
    unresolved: list[str] = []
    for field, entry in provenance.items():
        source = getattr(entry, "source", None) or (entry.get("source") if isinstance(entry, Mapping) else None)
        note = getattr(entry, "note", None) or (entry.get("note") if isinstance(entry, Mapping) else "")
        if source == "ai_assumption":
            assumptions.append(f"{field}: {note or 'recorded as an AI assumption'}")
        elif source == "user_input" and note and "unresolved" in note.casefold():
            unresolved.append(f"{field}: {note}")

    return {
        "specification_id": getattr(model, "product_name", "") and "",
        "revision_id": revision_id,
        "revision_hash": revision_hash,
        "template_id": selected,
        "rationale": _text(probe.get("summary"))
        or f"{capability['template_name']} is the closest supported template for this revision.",
        "requirements": requirements,
        "blocking": blocking,
        "ai_assumptions": assumptions,
        "unresolved": unresolved,
        "evaluable": bool(requirements),
    }


def to_acknowledgment_fit(evaluation: Any) -> list[dict[str, Any]]:
    """Project a ``FitEvaluation`` into the flat list merged #140 validates.

    ``product_specifications._normalize_current_fit`` requires a ``list`` of
    ``{requirement_id, status, missing}`` dicts and raises on anything else. This
    adapter reproduces that shape exactly and **fails closed**: it never repairs,
    coerces, drops or reorders a malformed entry, and it never returns an empty
    list for a non-evaluable revision — an empty list would read as "nothing
    blocks", which is the vacuous pass this feature exists to prevent.
    """
    if not isinstance(evaluation, Mapping):
        raise FitEvaluationMalformed("Fit evaluation is malformed: expected a mapping.")
    if evaluation.get("evaluable") is False:
        raise FitEvaluationUnavailable(
            "Nothing in this revision can be evaluated, so no fit can be acknowledged."
        )
    requirements = evaluation.get("requirements")
    if not isinstance(requirements, Sequence) or isinstance(requirements, (str, bytes)):
        raise FitEvaluationMalformed("Fit evaluation is malformed: requirements must be a list.")
    projected: list[dict[str, Any]] = []
    for entry in requirements:
        if not isinstance(entry, Mapping):
            raise FitEvaluationMalformed("Fit evaluation is malformed: each requirement must be a mapping.")
        requirement_id = entry.get("requirement_id")
        status = entry.get("status")
        missing = entry.get("missing")
        if not isinstance(requirement_id, str) or not requirement_id:
            raise FitEvaluationMalformed("Fit evaluation is malformed: requirement_id must be a non-empty string.")
        if status not in FIT_STATUSES:
            raise FitEvaluationMalformed("Fit evaluation is malformed: unsupported status.")
        if not isinstance(missing, str):
            raise FitEvaluationMalformed("Fit evaluation is malformed: missing must be a string.")
        if status in BLOCKING_STATUSES and not missing.strip():
            raise FitEvaluationMalformed(
                "Fit evaluation omits the missing functionality for a blocking requirement."
            )
        projected.append({"requirement_id": requirement_id, "status": status, "missing": missing})
    # Declaration order is preserved deliberately: it is the order the owner saw.
    return projected
