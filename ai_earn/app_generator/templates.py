"""Allow-listed application templates supported by the local project generator."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping


@dataclass(frozen=True)
class PageDefinition:
    path: str
    label: str
    title: str
    kind: str
    roles: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "label": self.label,
            "title": self.title,
            "kind": self.kind,
            "roles": list(self.roles),
        }


@dataclass(frozen=True)
class ApplicationTemplate:
    id: str
    name: str
    summary: str
    auth_enabled: bool
    default_role: str
    roles: tuple[str, ...]
    pages: tuple[PageDefinition, ...]
    record_kinds: tuple[str, ...] = ()
    record_permissions: Mapping[str, tuple[str, ...]] | None = None
    seed_records: tuple[tuple[str, str, str], ...] = ()
    profile: str = "website"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "summary": self.summary,
            "auth_enabled": self.auth_enabled,
            "default_role": self.default_role,
            "roles": list(self.roles),
            "pages": [page.to_dict() for page in self.pages],
            "record_kinds": list(self.record_kinds),
            "record_permissions": {
                key: list(value) for key, value in (self.record_permissions or {}).items()
            },
            "seed_records": [
                {"kind": kind, "name": name, "description": description}
                for kind, name, description in self.seed_records
            ],
            "profile": self.profile,
        }


TEMPLATES: dict[str, ApplicationTemplate] = {
    "business_website": ApplicationTemplate(
        id="business_website",
        name="Business website",
        summary="A responsive multi-page service business site with a validated, locally stored contact form.",
        auth_enabled=False,
        default_role="visitor",
        roles=("visitor",),
        pages=(
            PageDefinition("/", "Home", "A clear first impression", "home"),
            PageDefinition("/services", "Services", "Services and outcomes", "services"),
            PageDefinition("/about", "About", "About the business", "about"),
            PageDefinition("/contact", "Contact", "Start a conversation", "contact"),
        ),
    ),
    "professional_portfolio": ApplicationTemplate(
        id="professional_portfolio",
        name="Professional portfolio",
        summary="A multi-page portfolio with project cards, profile content, and a validated contact flow.",
        auth_enabled=False,
        default_role="visitor",
        roles=("visitor",),
        pages=(
            PageDefinition("/", "Home", "Selected work and outcomes", "home"),
            PageDefinition("/work", "Work", "Project portfolio", "work"),
            PageDefinition("/about", "About", "Practice and experience", "about"),
            PageDefinition("/contact", "Contact", "Discuss a project", "contact"),
        ),
    ),
    "saas_landing_page": ApplicationTemplate(
        id="saas_landing_page",
        name="SaaS landing page",
        summary="A fast marketing site with feature, pricing, and contact pages; no payment or account claims.",
        auth_enabled=False,
        default_role="visitor",
        roles=("visitor",),
        pages=(
            PageDefinition("/", "Overview", "A focused product overview", "home"),
            PageDefinition("/features", "Features", "Capabilities and workflow", "features"),
            PageDefinition("/pricing", "Plans", "Plan information", "pricing"),
            PageDefinition("/contact", "Contact", "Request product information", "contact"),
        ),
    ),
    "admin_dashboard": ApplicationTemplate(
        id="admin_dashboard",
        name="Admin dashboard",
        summary="A protected workspace with account sign-in, role checks, records, and an admin-only overview.",
        auth_enabled=True,
        default_role="member",
        roles=("admin", "member"),
        profile="saas",
        pages=(
            PageDefinition("/", "Overview", "Workspace overview", "home"),
            PageDefinition("/app", "Workspace", "Your workspace", "workspace", ("admin", "member")),
            PageDefinition("/admin", "Administration", "Administration", "admin", ("admin",)),
            PageDefinition("/contact", "Contact", "Contact the team", "contact"),
        ),
        record_kinds=("workspace_item",),
        record_permissions={"workspace_item": ("admin", "member")},
    ),
    "online_course_platform": ApplicationTemplate(
        id="online_course_platform",
        name="Online course platform",
        summary="A course catalog, protected learner workspace, enrollment and coursework records, administrator review, and instructor controls.",
        auth_enabled=True,
        default_role="student",
        roles=("admin", "instructor", "student"),
        profile="saas",
        pages=(
            PageDefinition("/", "Overview", "Learn with a clear path", "home"),
            PageDefinition("/courses", "Courses", "Course catalog", "catalog"),
            PageDefinition("/learn", "My learning", "Learner workspace", "workspace", ("admin", "instructor", "student")),
            PageDefinition("/coursework", "Coursework", "Student coursework", "coursework", ("student",)),
            PageDefinition("/instructor", "Instructor", "Instructor tools", "instructor", ("admin", "instructor")),
            PageDefinition("/admin", "Administration", "Course platform administration", "admin", ("admin",)),
            PageDefinition("/contact", "Contact", "Contact the team", "contact"),
        ),
        record_kinds=("course", "enrollment", "learning_note", "coursework"),
        record_permissions={"course": ("admin", "instructor"), "enrollment": ("student",), "learning_note": ("student", "instructor", "admin"), "coursework": ("student",)},
        seed_records=(
            ("course", "Getting started", "A sample course record. Replace its lesson content before inviting learners."),
            ("course", "Core workflow", "A sample course record. Add reviewed lessons and accessibility notes."),
        ),
    ),
    "ecommerce_storefront": ApplicationTemplate(
        id="ecommerce_storefront",
        name="E-commerce storefront",
        summary="A product catalog and account-scoped cart. It intentionally does not collect payment details or process charges.",
        auth_enabled=True,
        default_role="customer",
        roles=("admin", "customer"),
        profile="saas",
        pages=(
            PageDefinition("/", "Overview", "A thoughtful storefront", "home"),
            PageDefinition("/shop", "Shop", "Product catalog", "catalog"),
            PageDefinition("/cart", "Cart", "Your saved cart", "workspace", ("admin", "customer")),
            PageDefinition("/admin", "Catalog admin", "Manage catalog", "admin", ("admin",)),
            PageDefinition("/contact", "Contact", "Contact the store", "contact"),
        ),
        record_kinds=("product", "cart_item"),
        record_permissions={"product": ("admin",), "cart_item": ("customer", "admin")},
        seed_records=(
            ("product", "Starter collection", "Sample catalog item. Set your real description and price outside this starter."),
            ("product", "Featured item", "Sample catalog item. No payment or checkout integration is configured."),
        ),
    ),
    "customer_portal": ApplicationTemplate(
        id="customer_portal",
        name="Customer portal",
        summary="A private account area with customer-owned requests and admin-only service overview.",
        auth_enabled=True,
        default_role="customer",
        roles=("admin", "customer"),
        profile="saas",
        pages=(
            PageDefinition("/", "Overview", "A clear client workspace", "home"),
            PageDefinition("/portal", "Portal", "Your portal", "workspace", ("admin", "customer")),
            PageDefinition("/requests", "Requests", "Your requests", "requests", ("admin", "customer")),
            PageDefinition("/admin", "Administration", "Service overview", "admin", ("admin",)),
            PageDefinition("/contact", "Contact", "Contact the team", "contact"),
        ),
        record_kinds=("support_request",),
        record_permissions={"support_request": ("customer", "admin")},
    ),
    "subscription_saas": ApplicationTemplate(
        id="subscription_saas",
        name="Subscription-based SaaS application",
        summary="An authenticated workspace with roles and a local plan preference; billing and payment collection are deliberately absent.",
        auth_enabled=True,
        default_role="member",
        roles=("admin", "member"),
        profile="saas",
        pages=(
            PageDefinition("/", "Overview", "Product overview", "home"),
            PageDefinition("/features", "Features", "Features and workflow", "features"),
            PageDefinition("/pricing", "Plans", "Plan options", "pricing"),
            PageDefinition("/app", "Workspace", "Your workspace", "workspace", ("admin", "member")),
            PageDefinition("/settings", "Settings", "Account and plan settings", "settings", ("admin", "member")),
            PageDefinition("/contact", "Contact", "Contact the team", "contact"),
        ),
        record_kinds=("workspace_item", "plan_preference"),
        record_permissions={"workspace_item": ("admin", "member"), "plan_preference": ("admin", "member")},
    ),
}


def get_template(template_id: str) -> ApplicationTemplate:
    """Return only a supported template; never interpret a template as source code."""
    try:
        return TEMPLATES[template_id]
    except KeyError as exc:
        raise ValueError("Unsupported application template.") from exc


def select_template(specification: Mapping[str, Any]) -> str:
    """Choose a safe supported template from product-specification content."""
    category = str(specification.get("product_category", ""))
    name = str(specification.get("product_name") or specification.get("title") or "")
    description = str(specification.get("description", ""))
    problem = str(specification.get("customer_problem", ""))
    roles = specification.get("user_roles") or []
    journeys = specification.get("user_journeys") or []
    acceptance = specification.get("acceptance_criteria") or []
    acceptance_text = " ".join(str(item) for item in acceptance[:50] if isinstance(item, str)).casefold() if isinstance(acceptance, list) else ""
    haystack = " ".join([category, name, description, problem])
    for item in roles[:10] if isinstance(roles, list) else []:
        if isinstance(item, dict):
            haystack += " " + str(item.get("name", "")) + " " + str(item.get("description", ""))
    features = specification.get("features") or []
    for item in features[:30] if isinstance(features, list) else []:
        if isinstance(item, dict):
            haystack += " " + str(item.get("name", "")) + " " + str(item.get("description", ""))
            requirements = item.get("requirements") or []
            if isinstance(requirements, list):
                haystack += " " + " ".join(str(value) for value in requirements[:10])
    for item in journeys[:10] if isinstance(journeys, list) else []:
        if isinstance(item, dict):
            haystack += " " + str(item.get("name", "")) + " " + str(item.get("persona", ""))
    text = haystack.casefold()
    category_key = category.casefold().replace("-", " ").replace("_", " ")
    explicit = {
        "business website": "business_website",
        "professional portfolio": "professional_portfolio",
        "portfolio": "professional_portfolio",
        "saas landing page": "saas_landing_page",
        "admin dashboard": "admin_dashboard",
        "online course platform": "online_course_platform",
        "education platform": "online_course_platform",
        "education technology": "online_course_platform",
        "education technology platform": "online_course_platform",
        "education saas": "online_course_platform",
        "edtech": "online_course_platform",
        "edtech platform": "online_course_platform",
        "learning management system": "online_course_platform",
        "student information system": "online_course_platform",
        "school platform": "online_course_platform",
        "student management": "online_course_platform",
        "student management saas": "online_course_platform",
        "school management system": "online_course_platform",
        "e commerce storefront": "ecommerce_storefront",
        "ecommerce storefront": "ecommerce_storefront",
        "customer portal": "customer_portal",
        "subscription saas": "subscription_saas",
    }
    if category_key in explicit:
        return explicit[category_key]
    rules = (
        ("subscription_saas", ("subscription-based", "subscription saas", "subscription application", "membership platform", "recurring workspace")),
        ("online_course_platform", (
            "online course", "course platform", "learning platform", "learning management",
            "student portal", "student management", "student records", "student information system",
            "student coursework", "student enrollment", "coursework management", "coursework submission",
            "school management", "school administration", "school platform", "education technology",
            "education platform", "educational platform", "e-learning", "edtech", "classroom management",
            "course enrollment", "course assignments", "teacher portal", "instructor portal", "gradebook",
        )),
        ("customer_portal", ("customer portal", "client portal", "support portal", "customer account area")),
        ("ecommerce_storefront", ("e-commerce", "ecommerce", "storefront", "online store", "shop platform")),
        ("admin_dashboard", ("admin dashboard", "analytics dashboard", "administrative dashboard")),
        ("professional_portfolio", ("portfolio", "case studies", "professional showcase", "freelance work")),
        ("saas_landing_page", ("saas landing", "software landing", "product launch page", "software as a service")),
        ("business_website", ("business website", "company website", "service business", "agency website", "local business")),
    )
    for template_id, keywords in rules:
        if any(keyword in text for keyword in keywords):
            return template_id
    if re.search(r"another owner|private records|owner-scoped|role-based|login/logout|authenticated|registration assigns", acceptance_text):
        return "customer_portal"
    # Template recommendations may name a supported family in a route label.
    navigation = specification.get("page_navigation") or []
    if isinstance(navigation, list):
        nav = " ".join(str(item.get("label", "")) for item in navigation if isinstance(item, dict)).casefold()
        if "course" in nav or "learn" in nav:
            return "online_course_platform"
        if "portal" in nav or "request" in nav:
            return "customer_portal"
        if "admin" in nav or "dashboard" in nav:
            return "admin_dashboard"
    return "business_website"
