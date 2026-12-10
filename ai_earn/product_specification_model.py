"""Typed, validation-first ProductSpecification model.

The model is deliberately a planning artifact: it contains no source-code
execution or arbitrary product-generation instructions. Unverified suggestions
remain distinguishable from user input and source-checked observations.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
import time
from typing import Any, Mapping

SPECIFICATION_SCHEMA_VERSION = 1
PRODUCT_TYPES = frozenset({
    "pdf_ebook",
    "spreadsheet_xlsx",
    "notion_template",
    "python_tool",
    "website_asset",
})
PROVENANCE_SOURCES = frozenset({"user_input", "ai_assumption", "verified_fact", "owner_decision"})
COMPLEXITY_LEVELS = frozenset({"low", "medium", "high", "very_high"})

CONTENT_FIELDS = (
    "product_name",
    "description",
    "target_customers",
    "customer_problem",
    "market_research",
    "product_category",
    "features",
    "user_roles",
    "user_journeys",
    "page_navigation",
    "ui_design",
    "design_template",
    "brand_identity",
    "technology_recommendations",
    "database_requirements",
    "api_requirements",
    "security_requirements",
    "accessibility_requirements",
    "acceptance_criteria",
    "estimated_build_complexity",
    "infrastructure_requirements",
    "monetization_strategy",
)
_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\Z")
_DESIGN_TEMPLATE_IDS = frozenset({"editorial", "modern", "workbook", "classroom", "minimal"})


class ProductSpecificationValidationError(ValueError):
    """Raised when a specification payload does not match the typed model."""


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ProductSpecificationValidationError(f"{name} must be an object.")
    return value


def _only(value: Mapping[str, Any], allowed: set[str], name: str) -> None:
    extra = set(value) - allowed
    if extra:
        raise ProductSpecificationValidationError(f"{name} contains unsupported fields.")


def _text(value: Any, name: str, *, maximum: int, minimum: int = 0) -> str:
    if not isinstance(value, str):
        raise ProductSpecificationValidationError(f"{name} must be text.")
    result = value.strip()
    if not minimum <= len(result) <= maximum:
        raise ProductSpecificationValidationError(f"{name} must contain {minimum}..{maximum} characters.")
    if any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in result):
        raise ProductSpecificationValidationError(f"{name} contains an unsupported control character.")
    return result


def _string_list(
    value: Any,
    name: str,
    *,
    max_items: int,
    max_chars: int,
    min_chars: int = 1,
) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)) or len(value) > max_items:
        raise ProductSpecificationValidationError(f"{name} must be a list with at most {max_items} items.")
    items: list[str] = []
    for index, item in enumerate(value):
        text = _text(item, f"{name}[{index}]", maximum=max_chars, minimum=min_chars)
        if text:
            items.append(text)
    return tuple(items)


def _optional_time(value: Any, name: str) -> int | None:
    if value is None or value == "":
        return None
    if type(value) is not int or not 0 <= value <= 4_102_444_800:
        raise ProductSpecificationValidationError(f"{name} must be a valid Unix timestamp.")
    return value


@dataclass(frozen=True)
class Provenance:
    source: str
    note: str = ""
    evidence_url: str = ""
    verified_at: int | None = None

    @classmethod
    def from_value(cls, value: Any, name: str) -> "Provenance":
        raw = _mapping(value, name)
        _only(raw, {"source", "note", "evidence_url", "verified_at"}, name)
        source = raw.get("source", "ai_assumption")
        if not isinstance(source, str) or source not in PROVENANCE_SOURCES:
            raise ProductSpecificationValidationError(f"{name}.source is unsupported.")
        note = _text(raw.get("note", ""), f"{name}.note", maximum=500)
        evidence_url = _text(raw.get("evidence_url", ""), f"{name}.evidence_url", maximum=2048)
        if evidence_url and not evidence_url.startswith("https://"):
            raise ProductSpecificationValidationError(f"{name}.evidence_url must use HTTPS.")
        verified_at = _optional_time(raw.get("verified_at"), f"{name}.verified_at")
        if source == "verified_fact" and (not evidence_url or verified_at is None):
            raise ProductSpecificationValidationError(f"{name} verified facts require an HTTPS source and timestamp.")
        return cls(source=source, note=note, evidence_url=evidence_url, verified_at=verified_at)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "note": self.note,
            "evidence_url": self.evidence_url,
            "verified_at": self.verified_at,
        }


@dataclass(frozen=True)
class VerifiedFact:
    claim: str
    source_url: str
    checked_at: int
    verification_method: str
    limitations: str

    @classmethod
    def from_value(cls, value: Any, name: str) -> "VerifiedFact":
        raw = _mapping(value, name)
        _only(raw, {"claim", "source_url", "checked_at", "verification_method", "limitations"}, name)
        claim = _text(raw.get("claim", ""), f"{name}.claim", maximum=500, minimum=1)
        source_url = _text(raw.get("source_url", ""), f"{name}.source_url", maximum=2048, minimum=8)
        if not source_url.startswith("https://"):
            raise ProductSpecificationValidationError(f"{name}.source_url must use HTTPS.")
        checked_at = _optional_time(raw.get("checked_at"), f"{name}.checked_at")
        if checked_at is None:
            raise ProductSpecificationValidationError(f"{name}.checked_at is required.")
        method = _text(raw.get("verification_method", ""), f"{name}.verification_method", maximum=160, minimum=1)
        limitations = _text(raw.get("limitations", ""), f"{name}.limitations", maximum=500)
        return cls(claim, source_url, checked_at, method, limitations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim": self.claim,
            "source_url": self.source_url,
            "checked_at": self.checked_at,
            "verification_method": self.verification_method,
            "limitations": self.limitations,
        }


@dataclass(frozen=True)
class CompetitorSignal:
    name: str
    url: str
    signal: str
    observed_at: int | None
    limitations: str

    @classmethod
    def from_value(cls, value: Any, name: str) -> "CompetitorSignal":
        raw = _mapping(value, name)
        _only(raw, {"name", "url", "signal", "observed_at", "limitations"}, name)
        signal_name = _text(raw.get("name", ""), f"{name}.name", maximum=160, minimum=1)
        url = _text(raw.get("url", ""), f"{name}.url", maximum=2048, minimum=8)
        if not url.startswith("https://"):
            raise ProductSpecificationValidationError(f"{name}.url must use HTTPS.")
        signal = _text(raw.get("signal", ""), f"{name}.signal", maximum=500, minimum=1)
        observed_at = _optional_time(raw.get("observed_at"), f"{name}.observed_at")
        limitations = _text(raw.get("limitations", ""), f"{name}.limitations", maximum=500)
        return cls(signal_name, url, signal, observed_at, limitations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "signal": self.signal,
            "observed_at": self.observed_at,
            "limitations": self.limitations,
        }


@dataclass(frozen=True)
class MarketResearch:
    summary: str
    assumptions: tuple[str, ...]
    verified_facts: tuple[VerifiedFact, ...]
    competitor_analysis: tuple[CompetitorSignal, ...]
    research_report_id: str

    @classmethod
    def from_value(cls, value: Any) -> "MarketResearch":
        raw = _mapping(value, "market_research")
        _only(raw, {"summary", "assumptions", "verified_facts", "competitor_analysis", "research_report_id"}, "market_research")
        summary = _text(raw.get("summary", ""), "market_research.summary", maximum=2000)
        assumptions = _string_list(raw.get("assumptions", []), "market_research.assumptions", max_items=30, max_chars=500)
        facts_raw = raw.get("verified_facts", [])
        if not isinstance(facts_raw, (list, tuple)) or len(facts_raw) > 20:
            raise ProductSpecificationValidationError("market_research.verified_facts must be a list with at most 20 items.")
        competitors_raw = raw.get("competitor_analysis", [])
        if not isinstance(competitors_raw, (list, tuple)) or len(competitors_raw) > 20:
            raise ProductSpecificationValidationError("market_research.competitor_analysis must be a list with at most 20 items.")
        facts = tuple(VerifiedFact.from_value(item, f"market_research.verified_facts[{i}]") for i, item in enumerate(facts_raw))
        competitors = tuple(CompetitorSignal.from_value(item, f"market_research.competitor_analysis[{i}]") for i, item in enumerate(competitors_raw))
        report_id = _text(raw.get("research_report_id", ""), "market_research.research_report_id", maximum=32)
        if report_id and not _ID_RE.fullmatch(report_id):
            raise ProductSpecificationValidationError("market_research.research_report_id is invalid.")
        return cls(summary, assumptions, facts, competitors, report_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "summary": self.summary,
            "assumptions": list(self.assumptions),
            "verified_facts": [item.to_dict() for item in self.verified_facts],
            "competitor_analysis": [item.to_dict() for item in self.competitor_analysis],
            "research_report_id": self.research_report_id,
        }


@dataclass(frozen=True)
class Feature:
    name: str
    description: str
    priority: str
    requirements: tuple[str, ...]
    included: bool

    @classmethod
    def from_value(cls, value: Any, name: str) -> "Feature":
        raw = _mapping(value, name)
        _only(raw, {"name", "description", "priority", "requirements", "included"}, name)
        feature_name = _text(raw.get("name", ""), f"{name}.name", maximum=160)
        description = _text(raw.get("description", ""), f"{name}.description", maximum=800)
        priority = raw.get("priority", "should")
        if not isinstance(priority, str) or priority not in {"must", "should", "could"}:
            raise ProductSpecificationValidationError(f"{name}.priority must be must, should, or could.")
        requirements = _string_list(raw.get("requirements", []), f"{name}.requirements", max_items=20, max_chars=500)
        included = raw.get("included", True)
        if type(included) is not bool:
            raise ProductSpecificationValidationError(f"{name}.included must be boolean.")
        return cls(feature_name, description, priority, requirements, included)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "priority": self.priority, "requirements": list(self.requirements), "included": self.included}


@dataclass(frozen=True)
class UserRole:
    name: str
    description: str
    permissions: tuple[str, ...]

    @classmethod
    def from_value(cls, value: Any, name: str) -> "UserRole":
        raw = _mapping(value, name)
        _only(raw, {"name", "description", "permissions"}, name)
        return cls(
            _text(raw.get("name", ""), f"{name}.name", maximum=100),
            _text(raw.get("description", ""), f"{name}.description", maximum=500),
            _string_list(raw.get("permissions", []), f"{name}.permissions", max_items=30, max_chars=160),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "permissions": list(self.permissions)}


@dataclass(frozen=True)
class UserJourney:
    name: str
    persona: str
    steps: tuple[str, ...]

    @classmethod
    def from_value(cls, value: Any, name: str) -> "UserJourney":
        raw = _mapping(value, name)
        _only(raw, {"name", "persona", "steps"}, name)
        return cls(
            _text(raw.get("name", ""), f"{name}.name", maximum=160),
            _text(raw.get("persona", ""), f"{name}.persona", maximum=160),
            _string_list(raw.get("steps", []), f"{name}.steps", max_items=25, max_chars=500),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "persona": self.persona, "steps": list(self.steps)}


@dataclass(frozen=True)
class NavigationItem:
    label: str
    path: str
    purpose: str
    roles: tuple[str, ...]

    @classmethod
    def from_value(cls, value: Any, name: str) -> "NavigationItem":
        raw = _mapping(value, name)
        _only(raw, {"label", "path", "purpose", "roles"}, name)
        path = _text(raw.get("path", ""), f"{name}.path", maximum=180)
        if path and not path.startswith("/"):
            raise ProductSpecificationValidationError(f"{name}.path must be a local route beginning with '/'.")
        return cls(
            _text(raw.get("label", ""), f"{name}.label", maximum=120),
            path,
            _text(raw.get("purpose", ""), f"{name}.purpose", maximum=500),
            _string_list(raw.get("roles", []), f"{name}.roles", max_items=10, max_chars=100),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "path": self.path, "purpose": self.purpose, "roles": list(self.roles)}


@dataclass(frozen=True)
class UIDesign:
    style: str
    layout: str
    components: tuple[str, ...]
    interaction_guidelines: str
    responsive_behavior: str

    @classmethod
    def from_value(cls, value: Any) -> "UIDesign":
        raw = _mapping(value, "ui_design")
        _only(raw, {"style", "layout", "components", "interaction_guidelines", "responsive_behavior"}, "ui_design")
        return cls(
            _text(raw.get("style", ""), "ui_design.style", maximum=500),
            _text(raw.get("layout", ""), "ui_design.layout", maximum=800),
            _string_list(raw.get("components", []), "ui_design.components", max_items=30, max_chars=180),
            _text(raw.get("interaction_guidelines", ""), "ui_design.interaction_guidelines", maximum=800),
            _text(raw.get("responsive_behavior", ""), "ui_design.responsive_behavior", maximum=800),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "style": self.style,
            "layout": self.layout,
            "components": list(self.components),
            "interaction_guidelines": self.interaction_guidelines,
            "responsive_behavior": self.responsive_behavior,
        }


@dataclass(frozen=True)
class BrandIdentity:
    """Owner-editable brand and licensing fields stored with each spec revision."""

    brand_name: str
    creator_name: str
    tagline: str
    primary_color: str
    accent_color: str
    license_note: str

    @classmethod
    def from_value(cls, value: Any) -> "BrandIdentity":
        raw = _mapping(value, "brand_identity")
        _only(raw, {"brand_name", "creator_name", "tagline", "primary_color", "accent_color", "license_note"}, "brand_identity")

        def brand_text(field: str, default: str, maximum: int) -> str:
            raw_text = raw.get(field, default)
            if isinstance(raw_text, str) and any(ord(char) < 32 or ord(char) == 127 for char in raw_text):
                raise ProductSpecificationValidationError(f"brand_identity.{field} contains an unsupported control character.")
            return _text(raw_text, f"brand_identity.{field}", maximum=maximum, minimum=1)

        colors: dict[str, str] = {}
        for field, default in (("primary_color", "#12304A"), ("accent_color", "#0E7490")):
            color = _text(raw.get(field, default), f"brand_identity.{field}", maximum=7, minimum=7)
            if not _COLOR_RE.fullmatch(color):
                raise ProductSpecificationValidationError(f"brand_identity.{field} must be a six-digit hexadecimal color.")
            colors[field] = color.upper()
        return cls(
            brand_name=brand_text("brand_name", "Creator Studio", 120),
            creator_name=brand_text("creator_name", "Creator not supplied", 120),
            tagline=brand_text("tagline", "A practical, editable product draft", 240),
            primary_color=colors["primary_color"],
            accent_color=colors["accent_color"],
            license_note=brand_text(
                "license_note",
                "No license is granted by default. Add and review creator-approved licensing terms before distribution.",
                1000,
            ),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "brand_name": self.brand_name,
            "creator_name": self.creator_name,
            "tagline": self.tagline,
            "primary_color": self.primary_color,
            "accent_color": self.accent_color,
            "license_note": self.license_note,
        }


@dataclass(frozen=True)
class TechnologyRecommendations:
    frontend: str
    backend: str
    database: str
    hosting: str
    rationale: str

    @classmethod
    def from_value(cls, value: Any) -> "TechnologyRecommendations":
        raw = _mapping(value, "technology_recommendations")
        _only(raw, {"frontend", "backend", "database", "hosting", "rationale"}, "technology_recommendations")
        return cls(
            _text(raw.get("frontend", ""), "technology_recommendations.frontend", maximum=500),
            _text(raw.get("backend", ""), "technology_recommendations.backend", maximum=500),
            _text(raw.get("database", ""), "technology_recommendations.database", maximum=500),
            _text(raw.get("hosting", ""), "technology_recommendations.hosting", maximum=500),
            _text(raw.get("rationale", ""), "technology_recommendations.rationale", maximum=1000),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"frontend": self.frontend, "backend": self.backend, "database": self.database, "hosting": self.hosting, "rationale": self.rationale}


@dataclass(frozen=True)
class BuildComplexity:
    level: str
    rationale: str
    estimated_person_days: int

    @classmethod
    def from_value(cls, value: Any) -> "BuildComplexity":
        raw = _mapping(value, "estimated_build_complexity")
        _only(raw, {"level", "rationale", "estimated_person_days"}, "estimated_build_complexity")
        level = raw.get("level", "medium")
        if not isinstance(level, str) or level not in COMPLEXITY_LEVELS:
            raise ProductSpecificationValidationError("estimated_build_complexity.level is invalid.")
        days = raw.get("estimated_person_days", 0)
        if type(days) is not int or not 0 <= days <= 365:
            raise ProductSpecificationValidationError("estimated_build_complexity.estimated_person_days must be 0..365.")
        return cls(level, _text(raw.get("rationale", ""), "estimated_build_complexity.rationale", maximum=800), days)

    def to_dict(self) -> dict[str, Any]:
        return {"level": self.level, "rationale": self.rationale, "estimated_person_days": self.estimated_person_days}


@dataclass(frozen=True)
class ProductSpecification:
    """Canonical specification snapshot; revisions are immutable once stored."""

    schema_version: int
    product_name: str
    description: str
    target_customers: tuple[str, ...]
    customer_problem: str
    market_research: MarketResearch
    product_category: str
    features: tuple[Feature, ...]
    user_roles: tuple[UserRole, ...]
    user_journeys: tuple[UserJourney, ...]
    page_navigation: tuple[NavigationItem, ...]
    ui_design: UIDesign
    design_template: str
    brand_identity: BrandIdentity
    technology_recommendations: TechnologyRecommendations
    database_requirements: tuple[str, ...]
    api_requirements: tuple[str, ...]
    security_requirements: tuple[str, ...]
    accessibility_requirements: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    estimated_build_complexity: BuildComplexity
    infrastructure_requirements: tuple[str, ...]
    monetization_strategy: tuple[str, ...]
    provenance: Mapping[str, Provenance]
    locked_fields: tuple[str, ...]

    @classmethod
    def from_payload(
        cls,
        value: Any,
        *,
        provenance: Mapping[str, Any] | None = None,
        locked_fields: tuple[str, ...] | list[str] | None = None,
    ) -> "ProductSpecification":
        raw = _mapping(value, "specification")
        allowed = set(CONTENT_FIELDS) | {"schema_version", "provenance", "locked_fields"}
        _only(raw, allowed, "specification")
        schema_version = raw.get("schema_version", SPECIFICATION_SCHEMA_VERSION)
        if type(schema_version) is not int or schema_version != SPECIFICATION_SCHEMA_VERSION:
            raise ProductSpecificationValidationError("Unsupported specification schema version.")
        fields: dict[str, Any] = {
            "product_name": _text(raw.get("product_name", ""), "product_name", maximum=160),
            "description": _text(raw.get("description", ""), "description", maximum=2000),
            "target_customers": _string_list(raw.get("target_customers", []), "target_customers", max_items=20, max_chars=200),
            "customer_problem": _text(raw.get("customer_problem", ""), "customer_problem", maximum=1000),
            "market_research": MarketResearch.from_value(raw.get("market_research", {})),
            "product_category": _text(raw.get("product_category", ""), "product_category", maximum=120),
            "features": cls._records(raw.get("features", []), "features", 40, Feature.from_value),
            "user_roles": cls._records(raw.get("user_roles", []), "user_roles", 12, UserRole.from_value),
            "user_journeys": cls._records(raw.get("user_journeys", []), "user_journeys", 20, UserJourney.from_value),
            "page_navigation": cls._records(raw.get("page_navigation", []), "page_navigation", 30, NavigationItem.from_value),
            "ui_design": UIDesign.from_value(raw.get("ui_design", {})),
            "design_template": cls._design_template(raw.get("design_template", "editorial")),
            "brand_identity": BrandIdentity.from_value(raw.get("brand_identity", {})),
            "technology_recommendations": TechnologyRecommendations.from_value(raw.get("technology_recommendations", {})),
            "database_requirements": _string_list(raw.get("database_requirements", []), "database_requirements", max_items=30, max_chars=500),
            "api_requirements": _string_list(raw.get("api_requirements", []), "api_requirements", max_items=40, max_chars=500),
            "security_requirements": _string_list(raw.get("security_requirements", []), "security_requirements", max_items=30, max_chars=500),
            "accessibility_requirements": _string_list(raw.get("accessibility_requirements", []), "accessibility_requirements", max_items=30, max_chars=500),
            "acceptance_criteria": _string_list(raw.get("acceptance_criteria", []), "acceptance_criteria", max_items=50, max_chars=500),
            "estimated_build_complexity": BuildComplexity.from_value(raw.get("estimated_build_complexity", {})),
            "infrastructure_requirements": _string_list(raw.get("infrastructure_requirements", []), "infrastructure_requirements", max_items=30, max_chars=500),
            "monetization_strategy": _string_list(raw.get("monetization_strategy", []), "monetization_strategy", max_items=20, max_chars=500),
        }
        raw_provenance = provenance if provenance is not None else raw.get("provenance", {})
        prov_mapping = _mapping(raw_provenance or {}, "provenance")
        _only(prov_mapping, set(CONTENT_FIELDS), "provenance")
        normalized_provenance: dict[str, Provenance] = {}
        locks_value = locked_fields if locked_fields is not None else raw.get("locked_fields", [])
        if not isinstance(locks_value, (list, tuple)) or len(locks_value) > len(CONTENT_FIELDS):
            raise ProductSpecificationValidationError("locked_fields must be a bounded list.")
        locks: list[str] = []
        for field in locks_value:
            if not isinstance(field, str) or field not in CONTENT_FIELDS:
                raise ProductSpecificationValidationError("locked_fields contains an unsupported field.")
            if field not in locks:
                locks.append(field)
        for field in CONTENT_FIELDS:
            raw_item = prov_mapping.get(field)
            if raw_item is None:
                source = "owner_decision" if field in locks else "ai_assumption"
                raw_item = {"source": source, "note": "Owner-selected decision; retained during regeneration." if field in locks else "Generated planning assumption; verify before relying on it."}
            item = Provenance.from_value(raw_item, f"provenance.{field}")
            if field in locks and item.source != "owner_decision":
                item = Provenance("owner_decision", "Owner marked this field to preserve during regeneration.", item.evidence_url, item.verified_at)
            normalized_provenance[field] = item
        return cls(
            schema_version=schema_version,
            **fields,
            provenance=normalized_provenance,
            locked_fields=tuple(locks),
        )

    @staticmethod
    def _design_template(value: Any) -> str:
        if not isinstance(value, str) or value not in _DESIGN_TEMPLATE_IDS:
            raise ProductSpecificationValidationError("design_template is unsupported.")
        return value

    @staticmethod
    def _records(value: Any, name: str, maximum: int, parser) -> tuple[Any, ...]:
        if not isinstance(value, (list, tuple)) or len(value) > maximum:
            raise ProductSpecificationValidationError(f"{name} must be a list with at most {maximum} items.")
        return tuple(parser(item, f"{name}[{index}]") for index, item in enumerate(value))

    def content_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "product_name": self.product_name,
            "description": self.description,
            "target_customers": list(self.target_customers),
            "customer_problem": self.customer_problem,
            "market_research": self.market_research.to_dict(),
            "product_category": self.product_category,
            "features": [item.to_dict() for item in self.features],
            "user_roles": [item.to_dict() for item in self.user_roles],
            "user_journeys": [item.to_dict() for item in self.user_journeys],
            "page_navigation": [item.to_dict() for item in self.page_navigation],
            "ui_design": self.ui_design.to_dict(),
            "design_template": self.design_template,
            "brand_identity": self.brand_identity.to_dict(),
            "technology_recommendations": self.technology_recommendations.to_dict(),
            "database_requirements": list(self.database_requirements),
            "api_requirements": list(self.api_requirements),
            "security_requirements": list(self.security_requirements),
            "accessibility_requirements": list(self.accessibility_requirements),
            "acceptance_criteria": list(self.acceptance_criteria),
            "estimated_build_complexity": self.estimated_build_complexity.to_dict(),
            "infrastructure_requirements": list(self.infrastructure_requirements),
            "monetization_strategy": list(self.monetization_strategy),
        }

    def provenance_dict(self) -> dict[str, Any]:
        return {field: self.provenance[field].to_dict() for field in CONTENT_FIELDS}

    def to_dict(self) -> dict[str, Any]:
        result = self.content_dict()
        result["provenance"] = self.provenance_dict()
        result["locked_fields"] = list(self.locked_fields)
        return result


def revision_hash(
    content: Mapping[str, Any],
    provenance: Mapping[str, Any],
    locked_fields: tuple[str, ...] | list[str],
    *,
    schema_version: int = SPECIFICATION_SCHEMA_VERSION,
    generation: Mapping[str, Any] | None = None,
) -> str:
    """Hash the complete immutable snapshot used by approval and build bindings."""
    if generation is not None and not isinstance(generation, Mapping):
        raise ProductSpecificationValidationError("generation metadata must be an object.")
    payload = {
        "schema_version": schema_version,
        "content": dict(content),
        "provenance": dict(provenance),
        "locked_fields": sorted(set(locked_fields)),
        "generation": dict(generation or {}),
    }
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def legacy_revision_hash(
    content: Mapping[str, Any],
    provenance: Mapping[str, Any],
    locked_fields: tuple[str, ...] | list[str],
    *,
    schema_version: int = SPECIFICATION_SCHEMA_VERSION,
) -> str:
    """Hash snapshots written before generation metadata was included in the digest.

    This compatibility digest permits existing v34 snapshots to remain readable
    without changing their approval or job-binding hashes. New revisions must use
    :func:`revision_hash`; legacy matches do not authenticate generation metadata.
    """
    payload = {
        "schema_version": schema_version,
        "content": dict(content),
        "provenance": dict(provenance),
        "locked_fields": sorted(set(locked_fields)),
    }
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _looks_unresolved(value: str) -> bool:
    normalized = re.sub(r"[^a-z]+", " ", value.lower()).strip()
    return not normalized or normalized in {
        "unknown", "tbd", "to be determined", "to be confirmed", "placeholder", "n a", "not applicable", "none"
    }


def validate_specification(specification: ProductSpecification) -> dict[str, Any]:
    """Return actionable completeness errors and evidence warnings for approval."""
    errors: list[str] = []
    warnings: list[str] = []

    if len(specification.product_name) < 3 or _looks_unresolved(specification.product_name):
        errors.append("Add a specific product name.")
    if len(specification.description) < 40 or _looks_unresolved(specification.description):
        errors.append("Add a product description of at least 40 characters.")
    if not specification.target_customers or any(_looks_unresolved(item) for item in specification.target_customers):
        errors.append("Identify at least one target customer segment.")
    if len(specification.customer_problem) < 20 or _looks_unresolved(specification.customer_problem):
        errors.append("Describe the customer problem in actionable detail.")
    if len(specification.market_research.summary) < 20:
        errors.append("Summarize the market research status and evidence limits.")
    if not specification.market_research.assumptions:
        errors.append("List the market assumptions that still need validation.")
    if not specification.product_category:
        errors.append("Choose a product category.")
    included = [feature for feature in specification.features if feature.included]
    if not included:
        errors.append("Select at least one feature in the feature checklist.")
    for index, feature in enumerate(included, start=1):
        if len(feature.name) < 2 or _looks_unresolved(feature.name):
            errors.append(f"Included feature {index} needs a specific name.")
        if len(feature.description) < 12 or _looks_unresolved(feature.description):
            errors.append(f"Included feature {index} needs a useful description.")
        if not feature.requirements:
            errors.append(f"Included feature {index} needs at least one testable requirement.")
    if not specification.user_roles:
        errors.append("Define at least one user role.")
    elif any(not role.name or not role.description or not role.permissions for role in specification.user_roles):
        errors.append("Each user role needs a name, description, and explicit permissions.")
    if not specification.user_journeys or not any(journey.steps for journey in specification.user_journeys):
        errors.append("Add at least one user journey with steps.")
    elif any(not journey.name or not journey.persona or not journey.steps for journey in specification.user_journeys):
        errors.append("Each user journey needs a name, persona, and ordered steps.")
    if len(specification.page_navigation) < 2:
        errors.append("Define at least two pages or navigation destinations.")
    elif any(not item.label or not item.path or not item.purpose for item in specification.page_navigation):
        errors.append("Each navigation destination needs a label, local path, and purpose.")
    if len(specification.ui_design.style) < 10 or len(specification.ui_design.layout) < 10:
        errors.append("Add visual style and layout guidance.")
    tech = specification.technology_recommendations
    if not all((tech.frontend, tech.backend, tech.database, tech.rationale)):
        errors.append("Select frontend, backend, database, and explain the technology rationale.")
    if not specification.database_requirements:
        errors.append("Add database requirements.")
    if not specification.api_requirements:
        errors.append("Add API requirements.")
    if len(specification.security_requirements) < 2:
        errors.append("Add at least two security requirements.")
    if len(specification.accessibility_requirements) < 2:
        errors.append("Add at least two accessibility requirements.")
    if len(specification.acceptance_criteria) < 3:
        errors.append("Add at least three testable acceptance criteria.")
    complexity = specification.estimated_build_complexity
    if not complexity.rationale or complexity.estimated_person_days < 1:
        errors.append("Estimate build complexity and person-days, and explain the estimate.")
    if not specification.infrastructure_requirements:
        errors.append("Estimate infrastructure requirements.")
    if not specification.monetization_strategy:
        errors.append("Suggest at least one monetization strategy.")

    if not specification.market_research.verified_facts:
        warnings.append("No source-checked facts are attached; demand, pricing, and competitor claims remain unverified.")
    elif any(int(time.time()) - fact.checked_at > 14 * 86400 for fact in specification.market_research.verified_facts):
        warnings.append("Some source observations are older than 14 days; refresh them before relying on current market conditions.")
    if not specification.market_research.competitor_analysis:
        warnings.append("No reliable competitor signals were found or attached; no competitor metrics are inferred.")
    if any(item.source == "ai_assumption" for item in specification.provenance.values()):
        warnings.append("AI-generated assumptions are proposals only and should be reviewed before approval.")
    return {
        "can_approve": not errors,
        "errors": errors,
        "warnings": warnings,
        "verified_fact_count": len(specification.market_research.verified_facts),
        "assumption_count": len(specification.market_research.assumptions),
    }
