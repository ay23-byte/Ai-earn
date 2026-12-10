"""Editable, deterministic supporting content for advanced product packages.

Generated material is a draft derived from an owner-approved specification. It
never invents academic citations, sales metrics, or verified market claims.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
from typing import Any, Mapping

from .product_design import css_color_variables, design_template_catalog, get_design_template

_EDUCATION_RE = re.compile(
    r"\b(?:course|learning|learn|education|educational|student|lesson|quiz|curriculum|teacher|teaching|school|university|academic|tutor|training)\b",
    re.IGNORECASE,
)


def is_educational_product(*values: Any) -> bool:
    return any(_EDUCATION_RE.search(str(value or "")) for value in values)


def educational_course_payload(
    *,
    title: str,
    description: str,
    target_customer: str,
    problem: str,
    category: str,
    features: list[dict[str, Any]],
    research: Mapping[str, Any] | None = None,
    authoring_method: str = "deterministic_template",
) -> dict[str, Any] | None:
    """Turn approved feature requirements into an editable course outline and assessments."""
    if not is_educational_product(title, description, target_customer, problem, category):
        return None
    normalized_features = [item for item in features if isinstance(item, dict) and item.get("included", True) is not False]
    if not normalized_features:
        normalized_features = [{"name": title, "description": problem or description, "requirements": []}]
    modules: list[dict[str, Any]] = []
    for index, feature in enumerate(normalized_features[:8], start=1):
        name = str(feature.get("name") or f"Module {index}").strip()[:120]
        overview = str(feature.get("description") or "Review the approved module brief and identify an observable outcome.").strip()[:700]
        raw_requirements = feature.get("requirements")
        requirements = [str(item).strip()[:300] for item in raw_requirements[:5] if isinstance(item, str) and item.strip()] if isinstance(raw_requirements, list) else []
        if not requirements:
            requirements = [f"Explain the intended outcome of {name} in the learner's own words."]
        modules.append({
            "module_number": index,
            "title": name,
            "overview": overview,
            "learning_objectives": requirements[:4],
            "requirements": requirements,
            "practice_prompt": f"Apply the approved requirements for {name} to a small, realistic scenario. Record the inputs, decisions, and evidence that would show completion.",
        })
    market = research if isinstance(research, Mapping) else {}
    facts = market.get("verified_facts", [])
    assumptions = market.get("assumptions", [])
    return {
        "enabled": True,
        "title": title[:160],
        "audience": target_customer[:300],
        "description": description[:1000],
        "problem": problem[:800],
        "target_level": "Not specified in the approved brief; instructor review required.",
        "authoring_method": authoring_method[:120],
        "modules": modules,
        "verified_facts": [dict(item) for item in facts[:10] if isinstance(item, Mapping)],
        "assumptions": [str(item)[:300] for item in assumptions[:20] if isinstance(item, str)],
    }


def _csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return out.getvalue().encode("utf-8")


def _course_quiz(module: Mapping[str, Any]) -> dict[str, str]:
    requirement = str((module.get("requirements") or [""])[0])[:280]
    options = [
        requirement,
        "Skip the stated acceptance check and infer missing facts.",
        "Mark the activity complete without reviewing its outcome.",
        "Replace the approved requirement with an unverified external claim.",
    ]
    return {
        "module": str(module.get("title") or "Module"),
        "question": f"Which option best matches the approved learning requirement for {str(module.get('title') or 'this module')[:100]}?",
        "option_a": options[0],
        "option_b": options[1],
        "option_c": options[2],
        "option_d": options[3],
        "correct_option": "A",
        "correct_answer": options[0],
        "explanation": "Option A restates the requirement in the approved product specification. The other options bypass verification or substitute an unverified claim. Review this draft key before teaching.",
    }


def build_course_assets(course: Mapping[str, Any], *, brand_name: str) -> dict[str, bytes]:
    """Return lesson plans, practice, quizzes, answer keys, and fact/assumption provenance."""
    modules = [item for item in course.get("modules", []) if isinstance(item, Mapping)]
    lines = [
        f"# {course.get('title', 'Course')} — Course and Lesson Plan",
        "",
        f"**Brand:** {brand_name}",
        f"**Audience:** {course.get('audience', 'Audience not specified')}",
        f"**Target level:** {course.get('target_level', 'Instructor review required')}",
        "",
        "> Generated course draft: objectives, examples, exercises, quizzes, keys, and explanations need instructor review. The lesson framing is derived from approved product requirements, not a source of academic facts.",
        "",
        "## Course outcomes",
    ]
    for module in modules:
        for objective in module.get("learning_objectives", []):
            lines.append(f"- {objective}")
    lines.extend(["", "## Module and lesson plans"])
    answer_lines = ["# Quiz Answer Key and Explanations", "", "> Draft key derived from the approved product requirements. Validate pedagogical accuracy and accessibility before use.", ""]
    lesson_rows: list[list[Any]] = []
    quiz_rows: list[list[Any]] = []
    for module in modules:
        number = int(module.get("module_number", 0) or 0)
        module_title = str(module.get("title") or f"Module {number}")
        objectives = [str(item) for item in module.get("learning_objectives", []) if isinstance(item, str)]
        requirements = [str(item) for item in module.get("requirements", []) if isinstance(item, str)]
        quiz = _course_quiz(module)
        lines.extend([
            f"### Module {number}: {module_title}",
            "",
            f"**Lesson focus:** {module.get('overview', '')}",
            "",
            "**Learning objectives**",
            *[f"- {item}" for item in objectives],
            "",
            "**Draft lesson sequence (30-minute planning estimate)**",
            "1. 5 min — connect the topic to the learner's current task and state the intended outcome.",
            "2. 8 min — explain the approved brief and model how each requirement can be checked.",
            "3. 10 min — guided practice using the exercise below; ask learners to show their evidence.",
            "4. 5 min — individual retrieval check using the quiz question.",
            "5. 2 min — reflection: name one uncertainty that should be verified before applying the lesson.",
            "",
            "**Concept explanation**",
            f"{module.get('overview', '')} Treat the requirements below as the scope of this lesson. They describe the approved product workflow; they are not independent academic facts.",
            "",
            "**Worked practice prompt**",
            str(module.get("practice_prompt") or "Apply the listed requirements to a bounded scenario and record your evidence."),
            "",
            "**Exercise**",
            f"For a small scenario related to {module_title}, produce a short response that addresses each criterion:",
            *[f"- {item}" for item in requirements],
            "",
            "**Assessment / feedback rubric**",
            "- Complete: addresses every listed requirement and explains the evidence used.",
            "- Developing: addresses some requirements; identify the missing evidence and try again.",
            "- Needs review: relies on a guess or an external claim that has not been checked.",
            "",
            "**Knowledge check**",
            quiz["question"],
            f"A. {quiz['option_a']}",
            f"B. {quiz['option_b']}",
            f"C. {quiz['option_c']}",
            f"D. {quiz['option_d']}",
            "",
        ])
        answer_lines.extend([
            f"## Module {number}: {module_title}",
            f"**Correct option:** {quiz['correct_option']} — {quiz['correct_answer']}",
            f"**Explanation:** {quiz['explanation']}",
            "",
        ])
        lesson_rows.append([
            number, module_title, " | ".join(objectives), 30,
            "5 min connect; 8 min explain/model; 10 min guided practice; 5 min retrieval check; 2 min reflection",
            str(module.get("practice_prompt") or "Apply the approved requirements to a bounded scenario."),
            "Complete if every approved requirement is addressed with reviewable evidence.",
        ])
        quiz_rows.append([
            number, quiz["question"], quiz["option_a"], quiz["option_b"], quiz["option_c"], quiz["option_d"],
            quiz["correct_option"], quiz["correct_answer"], quiz["explanation"],
        ])
    fact_lines = [
        "# Source-Checked Observations, Assumptions, and Content Origin",
        "",
        "## Source-checked observations",
        "A source check records reachability or metadata, not the truth of the underlying claim. Review each source and limitation before presenting a claim as factual.",
        "",
    ]
    facts = [item for item in course.get("verified_facts", []) if isinstance(item, Mapping)]
    if facts:
        for item in facts:
            fact_lines.extend([
                f"- **Observation:** {str(item.get('claim', ''))[:500]}",
                f"  - Source: {str(item.get('source_url', ''))[:2048]}",
                f"  - Checked at (Unix UTC): {item.get('checked_at', 'not recorded')}",
                f"  - Method: {str(item.get('verification_method', ''))[:160]}",
                f"  - Limitation: {str(item.get('limitations', ''))[:500]}",
            ])
    else:
        fact_lines.append("- No source-checked observations were attached to the approved specification.")
    fact_lines.extend(["", "## Assumptions requiring review"])
    assumptions = [str(item) for item in course.get("assumptions", []) if isinstance(item, str)]
    fact_lines.extend([f"- {item}" for item in assumptions] or ["- No assumptions were supplied; do not infer demand, accuracy, or learner outcomes."])
    fact_lines.extend([
        "",
        "## Generated content classification",
        f"- Authoring method: {course.get('authoring_method', 'deterministic_template')}",
        "- Narrative, examples, lesson sequence, exercises, quiz choices, answer keys, and explanations are generated draft content. They are not independently fact-checked.",
        "- No academic references were generated. Add only sources that an instructor has personally checked and is permitted to cite.",
        "- Review learning level, subject-matter accuracy, assessment fairness, accessibility, and copyright before distribution.",
        "",
    ])
    module_rows = [[int(m.get("module_number", 0) or 0), str(m.get("title", "")), str(m.get("overview", "")), " | ".join(str(x) for x in m.get("learning_objectives", []))] for m in modules]
    assets = {
        "deliverables/course/course_outline_and_lesson_plans.md": ("\n".join(lines) + "\n").encode("utf-8"),
        "deliverables/course/answer_key.md": ("\n".join(answer_lines) + "\n").encode("utf-8"),
        "deliverables/course/source_and_assumptions.md": ("\n".join(fact_lines) + "\n").encode("utf-8"),
        "deliverables/course/lesson_plans.csv": _csv_bytes(
            ["Module", "Lesson", "Learning_Objectives", "Draft_Duration_Minutes", "Teaching_Sequence", "Exercise", "Assessment_Rubric"],
            lesson_rows,
        ),
        "deliverables/course/quiz_bank.csv": _csv_bytes(
            ["Module", "Question", "Option_A", "Option_B", "Option_C", "Option_D", "Correct_Option", "Correct_Answer", "Explanation"],
            quiz_rows,
        ),
        "deliverables/course/modules.csv": _csv_bytes(
            ["Module", "Title", "Overview", "Learning_Objectives"], module_rows,
        ),
    }
    return assets


def build_business_kit_assets(
    *,
    title: str,
    description: str,
    target_customer: str,
    problem: str,
    features: list[dict[str, Any]],
    brand_name: str,
    price_paise: int | None = None,
) -> dict[str, bytes]:
    included = [item for item in features if isinstance(item, dict) and item.get("included", True) is not False][:12]
    feature_lines = [f"- {str(item.get('name', ''))}: {str(item.get('description', ''))}" for item in included]
    offer = [
        f"# {title} — Product and Offer Brief",
        "",
        f"**Brand:** {brand_name}",
        f"**Audience:** {target_customer}",
        f"**Problem hypothesis:** {problem}",
        f"**Description:** {description}",
        "",
        "## Included scope from the approved specification",
        *(feature_lines or ["- No included features were supplied."]),
        "",
        "## Commercial review",
        "- Price and willingness-to-pay are owner decisions; no market price is inferred here.",
        f"- Current catalog price (if set): {price_paise if type(price_paise) is int else 'not supplied'} paise.",
        "- Verify payment fees, tax, support cost, refund policy, and delivery commitments independently.",
        "- Avoid promises about earnings, customer results, or market demand unless supported by reviewed evidence.",
        "",
    ]
    rows: list[list[Any]] = [
        ["Product list price", price_paise if type(price_paise) is int else "", "INR paise", "Owner catalog value; not a market recommendation"],
        ["Platform fees", "", "INR paise", "Enter a verified provider fee; blank until checked"],
        ["Refund reserve", "", "INR paise", "Owner-selected planning input"],
        ["Support and delivery cost", "", "INR paise", "Enter reviewed actual or planned costs"],
        ["Net estimate", "", "INR paise", "Calculate only after inputs are supplied; not realized earnings"],
    ]
    launch = [
        f"# {title} — Launch and Delivery Checklist",
        "",
        "## Before distribution",
        "- [ ] Review content accuracy, accessibility, privacy, and the exact approved product scope.",
        "- [ ] Confirm the license, attribution, refund terms, tax handling, and any third-party asset permissions.",
        "- [ ] Open every package file in the target application and verify the editable source files.",
        "- [ ] Replace any sample data with reviewed examples or clearly label it as sample data.",
        "- [ ] Review every marketing statement; remove unsupported performance, earnings, or demand claims.",
        "- [ ] Confirm the version, checksums, and delivery path after the final edit.",
        "",
        "## After distribution",
        "- [ ] Record support questions and distinguish observations from assumptions.",
        "- [ ] Change product version and changelog when content changes.",
        "- [ ] Keep a private backup of source files and the release ZIP.",
        "",
    ]
    operations = [
        f"# {title} — Operating SOP",
        "",
        "1. Start with the approved brief and check its revision hash in the product manifest.",
        "2. Edit the Markdown, CSV, Python, or other editable source rather than editing a final-only preview.",
        "3. Run the format-specific checks and isolated Python security/test profile where supported.",
        "4. Rebuild from the same inputs and compare package checksums to confirm reproducibility.",
        "5. Review the QA report, license and attribution notice before sharing or selling.",
        "6. Increment the product version and update the version history for an intentional release change.",
        "",
        "This SOP is a planning aid; it does not verify compliance or commercial readiness.",
    ]
    return {
        "business_kit/offer_brief.md": ("\n".join(offer) + "\n").encode("utf-8"),
        "business_kit/price_and_cost_inputs.csv": _csv_bytes(["Input", "Value", "Unit", "Notes"], rows),
        "business_kit/launch_checklist.md": ("\n".join(launch) + "\n").encode("utf-8"),
        "business_kit/operating_sop.md": ("\n".join(operations) + "\n").encode("utf-8"),
    }


def build_marketing_assets(
    *,
    title: str,
    description: str,
    target_customer: str,
    features: list[dict[str, Any]],
    brand_name: str,
) -> dict[str, bytes]:
    included = [item for item in features if isinstance(item, dict) and item.get("included", True) is not False][:8]
    feature_lines = [f"- {str(item.get('name', ''))}: {str(item.get('description', ''))}" for item in included]
    short = f"{title}: an editable digital product draft for {target_customer}. Review the contents, scope, and license before use."
    long = [
        f"# {title} — Listing Copy Draft",
        "",
        f"**Brand:** {brand_name}",
        f"**For:** {target_customer}",
        "",
        "## Overview",
        description,
        "",
        "## Included in this draft",
        *(feature_lines or ["- See the product manifest for the shipped files."]),
        "",
        "## Before purchase or use",
        "Review file formats, sample data, system requirements, attribution, and licensing terms. No customer outcome, earning result, or demand level is guaranteed.",
        "",
        "> Promotional copy is machine-generated draft text. Confirm every statement against the final files before publishing.",
        "",
    ]
    social = [
        f"# {title} — Social and Promotion Drafts",
        "",
        "Review and personalize each message. Avoid unsupported customer, revenue, performance, or market claims.",
        "",
        f"1. Introducing {title} — an editable resource for {target_customer}. Review the included files and decide whether it fits your workflow.",
        f"2. A practical starting point: {title}. Explore the outline, templates, and usage notes before adopting it.",
        f"3. Building a repeatable workflow? {title} is a draft toolkit with editable files and a clear review checklist.",
        f"4. Take a closer look at {title}: check its contents, license, and limitations before sharing with a team.",
        f"5. New resource from {brand_name}: {title}. Feedback and corrections are welcome; review the source files before use.",
        "",
    ]
    email = [
        f"# {title} — Three-Message Email Sequence Draft",
        "",
        "## 1. Introduction",
        f"Subject: A new editable resource for {target_customer}",
        "",
        f"Hello,\n\nI prepared {title}, a digital product draft intended to organize the workflow described in its product documentation. Review the contents and licensing terms to see whether it fits your needs.\n\nNo outcome or performance claim is implied.\n\nRegards,\n{brand_name}",
        "",
        "## 2. Contents overview",
        f"Subject: What is inside {title}",
        "",
        "Hello,\n\nThe package includes editable source files, usage notes, a manifest, and a QA report. Please review the file list and any limitations before use.\n\nRegards,\n" + brand_name,
        "",
        "## 3. Follow-up",
        "Subject: Questions about the resource?",
        "",
        "Hello,\n\nIf you reviewed the files, reply with any accessibility, format, or documentation issues. Confirm licensing and support terms before relying on the material.\n\nRegards,\n" + brand_name,
        "",
    ]
    keywords = list(dict.fromkeys(re.findall(r"[A-Za-z0-9]{3,}", f"{title} {target_customer}".lower())))[:12]
    seo = {
        "title": title[:120],
        "description": description[:300],
        "keywords": keywords,
        "status": "draft; keywords are derived from the product title and target audience, not search-volume research",
        "claims_review_required": True,
    }
    return {
        "marketing/short_description.md": (short + "\n").encode("utf-8"),
        "marketing/listing_copy.md": ("\n".join(long)).encode("utf-8"),
        "marketing/social_posts.md": ("\n".join(social)).encode("utf-8"),
        "marketing/email_sequence.md": ("\n".join(email)).encode("utf-8"),
        "marketing/seo_metadata.json": (json.dumps(seo, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    }


def build_brand_assets(*, brand: Mapping[str, str], template_id: str, product_type: str) -> dict[str, bytes]:
    template = get_design_template(template_id)
    catalog = design_template_catalog()
    guidelines = [
        f"# {brand['brand_name']} — Brand and Design Notes",
        "",
        f"**Product format:** {product_type}",
        f"**Selected template:** {template['name']} (`{template_id}`) — {template['description']}",
        f"**Creator / attribution:** {brand['creator_name']}",
        f"**Tagline draft:** {brand['tagline']}",
        f"**Primary color:** {brand['primary_color']}",
        f"**Accent color:** {brand['accent_color']}",
        "",
        "## Available design templates",
        *[f"- `{item['id']}` — {item['name']}: {item['description']}" for item in catalog],
        "",
        "Color swatches and preview assets are included under `design/`. The selected brand colors are applied consistently to the cover, preview, workbook, and generated web stylesheet where supported.",
        "",
    ]
    tokens = {
        "template_id": template_id,
        "template": template,
        "brand": dict(brand),
        "css_variables": css_color_variables(template_id, dict(brand)),
    }
    return {
        "brand/brand_guidelines.md": ("\n".join(guidelines) + "\n").encode("utf-8"),
        "design/templates.json": (json.dumps(catalog, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8"),
        "design/brand_tokens.json": (json.dumps(tokens, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8"),
    }


def build_product_documentation(
    *,
    title: str,
    description: str,
    product_type: str,
    brand: Mapping[str, str],
    template_id: str,
    main_name: str,
    course_enabled: bool,
    content_origin: str,
) -> dict[str, bytes]:
    docs = [
        f"# {title} — Product Documentation",
        "",
        f"**Version:** generated from the linked product record\n**Format:** {product_type}\n**Brand:** {brand['brand_name']}\n**Design template:** {template_id}",
        "",
        "## Purpose and scope",
        description,
        "",
        "## Start here",
        f"1. Read `README.md` and `USAGE.md`.\n2. Open `{main_name}` in a compatible editor or viewer.\n3. Review the editable sources and replace or approve sample values.\n4. Check `MANIFEST.json`, `VERSION_HISTORY.json`, and `QA_REPORT.md` before distribution.",
        "",
        "## Content origin and verification",
        f"- Specification/content origin: {content_origin}",
        "- AI/template-generated prose, examples, and promotional drafts are not independently verified facts.",
        "- Source-checked observations and their limitations, when present, are recorded separately in `deliverables/course/source_and_assumptions.md` or the approved specification.",
        "- No academic references are fabricated. Add only citations an owner or instructor has checked and is permitted to use.",
        "",
        "## Quality and safety limits",
        "- QA checks file structure, format constraints, static source properties, manifest hashes, and supported isolated tests; it does not certify factual correctness, legal compliance, accessibility for every user, market demand, or commercial suitability.",
        "- Python security and test execution is performed only through the isolated QA profile. If the OS sandbox is unavailable, the report must show that result as unverified.",
        "- Rebuild after changing a file, increment the version, update the changelog, and rerun QA before export.",
        "",
        "## Accessibility and human review",
        "Use accessible headings, readable contrast, descriptive links, keyboard-operable source applications, and a human review of the final exported files. Check PDF reading order in a suitable reader.",
        "",
        f"Educational course assets included: {'yes' if course_enabled else 'not detected from the approved brief'}.",
        "",
    ]
    attribution = [
        f"# {title} — Attribution and Licensing",
        "",
        f"**Creator field:** {brand['creator_name']}",
        f"**Brand:** {brand['brand_name']}",
        "**Factory attribution:** Generated by the Earn OS Digital Product Factory from an owner-approved specification.",
        "",
        "## Licensing notice",
        brand["license_note"],
        "",
        "No license is inferred for third-party names, marks, source material, software, or linked references. Review permissions and add required notices before distribution. This generated notice is not legal advice.",
        "",
        "## Source and content attribution",
        f"- Owner-approved specification: {content_origin}",
        "- Generated narrative, lessons, exercises, answer keys, marketing copy, and examples are drafts and should be attributed/reviewed according to the creator's policy.",
        "- Source-checked observations are listed separately with URLs, timestamps, methods, and limitations; reachability does not establish truth.",
        "- No academic bibliography is synthesized. Cite only sources actually reviewed by the responsible author.",
        "",
    ]
    return {
        "documentation/PRODUCT_DOCUMENTATION.md": ("\n".join(docs) + "\n").encode("utf-8"),
        "ATTRIBUTION.md": ("\n".join(attribution) + "\n").encode("utf-8"),
        "LICENSE": (brand["license_note"].strip() + "\n\nSee ATTRIBUTION.md for attribution boundaries and third-party content limits.\n").encode("utf-8"),
    }


def build_preview_html(
    *,
    title: str,
    description: str,
    brand: Mapping[str, str],
    template_id: str,
    product_type: str,
    course_enabled: bool,
    output_names: list[str],
) -> bytes:
    """Create a self-contained, script-free preview page with no remote assets."""
    template = get_design_template(template_id)
    safe_outputs = "".join(f"<li>{html.escape(name, quote=True)}</li>" for name in output_names[:24])
    course_badge = "<span class=\"badge\">Course assets included</span>" if course_enabled else ""
    page = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src 'none'; script-src 'none'; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'">
<title>{html.escape(title, quote=True)} — product preview</title>
<style>
:root{{--primary:{brand['primary_color']};--accent:{brand['accent_color']};--primary-text:{css_color_variables(template_id, dict(brand))['--brand-text']};--accent-text:{css_color_variables(template_id, dict(brand))['--accent-text']};--paper:{template['paper']};--ink:{template['ink']};--surface:{template['surface']}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 system-ui,sans-serif}}
main{{max-width:860px;margin:4vh auto;padding:clamp(1rem,4vw,3rem)}}.cover{{padding:clamp(1.5rem,5vw,3rem);border-radius:1.25rem;background:var(--surface);border:2px solid var(--primary);box-shadow:0 14px 40px #0f172a18}}
.brand{{display:inline-block;padding:.25rem .6rem;border:1px solid var(--ink);border-radius:.35rem;background:var(--primary);color:var(--primary-text);font-weight:800;letter-spacing:.08em;text-transform:uppercase}}h1{{font-size:clamp(2rem,6vw,3.7rem);line-height:1.08;margin:.6rem 0}}.accent{{color:var(--ink)}}.badge{{display:inline-block;margin:.4rem .4rem .4rem 0;padding:.3rem .7rem;border-radius:999px;background:var(--accent);color:var(--accent-text)}}li{{margin:.25rem 0}}.notice{{padding:1rem;border-left:4px solid var(--accent);background:var(--paper)}}
</style>
</head>
<body><main><article class="cover"><div class="brand">{html.escape(brand['brand_name'], quote=True)}</div>
<p class="accent">{html.escape(template['name'], quote=True)} · {html.escape(product_type.replace('_', ' '), quote=True)}</p>
<h1>{html.escape(title, quote=True)}</h1><p>{html.escape(brand['tagline'], quote=True)}</p>
<p>{html.escape(description[:1200], quote=True)}</p>{course_badge}
<h2>Package preview</h2><ul>{safe_outputs}</ul>
<p class="notice">Preview only. Generated text and promotional content require owner review. Check the QA report, attribution, and license before export.</p>
</article></main></body></html>'''
    return page.encode("utf-8")


def build_ebook_source_markdown(title: str, spec: Mapping[str, Any], *, brand_name: str) -> bytes:
    """Create an editable Markdown companion for the generated PDF publication."""
    lines = [
        f"# {title} — Editable source",
        "",
        f"**Brand:** {brand_name}",
        f"**Audience:** {str(spec.get('target_customer') or 'Not specified')[:500]}",
        f"**Problem hypothesis:** {str(spec.get('problem') or 'Review the approved product specification.')[:600]}",
        "",
        "> This Markdown source is editable. Generated explanations and examples are draft content; source reachability does not independently verify factual claims.",
        "",
    ]
    chapters = spec.get("chapters", [])
    if isinstance(chapters, list):
        for index, chapter in enumerate(chapters[:12], start=1):
            if isinstance(chapter, Mapping):
                heading = str(chapter.get("heading") or f"Chapter {index}")[:160]
                body = str(chapter.get("body") or "")[:8000]
            else:
                heading, body = f"Chapter {index}", str(chapter)[:8000]
            lines.extend([f"## {heading}", "", body, ""])
    course = spec.get("course")
    if isinstance(course, Mapping) and course.get("enabled"):
        lines.extend(["## Course and lesson material", ""])
        for module in course.get("modules", [])[:8]:
            if not isinstance(module, Mapping):
                continue
            lines.extend([
                f"### Module {module.get('module_number', '')}: {str(module.get('title') or 'Lesson')[:160]}",
                "",
                str(module.get("overview") or ""),
                "",
                "**Learning objectives**",
                *[f"- {str(item)[:300]}" for item in module.get("learning_objectives", [])[:4]],
                "",
                "**Exercise**",
                str(module.get("practice_prompt") or "Apply the approved requirements and record evidence."),
                "",
            ])
        lines.extend([
            "Quiz bank, answer keys, explanations, lesson-plan CSV, and source/assumption notes are in `deliverables/course/`.",
            "",
        ])
    research = spec.get("research") if isinstance(spec.get("research"), Mapping) else {}
    facts = research.get("verified_facts", []) if isinstance(research, Mapping) else []
    assumptions = research.get("assumptions", []) if isinstance(research, Mapping) else []
    lines.extend(["## Sources, assumptions, and licensing", ""])
    if isinstance(facts, list) and facts:
        lines.append("### Source-checked observations (not independent proof of claims)")
        for fact in facts[:10]:
            if not isinstance(fact, Mapping):
                continue
            lines.extend([
                f"- Observation: {str(fact.get('claim') or '')[:400]}",
                f"  - Source: {str(fact.get('source_url') or '')[:300]}",
                f"  - Checked at (Unix UTC): {fact.get('checked_at', 'not recorded')}",
                f"  - Method: {str(fact.get('verification_method') or '')[:160]}",
                f"  - Limitation: {str(fact.get('limitations') or '')[:300]}",
            ])
    else:
        lines.append("- No source-checked observations were attached to the approved specification.")
    lines.extend(["", "### Assumptions requiring review"])
    lines.extend([f"- {str(item)[:300]}" for item in assumptions[:12] if isinstance(item, str)] or ["- No assumptions were supplied."])
    lines.extend([
        "",
        f"Content origin: {str(spec.get('content_origin') or 'Deterministic template expansion of the owner-approved specification.')[:400]}",
        "No academic citations are generated by default. Add only sources a responsible author has reviewed and is permitted to cite.",
        "Generated examples and explanations are draft material; subject-matter review is required before teaching or publication.",
        "Review `ATTRIBUTION.md` and `LICENSE` before distribution.",
        "",
        "## Release and accessibility checklist",
        "- [ ] Reopen the PDF in a reader and inspect text order, wrapping, contrast, metadata, and page numbering.",
        "- [ ] Edit this Markdown source and regenerate the PDF for intentional content changes.",
        "- [ ] Confirm lesson keys, calculations, factual statements, source permissions, and attribution.",
        "- [ ] Verify the approved revision hash, ZIP integrity, manifest, version history, and QA report.",
        "- [ ] Increment the version and update the changelog when preparing a new release.",
        "",
    ])
    return ("\n".join(lines) + "\n").encode("utf-8")


def build_qa_artifacts(
    *,
    product_type: str,
    format_checks: Mapping[str, Any],
    source_editable: bool,
    license_present: bool,
    preview_present: bool,
    python_isolation_note: str = "",
) -> dict[str, bytes]:
    """Package a deterministic preflight QA report; final QA stays in the authenticated job report."""
    checks = [
        {"id": "format_validation", "status": "passed" if bool(format_checks) else "failed", "evidence": "Format-specific checks are recorded in format_checks."},
        {"id": "editable_sources", "status": "passed" if source_editable else "failed", "evidence": "At least one editable source or template companion is included."},
        {"id": "license_and_attribution", "status": "passed" if license_present else "failed", "evidence": "A license notice and attribution boundaries are included; owner review remains required."},
        {"id": "preview_asset", "status": "passed" if preview_present else "failed", "evidence": "A static preview is included before package export."},
        {"id": "integrity_manifest", "status": "verified_by_enclosing_manifest", "evidence": "The final deterministic archive includes MANIFEST.json checksums."},
    ]
    if product_type == "python_tool":
        checks.append({"id": "python_isolated_execution", "status": "reported_by_final_qa", "evidence": python_isolation_note or "Final QA reports the isolated test result; generated code is not executed during package assembly."})
    limitations = [
        "AI/template-generated content needs subject-matter and editorial review.",
        "Source reachability is not proof that a claim is true.",
        "Final archive checks, revision binding, and isolated-code results are available in the authenticated Product QA Studio report.",
    ]
    report = {
        "report_schema_version": 1,
        "scope": "Deterministic package assembly preflight; not a final human, factual, legal, or commercial certification.",
        "product_type": product_type,
        "checks": checks,
        "format_checks": dict(format_checks),
        "limitations": limitations,
    }
    report_json = (json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8")
    lines = [
        "# Package Preflight QA Report",
        "",
        f"**Product format:** {product_type}",
        f"**Scope:** {report['scope']}",
        "",
        "## Checks",
        *[f"- `{item['id']}` — **{item['status']}**: {item['evidence']}" for item in checks],
        "",
        "## Format checks",
        "```json",
        json.dumps(dict(format_checks), ensure_ascii=True, sort_keys=True, indent=2),
        "```",
        "",
        "## Limitations",
        *[f"- {item}" for item in limitations],
        "",
    ]
    return {
        "QA_REPORT.json": report_json,
        "QA_REPORT.md": ("\n".join(lines)).encode("utf-8"),
    }
