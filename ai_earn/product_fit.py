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
    "auth": (r"\blog ?in\b", r"\blogin\b", r"\bsign ?in\b", r"\bsign ?up\b",
             r"\baccount\b", r"\bauthentication\b", r"\bpassword\b", r"\bsession\b"),
    "roles": (r"\broles?\b", r"\bpermissions?\b", r"\badmin\b", r"\binstructor\b", r"\bstudent\b"),
    "records": (r"\brecords?\b", r"\bstore\b", r"\bcrud\b", r"\bpersist\w*\b",
                r"\bworkspace item\b", r"\bentries\b"),
    "catalog": (r"\bcatalog\b", r"\blisting\b", r"\bproducts?\b", r"\bbrowse\b"),
    "pricing": (r"\bpricing\b", r"\bsubscriptions?\b", r"\bpricing page\b", r"\bpaid plans?\b"),
    "coursework": (r"\bcoursework\b", r"\bassignments?\b", r"\bsubmissions?\b",
                   r"\bquizzes?\b", r"\bgradebook\b"),
    "contact": (r"\bcontact us\b", r"\bcontact form\b", r"\bcontact page\b",
                r"\benquir(?:y|ies)\b", r"\binquir(?:y|ies)\b"),
}

# Requirement families the generated output demonstrably does not contain, no
# matter which template is selected: the emitted configuration has no API layer,
# Capabilities no supported template emits at all. A requirement naming one of
# these is unsupported regardless of template, with an explicit gap (SC-003).
_NEVER_EMITTED_KEYWORDS: dict[str, str] = {
    "payment": "payment collection, checkout and settlement",
    "payout": "payout settlement to third parties",
    "refund": "refund processing",
    "invoice": "invoice generation and delivery",
    "checkout": "checkout and order completion",
    "email": "transactional email delivery",
    "sms": "SMS delivery",
    "push notification": "push notification delivery",
    "marketplace": "marketplace listing and syndication",
    "deploy": "production deployment and hosting",
    "cdn": "CDN and hosting infrastructure",
    "search engine": "external search indexing",
    "sso": "single sign-on integration",
}

# Families the generated artifact does not contain. Kept deliberately narrow:
# an earlier draft listed "accessibility" and "API" here, and verifying against
# the generator's emitted files showed both are in fact delivered
# (app/api.py, labelled inputs, aria-live regions). Asserting absence without
# checking would have blocked every spec with a false gap.
_NOT_DELIVERABLE: tuple[tuple[str, str], ...] = (
    (r"\\bwccag\\b", "an accessibility conformance programme"),
)

# Facts about the generated artifact itself, read from the generator's own file
# set rather than asserted here. The generator always emits a JSON API layer
# (app/api.py + app/security.py) and accessible page markup (labelled inputs,
# aria-live status regions, labelled navigation), so requirements asking for
# those are deliverable; claims about *operations* are not.
_API_FILE_HINTS = ("app/api.py",)
_A11Y_MARKUP_PATTERNS = (
    r'aria-live',
    r'<label',
    r'aria-label',
    r'role="status"',
)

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
    page_labels = tuple(
        _fold(f"{_text(page.get('label'))} {_text(page.get('title'))}")
        for page in emitted.get("pages", ())
        if isinstance(page, Mapping)
    )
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
        "page_labels": page_labels,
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


def emitted_surfaces() -> dict[str, bool]:
    """What every generated package contains, read from the generator itself.

    Derived by building a throwaway package so this cannot drift from what the
    generator actually emits (FR-008). Used only for surfaces that are
    template-independent: every template's package ships the same API and markup.
    """
    from .app_generator.generator import ApplicationGenerator

    generated = ApplicationGenerator().generate(
        {
            "product_name": "Capability Probe",
            "description": "A capability probe used to read the emitted file set.",
            "product_category": "business website",
            "features": [],
            "template_id": "business_website",
        }
    )
    files = generated.files
    names = set(files)
    markup = b"".join(
        content for name, content in files.items()
        if name.endswith((".html", ".py"))
    ).decode("utf-8", "ignore")
    surfaces = {
        "api_layer": any(hint in names for hint in _API_FILE_HINTS),
        # Success and failure notices are emitted; explicit empty-state screens
        # are not (verified against the generated files), so this deliberately
        # does not claim them.
        "ui_states": all(
            re.search(pattern, markup)
            for pattern in (r"could not be loaded", r"role=\"status\"", r"role=\"alert\"")
        ),
        "accessible_markup": any(
            re.search(pattern, markup) for pattern in _A11Y_MARKUP_PATTERNS
        ),
    }
    surfaces["page_markup"] = True
    return surfaces


def _matches(pattern: str, text: str) -> bool:
    return re.search(pattern, text) is not None


def _classify(
    text: str,
    capability: Mapping[str, Any],
    tokens: set[str],
    surfaces: Mapping[str, bool] | None = None,
) -> tuple[str, str, list[str]]:
    """Classify one requirement: (status, reason, evidence).

    Conservative in one direction only. A requirement is reported ``supported``
    when the template emits a matching surface, or when it asks for something the
    generator always emits (the JSON API layer, accessible page markup). Every
    other outcome is blocking with a named gap, because overstating what will be
    built is the failure this feature exists to prevent (FR-002, FR-027).
    """
    folded = _fold(text)
    surfaces = surfaces or {}

    # Named gap first: capabilities no supported template emits at all.
    for keyword, gap in _NEVER_EMITTED_KEYWORDS.items():
        if _matches(rf"\b{re.escape(keyword)}", folded):
            return ("unsupported", f"No supported template emits {gap}.", [])

    # Whole families the generated artifact does not contain.
    for pattern, _gap in _NOT_DELIVERABLE:
        if _matches(pattern, folded):
            return ("unsupported", "The generated product does not contain this capability.", [])

    # Surfaces every generated package ships, read from the generator (FR-008).
    if surfaces.get("api_layer") and _matches(
        r"\b(?:api|apis|endpoints?|rest|restful|json)\b", folded
    ):
        return (
            "supported",
            "The generator always emits a JSON API layer with these workflows.",
            ["file:app/api.py", "file:app/security.py"],
        )
    if surfaces.get("accessible_markup") and _matches(
        r"\b(?:accessib\w*|wcag|aria|screen reader|screen-reader|keyboard(?: navigation| operation)?|"
        r"focus|labels?|text alternatives?|contrast)\b",
        folded,
    ):
        return (
            "supported",
            "The generator emits accessible markup: labelled controls, live regions and labelled navigation.",
            ["markup:aria-live", "markup:<label>", "markup:aria-label"],
        )

    # A requirement naming an emitted page's own label is delivered by that page.
    # Matching on emitted labels (not a hand-written list) keeps this honest.
    for label in capability.get("page_labels", ()):
        for word in re.findall(r"[a-z]{4,}", label):
            if word in {"page", "with", "clear", "path", "the", "and", "tools"}:
                continue
            if re.search(rf"\b{word}s?\b", folded):
                return (
                    "supported",
                    "Mapped to an emitted page of the selected template.",
                    [f"page:{path}" for path in capability["pages"]][:3],
                )

    # Success and failure states are emitted for every page; explicit empty-state
    # screens are not, so a requirement asking for both is only partly delivered.
    if surfaces.get("ui_states") and _matches(
        r"\b(?:success state|failure state|error state|empty state|status changes?)\b", folded
    ):
        if _matches(r"\bempty state\b", folded):
            return (
                "partially_supported",
                "Success and failure states are emitted; explicit empty states are not.",
                ["markup:role=status", "markup:role=alert"],
            )
        return (
            "supported",
            "The generator emits success, failure and status states for every page.",
            ["markup:role=status", "markup:role=alert"],
        )

    matched = [
        token
        for token, patterns in _CAPABILITY_KEYWORDS.items()
        if any(_matches(pattern, folded) for pattern in patterns)
    ]
    supported = [token for token in matched if token in tokens]
    unsupported = [token for token in matched if token not in tokens]

    if supported and not unsupported:
        evidence = _evidence_for(supported, capability)
        if evidence:
            return ("supported", "Mapped to capability the selected template emits.", evidence)

    if supported and unsupported:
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
    surfaces = emitted_surfaces()

    requirements: list[dict[str, Any]] = []
    classifiable = 0
    for requirement_id, text in _requirement_texts(model):
        status, reason, evidence = _classify(text, capability, tokens, surfaces)
        if status != "unsupported" or evidence:
            classifiable += 1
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
        "specification_id": "",
        "revision_id": revision_id,
        "revision_hash": revision_hash,
        "template_id": selected,
        "rationale": _text(probe.get("summary"))
        or f"{capability['template_name']} is the closest supported template for this revision.",
        "requirements": requirements,
        "blocking": blocking,
        "ai_assumptions": assumptions,
        "unresolved": unresolved,
        # data-model invariant 6: not evaluable when nothing in the revision could
        # be classified at all. A revision whose every requirement is a definite
        # gap is still evaluable — it is simply fully blocking.
        "evaluable": classifiable > 0,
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


def _bounded(text: str, maximum: int = 400) -> str:
    """Bound provider-supplied text so a proposal cannot bloat storage (R5)."""
    return " ".join(text.split())[:maximum]


def to_proposal(
    evaluation: Mapping[str, Any],
    provider_output: Any,
    *,
    provider: str | None,
    generation_mode: str | None,
) -> dict[str, Any]:
    """Turn a provider's classification suggestion into a bounded proposal.

    The proposal is advisory only: ``verified`` is always false, and anything the
    provider claims that the emitted configuration cannot back is reduced to
    ``partially_supported``/``unsupported`` with the derivation's own gap text
    (the evidence ceiling). A proposal can never authorise generation — only the
    owner's acknowledgment does that.
    """
    requirements = evaluation.get("requirements") or []
    by_id = {
        item["requirement_id"]: item
        for item in requirements
        if isinstance(item, Mapping) and isinstance(item.get("requirement_id"), str)
    }
    proposed: list[dict[str, Any]] = []
    entries = provider_output if isinstance(provider_output, list) else []
    for entry in entries[:200]:
        if not isinstance(entry, Mapping):
            continue
        requirement_id = entry.get("requirement_id")
        if not isinstance(requirement_id, str) or requirement_id not in by_id:
            continue
        derived = by_id[requirement_id]
        claimed = entry.get("status")
        if claimed not in FIT_STATUSES:
            claimed = derived["status"]
        # Evidence ceiling: never let a claim exceed what derivation proved.
        if claimed == "supported" and derived["status"] != "supported":
            claimed = derived["status"]
        status = derived["status"] if derived["status"] == "unsupported" else claimed
        # Reuse the derivation's own gap text: it already names the absent
        # functionality, and a proposal must not invent a different gap.
        missing = "" if status == "supported" else derived["missing"]
        proposed.append(
            {
                "requirement_id": requirement_id,
                "text": derived["text"],
                "status": status,
                "reason": _bounded(str(entry.get("reason") or derived["reason"])),
                "missing": _bounded(missing),
                "evidence": list(derived["evidence"]) if status != "unsupported" else [],
            }
        )
    return {
        "revision_id": evaluation.get("revision_id", ""),
        "revision_hash": evaluation.get("revision_hash", ""),
        "provider": provider,
        "generation_mode": generation_mode,
        "verified": False,
        "unavailable": False,
        "requirements": proposed,
    }


def unavailable_proposal(
    evaluation: Mapping[str, Any], failure_reason: str
) -> dict[str, Any]:
    """An explicit "no proposal exists" outcome.

    Returned instead of inventing a classification when no provider is
    configured or the provider fails. ``requirements`` is empty on purpose: an
    empty list here is honest, unlike an empty blocking set.
    """
    return {
        "revision_id": evaluation.get("revision_id", ""),
        "revision_hash": evaluation.get("revision_hash", ""),
        "provider": None,
        "generation_mode": None,
        "verified": False,
        "unavailable": True,
        "failure_reason": _bounded(failure_reason, 300),
        "requirements": [],
    }
