"""AI Digital Product Factory & Quality Assurance Pipeline (Phase E).

Generates real, valid, downloadable deliverables in pure Python 3.11 stdlib:
  - pdf_ebook        : Multi-page PDF 1.4 (cover, TOC, chapters, page numbers, metadata)
  - spreadsheet_xlsx : Valid OOXML .xlsx with real Excel formulas (SUM/AVERAGE/IF) & [SAMPLE] rows
  - notion_template  : Notion-compatible Markdown + CSV database + usage instructions
  - python_tool      : Installable Python package + CLI + unit tests (AST-validated, never auto-run)
  - website_asset    : Responsive HTML/CSS/JS template + SVG preview + link validation

Every completed job undergoes automated Quality Assurance (ZIP reopen/testzip,
format validation, formula/AST checks, secret scanning, broken-link checks,
README/LICENSE/CHANGELOG/VERSION verification) and produces an owner-scoped
downloadable ZIP package stored privately on disk and registered in
`product_files` / `product_deliverables`.
"""

from __future__ import annotations

from contextlib import contextmanager
import ast
import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import threading
import tomllib
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .auth import AccessDenied, AuthService
from .app_generator import ApplicationGenerator
from .product_workspace import ProductDeliverables, ProductFiles, ProductVersions
from .products import Products
from .product_specification_model import (
    ProductSpecification,
    ProductSpecificationValidationError,
    legacy_revision_hash,
    revision_hash,
    validate_specification,
)
from .product_qa import (
    add_repair_to_report,
    apply_safe_repair,
    build_package,
    extract_package_files,
    run_product_qa,
    update_browser_checks,
    qa_report_valid_for_approval,
)
from .product_content import (
    build_brand_assets,
    build_business_kit_assets,
    build_course_assets,
    build_ebook_source_markdown,
    build_marketing_assets,
    build_preview_html,
    build_product_documentation,
    build_qa_artifacts,
    educational_course_payload,
    is_educational_product,
)
from .product_design import (
    default_design_template,
    get_design_template,
    normalize_brand_identity,
    css_color_variables,
    contrast_text_color,
)
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.artifact_store import ArtifactStore, ArtifactStoreError, LocalArtifactStore
from .storage.backend import schema_version

_PRODUCT_TYPES = frozenset({
    "pdf_ebook",
    "spreadsheet_xlsx",
    "notion_template",
    "python_tool",
    "website_asset",
})
_STAGES = frozenset({
    "idea",
    "researched",
    "validated",
    "generation_queued",
    "generating",
    "generated",
    "quality_review",
    "approved",
    "ready_to_sell",
    "listing_draft",
    "published",
    "archived",
    "failed",
})
_MAX_PACKAGE_BYTES = 10 * 1024 * 1024  # 10 MB cap
_MAX_FACTORY_SPEC_BYTES = 8000
_MAX_JOB_ATTEMPTS = 5
_FACTORY_JOB_LEASE_SECONDS = 120
_FACTORY_JOB_HEARTBEAT_INTERVAL_SECONDS = 30.0
_SECRET_PATTERNS = (
    re.compile(r"BEGIN\s+PRIVATE\s+KEY"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
)
_PLACEHOLDER_LEAK_RE = re.compile(r"\b(?:TODO|FIXME|TBD|XXX|LOREM\s+IPSUM|PLACEHOLDER_)\b", re.IGNORECASE)


class ProductFactoryError(Exception):
    """A factory operation was refused or could not proceed."""


class FitGateRefusal(ProductFactoryError):
    """Generation refused because the disclosed fit is not validly acknowledged.

    Carries a stable ``code`` so the refusal is distinguishable from any generic
    factory validation error (FR-023), and so the API can surface it without
    matching on message text.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code

    """Invalid specification, QA failure, or unsafe path."""


def _artifacts_root() -> Path:
    return LocalArtifactStore().root_dir()


def _safe_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    return (slug[:40] or "digital_product")


def _pdf_escape(text: str) -> str:
    # PDF literal strings must not let untrusted metadata introduce operators or
    # line breaks. Unsupported glyphs fall back to the standard font's encoding.
    safe = "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in str(text))
    ascii_text = safe.encode("latin-1", "replace").decode("latin-1")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf_ebook(title: str, spec: dict[str, Any]) -> bytes:
    """Build a branded, paginated PDF while preserving an editable Markdown source."""
    from .product_design import get_design_template, normalize_brand_identity

    template_id = str(spec.get("design_template") or "editorial")
    try:
        theme = get_design_template(template_id)
        brand = normalize_brand_identity(spec.get("brand_identity"), product_title=title, template_id=template_id)
    except ValueError as exc:
        raise ProductFactoryError(str(exc)) from exc
    subtitle = str(spec.get("target_customer") or "Independent Operators & Teams")[:240]
    problem = str(spec.get("problem") or "Structured operational workflow and monetization playbook")[:600]
    focus = str(spec.get("focus") or title)[:180]
    version = str(spec.get("version") or "1.0.0")[:40]

    raw_chapters = spec.get("chapters")
    chapters = [item for item in raw_chapters[:12] if isinstance(item, (dict, str))] if isinstance(raw_chapters, list) else []
    if not chapters:
        chapters = [
            {
                "heading": "1. Define the outcome and audience",
                "body": f"Audience: {subtitle}\n\nProblem hypothesis: {problem}\n\nStart by describing the current workflow, the intended outcome, and the limits of this guide. Treat untested assumptions as questions to investigate rather than established facts.\n\nAction: write one observable completion condition and name the person who will review it.",
            },
            {
                "heading": "2. Prepare a repeatable workflow",
                "body": f"Use {focus} as a structured starting point.\n\n1. Gather only the inputs needed for the task.\n2. Record decisions and unresolved questions.\n3. Follow the approved steps in order.\n4. Check the output against its acceptance criteria.\n5. Save the editable source and record any change for the next version.",
            },
            {
                "heading": "3. Practice, review, and improve",
                "body": "Run a small, low-risk practice task before using the workflow on important work. Note where instructions were unclear, which inputs were missing, and what evidence shows completion.\n\nReview the results with a peer or subject-matter reviewer. Change one thing at a time, then rerun the checks so that the effect of each change is visible.",
            },
        ]

    sections: list[tuple[str, str]] = []
    for index, chapter in enumerate(chapters, start=1):
        if isinstance(chapter, dict):
            heading = str(chapter.get("heading") or f"Chapter {index}")[:140]
            body = str(chapter.get("body") or "")
        else:
            heading = f"Chapter {index}"
            body = str(chapter)
        if body.strip():
            sections.append((heading, body))

    course = spec.get("course") if isinstance(spec.get("course"), dict) else None
    if course and course.get("enabled"):
        learning_lines = [
            f"Course: {str(course.get('title') or title)[:160]}",
            f"Audience: {str(course.get('audience') or subtitle)[:240]}",
            f"Target level: {str(course.get('target_level') or 'Instructor review required')[:160]}",
            "",
            "Generated lesson plans, examples, exercises, quiz items, answer keys, and explanations are draft content. Review subject-matter accuracy before teaching.",
        ]
        for module in course.get("modules", [])[:8]:
            if not isinstance(module, dict):
                continue
            learning_lines.extend([
                "",
                f"Module {module.get('module_number', '')}: {str(module.get('title') or 'Lesson')[:120]}",
                str(module.get("overview") or ""),
                "Learning objectives:",
                *["- " + str(item)[:300] for item in module.get("learning_objectives", [])[:4]],
                "Exercise: " + str(module.get("practice_prompt") or "Apply the approved requirements and record evidence.")[:500],
                "Answer-key basis: a complete response addresses the approved module requirements; review the editable course answer key before use.",
            ])
        sections.append(("Course outline, lesson plans, and exercises", "\n".join(learning_lines)))

        quiz_lines = ["All quiz questions and answer explanations are generated drafts based on the approved requirements."]
        for module in course.get("modules", [])[:8]:
            if not isinstance(module, dict):
                continue
            requirement = str((module.get("requirements") or ["Review the approved learning objective."])[0])[:300]
            quiz_lines.extend([
                "",
                f"Question for {str(module.get('title') or 'module')[:120]}: Which option best matches the approved learning requirement?",
                "A. " + requirement,
                "B. Skip the stated acceptance check and infer missing facts.",
                "C. Mark the activity complete without reviewing its outcome.",
                "D. Replace the approved requirement with an unverified external claim.",
                "Answer: A. Explanation: A restates the approved requirement. Validate this draft key before teaching.",
            ])
        sections.append(("Knowledge checks, answer keys, and explanations", "\n".join(quiz_lines)))

    sections.append((
        "Publishing, quality checks, and reproducible releases",
        "Before sharing, reopen the editable source and exported file, check headings and reading order, validate every calculation or lesson key, and review links and accessibility. Keep the approved source specification with its revision hash. Rebuild from the same inputs and compare the manifest checksums; intentional edits require a new product version and a concise changelog entry. A passing structural check does not establish factual accuracy, legal compliance, or commercial readiness.\n\nRelease checklist:\n- Confirm the exact approved specification revision in the manifest.\n- Review factual statements, generated examples, attribution, and third-party permissions.\n- Check the PDF in a reader, and retain the Markdown source for edits.\n- Verify the package ZIP, checksums, preview, and QA report before distribution."
    ))

    research = spec.get("research") if isinstance(spec.get("research"), dict) else {}
    facts = research.get("verified_facts", []) if isinstance(research, dict) else []
    assumptions = research.get("assumptions", []) if isinstance(research, dict) else []
    evidence_lines = [
        "Source checks can confirm reachability or metadata; they do not prove a claim is true.",
        "",
        "Source-checked observations:",
    ]
    if isinstance(facts, list) and facts:
        for fact in facts[:10]:
            if not isinstance(fact, dict):
                continue
            evidence_lines.extend([
                f"- Observation: {str(fact.get('claim') or '')[:400]}",
                f"  Source: {str(fact.get('source_url') or '')[:300]}",
                f"  Limitation: {str(fact.get('limitations') or '')[:300]}",
            ])
    else:
        evidence_lines.append("- No source-checked observations were attached to the approved specification.")
    evidence_lines.extend(["", "Assumptions to review:"])
    evidence_lines.extend(["- " + str(item)[:300] for item in assumptions[:12] if isinstance(item, str)] or ["- No verified market or academic claims are supplied."])
    evidence_lines.extend([
        "",
        "No academic references were generated. Add only citations that a responsible author has reviewed and is permitted to use.",
        "",
        "Attribution: generated by the Earn OS Product Factory from an owner-approved specification. Generated explanations and examples are not independent factual research.",
        f"License review: {brand['license_note']}",
    ])
    sections.append(("Sources, assumptions, attribution, and licensing", "\n".join(evidence_lines)))

    def body_lines(body: str) -> list[str]:
        result: list[str] = []
        for raw in body.splitlines():
            line = raw.rstrip()
            if not line:
                result.append("")
                continue
            result.extend(_wrap_lines(line, width=88))
        return result or ["Review the approved specification and complete the suggested exercise."]

    pages: list[dict[str, Any]] = [
        {"kind": "cover", "heading": title, "lines": [brand["tagline"], f"A practical guide for {subtitle}", "", f"Focus: {problem}", "", f"Version {version} · {theme['name']} template", f"Prepared by {brand['creator_name']}", "", "Generated draft. Review facts, accessibility, and licensing before distribution."]}
    ]
    toc_rows: list[tuple[str, int]] = []
    # Page 2 is the table of contents; remember the start page for each section.
    current_page = 3
    body_capacity = 36
    for heading, body in sections:
        lines = body_lines(body)
        chunks = [lines[i:i + body_capacity] for i in range(0, len(lines), body_capacity)] or [[]]
        toc_rows.append((heading, current_page))
        for chunk_index, chunk in enumerate(chunks):
            page_heading = heading if chunk_index == 0 else f"{heading} (continued)"
            pages.append({"kind": "content", "heading": page_heading, "lines": chunk})
            current_page += 1

    toc_lines = [
        wrapped
        for index, (heading, page_no) in enumerate(toc_rows)
        for wrapped in _wrap_lines(f"{index + 1:02d}. {heading} — page {page_no}", width=76)
    ]
    pages.insert(1, {"kind": "contents", "heading": "Contents", "lines": toc_lines})
    total_pages = len(pages)
    primary = brand["primary_color"]
    accent = brand["accent_color"]
    primary_text = contrast_text_color(primary)
    paper = theme["paper"]

    def rgb(hex_color: str) -> tuple[float, float, float]:
        value = hex_color.lstrip("#")
        return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]

    def render_page(page: dict[str, Any], page_number: int) -> bytes:
        pr, pg, pb = rgb(primary)
        ar, ag, ab = rgb(accent)
        tr, tg, tb = rgb(primary_text)
        ir, ig, ib = rgb(theme["ink"])
        br, bg, bb = rgb(paper)
        commands = ["q", f"{br:.3f} {bg:.3f} {bb:.3f} rg", "0 0 612 792 re f", "Q"]
        if page["kind"] == "cover":
            commands.extend(["q", f"{pr:.3f} {pg:.3f} {pb:.3f} rg", "0 548 612 244 re f", "Q"])
            commands.extend(["q", f"{ar:.3f} {ag:.3f} {ab:.3f} rg", "58 520 112 6 re f", "Q"])
            y = 690
            for line in _wrap_lines(str(page["heading"]), width=34)[:4]:
                commands.extend(["BT", "/F2 24 Tf", f"{tr:.3f} {tg:.3f} {tb:.3f} rg", f"1 0 0 1 58 {y} Tm", f"({_pdf_escape(line)}) Tj", "ET"])
                y -= 36
            y = 478
            for index, raw_line in enumerate(page["lines"]):
                if not raw_line:
                    y -= 10
                    continue
                size = 13 if index < 2 else 10
                for wrapped in _wrap_lines(str(raw_line), width=76):
                    commands.extend(["BT", f"/F1 {size} Tf", f"{ir:.3f} {ig:.3f} {ib:.3f} rg", f"1 0 0 1 60 {y} Tm", f"({_pdf_escape(wrapped)}) Tj", "ET"])
                    y -= 24 if index < 2 else 18
        else:
            commands.extend(["q", f"{pr:.3f} {pg:.3f} {pb:.3f} rg", "0 754 612 38 re f", "Q"])
            commands.extend(["BT", "/F1 9 Tf", f"{tr:.3f} {tg:.3f} {tb:.3f} rg", "1 0 0 1 54 770 Tm", f"({_pdf_escape(brand['brand_name'][:90])}) Tj", "ET"])
            heading_lines = _wrap_lines(str(page["heading"]), width=62)[:2]
            for heading_index, heading_line in enumerate(heading_lines):
                heading_y = 716 - heading_index * 18
                commands.extend(["BT", "/F2 16 Tf", f"{ir:.3f} {ig:.3f} {ib:.3f} rg", f"1 0 0 1 54 {heading_y} Tm", f"({_pdf_escape(heading_line)}) Tj", "ET"])
            underline_y = 700 - (len(heading_lines) - 1) * 18
            commands.extend(["q", f"{ar:.3f} {ag:.3f} {ab:.3f} rg", f"54 {underline_y} 72 3 re f", "Q"])
            y = underline_y - 22
            for line in page["lines"]:
                if not line:
                    y -= 9
                    continue
                if line.startswith(("- ", "* ")):
                    x, rendered = 68, "• " + line[2:]
                else:
                    x, rendered = 58, line
                for wrapped in _wrap_lines(rendered, width=82):
                    commands.extend(["BT", "/F1 9 Tf", f"{ir:.3f} {ig:.3f} {ib:.3f} rg", f"1 0 0 1 {x} {y} Tm", f"({_pdf_escape(wrapped)}) Tj", "ET"])
                    y -= 15
        footer = f"{brand['brand_name']} | Version {version} | Page {page_number} of {total_pages}"
        commands.extend(["BT", "/F1 8 Tf", f"{ir:.3f} {ig:.3f} {ib:.3f} rg", "1 0 0 1 54 28 Tm", f"({_pdf_escape(footer)}) Tj", "ET"])
        return "\n".join(commands).encode("latin-1", "replace")

    content_streams = [render_page(page, index) for index, page in enumerate(pages, start=1)]
    objects: list[bytes] = []
    page_ids: list[int] = []
    page_objects: list[tuple[int, bytes, int, bytes]] = []
    next_id = 6
    for stream in content_streams:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        content_obj = f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        page_obj = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        page_objects.append((page_id, page_obj, content_id, content_obj))
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects.extend([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
        f"<< /Title ({_pdf_escape(title)}) /Author ({_pdf_escape(brand['creator_name'])}) /Subject ({_pdf_escape(subtitle)}) >>".encode("ascii"),
    ])
    for _page_id, page_obj, _content_id, content_obj in page_objects:
        objects.extend([page_obj, content_obj])
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for obj_id, obj_bytes in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{obj_id} 0 obj\n".encode("ascii"))
        out.write(obj_bytes)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets[1:]:
        out.write(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return out.getvalue()

def _wrap_lines(text: str, *, width: int = 82) -> list[str]:
    lines: list[str] = []
    for para in (text or "").splitlines() or [""]:
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = ""
        for word in words:
            pieces = [word[index:index + width] for index in range(0, len(word), width)] or [word]
            for piece in pieces:
                if cur and len(cur) + 1 + len(piece) <= width:
                    cur += " " + piece
                else:
                    if cur:
                        lines.append(cur)
                    cur = piece
        if cur:
            lines.append(cur)
    return lines


def _render_pdf_page_stream(items: list[tuple[str, int, int, int, str]], *, page_num: int, total_pages: int) -> str:
    cmds = ["BT"]
    for font, size, x, y, txt in items:
        cmds.append(f"/{font} {size} Tf")
        cmds.append(f"1 0 0 1 {x} {y} Tm")
        cmds.append(f"({_pdf_escape(txt)}) Tj")
    cmds.append("/F1 9 Tf")
    cmds.append("1 0 0 1 60 36 Tm")
    cmds.append(f"(Page {page_num} of {total_pages}) Tj")
    cmds.append("ET")
    return "\n".join(cmds)


def validate_pdf_bytes(pdf_bytes: bytes) -> dict[str, Any]:
    if not isinstance(pdf_bytes, bytes) or not pdf_bytes.startswith(b"%PDF-1.4") or b"%%EOF" not in pdf_bytes[-64:]:
        raise ProductFactoryError("Invalid PDF header or EOF trailer.")
    pages_match = re.search(rb"/Type\s*/Pages\b[^>]*?/Count\s+(\d+)", pdf_bytes)
    if not pages_match:
        raise ProductFactoryError("PDF missing /Pages /Count.")
    page_count = int(pages_match.group(1))
    page_objects = re.findall(rb"/Type\s*/Page\b", pdf_bytes)
    if page_count < 1 or len(page_objects) != page_count:
        raise ProductFactoryError("PDF page tree count does not match its page objects.")
    startxref_match = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", pdf_bytes)
    if not startxref_match:
        raise ProductFactoryError("PDF is missing a valid startxref trailer.")
    xref_offset = int(startxref_match.group(1))
    if xref_offset < 0 or xref_offset >= len(pdf_bytes) or not pdf_bytes[xref_offset:].startswith(b"xref\n"):
        raise ProductFactoryError("PDF xref pointer is invalid.")
    xref_match = re.match(rb"xref\n0\s+(\d+)\n0000000000 65535 f\s\n", pdf_bytes[xref_offset:])
    if not xref_match:
        raise ProductFactoryError("PDF xref table is malformed.")
    object_count = int(xref_match.group(1))
    entries_start = xref_offset + xref_match.end()
    entries = re.findall(rb"(\d{10}) 00000 n\s\n", pdf_bytes[entries_start:])
    if len(entries) != object_count - 1:
        raise ProductFactoryError("PDF xref entry count does not match the trailer.")
    for object_number, raw_offset in enumerate(entries, start=1):
        object_offset = int(raw_offset)
        if not pdf_bytes[object_offset:].startswith(f"{object_number} 0 obj\n".encode("ascii")):
            raise ProductFactoryError("PDF xref table points to an invalid object offset.")
    return {"valid": True, "page_count": page_count, "object_count": object_count, "bytes": len(pdf_bytes)}


def _xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )



def _build_course_tracker_xlsx(
    title: str,
    *,
    theme: Mapping[str, str],
    brand: Mapping[str, str],
    course: Mapping[str, Any],
) -> bytes:
    """Build an editable lesson tracker with reviewable formulas and input controls."""
    shared_strings: list[str] = []
    string_ids: dict[str, int] = {}

    def string_id(value: Any) -> int:
        text = str(value)
        if text not in string_ids:
            string_ids[text] = len(shared_strings)
            shared_strings.append(text)
        return string_ids[text]

    def string_cell(column: str, row: int, value: Any, *, style: int = 0) -> str:
        return f'<c r="{column}{row}" t="s" s="{style}"><v>{string_id(value)}</v></c>'

    def formula_cell(column: str, row: int, formula: str, cached: Any) -> str:
        return f'<c r="{column}{row}"><f>{_xml_escape(formula)}</f><v>{cached}</v></c>'

    modules = [item for item in course.get("modules", []) if isinstance(item, Mapping)][:8]
    if not modules:
        modules = [{
            "module_number": 1,
            "title": str(course.get("title") or title),
            "overview": str(course.get("description") or "Review the course outline."),
            "learning_objectives": ["Review the approved learning objectives and record evidence."],
        }]
    headers = ["Module", "Lesson focus", "Learning objective", "Status", "Study minutes", "Confidence (1–5)", "Evidence / reflection", "Completed (formula)"]
    course_title_cell = string_cell("A", 1, f"{brand['brand_name']} — {title} Course Tracker", style=1)
    rows = [f'<row r="1">{course_title_cell}</row>']
    header_cells = "".join(string_cell(chr(65 + index), 2, heading, style=2) for index, heading in enumerate(headers))
    rows.append(f'<row r="2">{header_cells}</row>')
    for row_number, module in enumerate(modules, start=3):
        objectives = [str(item)[:240] for item in module.get("learning_objectives", []) if isinstance(item, str)]
        if not objectives:
            objectives = ["Review the approved learning objective and record evidence."]
        lesson = str(module.get("title") or f"Module {row_number - 2}")[:160]
        focus = str(module.get("overview") or "Review the approved lesson brief.")[:260]
        formula = f'IF(D{row_number}="Complete",1,0)'
        rows.append(
            f'<row r="{row_number}">'
            + string_cell("A", row_number, lesson)
            + string_cell("B", row_number, focus)
            + string_cell("C", row_number, objectives[0])
            + string_cell("D", row_number, "Not started")
            + f'<c r="E{row_number}"><v>0</v></c>'
            + f'<c r="F{row_number}"><v>1</v></c>'
            + string_cell("G", row_number, "[SAMPLE] Add reviewable evidence")
            + formula_cell("H", row_number, formula, 0)
            + '</row>'
        )
    last_row = 2 + len(modules)
    summary_title_cell = string_cell("A", 1, f"{title} — Course Progress Summary", style=1)
    summary_header_cells = string_cell("A", 2, "Measure", style=2) + string_cell("B", 2, "Value", style=2)
    total_lessons_formula = f"COUNTA(Lesson_Tracker!A3:A{last_row})"
    completed_lessons_formula = f'COUNTIF(Lesson_Tracker!D3:D{last_row},"Complete")'
    study_minutes_formula = f"SUM(Lesson_Tracker!E3:E{last_row})"
    confidence_formula = f"AVERAGE(Lesson_Tracker!F3:F{last_row})"
    summary_rows = [
        f'<row r="1">{summary_title_cell}</row>',
        f'<row r="2">{summary_header_cells}</row>',
        f'<row r="3">{string_cell("A", 3, "Total lessons")}{formula_cell("B", 3, total_lessons_formula, len(modules))}</row>',
        f'<row r="4">{string_cell("A", 4, "Completed lessons")}{formula_cell("B", 4, completed_lessons_formula, 0)}</row>',
        f'<row r="5">{string_cell("A", 5, "Completion percent")}{formula_cell("B", 5, "IF(B3>0,B4/B3*100,0)", 0)}</row>',
        f'<row r="6">{string_cell("A", 6, "Study minutes logged")}{formula_cell("B", 6, study_minutes_formula, 0)}</row>',
        f'<row r="7">{string_cell("A", 7, "Average confidence (1–5)")}{formula_cell("B", 7, confidence_formula, 1)}</row>',
    ]
    instructions = [
        f"{title} — Editable Course Tracker",
        f"Brand: {brand['brand_name']} · Template: {theme['name']}",
        "Replace sample evidence with a learner-approved reflection or link.",
        "Select a status from the list; do not treat completion as proof of mastery.",
        "Enter non-negative study minutes and a confidence rating from 1 to 5.",
        "Progress Summary formulas recalculate when the workbook is opened in a spreadsheet application.",
        "Lesson objectives are generated drafts; ask an instructor to verify them before teaching.",
        "No academic sources or grades are independently verified by this workbook.",
    ]
    instruction_rows = [f'<row r="{index}">{string_cell("A", index, text)}</row>' for index, text in enumerate(instructions, start=1)]
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="20"/><cols>'
        '<col min="1" max="1" width="28" customWidth="1"/><col min="2" max="3" width="42" customWidth="1"/>'
        '<col min="4" max="6" width="20" customWidth="1"/><col min="7" max="7" width="38" customWidth="1"/>'
        '<col min="8" max="8" width="22" customWidth="1"/></cols>'
        f'<sheetData>{"".join(rows)}</sheetData>'
        f'<autoFilter ref="A2:H{last_row}"/>'
        '<dataValidations count="2">'
        f'<dataValidation type="list" allowBlank="0" sqref="D3:D{last_row}"><formula1>&quot;Not started,In progress,Complete,Needs review&quot;</formula1></dataValidation>'
        f'<dataValidation type="decimal" operator="between" allowBlank="0" sqref="F3:F{last_row}"><formula1>1</formula1><formula2>5</formula2></dataValidation>'
        '</dataValidations></worksheet>'
    )
    sheet2 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(summary_rows)}</sheetData></worksheet>'
    )
    sheet3 = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(instruction_rows)}</sheetData></worksheet>'
    )
    shared_items = "".join(f'<si><t>{_xml_escape(item)}</t></si>' for item in shared_strings)
    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">{shared_items}</sst>'
    )
    primary_rgb = brand["primary_color"].lstrip("#")
    accent_rgb = brand["accent_color"].lstrip("#")
    primary_text_rgb = contrast_text_color(brand["primary_color"]).lstrip("#")
    accent_text_rgb = contrast_text_color(brand["accent_color"]).lstrip("#")
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="3"><font><sz val="11"/><name val="Calibri"/><color rgb="FF' + _xml_escape(theme["ink"].lstrip("#")) + '"/></font>'
        '<font><b/><sz val="12"/><name val="Calibri"/><color rgb="FF' + _xml_escape(primary_text_rgb) + '"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/><color rgb="FF' + _xml_escape(accent_text_rgb) + '"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF' + _xml_escape(primary_rgb) + '"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF' + _xml_escape(accent_rgb) + '"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="1" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/></cellXfs>'
        '</styleSheet>'
    )
    content_types = "".join([
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        *[
            f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.worksheet+xml"/>'
            for index in range(1, 4)
        ],
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>',
        '</Types>',
    ])
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Lesson_Tracker" sheetId="1" r:id="rId1"/><sheet name="Progress_Summary" sheetId="2" r:id="rId2"/>'
        '<sheet name="Instructions" sheetId="3" r:id="rId3"/></sheets><calcPr calcMode="auto" fullCalcOnLoad="1" forceFullCalc="1"/></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        '</Relationships>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        parts = {
            "[Content_Types].xml": "".join(content_types),
            "_rels/.rels": root_rels,
            "xl/workbook.xml": workbook,
            "xl/_rels/workbook.xml.rels": workbook_rels,
            "xl/styles.xml": styles,
            "xl/sharedStrings.xml": shared_xml,
            "xl/worksheets/sheet1.xml": sheet1,
            "xl/worksheets/sheet2.xml": sheet2,
            "xl/worksheets/sheet3.xml": sheet3,
        }
        for name, content in parts.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content.encode("utf-8"))
    return buffer.getvalue()

def build_spreadsheet_xlsx(title: str, spec: dict[str, Any]) -> bytes:
    """Build an editable, styled OOXML workbook with formula-backed KPIs and sample inputs."""
    template_id = str(spec.get("design_template") or "workbook")
    try:
        theme = get_design_template(template_id)
        brand = normalize_brand_identity(spec.get("brand_identity"), product_title=title, template_id=template_id)
    except ValueError as exc:
        raise ProductFactoryError(str(exc)) from exc
    course = spec.get("course")
    if isinstance(course, Mapping) and course.get("enabled") is True:
        return _build_course_tracker_xlsx(title, theme=theme, brand=brand, course=course)
    shared_strings: list[str] = []
    ss_idx: dict[str, int] = {}

    def s_id(val: str) -> int:
        if val not in ss_idx:
            ss_idx[val] = len(shared_strings)
            shared_strings.append(val)
        return ss_idx[val]

    # Sheet 1: Calculator & Margin Ledger
    headers = [
        "Item (SAMPLE DATA)",
        "Category",
        "Hours",
        "Rate (INR)",
        "Gross Value (Formula)",
        "Direct Cost (INR)",
        "Net Margin (Formula)",
        "Tier (Formula)",
    ]
    custom_rows = spec.get("rows")

    def numeric_input(value: Any, default: int, *, minimum: int = 0, maximum: int = 10_000_000) -> int:
        if isinstance(value, bool):
            return default
        try:
            number = int(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return max(minimum, min(number, maximum))

    if isinstance(custom_rows, list) and custom_rows:
        sample_rows: list[tuple[str, str, int, int, int]] = []
        for r in custom_rows[:12]:
            if isinstance(r, dict):
                sample_rows.append((
                    str(r.get("item") or "[SAMPLE] Item")[:80],
                    str(r.get("category") or "Operations")[:40],
                    numeric_input(r.get("hours"), 1, minimum=1),
                    numeric_input(r.get("rate"), 1000),
                    numeric_input(r.get("cost"), 0),
                ))
        if not sample_rows:
            sample_rows = [("[SAMPLE] Review input", "Operations", 1, 1000, 0)]
    else:
        sample_rows = [
            ("[SAMPLE] Discovery & Scope Audit", "Research", 4, 1800, 300),
            ("[SAMPLE] Core Template Architecture", "Build", 10, 2200, 800),
            ("[SAMPLE] Automation Script & CLI", "Engineering", 8, 2500, 500),
            ("[SAMPLE] QA & Packaging Verification", "QA", 3, 1500, 200),
            ("[SAMPLE] Listing Copy & SEO Assets", "Marketing", 4, 1600, 250),
            ("[SAMPLE] Onboarding Guide & FAQ", "Docs", 3, 1400, 150),
            ("[SAMPLE] Client Handover Session", "Support", 2, 2000, 100),
            ("[SAMPLE] Post-Launch Retainer Buffer", "Ops", 4, 1750, 300),
        ]

    sheet1_rows: list[str] = [
        f'<row r="1"><c r="A1" t="s" s="1"><v>{s_id(title + " — Commercial Margin & Pricing Calculator")}</v></c></row>'
    ]
    hdr_cells = [
        f'<c r="{chr(ord("A") + col_i)}2" t="s" s="2"><v>{s_id(h)}</v></c>'
        for col_i, h in enumerate(headers)
    ]
    sheet1_rows.append(f'<row r="2">{"".join(hdr_cells)}</row>')

    last_data_row = 2 + len(sample_rows)
    for idx, (item_name, cat, hrs, rate, cost) in enumerate(sample_rows, start=3):
        gross = hrs * rate
        net = gross - cost
        tier = "High" if net >= 5000 else "Standard"
        sheet1_rows.append(
            f'<row r="{idx}">'
            f'<c r="A{idx}" t="s"><v>{s_id(item_name)}</v></c>'
            f'<c r="B{idx}" t="s"><v>{s_id(cat)}</v></c>'
            f'<c r="C{idx}"><v>{hrs}</v></c>'
            f'<c r="D{idx}"><v>{rate}</v></c>'
            f'<c r="E{idx}"><f>C{idx}*D{idx}</f><v>{gross}</v></c>'
            f'<c r="F{idx}"><v>{cost}</v></c>'
            f'<c r="G{idx}"><f>E{idx}-F{idx}</f><v>{net}</v></c>'
            f'<c r="H{idx}" t="str"><f>IF(G{idx}&gt;=5000,"High","Standard")</f><v>{tier}</v></c>'
            '</row>'
        )

    tot_row = last_data_row + 1
    total_hrs = sum(r[2] for r in sample_rows)
    avg_rate = sum(r[3] for r in sample_rows) / len(sample_rows)
    total_gross = sum(r[2] * r[3] for r in sample_rows)
    total_cost = sum(r[4] for r in sample_rows)
    total_net = total_gross - total_cost
    sheet1_rows.append(
        f'<row r="{tot_row}">'
        f'<c r="A{tot_row}" t="s" s="3"><v>{s_id("TOTAL / AVERAGE")}</v></c>'
        f'<c r="C{tot_row}" s="3"><f>SUM(C3:C{last_data_row})</f><v>{total_hrs}</v></c>'
        f'<c r="D{tot_row}" s="3"><f>AVERAGE(D3:D{last_data_row})</f><v>{avg_rate:.2f}</v></c>'
        f'<c r="E{tot_row}" s="3"><f>SUM(E3:E{last_data_row})</f><v>{total_gross}</v></c>'
        f'<c r="F{tot_row}" s="3"><f>SUM(F3:F{last_data_row})</f><v>{total_cost}</v></c>'
        f'<c r="G{tot_row}" s="3"><f>SUM(G3:G{last_data_row})</f><v>{total_net}</v></c>'
        '</row>'
    )

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="2" topLeftCell="A3" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="18"/><cols>'
        '<col min="1" max="1" width="34" customWidth="1"/><col min="2" max="2" width="18" customWidth="1"/>'
        '<col min="3" max="8" width="18" customWidth="1"/></cols>'
        '<sheetData>' + "".join(sheet1_rows) + '</sheetData>'
        f'<autoFilter ref="A2:H{last_data_row}"/>'
        '<dataValidations count="1">'
        f'<dataValidation type="decimal" operator="greaterThanOrEqual" allowBlank="0" sqref="C3:D{last_data_row}"><formula1>0</formula1></dataValidation>'
        '</dataValidations>'
        '</worksheet>'
    )

    # Sheet 2: Executive KPI Summary pulling live cross-sheet formulas
    eff_hourly = total_net / max(1, total_hrs)
    margin_pct = (total_net / total_gross * 100.0) if total_gross > 0 else 0.0
    kpi_rows = [
        f'<row r="1"><c r="A1" t="s" s="1"><v>{s_id(title + " — Executive KPI Summary")}</v></c></row>',
        f'<row r="2"><c r="A2" t="s" s="1"><v>{s_id("Metric")}</v></c><c r="B2" t="s" s="1"><v>{s_id("Live Formula Value")}</v></c></row>',
        f'<row r="3"><c r="A3" t="s"><v>{s_id("Total Hours")}</v></c><c r="B3"><f>Calculator!C{tot_row}</f><v>{total_hrs}</v></c></row>',
        f'<row r="4"><c r="A4" t="s"><v>{s_id("Total Gross Revenue (INR)")}</v></c><c r="B4"><f>Calculator!E{tot_row}</f><v>{total_gross}</v></c></row>',
        f'<row r="5"><c r="A5" t="s"><v>{s_id("Total Direct Cost (INR)")}</v></c><c r="B5"><f>Calculator!F{tot_row}</f><v>{total_cost}</v></c></row>',
        f'<row r="6"><c r="A6" t="s"><v>{s_id("Net Margin (INR)")}</v></c><c r="B6"><f>Calculator!G{tot_row}</f><v>{total_net}</v></c></row>',
        f'<row r="7"><c r="A7" t="s"><v>{s_id("Effective Net Hourly Rate (INR)")}</v></c><c r="B7"><f>IF(B3&gt;0,B6/B3,0)</f><v>{eff_hourly:.2f}</v></c></row>',
        f'<row r="8"><c r="A8" t="s"><v>{s_id("Net Margin %")}</v></c><c r="B8"><f>IF(B4&gt;0,(B6/B4)*100,0)</f><v>{margin_pct:.2f}</v></c></row>',
    ]
    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>' + "".join(kpi_rows) + '</sheetData></worksheet>'
    )

    # Sheet 3: Instructions
    inst_lines = [
        f"{title} — Commercial Setup & Usage Guide",
        f"Target customer: {spec.get('target_customer', 'Operators & Freelancers')}",
        f"1. Replace [SAMPLE] rows in Calculator!A3:D{last_data_row} and F3:F{last_data_row} with your real project numbers.",
        f"2. Do not overwrite formula cells in columns E, G, H, Row {tot_row}, or the Summary_KPIs sheet.",
        "3. Input validation enforces non-negative hours and hourly rates across C3:D.",
        "4. Review Summary_KPIs!B7 (Effective Net Hourly Rate) weekly to protect profit margins.",
    ]
    sheet3_rows = [
        f'<row r="{i}"><c r="A{i}" t="s"><v>{s_id(line)}</v></c></row>'
        for i, line in enumerate(inst_lines, start=1)
    ]
    sheet3_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>' + "".join(sheet3_rows) + '</sheetData></worksheet>'
    )

    ss_items = "".join(f"<si><t>{_xml_escape(s)}</t></si>" for s in shared_strings)
    shared_strings_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(shared_strings)}" uniqueCount="{len(shared_strings)}">'
        f"{ss_items}</sst>"
    )

    primary_rgb = brand["primary_color"].lstrip("#")
    accent_rgb = brand["accent_color"].lstrip("#")
    primary_text_rgb = contrast_text_color(brand["primary_color"]).lstrip("#")
    accent_text_rgb = contrast_text_color(brand["accent_color"]).lstrip("#")
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="4"><font><sz val="11"/><name val="Calibri"/><color rgb="FF' + _xml_escape(theme["ink"].lstrip("#")) + '"/></font>'
        '<font><b/><sz val="12"/><name val="Calibri"/><color rgb="FF' + _xml_escape(primary_text_rgb) + '"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/><color rgb="FF' + _xml_escape(accent_text_rgb) + '"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/><color rgb="FF' + _xml_escape(theme["ink"].lstrip("#")) + '"/></font></fonts>'
        '<fills count="3"><fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF' + _xml_escape(primary_rgb) + '"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF' + _xml_escape(accent_rgb) + '"/><bgColor indexed="64"/></patternFill></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="1" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="0" fontId="2" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="0" fontId="3" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
        '</styleSheet>'
    )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-package.spreadsheetml.sharedStrings+xml"/>'
        '</Types>'
    )

    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="Calculator" sheetId="1" r:id="rId1"/>'
        '<sheet name="Summary_KPIs" sheetId="2" r:id="rId2"/>'
        '<sheet name="Instructions" sheetId="3" r:id="rId3"/>'
        '</sheets><calcPr calcMode="auto" fullCalcOnLoad="1" forceFullCalc="1"/></workbook>'
    )

    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '<Relationship Id="rId5" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
        '</Relationships>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels.encode("utf-8"))
        zf.writestr("xl/workbook.xml", workbook_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", workbook_rels.encode("utf-8"))
        zf.writestr("xl/styles.xml", styles_xml.encode("utf-8"))
        zf.writestr("xl/sharedStrings.xml", shared_strings_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet2.xml", sheet2_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet3.xml", sheet3_xml.encode("utf-8"))
    return buf.getvalue()


def validate_xlsx_bytes(xlsx_bytes: bytes) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise ProductFactoryError(f"Corrupt entry inside XLSX: {bad}")
            names_list = zf.namelist()
            if len(names_list) != len(set(names_list)):
                raise ProductFactoryError("XLSX contains duplicate OOXML paths.")
            names = set(names_list)
            required = {
                "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml", "xl/_rels/workbook.xml.rels",
                "xl/styles.xml", "xl/sharedStrings.xml", "xl/worksheets/sheet1.xml",
                "xl/worksheets/sheet2.xml", "xl/worksheets/sheet3.xml",
            }
            if not required.issubset(names):
                raise ProductFactoryError("XLSX missing required OOXML parts.")
            xml_names = [name for name in names if name.endswith((".xml", ".rels")) or name == "[Content_Types].xml"]
            for name in xml_names:
                ET.fromstring(zf.read(name))
            workbook = ET.fromstring(zf.read("xl/workbook.xml"))
            sheet_nodes = [node for node in workbook.iter() if node.tag.endswith("}sheet") or node.tag == "sheet"]
            if len(sheet_nodes) != 3:
                raise ProductFactoryError("XLSX must contain the expected three worksheets.")
            sheet_names = [node.attrib.get("name", "") for node in sheet_nodes]
            if len(set(sheet_names)) != 3 or any(not value for value in sheet_names):
                raise ProductFactoryError("XLSX worksheet names must be present and unique.")
            rel_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            relationships = [node for node in rel_root.iter() if node.tag.endswith("}Relationship") or node.tag == "Relationship"]
            relationship_ids = [node.attrib.get("Id", "") for node in relationships]
            targets = [node.attrib.get("Target", "") for node in relationships]
            if (
                not targets
                or len(set(relationship_ids)) != len(relationship_ids)
                or any(
                    not target
                    or target.startswith("/")
                    or ":" in target
                    or any(ord(character) == 92 for character in target)
                    or any(part in {"", ".", ".."} for part in target.split("/"))
                    or "xl/" + target not in names
                    for target in targets
                )
            ):
                raise ProductFactoryError("XLSX workbook relationships contain an unsafe or missing target.")
            workbook_rel_ids = {
                node.attrib.get("{%s}id" % "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "")
                for node in sheet_nodes
            }
            if not workbook_rel_ids.issubset(set(relationship_ids)) or "" in workbook_rel_ids:
                raise ProductFactoryError("XLSX worksheet relationships are incomplete.")
            sheet_files = sorted(name for name in names if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"))
            formulas: list[str] = []
            for name in sheet_files:
                root = ET.fromstring(zf.read(name))
                formulas.extend(el.text or "" for el in root.iter() if el.tag.endswith("}f") or el.tag == "f")
            if len(formulas) < 4 or not any(value.startswith("SUM(") for value in formulas):
                raise ProductFactoryError("XLSX missing expected SUM/row formulas.")
            first_sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
            has_frozen_header = any(node.tag.endswith("}pane") and node.attrib.get("state") == "frozen" for node in first_sheet.iter())
            has_filter = any(node.tag.endswith("}autoFilter") for node in first_sheet.iter())
            if not has_frozen_header or not has_filter:
                raise ProductFactoryError("XLSX is missing the frozen-header or table-filter controls.")
            return {"valid": True, "formula_count": len(formulas), "sheets": len(sheet_files), "frozen_header": True, "filter": True}
    except zipfile.BadZipFile as exc:
        raise ProductFactoryError("XLSX is not a valid OOXML ZIP archive.") from exc
    except ET.ParseError as exc:
        raise ProductFactoryError("XLSX contains malformed OOXML.") from exc


def _build_preview_svg(
    title: str,
    subtitle: str,
    product_type: str,
    *,
    template_id: str = "modern",
    brand_identity: dict[str, str] | None = None,
) -> bytes:
    try:
        theme = get_design_template(template_id)
        brand = normalize_brand_identity(brand_identity, product_title=title, template_id=template_id)
    except ValueError as exc:
        raise ProductFactoryError(str(exc)) from exc
    primary_text = contrast_text_color(brand["primary_color"])
    accent_text = contrast_text_color(brand["accent_color"])
    surface_text = contrast_text_color(theme["surface"])
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450" role="img">'
        f'<rect width="800" height="450" rx="20" fill="{theme["paper"]}"/>'
        f'<rect x="32" y="32" width="736" height="386" rx="14" fill="{theme["surface"]}" stroke="{surface_text}" stroke-opacity="0.28" stroke-width="2"/>'
        f'<rect x="64" y="57" width="450" height="42" rx="6" fill="{brand["primary_color"]}" stroke="{surface_text}" stroke-opacity="0.25"/>'
        f'<text x="76" y="84" fill="{primary_text}" font-family="sans-serif" font-size="15" font-weight="bold">{_xml_escape(brand["brand_name"][:55])}</text>'
        f'<rect x="64" y="114" width="350" height="30" rx="15" fill="{brand["accent_color"]}" stroke="{surface_text}" stroke-opacity="0.25"/>'
        f'<text x="76" y="134" fill="{accent_text}" font-family="sans-serif" font-size="12" font-weight="bold">{_xml_escape(theme["name"].upper())} · {_xml_escape(product_type.upper())}</text>'
        f'<text x="64" y="207" fill="{theme["ink"]}" font-family="sans-serif" font-size="30" font-weight="bold">{_xml_escape(title[:48])}</text>'
        f'<text x="64" y="260" fill="{theme["ink"]}" opacity="0.75" font-family="sans-serif" font-size="18">{_xml_escape(subtitle[:65])}</text>'
        f'<rect x="64" y="316" width="106" height="5" rx="3" fill="{brand["accent_color"]}"/>'
        f'<text x="64" y="370" fill="{theme["ink"]}" font-family="sans-serif" font-size="13">Preview asset · review content, attribution, and license before export</text>'
        '</svg>'
    )
    return svg.encode("utf-8")


def _validate_spec(product_type: str, spec: dict[str, Any]) -> None:
    if "chapters" in spec:
        chapters = spec["chapters"]
        if not isinstance(chapters, list) or not chapters:
            raise ProductFactoryError("spec.chapters must be a non-empty list when provided.")
        for ch in chapters:
            if isinstance(ch, dict):
                heading = str(ch.get("heading") or "").strip()
                body = str(ch.get("body") or "").strip()
                if not heading or not body:
                    raise ProductFactoryError("Each chapter in spec.chapters must have non-empty heading and body.")
            elif not isinstance(ch, str) or not ch.strip():
                raise ProductFactoryError("Each chapter in spec.chapters must be non-empty.")
    if "rows" in spec:
        rows = spec["rows"]
        if not isinstance(rows, list) or not rows:
            raise ProductFactoryError("spec.rows must be a non-empty list when provided.")
        for r in rows:
            if not isinstance(r, dict) or not str(r.get("item") or "").strip():
                raise ProductFactoryError("Each row in spec.rows must be an object with a non-empty item name.")
    if "target_customer" in spec and spec["target_customer"] is not None:
        if not isinstance(spec["target_customer"], str):
            raise ProductFactoryError("spec.target_customer must be a string.")
    template_id = spec.get("design_template", "modern")
    if not isinstance(template_id, str):
        raise ProductFactoryError("spec.design_template must be a supported template id.")
    try:
        get_design_template(template_id)
        normalize_brand_identity(spec.get("brand_identity"), product_title=str(spec.get("focus") or "Creator Studio"), template_id=template_id)
    except ValueError as exc:
        raise ProductFactoryError(str(exc)) from exc
    course = spec.get("course")
    if course is not None:
        if not isinstance(course, dict) or type(course.get("enabled")) is not bool:
            raise ProductFactoryError("spec.course must be a validated learning-content object.")
        modules = course.get("modules")
        if not isinstance(modules, list) or len(modules) > 8:
            raise ProductFactoryError("spec.course.modules must be a bounded list.")
        for module in modules:
            if not isinstance(module, dict) or not isinstance(module.get("title"), str) or not isinstance(module.get("requirements"), list):
                raise ProductFactoryError("Each course module needs a title and requirements.")


def _factory_payload_from_specification(
    model: ProductSpecification,
    product_type: str,
    *,
    generation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Derive a compact, reproducible factory input from an approved revision."""
    content = model.content_dict()
    provenance = model.provenance_dict()
    raw_mode = (generation or {}).get("mode") if isinstance(generation, Mapping) else None
    allowed_modes = {"model_structured", "structured_template", "owner_edit", "evidence_research"}
    authoring_method = raw_mode if isinstance(raw_mode, str) and raw_mode in allowed_modes else "structured_template"
    if authoring_method == "model_structured":
        content_origin = "AI-assisted planning draft based on the owner brief; generated prose is not independently fact-checked."
    elif authoring_method == "owner_edit":
        content_origin = "Owner-edited planning specification with generated/template content; review all factual claims before use."
    else:
        content_origin = "Deterministic template expansion of the owner-approved specification; not an external fact source."
    feature_list = [
        {
            "name": item["name"][:80],
            "description": item["description"][:120],
            "requirements": [str(req)[:80] for req in item["requirements"][:1]],
            "included": item["included"],
        }
        for item in content["features"] if item["included"]
    ][:3]
    raw_research = content["market_research"]
    research = {
        "assumptions": [str(item)[:80] for item in raw_research["assumptions"][:2]],
        "verified_facts": [
            {
                "claim": str(item["claim"])[:120],
                "source_url": str(item["source_url"])[:200],
                "checked_at": item["checked_at"],
                "verification_method": str(item["verification_method"])[:80],
                "limitations": str(item["limitations"])[:100],
            }
            for item in raw_research["verified_facts"][:1]
        ],
    }
    target_customer = ", ".join(content["target_customers"][:3])[:240]
    payload: dict[str, Any] = {
        "target_customer": target_customer,
        "problem": content["customer_problem"][:400],
        "focus": content["product_name"][:120],
        "description": content["description"][:500],
        "product_category": content["product_category"][:120],
        "design_template": content["design_template"],
        "brand_identity": content["brand_identity"],
        "features": feature_list,
        "research": research,
        "content_origin": content_origin,
        "generation_method": authoring_method,
        "field_provenance": {
            field: str(provenance.get(field, {}).get("source", "ai_assumption"))[:40]
            for field in ("description", "features", "market_research")
        },
    }
    if is_educational_product(
        content["product_name"], content["description"], target_customer,
        content["customer_problem"], content["product_category"],
    ):
        course = educational_course_payload(
            title=content["product_name"][:120],
            description=content["description"][:200],
            target_customer=target_customer[:120],
            problem=content["customer_problem"][:200],
            category=content["product_category"][:80],
            features=feature_list,
            research=research,
            authoring_method=authoring_method,
        )
        if course is not None:
            # Full lesson plans, exercises, keys, and source notes are expanded at
            # build time from these approved module headings and requirements.
            payload["course"] = {
                "enabled": True,
                "title": course["title"][:120],
                "authoring_method": course["authoring_method"][:40],
                "modules": [
                    {
                        "module_number": int(module["module_number"]),
                        "title": str(module["title"])[:80],
                        "requirements": [str(item)[:80] for item in module["requirements"][:1]],
                    }
                    for module in course["modules"][:3]
                ],
            }
    if product_type == "pdf_ebook":
        payload["chapters"] = [
            {
                "heading": feature["name"],
                "body": (feature["description"] + "\n\n" + "\n".join(feature["requirements"]))[:360],
            }
            for feature in feature_list
        ][:3]
    elif product_type == "website_asset":
        payload.update({
            "title": content["product_name"][:120],
            "target_customers": [str(item)[:80] for item in content["target_customers"][:2]],
            "acceptance_criteria": [str(item)[:80] for item in content["acceptance_criteria"][:4]],
            "user_roles": [
                {"name": item["name"][:50], "description": item["description"][:80]}
                for item in content["user_roles"][:2]
            ],
            "user_journeys": [{"name": item["name"][:60]} for item in content["user_journeys"][:2]],
            "technology_recommendations": {
                key: value[:50]
                for key, value in content["technology_recommendations"].items()
                if key in {"frontend", "backend", "database", "hosting"}
            },
        })
    if len(json.dumps(payload, ensure_ascii=True, separators=(",", ":"))) > _MAX_FACTORY_SPEC_BYTES:
        raise ProductFactoryError("Approved specification exceeds the factory input size limit after compaction.")
    return payload


_FIT_ACKNOWLEDGED = "fit_acknowledged"


def _current_blocking_fit(model: Any) -> dict[str, dict[str, str]]:
    """Return the blocking set for ``model`` or refuse the generation.

    Fails closed: any error, or an evaluation that is not evaluable, refuses
    rather than defaulting to "fully supported" (FR-027). Nothing here can
    invent a fit — a missing evaluator is a refusal, not an empty blocking set.
    """
    from .product_fit import (
        FitEvaluationMalformed,
        FitEvaluationUnavailable,
        evaluate_fit,
        to_acknowledgment_fit,
    )
    from .product_specifications import _normalize_current_fit

    try:
        evaluation = evaluate_fit(model)
        if evaluation.get("evaluable") is not True:
            raise FitGateRefusal(
                "fit_evaluation_unavailable",
                "Fit evaluation is unavailable for this revision, so generation cannot proceed.",
            )
        return _normalize_current_fit(to_acknowledgment_fit(evaluation))
    except FitGateRefusal:
        raise
    except FitEvaluationUnavailable as exc:
        raise FitGateRefusal("fit_evaluation_unavailable", str(exc)) from exc
    except FitEvaluationMalformed as exc:
        raise FitGateRefusal("fit_evaluation_malformed", str(exc)) from exc
    except Exception as exc:  # fail closed on anything unexpected
        raise FitGateRefusal(
            "fit_evaluation_malformed",
            "The fit evaluation could not be determined, so generation is refused.",
        ) from exc


def _require_acknowledged_fit(
    conn: Any,
    owner: str,
    *,
    specification_id: str,
    revision_id: str,
    content_hash: str,
    model: Any,
) -> None:
    """Enforce the generation gate for this exact revision.

    A fully supported revision needs no acknowledgment. A blocking revision needs
    a stored acknowledgment whose confirmed details still equal the current
    blocking set for the same revision and hash, so editing the specification
    re-blocks generation (FR-021, FR-024).
    """
    blocking = _current_blocking_fit(model)
    if not blocking:
        return
    row = conn.execute(
        "SELECT content_hash, details_json FROM product_specification_events "
        "WHERE owner_id=? AND specification_id=? AND revision_id=? AND event_type=? "
        "ORDER BY id DESC LIMIT 1",
        (owner, specification_id, revision_id, _FIT_ACKNOWLEDGED),
    ).fetchone()
    if row is None:
        raise FitGateRefusal(
            "fit_acknowledgement_required",
            "This revision has disclosed fit gaps that the owner has not acknowledged.",
        )
    if not hmac.compare_digest(str(row["content_hash"]), content_hash):
        raise FitGateRefusal(
            "fit_acknowledgement_stale",
            "The acknowledgment does not cover the current specification revision.",
        )
    try:
        details = json.loads(row["details_json"])
        acknowledged = details["acknowledged"]
    except (TypeError, ValueError, KeyError) as exc:
        raise FitGateRefusal(
            "fit_acknowledgement_stale",
            "The stored fit acknowledgment is unreadable, so generation is refused.",
        ) from exc
    if details.get("confirmed") is not True:
        raise FitGateRefusal(
            "fit_acknowledgement_stale",
            "The stored fit acknowledgment was not owner-confirmed.",
        )
    submitted = {
        entry["requirement_id"]: {"status": entry["status"], "missing": entry["missing"]}
        for entry in acknowledged
        if isinstance(entry, dict) and set(entry) >= {"requirement_id", "status", "missing"}
    }
    if submitted != blocking:
        raise FitGateRefusal(
            "fit_acknowledgement_stale",
            "The acknowledged fit no longer matches the current fit evaluation; re-acknowledge before generating.",
        )


class ProductFactory:
    """Deterministic artifact factory gated by an owner-approved specification revision."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._artifact_store: ArtifactStore = artifact_store if artifact_store is not None else LocalArtifactStore()
        self._products = Products(auth, state)
        self._files = ProductFiles(auth, state)
        self._deliverables = ProductDeliverables(auth, state)
        self._versions = ProductVersions(auth, state)
    @staticmethod
    def _approved_specification_snapshot(
        conn: Any,
        owner: str,
        *,
        product_id: str,
        product_type: str,
        specification_id: str,
        revision_id: str,
        expected_hash: str,
    ) -> tuple[Any, Any, ProductSpecification]:
        root = conn.execute(
            "SELECT * FROM product_specifications WHERE id=? AND owner_id=?",
            (specification_id, owner),
        ).fetchone()
        if root is None:
            raise AccessDenied("Access denied.")
        if root["product_id"] != product_id or root["product_type"] != product_type or root["status"] != "active":
            raise ProductFactoryError("The approved specification is not linked to this product and type.")
        revision = conn.execute(
            "SELECT * FROM product_specification_revisions WHERE id=? AND owner_id=? AND specification_id=?",
            (revision_id, owner, specification_id),
        ).fetchone()
        if revision is None:
            raise AccessDenied("Access denied.")
        if revision["revision_number"] != root["current_revision_number"]:
            raise ProductFactoryError("Only the current specification revision may be used for a new factory job.")
        try:
            content = json.loads(revision["content_json"])
            provenance = json.loads(revision["provenance_json"])
            locked_fields = json.loads(revision["locked_fields_json"])
            generation = json.loads(revision["generation_json"])
            calculated_hash = revision_hash(
                content,
                provenance,
                locked_fields,
                schema_version=revision["schema_version"],
                generation=generation,
            )
            legacy_hash = legacy_revision_hash(
                content,
                provenance,
                locked_fields,
                schema_version=revision["schema_version"],
            )
            model = ProductSpecification.from_payload(
                content,
                provenance=provenance,
                locked_fields=locked_fields,
            )
        except (TypeError, ValueError, json.JSONDecodeError, ProductSpecificationValidationError) as exc:
            raise StateStorageError("Approved product specification snapshot is invalid.") from exc
        generation_hash_matches = hmac.compare_digest(calculated_hash, revision["content_hash"])
        legacy_hash_matches = hmac.compare_digest(legacy_hash, revision["content_hash"])
        if (not generation_hash_matches and not legacy_hash_matches) or not hmac.compare_digest(revision["content_hash"], expected_hash):
            raise ProductFactoryError("Approved specification revision hash does not match.")
        validation = validate_specification(model)
        if not validation["can_approve"]:
            raise ProductFactoryError("The approved specification is no longer complete.")
        approval = conn.execute(
            "SELECT event_type,content_hash FROM product_specification_events "
            "WHERE owner_id=? AND specification_id=? AND revision_id=? "
            "AND event_type IN ('revision_approved','revision_rejected') ORDER BY id DESC LIMIT 1",
            (owner, specification_id, revision_id),
        ).fetchone()
        if approval is None or approval["event_type"] != "revision_approved" or not hmac.compare_digest(approval["content_hash"], expected_hash):
            raise ProductFactoryError("Explicit owner approval of this exact specification revision is required.")
        _require_acknowledged_fit(
            conn,
            owner,
            specification_id=specification_id,
            revision_id=revision_id,
            content_hash=revision["content_hash"],
            model=model,
        )
        return root, revision, model

    def create_job(
        self,
        token: str,
        *,
        product_id: str,
        product_type: str,
        spec: dict[str, Any] | None = None,
        idea_id: str | None = None,
        specification_id: str | None = None,
        revision_id: str | None = None,
        revision_hash: str | None = None,
        operation_key: str | None = None,
    ) -> dict[str, Any]:
        """Queue a bounded template job for the exact current approved revision.

        The factory payload is derived server-side from the approved snapshot;
        callers cannot substitute free-form build instructions after approval.
        """
        if not isinstance(product_type, str) or product_type not in _PRODUCT_TYPES:
            raise ProductFactoryError(f"Unsupported product_type: {product_type}")
        if spec is not None and not isinstance(spec, dict):
            raise ProductFactoryError("spec must be a JSON object.")
        if spec is not None:
            _validate_spec(product_type, spec)
        if not isinstance(operation_key, str) or not 8 <= len(operation_key) <= 128:
            raise ProductFactoryError("An idempotency key is required to queue a factory job.")
        if not isinstance(product_id, str) or not re.fullmatch(r"[0-9a-f]{32}", product_id):
            raise ProductFactoryError("A valid product_id is required.")
        if not isinstance(specification_id, str) or not re.fullmatch(r"[0-9a-f]{32}", specification_id):
            raise ProductFactoryError("A valid specification_id is required.")
        if not isinstance(revision_id, str) or not re.fullmatch(r"[0-9a-f]{32}", revision_id):
            raise ProductFactoryError("A valid revision_id is required.")
        if not isinstance(revision_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", revision_hash):
            raise ProductFactoryError("A valid approved revision hash is required.")
        if idea_id is not None and (not isinstance(idea_id, str) or not re.fullmatch(r"[0-9a-f]{32}", idea_id)):
            raise ProductFactoryError("Invalid idea_id.")

        # Check the product through the established owner-scoped domain service
        # before building any job data from it.
        self._products.get(token, product_id)
        derived_event_key = "factory_" + hashlib.sha256(operation_key.encode("utf-8")).hexdigest()[:40]
        request_payload = {
            "product_id": product_id,
            "product_type": product_type,
            "specification_id": specification_id,
            "revision_id": revision_id,
            "revision_hash": revision_hash,
            "idea_id": idea_id,
        }
        request_hash = hashlib.sha256(
            json.dumps(request_payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).digest()
        job_id = secrets.token_hex(16)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if schema_version(conn) < 34:
                raise StateStorageError("State schema version 34 is required for approved specification builds.")
            prior_event = conn.execute(
                "SELECT specification_id,event_type,request_hash,details_json FROM product_specification_events "
                "WHERE owner_id=? AND operation_key=?",
                (owner, derived_event_key),
            ).fetchone()
            if prior_event is not None:
                if prior_event["event_type"] != "factory_job_created" or not hmac.compare_digest(prior_event["request_hash"], request_hash):
                    raise ProductFactoryError("Idempotency key was already used for another factory job.")
                details = json.loads(prior_event["details_json"])
                prior_job_id = details.get("job_id")
                prior_job = conn.execute(
                    "SELECT * FROM product_jobs WHERE id=? AND owner_id=?", (prior_job_id, owner)
                ).fetchone()
                if prior_job is None:
                    raise StateStorageError("Approved specification factory job history is inconsistent.")
                return self._row_to_dict(prior_job)

            root, revision, model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=product_id,
                product_type=product_type,
                specification_id=specification_id,
                revision_id=revision_id,
                expected_hash=revision_hash,
            )
            if idea_id is not None and idea_id != root["idea_id"]:
                raise ProductFactoryError("idea_id does not match the approved specification.")
            try:
                generation_metadata = json.loads(revision["generation_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise StateStorageError("Approved specification generation metadata is invalid.") from exc
            approved_payload = _factory_payload_from_specification(model, product_type, generation=generation_metadata)
            _validate_spec(product_type, approved_payload)
            if spec is not None:
                supplied_spec_json = json.dumps(spec, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                approved_spec_json = json.dumps(approved_payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                legacy_website_payload = {
                    "target_customer": ", ".join(model.content_dict()["target_customers"])[:500],
                    "problem": model.content_dict()["customer_problem"][:500],
                    "focus": model.content_dict()["product_name"][:120],
                }
                legacy_website_json = json.dumps(legacy_website_payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                if supplied_spec_json != approved_spec_json and not (
                    product_type == "website_asset" and supplied_spec_json == legacy_website_json
                ):
                    raise ProductFactoryError("Factory input must exactly match the approved specification revision.")
            spec_json = json.dumps(approved_payload, ensure_ascii=True, separators=(",", ":"))
            if len(spec_json) > _MAX_FACTORY_SPEC_BYTES:
                raise ProductFactoryError("Approved specification exceeds the factory input size limit.")
            bound_idea_id = root["idea_id"]

            existing_active = conn.execute(
                "SELECT j.* FROM product_jobs j JOIN product_specification_job_bindings b "
                "ON b.job_id=j.id AND b.owner_id=j.owner_id "
                "WHERE j.owner_id=? AND j.product_id=? AND j.product_type=? AND j.spec_json=? "
                "AND b.specification_id=? AND b.revision_id=? AND b.revision_hash=? "
                "AND j.status IN ('queued','running') LIMIT 1",
                (owner, product_id, product_type, spec_json, specification_id, revision_id, revision_hash),
            ).fetchone()
            if existing_active is None:
                conn.execute(
                    "INSERT INTO product_jobs(id, owner_id, product_id, idea_id, product_type, stage, status, spec_json, qa_report_json, package_path, error_detail, attempts, lease_id, leased_until, created_at, updated_at) "
                    "VALUES(?,?,?,?,?, 'generation_queued', 'queued', ?, '{}', '', '', 0, '', 0, ?, ?)",
                    (job_id, owner, product_id, bound_idea_id, product_type, spec_json, now, now),
                )
            else:
                job_id = existing_active["id"]

            binding = conn.execute(
                "SELECT 1 FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if binding is None:
                conn.execute(
                    "INSERT INTO product_specification_job_bindings(job_id,owner_id,specification_id,revision_id,revision_hash,created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (job_id, owner, specification_id, revision_id, revision_hash, now),
                )
            conn.execute(
                "INSERT INTO product_specification_events(owner_id,specification_id,revision_id,event_type,content_hash,operation_key,request_hash,details_json,created_at) "
                "VALUES(?,?,?,'factory_job_created',?,?,?,?,?)",
                (owner, specification_id, revision_id, revision_hash, derived_event_key, request_hash,
                 json.dumps({"job_id": job_id, "product_id": product_id}, ensure_ascii=True, sort_keys=True, separators=(",", ":")), now),
            )
            if existing_active is None:
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                    (now, owner, "factory_job_created", "product_factory_job", job_id),
                )
            job = conn.execute("SELECT * FROM product_jobs WHERE id=? AND owner_id=?", (job_id, owner)).fetchone()
            return self._row_to_dict(job)

    def get_job(self, token: str, job_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._row_to_dict(row)

    def list_jobs(self, token: str, *, product_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ProductFactoryError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            if product_id:
                rows = conn.execute(
                    "SELECT * FROM product_jobs WHERE owner_id=? AND product_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, product_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM product_jobs WHERE owner_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def _record_build_artifact_effect(
        self,
        token: str,
        job_id: str,
        lease_id: str,
        *,
        qa_report: dict[str, Any],
        package_ref: str,
        package_sha256: str,
        status: str,
    ) -> dict[str, Any]:
        """Persist a job-scoped artifact receipt before/after the external store write.

        ``prepared`` is durable before calling ArtifactStore. A replay can therefore
        compare the deterministic reference and digest if the process stops after
        storage accepted the object but before the factory or worker lease settles.
        """
        if status not in {"prepared", "accepted"}:
            raise ProductFactoryError("Invalid Product Factory artifact-effect status.")
        effect = {
            "effect_key": "product_factory_package_v1",
            "status": status,
            "artifact_ref_sha256": hashlib.sha256(package_ref.encode("utf-8")).hexdigest(),
            "package_sha256": package_sha256,
        }
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT qa_report_json FROM product_jobs "
                "WHERE id=? AND owner_id=? AND lease_id=? AND stage='generating' AND status='running'",
                (job_id, owner, lease_id),
            ).fetchone()
            if row is None:
                raise ProductFactoryError("Product Factory build lease was lost before artifact reconciliation.")
            try:
                current_report = json.loads(row["qa_report_json"] or "{}")
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise StateStorageError("Stored Product Factory effect receipt is invalid.") from exc
            if not isinstance(current_report, dict):
                raise StateStorageError("Stored Product Factory effect receipt is invalid.")
            prior = current_report.get("artifact_effect")
            if prior is not None:
                if (
                    not isinstance(prior, dict)
                    or prior.get("effect_key") != effect["effect_key"]
                    or prior.get("status") not in {"prepared", "accepted"}
                    or not hmac.compare_digest(str(prior.get("artifact_ref_sha256") or ""), effect["artifact_ref_sha256"])
                    or not hmac.compare_digest(str(prior.get("package_sha256") or ""), package_sha256)
                ):
                    raise ProductFactoryError(
                        "A prior package effect conflicts with this build; refusing to overwrite or duplicate it."
                    )
                if prior["status"] == "accepted":
                    effect["status"] = "accepted"

            recorded_report = dict(qa_report)
            recorded_report["artifact_effect"] = effect
            cur = conn.execute(
                "UPDATE product_jobs SET qa_report_json=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND lease_id=? AND stage='generating' AND status='running'",
                (
                    json.dumps(recorded_report, ensure_ascii=True),
                    now,
                    job_id,
                    owner,
                    lease_id,
                ),
            )
            if cur.rowcount != 1:
                raise ProductFactoryError("Product Factory build lease was lost before recording its artifact effect.")
        return recorded_report

    def _put_build_package_once(
        self,
        *,
        owner_id: str,
        namespace: str,
        filename: str,
        package_bytes: bytes,
        package_sha256: str,
    ) -> str:
        """Write a deterministic package once, or verify/reuse the accepted object."""
        expected_ref = self._artifact_store.ref_for(owner_id, namespace, filename)
        if self._artifact_store.exists(owner_id, expected_ref):
            existing = self._artifact_store.get_bytes(owner_id, expected_ref)
            if not hmac.compare_digest(hashlib.sha256(existing).hexdigest(), package_sha256):
                raise ProductFactoryError(
                    "A different package already occupies this factory-job artifact key; refusing to overwrite it."
                )
            return expected_ref

        create_once = getattr(self._artifact_store, "put_bytes_if_absent", None)
        if not callable(create_once):
            raise ProductFactoryError(
                "ArtifactStore does not support atomic write-once package creation; refusing an unsafe overwrite."
            )
        created = create_once(owner_id, namespace, filename, package_bytes)
        if type(created) is not bool:
            raise ProductFactoryError("ArtifactStore returned an invalid write-once result.")
        if not created:
            if not self._artifact_store.exists(owner_id, expected_ref):
                raise ProductFactoryError(
                    "ArtifactStore rejected package creation but the existing object could not be reconciled."
                )
            existing = self._artifact_store.get_bytes(owner_id, expected_ref)
            if not hmac.compare_digest(hashlib.sha256(existing).hexdigest(), package_sha256):
                raise ProductFactoryError(
                    "A different package already occupies this factory-job artifact key; refusing to overwrite it."
                )
            return expected_ref

        stored = self._artifact_store.get_bytes(owner_id, expected_ref)
        if not hmac.compare_digest(hashlib.sha256(stored).hexdigest(), package_sha256):
            raise ProductFactoryError("Stored package digest does not match the accepted build effect.")
        return expected_ref

    def _renew_build_job_lease(self, token: str, job_id: str, lease_id: str) -> bool:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            renewed = conn.execute(
                "UPDATE product_jobs SET leased_until=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND lease_id=? AND stage='generating' AND status='running'",
                (now + _FACTORY_JOB_LEASE_SECONDS, now, job_id, owner, lease_id),
            )
            return int(renewed.rowcount) == 1

    @contextmanager
    def _build_job_lease_heartbeat(
        self, token: str, job_id: str, lease_id: str
    ) -> Iterator[threading.Event]:
        """Renew the factory lease while deterministic generation or storage is in progress."""
        stop = threading.Event()
        lease_lost = threading.Event()
        interval = _FACTORY_JOB_HEARTBEAT_INTERVAL_SECONDS

        def keep_factory_lease() -> None:
            while not stop.wait(interval):
                try:
                    renewed = self._renew_build_job_lease(token, job_id, lease_id)
                except Exception:
                    renewed = False
                if not renewed:
                    lease_lost.set()
                    return

        heartbeat = threading.Thread(
            target=keep_factory_lease,
            name=f"factory-lease-{job_id[:8]}",
            daemon=True,
        )
        heartbeat.start()
        try:
            yield lease_lost
        finally:
            stop.set()
            heartbeat.join(timeout=max(1.0, interval + 1.0))

    def run_job(self, token: str, job_id: str) -> dict[str, Any]:
        """Claim job lease, build deliverables, run QA checks, save ZIP package, and register files."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if binding is None:
                raise ProductFactoryError("A current owner-approved specification revision is required before generation.")
            root, approved_revision, approved_model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            if root["product_id"] != row["product_id"] or root["product_type"] != row["product_type"]:
                raise ProductFactoryError("Factory job no longer matches its approved specification.")
            try:
                generation_metadata = json.loads(approved_revision["generation_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise StateStorageError("Approved specification generation metadata is invalid.") from exc
            canonical_spec = _factory_payload_from_specification(approved_model, row["product_type"], generation=generation_metadata)
            try:
                stored_spec = json.loads(row["spec_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise StateStorageError("Factory job specification JSON is invalid.") from exc
            if stored_spec != canonical_spec:
                raise ProductFactoryError("Factory job payload differs from its approved specification revision.")
            replay_completed = bool(row["package_path"]) and row["status"] == "completed"
            if replay_completed:
                # The worker may have lost its lease after this durable package
                # and QA binding were committed. Verify and return that receipt;
                # do not claim another factory attempt or repeat the artifact write.
                pass
            else:
                expired_factory_lease = (
                    row["stage"] == "generating"
                    and bool(row["lease_id"])
                    and row["leased_until"] is not None
                    and int(row["leased_until"]) <= now
                )
                if row["stage"] not in {"generation_queued", "failed"} and not expired_factory_lease:
                    raise ProductFactoryError(f"Job in stage '{row['stage']}' cannot be started.")
                if int(row["attempts"] or 0) >= _MAX_JOB_ATTEMPTS:
                    raise ProductFactoryError(f"Maximum retry attempts ({_MAX_JOB_ATTEMPTS}) reached for this job.")
                attempt_num = int(row["attempts"] or 0) + 1
                lease_id = secrets.token_hex(16)
                if expired_factory_lease:
                    claim_condition = "stage='generating' AND lease_id=? AND leased_until<=?"
                    claim_state: tuple[Any, ...] = (row["lease_id"], now)
                else:
                    claim_condition = "stage=? AND status=?"
                    claim_state = (row["stage"], row["status"])
                claimed = conn.execute(
                    "UPDATE product_jobs SET stage='generating', status='running', attempts=?, lease_id=?, leased_until=?, error_detail='', updated_at=? "
                    f"WHERE id=? AND owner_id=? AND {claim_condition}",
                    (attempt_num, lease_id, now + _FACTORY_JOB_LEASE_SECONDS, now, job_id, owner, *claim_state),
                )
                if claimed.rowcount != 1:
                    raise ProductFactoryError("Factory build lease was concurrently claimed; refusing duplicate work.")
                product = conn.execute(
                    "SELECT * FROM products WHERE id=? AND owner_id=?",
                    (row["product_id"], owner),
                ).fetchone()
                product_dict = dict(product)
                job_type = row["product_type"]
                spec = json.loads(row["spec_json"])
                approved_revision_id = binding["revision_id"]
                approved_revision_hash = binding["revision_hash"]
                acceptance_criteria = list(approved_model.acceptance_criteria)

        if replay_completed:
            verified = self.verify_package(token, job_id)
            if verified.get("verified") is not True:
                raise ProductFactoryError("Completed factory package could not be reconciled from durable evidence.")
            return self.get_job(token, job_id)
        with self._build_job_lease_heartbeat(token, job_id, lease_id) as lease_lost:
            return self._run_claimed_build(
                token,
                job_id,
                lease_id,
                product_dict=product_dict,
                job_type=job_type,
                spec=spec,
                approved_revision_id=approved_revision_id,
                approved_revision_hash=approved_revision_hash,
                acceptance_criteria=acceptance_criteria,
                lease_lost=lease_lost,
            )

    def _run_claimed_build(
        self,
        token: str,
        job_id: str,
        lease_id: str,
        *,
        product_dict: dict[str, Any],
        job_type: str,
        spec: dict[str, Any],
        approved_revision_id: str,
        approved_revision_hash: str,
        acceptance_criteria: list[str],
        lease_lost: threading.Event,
    ) -> dict[str, Any]:
        try:
            version_history = self._versions.list(token, product_dict["id"])
            package_bytes, main_name, main_mime, extra_qa = self._build_and_qa_package(
                product=product_dict,
                product_type=job_type,
                spec=spec,
                specification_revision_id=approved_revision_id,
                specification_revision_hash=approved_revision_hash,
                version_history=version_history,
            )
            package_files = extract_package_files(package_bytes)
            qa_report = run_product_qa(
                job_type,
                package_files,
                acceptance_criteria=acceptance_criteria,
                format_checks=extra_qa.get("format_checks", {}),
                package_bytes=len(package_bytes),
                archive_integrity=True,
                acceptance_revision_hash=approved_revision_hash,
                acceptance_revision_id=approved_revision_id,
                revision_binding_verified=True,
            )
            qa_report.update({
                "version": product_dict["version"],
                "spec_hash": extra_qa.get("spec_hash", ""),
                "package_sha256": hashlib.sha256(package_bytes).hexdigest(),
                "file_count": len(package_files),
                "required_files_present": True,
                "zip_reopen_verified": True,
                "secret_scan_clean": bool(next((item["passed"] for item in qa_report["tests"] if item["id"] == "secret_scan"), False)),
                "placeholder_scan_clean": bool(next((item["passed"] for item in qa_report["tests"] if item["id"] == "placeholder_scan"), False)),
                "reproducible_manifest": bool(next((item["passed"] for item in qa_report["tests"] if item["id"] == "manifest_checksums"), False)),
            })
        except Exception as exc:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now2):
                failed = conn.execute(
                    "UPDATE product_jobs SET stage='failed', status='failed', error_detail=?, updated_at=? WHERE id=? AND owner_id=? AND lease_id=?",
                    (str(exc)[:900], now2, job_id, owner_id, lease_id),
                )
                if failed.rowcount == 1:
                    conn.execute(
                        "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                        (now2, owner_id, "factory_job_failed", "product_factory_job", job_id),
                    )
            raise ProductFactoryError(str(exc)) from exc

        # The ArtifactStore key is scoped to this owner/product/factory job so a
        # retry cannot overwrite another build. Persist its intent before the
        # write, then read back and hash-check any accepted object on replay.
        slug = _safe_slug(product_dict["title"])
        pkg_name = f"{slug}-v{product_dict['version']}.zip"
        package_namespace = f"{product_dict['id']}/factory_jobs/{job_id}"
        pkg_ref = self._artifact_store.ref_for(
            product_dict["owner_id"], package_namespace, pkg_name
        )
        package_sha256 = hashlib.sha256(package_bytes).hexdigest()
        pkg_hash = bytes.fromhex(package_sha256)

        try:
            if lease_lost.is_set():
                raise ProductFactoryError(
                    "Product Factory build lease was lost before artifact acceptance; retry will reconcile the package effect."
                )
            qa_report = self._record_build_artifact_effect(
                token,
                job_id,
                lease_id,
                qa_report=qa_report,
                package_ref=pkg_ref,
                package_sha256=package_sha256,
                status="prepared",
            )
            if lease_lost.is_set():
                raise ProductFactoryError(
                    "Product Factory build lease was lost before the write-once artifact call; retry will reconcile the package effect."
                )
            pkg_ref = self._put_build_package_once(
                owner_id=product_dict["owner_id"],
                namespace=package_namespace,
                filename=pkg_name,
                package_bytes=package_bytes,
                package_sha256=package_sha256,
            )
            if lease_lost.is_set():
                raise ProductFactoryError(
                    "Product Factory build lease was lost after artifact acceptance; retry will reconcile the package effect."
                )
            qa_report = self._record_build_artifact_effect(
                token,
                job_id,
                lease_id,
                qa_report=qa_report,
                package_ref=pkg_ref,
                package_sha256=package_sha256,
                status="accepted",
            )

            # state_operations enforces owner-scoped request-hash idempotency.
            # Keep these keys stable across worker/factory lease attempts; a
            # content change under the same job key is rejected as a conflict.
            operation_base = f"factory_{job_id}_build"
            self._deliverables.add(
                token,
                product_dict["id"],
                pkg_name,
                len(package_bytes),
                "application/zip",
                operation_key=f"{operation_base}_deliverable",
                file_hash=pkg_hash,
            )
            self._files.add(
                token,
                product_dict["id"],
                main_name,
                len(package_bytes),
                main_mime,
                operation_key=f"{operation_base}_file",
                file_hash=pkg_hash,
            )

            next_stage = "quality_review" if qa_report.get("server_passed") else "failed"
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now3):
                saved = conn.execute(
                    "UPDATE product_jobs SET stage=?, status=?, qa_report_json=?, package_path=?, updated_at=? WHERE id=? AND owner_id=? AND lease_id=? AND stage='generating' AND status='running'",
                    (
                        next_stage,
                        "completed" if qa_report.get("server_passed") else "failed",
                        json.dumps(qa_report, ensure_ascii=True),
                        pkg_ref,
                        now3,
                        job_id,
                        owner_id,
                        lease_id,
                    ),
                )
                if saved.rowcount != 1:
                    raise ProductFactoryError(
                        "Product Factory build lease was lost before the result was committed; retry will reconcile its effect."
                    )
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                    (now3, owner_id, "factory_job_completed" if qa_report.get("server_passed") else "factory_job_failed", "product_factory_job", job_id),
                )
        except Exception as exc:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now4):
                failed = conn.execute(
                    "UPDATE product_jobs SET stage='failed', status='failed', error_detail=?, updated_at=? "
                    "WHERE id=? AND owner_id=? AND lease_id=? AND stage='generating' AND status='running'",
                    (str(exc)[:900], now4, job_id, owner_id, lease_id),
                )
                if failed.rowcount == 1:
                    conn.execute(
                        "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                        (now4, owner_id, "factory_job_failed", "product_factory_job", job_id),
                    )
            if isinstance(exc, ProductFactoryError):
                raise
            raise ProductFactoryError(str(exc)) from exc
        return self.get_job(token, job_id)

    def retry_job(self, token: str, job_id: str, *, spec: dict[str, Any] | None = None) -> dict[str, Any]:
        """Retry only the unchanged payload bound to the same approved revision."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["stage"] != "failed":
                raise ProductFactoryError("Only failed factory jobs can be retried.")
            if int(row["attempts"] or 0) >= _MAX_JOB_ATTEMPTS:
                raise ProductFactoryError(f"Maximum retry attempts ({_MAX_JOB_ATTEMPTS}) reached for this job.")
            binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if binding is None:
                raise ProductFactoryError("A current owner-approved specification revision is required before retrying.")
            _root, approved_revision, model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            try:
                generation_metadata = json.loads(approved_revision["generation_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise StateStorageError("Approved specification generation metadata is invalid.") from exc
            canonical_spec = _factory_payload_from_specification(model, row["product_type"], generation=generation_metadata)
            if spec is not None:
                if not isinstance(spec, dict):
                    raise ProductFactoryError("spec must be a JSON object.")
                try:
                    supplied_json = json.dumps(spec, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                except (TypeError, ValueError) as exc:
                    raise ProductFactoryError("spec must contain JSON-compatible values only.") from exc
                expected_json = json.dumps(canonical_spec, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
                if supplied_json != expected_json:
                    raise ProductFactoryError("A retry cannot change the approved specification payload; revise and approve a new specification instead.")
            canonical_json = json.dumps(canonical_spec, ensure_ascii=True, separators=(",", ":"))
            if row["spec_json"] != canonical_json:
                raise ProductFactoryError("Factory job payload differs from its approved specification revision.")
            conn.execute(
                "UPDATE product_jobs SET stage='generation_queued', status='queued', error_detail='', updated_at=? WHERE id=? AND owner_id=?",
                (now, job_id, owner),
            )
        return self.run_job(token, job_id)

    def _get_job_and_owner(self, token: str, job_id: str) -> tuple[dict[str, Any], str]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._row_to_dict(row), owner

    def _package_export_context(
        self, token: str, job_id: str
    ) -> tuple[dict[str, Any], str, dict[str, Any] | None]:
        """Read package metadata and refuse a stale QA-to-approved-revision binding."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            binding_row = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            job = self._row_to_dict(row)
            if binding_row is None:
                return job, owner, None

            binding = dict(binding_row)
            root, _revision, _model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            if root["product_id"] != row["product_id"] or root["product_type"] != row["product_type"]:
                raise ProductFactoryError("Factory job no longer matches its approved specification revision binding.")

            qa = job.get("qa_report")
            if (
                not isinstance(qa, dict)
                or qa.get("specification_revision_id") != binding["revision_id"]
                or not isinstance(qa.get("specification_revision_hash"), str)
                or not hmac.compare_digest(qa["specification_revision_hash"], binding["revision_hash"])
            ):
                raise ProductFactoryError(
                    "Product QA specification revision binding does not match the current approved revision."
                )
            return job, owner, binding

    @staticmethod
    def _assert_manifest_revision_binding(manifest: Mapping[str, Any], binding: Mapping[str, Any] | None) -> None:
        if binding is None:
            return
        revision = manifest.get("specification_revision")
        if (
            not isinstance(revision, dict)
            or revision.get("id") != binding.get("revision_id")
            or not isinstance(revision.get("sha256"), str)
            or not hmac.compare_digest(revision["sha256"], str(binding.get("revision_hash") or ""))
        ):
            raise ProductFactoryError(
                "Package MANIFEST.json specification revision binding does not match the current approved revision."
            )

    def _bound_job_context(self, token: str, job_id: str) -> tuple[dict[str, Any], str, dict[str, Any], ProductSpecification, str]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if binding is None:
                raise ProductFactoryError("A current owner-approved specification revision is required for Product QA.")
            root, _revision, model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            if root["product_id"] != row["product_id"] or root["product_type"] != row["product_type"]:
                raise ProductFactoryError("Factory job no longer matches its approved specification.")
            return self._row_to_dict(row), owner, dict(binding), model, row["qa_report_json"]

    @staticmethod
    def _assert_qa_approvable(
        qa: dict[str, Any],
        *,
        product_type: str,
        revision_id: str,
        revision_hash_value: str,
        criteria: list[str],
    ) -> None:
        if not qa_report_valid_for_approval(
            qa,
            product_type=product_type,
            revision_id=revision_id,
            revision_hash_value=revision_hash_value,
            acceptance_criteria=criteria,
        ):
            raise ProductFactoryError(
                "Product QA evidence, acceptance results, package revision, and required browser or owner-review gates must all pass for this exact approved specification."
            )

    def preview_job(self, token: str, job_id: str) -> dict[str, Any]:
        """Return an owner-scoped preview from the verified package without executing artifacts."""
        job, _owner, binding, model, _qa_json = self._bound_job_context(token, job_id)
        if not job.get("package_path"):
            raise ProductFactoryError("The generated project package is not available yet.")
        qa = job.get("qa_report", {})
        criteria_rows = qa.get("acceptance_criteria", []) if isinstance(qa, dict) else []
        if job["product_type"] != "website_asset":
            package_bytes, _package_name = self.read_package_bytes(token, job_id, verify=True)
            package_files = extract_package_files(package_bytes)
            preview_bytes = package_files.get("preview.html", b"")
            try:
                static_preview_html = preview_bytes.decode("utf-8", errors="strict")
            except UnicodeDecodeError as exc:
                raise ProductFactoryError("The static product preview is not valid UTF-8.") from exc
            if (
                not static_preview_html
                or len(static_preview_html.encode("utf-8")) > 24_000
                or re.search(r"<(?:script|iframe|object|embed|form)\b", static_preview_html, re.IGNORECASE)
                or "script-src 'none'" not in static_preview_html
                or "connect-src 'none'" not in static_preview_html
            ):
                raise ProductFactoryError("The packaged static preview failed the isolated-preview safety checks.")
            try:
                design = get_design_template(model.design_template)
            except ValueError:
                design = get_design_template("minimal")
            return {
                "job_id": job_id,
                "stage": job["stage"],
                "status": job["status"],
                "product_type": job["product_type"],
                "specification_revision_id": binding["revision_id"],
                "specification_revision_hash": binding["revision_hash"],
                "product": {
                    "title": model.product_name[:120],
                    "description": model.description[:500],
                    "target_audience": list(model.target_customers[:4]),
                    "template_id": model.design_template,
                    "template_name": design["name"],
                    "brand_identity": model.brand_identity.to_dict(),
                    "auth_enabled": False,
                    "default_role": "",
                    "routes": [],
                    "features": [],
                },
                "acceptance_criteria": [
                    {
                        "id": row.get("id", f"AC-{index + 1}"),
                        "name": str(model.acceptance_criteria[index])[:500] if index < len(model.acceptance_criteria) else "Acceptance criterion",
                        **{key: row.get(key) for key in ("status", "passed", "evidence", "failure_details", "suggested_fix", "check_ids", "retest_status")},
                    }
                    for index, row in enumerate(criteria_rows[:50])
                    if isinstance(row, dict)
                ],
                "qa_report": qa,
                "static_preview_html": static_preview_html,
                "preview_mode": "sandboxed_script_free_file_preview",
                "note": "This preview uses the verified package's static HTML snapshot inside a script-disabled, isolated iframe. It does not run generated project code. Review the package and manual acceptance criteria before approval.",
            }
        package_bytes, _filename = self.read_package_bytes(token, job_id, verify=True)
        package_files = extract_package_files(package_bytes)
        try:
            app_config = json.loads(package_files["website_app/app/app_config.json"].decode("utf-8"))
        except (KeyError, UnicodeDecodeError, ValueError) as exc:
            raise ProductFactoryError("The generated application preview manifest is invalid.") from exc
        if not isinstance(app_config, dict):
            raise ProductFactoryError("The generated application preview manifest is invalid.")
        routes = app_config.get("pages", [])
        features = app_config.get("features", [])
        if not isinstance(routes, list) or not isinstance(features, list):
            raise ProductFactoryError("The generated application preview manifest is invalid.")
        safe_routes = [
            {key: str(page.get(key, ""))[:160] for key in ("path", "label", "title", "kind")}
            | {"roles": [str(role)[:80] for role in page.get("roles", [])[:8] if isinstance(role, str)]}
            for page in routes[:24]
            if isinstance(page, dict)
            and isinstance(page.get("path"), str)
            and page["path"].startswith("/")
            and len(page["path"]) <= 200
        ]
        if app_config.get("auth_enabled"):
            safe_routes.extend([
                {"path": "/login", "label": "Sign in", "title": "Sign in", "kind": "login", "roles": []},
                {"path": "/register", "label": "Create account", "title": "Create account", "kind": "register", "roles": []},
            ])
        safe_features = [
            {"name": str(item.get("name", ""))[:100], "description": str(item.get("description", ""))[:240]}
            for item in features[:12]
            if isinstance(item, dict)
        ]
        qa = job.get("qa_report", {})
        criteria_rows = qa.get("acceptance_criteria", []) if isinstance(qa, dict) else []
        return {
            "job_id": job_id,
            "stage": job["stage"],
            "status": job["status"],
            "product_type": job["product_type"],
            "specification_revision_id": binding["revision_id"],
            "specification_revision_hash": binding["revision_hash"],
            "product": {
                "title": str(app_config.get("site_title") or model.product_name)[:120],
                "description": str(app_config.get("site_description") or "")[:500],
                "target_audience": [str(value)[:160] for value in app_config.get("target_audience", [])[:4] if isinstance(value, str)],
                "template_id": str(app_config.get("id") or "")[:80],
                "template_name": str(app_config.get("template_name") or "")[:120],
                "auth_enabled": bool(app_config.get("auth_enabled")),
                "default_role": str(app_config.get("default_role") or "")[:80],
                "routes": safe_routes,
                "features": safe_features,
            },
            "acceptance_criteria": [
                {
                    "id": row.get("id", f"AC-{index + 1}"),
                    "name": str(model.acceptance_criteria[index])[:500] if index < len(model.acceptance_criteria) else "Acceptance criterion",
                    **{key: row.get(key) for key in ("status", "passed", "evidence", "failure_details", "suggested_fix", "check_ids", "retest_status")},
                }
                for index, row in enumerate(criteria_rows[:50])
                if isinstance(row, dict)
            ],
            "qa_report": qa,
            "preview_mode": "data_only_no_app_code_execution_no_persistence",
            "note": "The preview renderer displays approved specification data only; it does not run customer code or write to production data.",
        }

    def record_browser_qa(
        self,
        token: str,
        job_id: str,
        *,
        checks: list[dict[str, Any]],
        screenshots: list[dict[str, Any]] | None = None,
        specification_revision_id: str | None = None,
        specification_revision_hash: str | None = None,
        package_sha256: str | None = None,
        observation_source: str | None = None,
    ) -> dict[str, Any]:
        """Record owner-browser observations against the exact job/revision/package.

        API callers provide the binding they observed before running browser checks
        and declare an allow-listed owner-claimed observation_source. The service
        verifies the binding, not browser provenance. Internal callers may omit
        those declarations, but persisted evidence is always bound to the current
        owner-scoped job, approved revision, and verified package digest.
        """
        _job, _owner, binding, _model, _qa_json = self._bound_job_context(token, job_id)
        expected_binding = (
            specification_revision_id,
            specification_revision_hash,
            package_sha256,
        )
        if any(value is not None for value in expected_binding):
            if not all(isinstance(value, str) and value for value in expected_binding):
                raise ProductFactoryError("Browser QA must include the exact specification revision and package digest together.")
            if (
                specification_revision_id != binding["revision_id"]
                or not hmac.compare_digest(str(specification_revision_hash), binding["revision_hash"])
            ):
                raise ProductFactoryError("The specification revision changed since browser QA was captured; reload Product QA.")
        if observation_source is not None:
            allowed_sources = {
                "sandboxed_data_preview",
                "generated_application_chromium",
                "manual_owner_review",
            }
            if not isinstance(observation_source, str) or observation_source not in allowed_sources:
                raise ProductFactoryError("Browser QA observation_source is not allowed.")
            submitted_ids = {
                item.get("id") for item in checks if isinstance(item, dict)
            } if isinstance(checks, list) else set()
            browser_check_ids = {
                "browser_console_errors",
                "browser_interactions",
                "browser_accessibility",
                "browser_responsiveness",
                "browser_navigation",
                "browser_performance",
            }
            has_browser_observations = bool(submitted_ids & browser_check_ids)
            has_manual_observation = "human_review_plan" in submitted_ids
            if observation_source == "manual_owner_review":
                if has_browser_observations or not has_manual_observation:
                    raise ProductFactoryError("manual_owner_review must contain only the owner manual-review check.")
            elif has_manual_observation or not has_browser_observations:
                raise ProductFactoryError("Browser observations must use a browser observation_source, not manual_owner_review.")
        verification = self.verify_package(token, job_id)
        if package_sha256 is not None and not hmac.compare_digest(package_sha256, verification["package_sha256"]):
            raise ProductFactoryError("The package digest changed since browser QA was captured; reload Product QA.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["stage"] not in {"quality_review", "failed"}:
                raise ProductFactoryError("Browser QA can only be recorded for a job awaiting quality review.")
            current_binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if current_binding is None or current_binding["revision_id"] != binding["revision_id"] or not hmac.compare_digest(current_binding["revision_hash"], binding["revision_hash"]):
                raise ProductFactoryError("The approved specification binding changed; reload Product QA.")
            _root, _revision, current_model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=current_binding["specification_id"],
                revision_id=current_binding["revision_id"],
                expected_hash=current_binding["revision_hash"],
            )
            qa = json.loads(row["qa_report_json"])
            if qa.get("qa_version") != 2 or not qa.get("server_passed"):
                raise ProductFactoryError("Server-side Product QA must pass before browser evidence can be recorded.")
            if qa.get("package_sha256") != verification["package_sha256"]:
                raise ProductFactoryError("The package changed while browser QA was being recorded; reload Product QA.")
            if not hmac.compare_digest(str(qa.get("specification_revision_hash") or ""), current_binding["revision_hash"]):
                raise ProductFactoryError("Product QA evidence does not match the current specification binding.")
            updated = update_browser_checks(
                qa,
                checks,
                screenshots or [],
                acceptance_criteria=list(current_model.acceptance_criteria),
            )
            has_human_evidence = any(
                isinstance(item, dict) and item.get("id") == "human_review_plan"
                for item in updated.get("tests", [])
            )
            declared_source = observation_source or "internal_service_unattributed"
            updated["browser_review"] = {
                "source": declared_source,
                "observation_source": observation_source,
                "recorded_at": now,
                "job_id": job_id,
                "specification_revision_id": binding["revision_id"],
                "specification_revision_hash": binding["revision_hash"],
                "package_sha256": verification["package_sha256"],
                "acceptance_hash": updated["acceptance_hash"],
                "evidence_note": (
                    "Owner-claimed; this does not independently attest to browser execution."
                    if observation_source is not None else
                    "Internal service call; browser provenance is not independently attested."
                ) + (
                    " Owner attests to manual review of the verified package; this is not automated verification."
                    if has_human_evidence else ""
                ),
            }
            if not qa_report_valid_for_approval(
                updated,
                product_type=row["product_type"],
                revision_id=binding["revision_id"],
                revision_hash_value=binding["revision_hash"],
                acceptance_criteria=list(current_model.acceptance_criteria),
                require_passed=False,
            ):
                raise ProductFactoryError("Updated QA evidence is inconsistent with the approved specification or required gates.")
            updated_json = json.dumps(updated, ensure_ascii=True, separators=(",", ":"))
            if len(updated_json) > 15_800:
                raise ProductFactoryError("Product QA report exceeds the safe report-size budget.")
            conn.execute(
                "UPDATE product_jobs SET qa_report_json=?, status='completed', updated_at=? WHERE id=? AND owner_id=?",
                (updated_json, now, job_id, owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "product_qa_browser_review_recorded", "product_factory_job", job_id),
            )
            saved = conn.execute("SELECT * FROM product_jobs WHERE id=? AND owner_id=?", (job_id, owner)).fetchone()
        return self._row_to_dict(saved)

    def read_browser_qa(self, token: str, job_id: str) -> dict[str, Any] | None:
        """Read persisted owner-browser observations only while their binding is current."""
        job, _owner, binding, _model, _qa_json = self._bound_job_context(token, job_id)
        qa = job.get("qa_report")
        if not isinstance(qa, dict):
            raise ProductFactoryError("The Product QA report is invalid.")
        review = qa.get("browser_review")
        if review is None:
            existing_tests = qa.get("tests", [])
            has_unbound_observations = any(
                isinstance(item, dict)
                and (
                    str(item.get("id", "")).startswith("browser_")
                    or item.get("id") == "human_review_plan"
                )
                and item.get("status") in {"passed", "failed"}
                for item in existing_tests
            ) if isinstance(existing_tests, list) else False
            if has_unbound_observations:
                raise ProductFactoryError("Stored browser observations are missing their job/revision/package binding; record them again.")
            return None
        if not isinstance(review, dict):
            raise ProductFactoryError("Stored browser QA binding is invalid; rerun Product QA.")

        verification = self.verify_package(token, job_id)
        current_job, _current_owner, current_binding, current_model, _current_qa_json = self._bound_job_context(token, job_id)
        current_qa = current_job.get("qa_report")
        current_review = current_qa.get("browser_review") if isinstance(current_qa, dict) else None
        if (
            binding["revision_id"] != current_binding["revision_id"]
            or not hmac.compare_digest(binding["revision_hash"], current_binding["revision_hash"])
            or not isinstance(current_qa, dict)
            or not isinstance(current_review, dict)
            or current_review != review
        ):
            raise ProductFactoryError("Browser QA evidence changed while it was being read; reload Product QA.")
        if (
            current_review.get("job_id") != job_id
            or current_review.get("specification_revision_id") != current_binding["revision_id"]
            or not hmac.compare_digest(str(current_review.get("specification_revision_hash") or ""), current_binding["revision_hash"])
            or not hmac.compare_digest(str(current_review.get("package_sha256") or ""), verification["package_sha256"])
            or current_qa.get("specification_revision_id") != current_binding["revision_id"]
            or not hmac.compare_digest(str(current_qa.get("specification_revision_hash") or ""), current_binding["revision_hash"])
            or not hmac.compare_digest(str(current_qa.get("package_sha256") or ""), verification["package_sha256"])
            or not hmac.compare_digest(str(current_review.get("acceptance_hash") or ""), str(current_qa.get("acceptance_hash") or ""))
        ):
            raise ProductFactoryError("Browser QA evidence is stale for the current Product Factory job, specification revision, or package digest.")
        if not qa_report_valid_for_approval(
            current_qa,
            product_type=current_job["product_type"],
            revision_id=current_binding["revision_id"],
            revision_hash_value=current_binding["revision_hash"],
            acceptance_criteria=list(current_model.acceptance_criteria),
            require_passed=False,
        ):
            raise ProductFactoryError("Stored browser QA evidence is inconsistent with the approved revision.")

        stored_browser_tests = current_qa.get("browser_tests", [])
        stored_tests = current_qa.get("tests")
        if (
            not isinstance(stored_browser_tests, list)
            or not isinstance(stored_tests, list)
            or any(not isinstance(item, dict) for item in stored_browser_tests)
        ):
            raise ProductFactoryError("Stored browser-QA checks are invalid.")
        report_browser_tests = [
            dict(item)
            for item in stored_tests
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"].startswith("browser_")
        ]
        if [dict(item) for item in stored_browser_tests if isinstance(item, dict)] != report_browser_tests:
            raise ProductFactoryError("Stored browser-QA checks do not match the persisted Product QA report.")
        checks = [
            dict(item)
            for item in stored_browser_tests
            if isinstance(item, dict) and item.get("status") in {"passed", "failed"}
        ]
        if not any(item.get("id") == "human_review_plan" for item in checks):
            checks.extend(
                dict(item)
                for item in current_qa.get("tests", [])
                if isinstance(item, dict)
                and item.get("id") == "human_review_plan"
                and item.get("status") in {"passed", "failed"}
            )
        if not checks:
            raise ProductFactoryError("Stored browser QA binding has no persisted observations.")
        return {
            "job_id": job_id,
            "specification_revision_id": current_binding["revision_id"],
            "specification_revision_hash": current_binding["revision_hash"],
            "package_sha256": verification["package_sha256"],
            "acceptance_hash": current_qa["acceptance_hash"],
            "checks": checks,
            "browser_review": dict(current_review),
        }

    def preview_safe_repair(self, token: str, job_id: str, check_id: str) -> dict[str, Any]:
        """Produce an uncommitted diff for an allow-listed repair recipe."""
        job, _owner, _binding, _model, _qa_json = self._bound_job_context(token, job_id)
        if job["product_type"] != "website_asset":
            raise ProductFactoryError("Safe source repair is available for generated website projects only.")
        if job["stage"] not in {"quality_review", "failed"}:
            raise ProductFactoryError("A repair proposal is available only while the job awaits QA review.")
        qa = job.get("qa_report", {})
        findings = [item for item in qa.get("tests", []) if isinstance(item, dict) and item.get("id") == check_id]
        browser_findings = [item for item in qa.get("browser_tests", []) if isinstance(item, dict) and item.get("id") == "browser_responsiveness"]
        if not ((findings and not findings[0].get("passed")) or (check_id == "responsive_layout" and browser_findings and not browser_findings[0].get("passed"))):
            raise ProductFactoryError("A failed QA finding is required before a repair can be proposed.")
        package_bytes, _filename = self.read_package_bytes(token, job_id, verify=True)
        expected_package_sha = qa.get("package_sha256")
        if not isinstance(expected_package_sha, str) or not hmac.compare_digest(hashlib.sha256(package_bytes).hexdigest(), expected_package_sha):
            raise ProductFactoryError("Safe repair requires the exact QA-bound package; rerun server QA before proposing a repair.")
        package_files = extract_package_files(package_bytes)
        _repaired_files, repair_data = apply_safe_repair(package_files, check_id)
        repair: dict[str, Any] = dict(repair_data)
        repair["confirmation_sha256"] = hashlib.sha256(repair["diff"].encode("utf-8")).hexdigest()
        repair["allowlisted_recipe"] = True
        repair["model_output_executed"] = False
        return repair

    def apply_safe_repair(
        self,
        token: str,
        job_id: str,
        *,
        check_id: str,
        confirmed: bool,
        confirmation_sha256: str,
        repair_number: int | None = None,
    ) -> dict[str, Any]:
        """Apply an allow-listed, owner-confirmed repair and preserve its durable sequence number."""
        if repair_number is not None and (type(repair_number) is not int or not 1 <= repair_number <= 5):
            raise ProductFactoryError("repair_number must be an integer between 1 and 5.")
        if confirmed is not True or not isinstance(confirmation_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", confirmation_sha256):
            raise ProductFactoryError("An explicit owner approval of the exact repair diff is required.")
        job, owner, binding, model, original_qa_json = self._bound_job_context(token, job_id)
        if job["product_type"] != "website_asset" or job["stage"] not in {"quality_review", "failed"}:
            raise ProductFactoryError("Only website jobs awaiting quality review can accept a safe repair.")
        qa = job.get("qa_report", {})
        findings = [item for item in qa.get("tests", []) if isinstance(item, dict) and item.get("id") == check_id]
        browser_findings = [item for item in qa.get("browser_tests", []) if isinstance(item, dict) and item.get("id") == "browser_responsiveness"]
        if not ((findings and not findings[0].get("passed")) or (check_id == "responsive_layout" and browser_findings and not browser_findings[0].get("passed"))):
            raise ProductFactoryError("A failed QA finding is required before applying a repair.")
        package_bytes, _filename = self.read_package_bytes(token, job_id, verify=True)
        expected_package_sha = qa.get("package_sha256")
        if not isinstance(expected_package_sha, str) or not hmac.compare_digest(hashlib.sha256(package_bytes).hexdigest(), expected_package_sha):
            raise ProductFactoryError("Safe repair requires the exact QA-bound package; rerun server QA before applying a repair.")
        package_files = extract_package_files(package_bytes)
        repaired_files, repair = apply_safe_repair(package_files, check_id)
        expected_diff_hash = hashlib.sha256(repair["diff"].encode("utf-8")).hexdigest()
        if not hmac.compare_digest(expected_diff_hash, confirmation_sha256):
            raise ProductFactoryError("The repair diff changed after review; request a new proposal before applying it.")
        new_package_bytes = build_package(repaired_files)
        if len(new_package_bytes) > _MAX_PACKAGE_BYTES:
            raise ProductFactoryError("Repaired package exceeds the 10 MiB archive limit.")
        new_package_files = extract_package_files(new_package_bytes)
        new_qa = run_product_qa(
            job["product_type"],
            new_package_files,
            acceptance_criteria=list(model.acceptance_criteria),
            format_checks=qa.get("format_checks", {}),
            package_bytes=len(new_package_bytes),
            archive_integrity=True,
            acceptance_revision_hash=binding["revision_hash"],
            acceptance_revision_id=binding["revision_id"],
            revision_binding_verified=True,
        )
        new_qa.update({
            "version": job["qa_report"].get("version", "1.0.0"),
            "spec_hash": job["qa_report"].get("spec_hash", ""),
            "package_sha256": hashlib.sha256(new_package_bytes).hexdigest(),
            "file_count": len(new_package_files),
            "required_files_present": True,
            "zip_reopen_verified": True,
            "secret_scan_clean": bool(next((item["passed"] for item in new_qa["tests"] if item["id"] == "secret_scan"), False)),
            "placeholder_scan_clean": bool(next((item["passed"] for item in new_qa["tests"] if item["id"] == "placeholder_scan"), False)),
            "reproducible_manifest": bool(next((item["passed"] for item in new_qa["tests"] if item["id"] == "manifest_checksums"), False)),
        })
        new_qa["repair_history"] = [dict(item) for item in qa.get("repair_history", []) if isinstance(item, dict)][-1:]
        new_qa = add_repair_to_report(
            new_qa,
            repair,
            retest_passed=bool(new_qa.get("server_passed")),
            repair_number=repair_number,
        )
        product = self._products.get(token, job["product_id"])
        repair_number = repair_number or len(new_qa.get("repair_history", []))
        package_name = f"{_safe_slug(product['title'])}-v{product['version']}-qa{repair_number}.zip"
        package_ref = self._artifact_store.put_bytes(product["owner_id"], product["id"], package_name, new_package_bytes)
        operation_base = f"factory_{job_id[:16]}_repair{repair_number}"
        digest_bytes = hashlib.sha256(new_package_bytes).digest()
        self._deliverables.add(
            token, product["id"], package_name, len(new_package_bytes), "application/zip",
            operation_key=f"{operation_base}_deliv"[:128], file_hash=digest_bytes,
        )
        self._files.add(
            token, product["id"], f"website_app/app.py (QA repair {repair_number})", len(new_package_bytes),
            "application/zip", operation_key=f"{operation_base}_file"[:128], file_hash=digest_bytes,
        )
        new_qa_json = json.dumps(new_qa, ensure_ascii=True, separators=(",", ":"))
        if len(new_qa_json) > 15_000:
            raise ProductFactoryError("Repaired Product QA report exceeds the safe report-size budget.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, current_owner, now):
            row = conn.execute("SELECT * FROM product_jobs WHERE id=? AND owner_id=?", (job_id, current_owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["qa_report_json"] != original_qa_json or row["package_path"] != job["package_path"] or row["stage"] not in {"quality_review", "failed"}:
                raise ProductFactoryError("Product QA or review state changed during repair approval; reload the job and review a new diff.")
            current_binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, current_owner),
            ).fetchone()
            if current_binding is None or current_binding["revision_id"] != binding["revision_id"] or not hmac.compare_digest(current_binding["revision_hash"], binding["revision_hash"]):
                raise ProductFactoryError("The approved specification binding changed during repair; reload Product QA.")
            self._approved_specification_snapshot(
                conn,
                current_owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=current_binding["specification_id"],
                revision_id=current_binding["revision_id"],
                expected_hash=current_binding["revision_hash"],
            )
            status = "completed" if new_qa.get("server_passed") else "failed"
            stage = "quality_review" if new_qa.get("server_passed") else "failed"
            conn.execute(
                "UPDATE product_jobs SET stage=?,status=?,qa_report_json=?,package_path=?,updated_at=? WHERE id=? AND owner_id=?",
                (stage, status, new_qa_json, package_ref, now, job_id, current_owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, current_owner, "product_qa_safe_repair_applied", "product_factory_job", job_id),
            )
        self.verify_package(token, job_id)
        return self.get_job(token, job_id)

    def verify_package(self, token: str, job_id: str) -> dict[str, Any]:
        """Verify archived ZIP integrity, required files, manifest checksums, and revision binding."""
        job, owner_id, binding = self._package_export_context(token, job_id)
        pkg_str = job.get("package_path") or ""
        if not pkg_str:
            raise ProductFactoryError("No package generated for this job.")
        try:
            pkg_bytes = self._artifact_store.get_bytes(owner_id, pkg_str)
        except ArtifactStoreError as exc:
            raise ProductFactoryError(str(exc)) from exc
        if not pkg_bytes:
            raise ProductFactoryError("Package file is empty.")

        qa = dict(job.get("qa_report") or {})
        actual_pkg_sha = hashlib.sha256(pkg_bytes).hexdigest()
        expected_pkg_sha = qa.get("package_sha256")
        if binding is not None and (
            not isinstance(expected_pkg_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_pkg_sha)
        ):
            raise ProductFactoryError("Package QA report has no valid SHA-256 digest for its revision binding.")
        if expected_pkg_sha and (
            not isinstance(expected_pkg_sha, str) or not hmac.compare_digest(actual_pkg_sha, expected_pkg_sha)
        ):
            raise ProductFactoryError("Package SHA-256 mismatch against recorded QA report.")

        try:
            with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ProductFactoryError(f"Corrupt ZIP entry: {bad}")
                infolist = zf.infolist()
                names_list = [info.filename for info in infolist]
                if len(names_list) != len(set(names_list)):
                    raise ProductFactoryError("Archive contains duplicate file entries.")
                for arcname in names_list:
                    if ".." in arcname or arcname.startswith("/") or "\\" in arcname:
                        raise ProductFactoryError(f"Unsafe archive entry path: {arcname}")
                names = set(names_list)
                required = {
                "README.md", "USAGE.md", "DESCRIPTION.md", "VERSION", "VERSION_HISTORY.json",
                "LICENSE", "ATTRIBUTION.md", "CHANGELOG.md", "MANIFEST.json", "preview.svg", "preview.html",
                "QA_REPORT.md", "QA_REPORT.json", "documentation/PRODUCT_DOCUMENTATION.md",
            }
                missing = sorted(required - names)
                if missing:
                    raise ProductFactoryError(f"Archive missing required files: {missing}")
                try:
                    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
                except Exception as exc:
                    raise ProductFactoryError("Invalid MANIFEST.json in archive.") from exc
                if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
                    raise ProductFactoryError("MANIFEST.json missing valid 'files' map.")
                self._assert_manifest_revision_binding(manifest, binding)
                if qa.get("spec_hash") and manifest.get("spec_hash") != qa.get("spec_hash"):
                    raise ProductFactoryError("MANIFEST.json spec_hash mismatch.")
                manifest_files = manifest["files"]
                expected_names = set(manifest_files.keys()) | {"MANIFEST.json"}
                if expected_names != names:
                    extra = sorted(names - expected_names)
                    missing_from_zip = sorted(set(manifest_files.keys()) - names)
                    raise ProductFactoryError(f"Archive contents mismatch MANIFEST.json (missing={missing_from_zip}, extra={extra}).")
                for fname, expected_hex in manifest_files.items():
                    content = zf.read(fname)
                    if not content:
                        raise ProductFactoryError(f"Empty file inside archive: {fname}")
                    if hashlib.sha256(content).hexdigest() != expected_hex:
                        raise ProductFactoryError(f"Checksum mismatch for archived file: {fname}")
        except zipfile.BadZipFile as exc:
            raise ProductFactoryError("Archive is not a valid ZIP file.") from exc

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "factory_package_verified", "product_factory_job", job_id),
            )
        return {
            "verified": True,
            "job_id": job_id,
            "package_name": self._artifact_store.display_name(pkg_str),
            "package_bytes": len(pkg_bytes),
            "package_sha256": actual_pkg_sha,
            "file_count": len(manifest_files) + 1,
        }

    def approve_job(self, token: str, job_id: str) -> dict[str, Any]:
        """Promote a job only after exact-revision criteria, server QA, browser QA, and ZIP verification pass."""
        job, _owner, binding, model, original_qa_json = self._bound_job_context(token, job_id)
        if job["stage"] not in {"quality_review", "approved", "ready_to_sell"}:
            raise ProductFactoryError("Job must pass quality_review before approval.")
        qa = job.get("qa_report", {})
        if not isinstance(qa, dict):
            raise ProductFactoryError("The Product QA report is invalid.")
        self._assert_qa_approvable(
            qa,
            product_type=job["product_type"],
            revision_id=binding["revision_id"],
            revision_hash_value=binding["revision_hash"],
            criteria=list(model.acceptance_criteria),
        )
        verification = self.verify_package(token, job_id)
        if not hmac.compare_digest(str(qa.get("package_sha256") or ""), verification["package_sha256"]):
            raise ProductFactoryError("The package changed after QA; rerun verification before approval.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute(
                "SELECT * FROM product_jobs WHERE id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["qa_report_json"] != original_qa_json:
                raise ProductFactoryError("Product QA changed during approval; reload and review the latest report.")
            current_binding = conn.execute(
                "SELECT * FROM product_specification_job_bindings WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
            if current_binding is None or current_binding["revision_id"] != binding["revision_id"] or not hmac.compare_digest(current_binding["revision_hash"], binding["revision_hash"]):
                raise ProductFactoryError("The approved specification binding changed during approval.")
            _root, _revision, current_model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=current_binding["specification_id"],
                revision_id=current_binding["revision_id"],
                expected_hash=current_binding["revision_hash"],
            )
            current_qa = json.loads(row["qa_report_json"])
            self._assert_qa_approvable(
                current_qa,
                product_type=row["product_type"],
                revision_id=current_binding["revision_id"],
                revision_hash_value=current_binding["revision_hash"],
                criteria=list(current_model.acceptance_criteria),
            )
            if not hmac.compare_digest(str(current_qa.get("package_sha256") or ""), verification["package_sha256"]):
                raise ProductFactoryError("The package changed during approval; rerun verification.")
            conn.execute(
                "UPDATE product_jobs SET stage='ready_to_sell', updated_at=? WHERE id=? AND owner_id=?",
                (now, job_id, owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "factory_job_approved", "product_factory_job", job_id),
            )
        return self.get_job(token, job_id)

    def read_package_bytes(self, token: str, job_id: str, *, verify: bool = True) -> tuple[bytes, str]:
        verification = self.verify_package(token, job_id) if verify else None
        job, owner_id, binding = self._package_export_context(token, job_id)
        pkg_str = job.get("package_path") or ""
        if not pkg_str:
            raise ProductFactoryError("No package generated for this job.")
        try:
            package_bytes = self._artifact_store.get_bytes(owner_id, pkg_str)
        except ArtifactStoreError as exc:
            raise ProductFactoryError(str(exc)) from exc

        qa = job.get("qa_report")
        expected_package_sha = qa.get("package_sha256") if isinstance(qa, dict) else None
        if binding is not None and (
            not isinstance(expected_package_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_package_sha)
        ):
            raise ProductFactoryError("Package QA report has no valid SHA-256 digest for its revision binding.")
        actual_package_sha = hashlib.sha256(package_bytes).hexdigest()
        if isinstance(expected_package_sha, str) and re.fullmatch(r"[0-9a-f]{64}", expected_package_sha):
            if not hmac.compare_digest(actual_package_sha, expected_package_sha):
                raise ProductFactoryError("Returned package bytes do not match the SHA-256 digest recorded in Product QA.")
        if verification is not None and not hmac.compare_digest(
            actual_package_sha, str(verification.get("package_sha256") or "")
        ):
            raise ProductFactoryError("Package bytes changed during download verification.")

        if not verify and binding is not None:
            try:
                with zipfile.ZipFile(io.BytesIO(package_bytes), "r") as archive:
                    manifest = json.loads(archive.read("MANIFEST.json").decode("utf-8"))
            except (KeyError, OSError, UnicodeDecodeError, ValueError, zipfile.BadZipFile) as exc:
                raise ProductFactoryError("Package manifest cannot be verified against its revision binding.") from exc
            if not isinstance(manifest, dict):
                raise ProductFactoryError("Package manifest cannot be verified against its revision binding.")
            self._assert_manifest_revision_binding(manifest, binding)

        current_job, current_owner, current_binding = self._package_export_context(token, job_id)
        bindings_match = (
            binding is None and current_binding is None
            or binding is not None
            and current_binding is not None
            and binding.get("specification_id") == current_binding.get("specification_id")
            and binding.get("revision_id") == current_binding.get("revision_id")
            and hmac.compare_digest(str(binding.get("revision_hash") or ""), str(current_binding.get("revision_hash") or ""))
        )
        current_qa = current_job.get("qa_report")
        current_package_sha = current_qa.get("package_sha256") if isinstance(current_qa, dict) else None
        digest_binding_unchanged = (
            hmac.compare_digest(current_package_sha, expected_package_sha)
            if isinstance(current_package_sha, str) and isinstance(expected_package_sha, str)
            else current_package_sha == expected_package_sha
        )
        if (
            current_owner != owner_id
            or current_job.get("package_path") != pkg_str
            or not bindings_match
            or not isinstance(current_qa, dict)
            or not digest_binding_unchanged
        ):
            raise ProductFactoryError("Package or approved specification revision binding changed during download.")
        return package_bytes, self._artifact_store.display_name(pkg_str)

    def _build_and_qa_package(
        self,
        *,
        product: dict[str, Any],
        product_type: str,
        spec: dict[str, Any],
        specification_revision_id: str = "",
        specification_revision_hash: str = "",
        version_history: Sequence[Mapping[str, Any]] | None = None,
    ) -> tuple[bytes, str, str, dict[str, Any]]:
        title = str(product["title"])
        version = str(product["version"])
        desc = str(product.get("description") or spec.get("description") or "")[:2000]
        target = str(spec.get("target_customer") or "Independent professionals & teams")[:500]
        slug = _safe_slug(title)
        education_enabled = is_educational_product(
            title, desc, target, spec.get("problem"), spec.get("product_category")
        )
        template_id = str(spec.get("design_template") or default_design_template(product_type, educational=education_enabled))
        try:
            theme = get_design_template(template_id)
            brand = normalize_brand_identity(spec.get("brand_identity"), product_title=title, template_id=template_id)
        except ValueError as exc:
            raise ProductFactoryError(str(exc)) from exc
        feature_list = [
            item for item in spec.get("features", [])
            if isinstance(item, dict) and item.get("included", True) is not False
        ][:8] if isinstance(spec.get("features"), list) else []
        research = spec.get("research") if isinstance(spec.get("research"), dict) else {}
        generation_method = str(spec.get("generation_method") or "structured_template")[:40]
        content_origin = str(spec.get("content_origin") or "Deterministic template expansion of an owner-approved specification; not an external fact source.")[:240]
        course = educational_course_payload(
            title=title,
            description=desc,
            target_customer=target,
            problem=str(spec.get("problem") or "")[:600],
            category=str(spec.get("product_category") or "")[:120],
            features=feature_list,
            research=research,
            authoring_method=generation_method,
        )
        build_spec = {
            **spec,
            "version": version,
            "description": desc,
            "design_template": template_id,
            "brand_identity": brand,
            "features": feature_list,
            "research": research,
            "content_origin": content_origin,
            "generation_method": generation_method,
        }
        if course is not None:
            build_spec["course"] = course

        files: dict[str, bytes] = {}
        format_report: dict[str, Any] = {}

        if product_type == "pdf_ebook":
            main_name = f"deliverables/{slug}.pdf"
            main_mime = "application/pdf"
            pdf_bytes = build_pdf_ebook(title, {**build_spec, "problem": spec.get("problem") or desc})
            format_report["pdf"] = validate_pdf_bytes(pdf_bytes)
            files[main_name] = pdf_bytes
            files[f"deliverables/{slug}_source.md"] = build_ebook_source_markdown(title, build_spec, brand_name=brand["brand_name"])
            files[f"deliverables/{slug}_action_checklist.md"] = (
                f"# {title} — Quick-Start Action Checklist\n\n"
                f"**Audience:** {target}\n\n"
                "## Phase 1: Baseline Setup\n"
                "- [ ] Define target hourly rate and weekly delivery capacity\n"
                "- [ ] Import sample templates and replace all `[SAMPLE]` placeholders\n"
                "- [ ] Configure pre-delivery QA checklist\n\n"
                "## Phase 2: Weekly Review\n"
                "- [ ] Reconcile settled payments vs. marketplace fees\n"
                "- [ ] Record completed deliverable hours and effective hourly margin\n"
            ).encode("utf-8")
        elif product_type == "spreadsheet_xlsx":
            main_name = f"deliverables/{slug}.xlsx"
            main_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            xlsx_bytes = build_spreadsheet_xlsx(title, build_spec)
            format_report["xlsx"] = validate_xlsx_bytes(xlsx_bytes)
            files[main_name] = xlsx_bytes
        elif product_type == "notion_template":
            main_name = f"deliverables/{slug}_notion_template.md"
            main_mime = "text/markdown"
            md = (
                f"# {title} — Complete Notion Workspace Blueprint\n\n"
                f"**Target Buyer:** {target}\n"
                f"**Brand:** {brand['brand_name']} · **Design template:** {theme['name']} (`{template_id}`)\n\n"
                f"## Overview\n{desc}\n\n"
                "## Workspace Architecture\n"
                "1. **Command Center (Home):** Linked views for Active Sprint, Blocked Items, and Weekly Review.\n"
                "2. **Tasks & Delivery Pipeline (`tasks_database.csv`):** Track the approved workflow from Intake to Verified Delivery.\n"
                "3. **KPI & Margin Ledger (`metrics_database.csv`):** Editable inputs; verify fees and financial outcomes before relying on them.\n"
                "4. **Standard Operating Procedures (`sop_checklist.md`):** Human review and pre-ship quality gates.\n"
                + ("5. **Course workspace:** Import `deliverables/course/modules.csv`, `lesson_plans.csv`, and `quiz_bank.csv`; review `answer_key.md` before teaching.\n" if course else "")
                + "\n## Included feature scope\n"
                + "\n".join(f"- {str(item.get('name') or '')}: {str(item.get('description') or '')}" for item in feature_list)
                + "\n\n"
                "## Notion Import Steps\n"
                "1. Create a new Notion page and paste this Markdown blueprint.\n"
                "2. Use **Import -> CSV** on `deliverables/tasks_database.csv` to create your main Tasks Database.\n"
                "3. Use **Import -> CSV** on `deliverables/metrics_database.csv` to create your KPI Tracker Database.\n"
                "4. Create linked views filtered by `Stage = Ready` and `Priority = High`.\n"
            )
            tasks_buf = io.StringIO()
            tw = csv.writer(tasks_buf, lineterminator="\n")
            tw.writerow(["Task", "Category", "Stage", "Priority", "Effort_Hours", "Acceptance_Criteria", "Sample_Note"])
            for task_row in (
                ("[SAMPLE] Client Discovery & Scope Lock", "Intake", "Ready", "High", 2, "Signed scope summary", "Replace with real task"),
                ("[SAMPLE] Core Asset Drafting", "Production", "In Progress", "High", 6, "All sections complete", "Weekly milestone"),
                ("[SAMPLE] Quality Assurance & Link Audit", "QA", "Backlog", "High", 1, "Zero broken links or secrets", "Mandatory gate"),
                ("[SAMPLE] Marketplace Copy & Tags", "Launch", "Backlog", "Medium", 2, "SEO title + FAQ ready", "Prepare export pack"),
                ("[SAMPLE] Customer Onboarding Email", "Support", "Backlog", "Medium", 1, "Quick-start steps attached", "Reusable template"),
                ("[SAMPLE] Settlement & Fee Reconciliation", "Finance", "Backlog", "High", 1, "Bank statement matched", "Friday ritual"),
            ):
                tw.writerow(task_row)
            metrics_buf = io.StringIO()
            mw = csv.writer(metrics_buf, lineterminator="\n")
            mw.writerow(["Metric", "Target", "Current", "Cadence", "Notes"])
            for metric_row in (
                ("[SAMPLE] Effective Hourly Rate (INR)", "2500", "0", "Weekly", "Net revenue / total hours"),
                ("[SAMPLE] On-Time Delivery %", "95%", "0%", "Weekly", "Completed before promised SLA"),
                ("[SAMPLE] Refund Rate %", "<2%", "0%", "Monthly", "Monitor support friction"),
            ):
                mw.writerow(metric_row)
            sop_md = (
                f"# {title} — Standard Operating Checklist\n\n"
                "## Pre-Delivery Gate\n"
                "- [ ] All `[SAMPLE]` entries replaced with customer-specific values\n"
                "- [ ] Deliverable verified on clean reopen\n"
                "- [ ] Invoice / fee breakdown recorded accurately\n"
            )
            tasks_csv = tasks_buf.getvalue().encode("utf-8")
            metrics_csv = metrics_buf.getvalue().encode("utf-8")
            task_records = list(csv.reader(io.StringIO(tasks_csv.decode("utf-8"))))
            metric_records = list(csv.reader(io.StringIO(metrics_csv.decode("utf-8"))))
            csv_valid = (
                bool(task_records) and task_records[0][:3] == ["Task", "Category", "Stage"]
                and bool(metric_records) and metric_records[0][:3] == ["Metric", "Target", "Current"]
                and all(len(row) == len(task_records[0]) for row in task_records[1:])
                and all(len(row) == len(metric_records[0]) for row in metric_records[1:])
            )
            if not csv_valid:
                raise ProductFactoryError("Notion database CSV validation failed.")
            files[main_name] = md.encode("utf-8")
            files["deliverables/tasks_database.csv"] = tasks_csv
            files["deliverables/metrics_database.csv"] = metrics_csv
            files["deliverables/sop_checklist.md"] = sop_md.encode("utf-8")
            format_report["notion_template"] = {
                "markdown_bytes": len(files[main_name]),
                "csv_files": 2,
                "csv_data_rows": len(task_records) - 1 + len(metric_records) - 1,
                "csv_valid": True,
            }
        elif product_type == "python_tool":
            main_name = f"deliverables/{slug}/__init__.py"
            main_mime = "text/x-python"
            python_title_literal = json.dumps(title[:160], ensure_ascii=True)
            python_version_literal = json.dumps(version[:40], ensure_ascii=True)
            python_cli_description = json.dumps(f"{title[:120]} CLI analyzer", ensure_ascii=True)
            python_project_description = json.dumps(title[:120], ensure_ascii=True)
            init_py = (
                f"{json.dumps(title[:160] + ' — stdlib-only analytics and report CLI toolkit', ensure_ascii=True)}\n\n"
                "from __future__ import annotations\n\n"
                "import csv\n"
                "import json\n"
                "import math\n"
                "from pathlib import Path\n"
                "from typing import Any\n\n"
                f"__version__ = {python_version_literal}\n"
                f"__product_title__ = {python_title_literal}\n\n\n"
                "def load_records(path: Path) -> list[dict[str, Any]]:\n"
                '    """Load numeric records from a .json or .csv file."""\n'
                "    suffix = path.suffix.lower()\n"
                '    if suffix == ".json":\n'
                '        data = json.loads(path.read_text(encoding="utf-8"))\n'
                "        if not isinstance(data, list):\n"
                "            return []\n"
                "        return [dict(record) for record in data if isinstance(record, dict)][:10000]\n"
                '    if suffix == ".csv":\n'
                '        with path.open("r", encoding="utf-8", newline="") as fh:\n'
                "            return [dict(row) for row in csv.DictReader(fh)]\n"
                '    raise ValueError(f"Unsupported input format: {suffix}")\n\n\n'
                "def analyze_records(records: list[dict[str, Any]], *, value_key: str = \"amount\", threshold: float = 0.0) -> dict[str, Any]:\n"
                '    """Compute count, total, average, min, max, and above-threshold count."""\n'
                "    vals: list[float] = []\n"
                "    for rec in records:\n"
                "        if not isinstance(rec, dict) or value_key not in rec:\n"
                "            continue\n"
                "        try:\n"
                "            candidate = float(rec[value_key])\n"
                "        except (TypeError, ValueError, OverflowError):\n"
                "            continue\n"
                "        if math.isfinite(candidate):\n"
                "            vals.append(candidate)\n"
                "    if not vals:\n"
                '        return {"count": 0, "total": 0.0, "average": 0.0, "min": 0.0, "max": 0.0, "above_threshold": 0}\n'
                "    return {\n"
                '        "count": len(vals),\n'
                '        "total": round(sum(vals), 2),\n'
                '        "average": round(sum(vals) / len(vals), 2),\n'
                '        "min": round(min(vals), 2),\n'
                '        "max": round(max(vals), 2),\n'
                '        "above_threshold": sum(1 for v in vals if v >= threshold),\n'
                "    }\n\n\n"
                "def format_markdown_report(title: str, summary: dict[str, Any]) -> str:\n"
                '    lines = [f"# {title}", "", "| Metric | Value |", "| --- | --- |"]\n'
                "    for k, v in summary.items():\n"
                '        lines.append(f"| {k} | {v} |")\n'
                '    return "\\n".join(lines) + "\\n"\n'
            )
            cli_py = (
                f"{json.dumps('Command-line entrypoint for ' + title[:160], ensure_ascii=True)}\n\n"
                "from __future__ import annotations\n\n"
                "import argparse\n"
                "import json\n"
                "from pathlib import Path\n"
                "from . import analyze_records, format_markdown_report, load_records\n\n\n"
                "def main(argv: list[str] | None = None) -> int:\n"
                f"    parser = argparse.ArgumentParser(description={python_cli_description})\n"
                '    parser.add_argument("--input", required=True, help="Path to CSV or JSON input file")\n'
                '    parser.add_argument("--value-key", default="amount", help="Numeric field name")\n'
                '    parser.add_argument("--threshold", type=float, default=0.0, help="Highlight threshold")\n'
                '    parser.add_argument("--format", choices=("json", "md"), default="json")\n'
                '    parser.add_argument("--output", default="", help="Optional output file path")\n'
                "    args = parser.parse_args(argv)\n"
                "    records = load_records(Path(args.input))\n"
                "    summary = analyze_records(records, value_key=args.value_key, threshold=args.threshold)\n"
                '    rendered = json.dumps(summary, indent=2) if args.format == "json" else format_markdown_report("Report", summary)\n'
                "    if args.output:\n"
                '        Path(args.output).write_text(rendered, encoding="utf-8")\n'
                "    else:\n"
                "        print(rendered)\n"
                "    return 0\n\n\n"
                'if __name__ == "__main__":\n'
                "    raise SystemExit(main())\n"
            )
            test_py = (
                "import tempfile\n"
                "import unittest\n"
                "from pathlib import Path\n"
                f"from {slug} import analyze_records, format_markdown_report, load_records\n\n\n"
                "class ToolTests(unittest.TestCase):\n"
                "    def test_analyze_and_load_csv(self):\n"
                "        with tempfile.TemporaryDirectory() as tmp:\n"
                '            csv_path = Path(tmp) / "sample.csv"\n'
                '            csv_path.write_text("item,amount\\nA,100\\nB,250\\n", encoding="utf-8")\n'
                "            recs = load_records(csv_path)\n"
                '            res = analyze_records(recs, value_key="amount", threshold=200)\n'
                '            self.assertEqual(res["count"], 2)\n'
                '            self.assertEqual(res["total"], 350.0)\n'
                '            self.assertEqual(res["above_threshold"], 1)\n'
                '            md = format_markdown_report("Test", res)\n'
                '            self.assertIn("| total | 350.0 |", md)\n\n'
                "    def test_non_finite_values_are_ignored(self):\n"
                '        result = analyze_records([{"amount": "NaN"}, {"amount": "Infinity"}, {"amount": "12.5"}])\n'
                '        self.assertEqual(result["count"], 1)\n'
                '        self.assertEqual(result["total"], 12.5)\n\n\n'
                'if __name__ == "__main__":\n'
                "    unittest.main()\n"
            )
            sample_csv = "item,amount\n[SAMPLE] Discovery,1500\n[SAMPLE] Build,4500\n[SAMPLE] QA,1200\n"
            pyproject = (
                f'[project]\nname = "{slug}"\nversion = {python_version_literal}\n'
                'requires-python = ">=3.11"\n'
                f'description = {python_project_description}\n\n'
                "[project.scripts]\n"
                f'{slug} = "{slug}.cli:main"\n'
            )
            project_metadata = tomllib.loads(pyproject)
            project_table = project_metadata.get("project")
            if (
                not isinstance(project_table, dict)
                or project_table.get("name") != slug
                or project_table.get("version") != version
                or project_table.get("requires-python") != ">=3.11"
                or project_table.get("dependencies")
            ):
                raise ProductFactoryError("Generated Python package metadata is invalid or declares unchecked dependencies.")
            # Static AST verification (never executes generated code)
            for fname, src in ((main_name, init_py), (f"deliverables/{slug}/cli.py", cli_py), ("deliverables/tests/test_tool.py", test_py)):
                ast.parse(src)
                files[fname] = src.encode("utf-8")
            files["deliverables/sample_input.csv"] = sample_csv.encode("utf-8")
            files["deliverables/pyproject.toml"] = pyproject.encode("utf-8")
            format_report["python_tool"] = {
                "ast_verified_files": 3,
                "has_cli": True,
                "has_tests": True,
                "dependencies_declared": False,
                "dependency_files_included": True,
                "test_execution": "fixed_runner_only_in_bounded_os_namespace_sandbox",
            }
        else:  # website_asset
            application_spec = dict(build_spec)
            application_spec.setdefault("title", title)
            application_spec.setdefault("product_name", str(spec.get("focus") or title))
            application_spec.setdefault("description", desc)
            application_spec.setdefault("customer_problem", str(spec.get("problem") or ""))
            if "target_customers" not in application_spec:
                audience = spec.get("target_customer", target)
                application_spec["target_customers"] = [audience] if isinstance(audience, str) else []
            if "product_category" not in application_spec and isinstance(spec.get("category"), str):
                application_spec["product_category"] = spec["category"]
            generated_app = ApplicationGenerator().generate(application_spec)
            app_config = generated_app.config
            project_root = "website_app"
            main_name = f"{project_root}/app.py"
            main_mime = "text/x-python"
            css_variables = css_color_variables(template_id, brand)
            for relative_path, content in generated_app.files.items():
                if relative_path == "app/static/styles.css":
                    declarations = ";".join(f"{name}:{value}" for name, value in sorted(css_variables.items()))
                    themed_css = content.decode("utf-8", errors="strict").rstrip() + f"\n\n/* Owner-approved product design tokens: {template_id}. */\n:root{{{declarations}}}\n"
                    content = themed_css.encode("utf-8")
                files[f"{project_root}/{relative_path}"] = content
            format_report["website_asset"] = {
                "generated_application": True,
                "template_id": generated_app.template_id,
                "design_template": template_id,
                "brand_tokens_applied": True,
                "technology_profile": generated_app.technology_profile,
                "project_files": len(generated_app.files),
                "project_bytes": generated_app.total_bytes,
                "zip_bytes": len(generated_app.to_zip()),
                "routes": len(app_config["pages"]),
                "authentication_enabled": app_config["auth_enabled"],
                "payments_enabled": False,
                "build_command": "python -m compileall -q app.py app tests",
                "test_command": "python -m unittest discover -s tests -v",
            }

        # Common editable assets, visual system, product documentation, previews,
        # and release history are additive to the existing format builders.
        files["preview.svg"] = _build_preview_svg(
            title, target, product_type, template_id=template_id, brand_identity=brand
        )
        files["DESCRIPTION.md"] = f"# {title}\n\n{desc}\n".encode("utf-8")
        files.update(build_brand_assets(brand=brand, template_id=template_id, product_type=product_type))
        files.update(build_business_kit_assets(
            title=title,
            description=desc,
            target_customer=target,
            problem=str(spec.get("problem") or "")[:600],
            features=feature_list,
            brand_name=brand["brand_name"],
            price_paise=product.get("price_paise") if type(product.get("price_paise")) is int else None,
        ))
        files.update(build_marketing_assets(
            title=title,
            description=desc,
            target_customer=target,
            features=feature_list,
            brand_name=brand["brand_name"],
        ))
        if course is not None:
            files.update(build_course_assets(course, brand_name=brand["brand_name"]))

        history: list[dict[str, Any]] = []
        for entry in (version_history or [])[-49:]:
            if not isinstance(entry, Mapping):
                continue
            entry_version = entry.get("version")
            if not isinstance(entry_version, str) or not entry_version.strip():
                continue
            recorded_at = entry.get("created_at")
            history.append({
                "version": entry_version.strip()[:40],
                "recorded_at_unix_utc": recorded_at if type(recorded_at) is int and recorded_at >= 0 else None,
                "source": "owner_product_version_history",
                "package_state": "historical_record_not_in_this_archive",
            })
        current_recorded_at = product.get("created_at")
        current_entry = {
            "version": version,
            "recorded_at_unix_utc": current_recorded_at if type(current_recorded_at) is int and current_recorded_at >= 0 else None,
            "source": "current_product_record",
            "package_state": "generated_draft_pending_owner_qa_approval",
            "specification_revision_id": specification_revision_id[:32],
            "specification_revision_sha256": specification_revision_hash[:64],
        }
        matching_current = [index for index, item in enumerate(history) if item["version"] == version]
        if matching_current:
            history[matching_current[-1]] = current_entry
        else:
            history.append(current_entry)
        version_history_json = {
            "schema_version": 1,
            "note": "Owner product-version records and this generated draft build; these entries do not assert external publication or release approval.",
            "current_version": version,
            "versions": history[-50:],
        }
        files["VERSION_HISTORY.json"] = (json.dumps(version_history_json, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode("utf-8")
        files["VERSION"] = f"{version}\n".encode("utf-8")
        changelog_lines = [
            f"# {title} — Change Log",
            "",
            f"## v{version}",
            "- Generated a reproducible product-package draft from the approved specification revision.",
            "- Final publication remains pending the owner review and approval recorded in Product QA Studio.",
        ]
        if specification_revision_id:
            changelog_lines.append(f"- Specification revision: `{specification_revision_id}` (SHA-256 `{specification_revision_hash}`).")
        changelog_lines.extend(["", "Previous owner-recorded version metadata is in `VERSION_HISTORY.json`; historical archives are not included unless listed separately.", ""])
        files["CHANGELOG.md"] = ("\n".join(changelog_lines)).encode("utf-8")

        documentation_assets = build_product_documentation(
            title=title,
            description=desc,
            product_type=product_type,
            brand=brand,
            template_id=template_id,
            main_name=main_name,
            course_enabled=course is not None,
            content_origin=content_origin,
        )
        files.update(documentation_assets)

        if product_type == "website_asset":
            usage = (
                f"# Usage Instructions — {title}\n\n"
                "1. Extract the archive and enter the runnable project directory: `cd website_app`.\n"
                "2. Use Python 3.11 or newer; no third-party runtime packages are required.\n"
                "3. Run the project tests: `python -m unittest discover -s tests -v`.\n"
                "4. Start the local development server: `python app.py serve`, then open `http://127.0.0.1:8000/`.\n"
                "5. For private templates, create an administrator with `python app.py create-admin admin@example.test`; enter a strong password at the hidden prompt.\n\n"
                "This development server is not a production deployment. Payment processing and card-data collection are not included. Review `documentation/PRODUCT_DOCUMENTATION.md` and `ATTRIBUTION.md` before distribution.\n"
            )
            outer_readme = (
                f"# {title} (v{version})\n\nTarget customer: {target}\n\n"
                f"Runnable application project: `{project_root}/`\n\n"
                f"Start here: `{project_root}/README.md`. Main application entry point: `{main_name}`.\n"
            )
        elif product_type == "python_tool":
            tool_module = slug
            usage = (
                f"# Usage Instructions — {title}\n\n"
                "1. Extract the archive and enter `deliverables/`.\n"
                "2. Use Python 3.11 or newer. This tool declares no third-party runtime dependencies; see `requirements.txt`.\n"
                "3. Run the tests in an isolated local environment: `python -m unittest discover -s tests -v`.\n"
                f"4. Try the sample input: `PYTHONPATH=. python -m {tool_module}.cli --input sample_input.csv --format md`.\n"
                "5. Review the generated output and replace sample data before using real records.\n\n"
                "The Product QA report separately records AST checks and whether the fixed tests ran in the bounded OS namespace sandbox.\n"
            )
            files["deliverables/requirements.txt"] = b"# No third-party runtime dependencies; Python standard library only.\n"
            files["deliverables/requirements-dev.txt"] = b"# No third-party test dependencies; tests use Python unittest.\n"
            outer_readme = (
                f"# {title} (v{version})\n\nTarget customer: {target}\n\n"
                f"Python source and tests: `deliverables/{tool_module}/` and `deliverables/tests/`.\n"
            )
        elif product_type == "pdf_ebook":
            usage = (
                f"# Usage Instructions — {title}\n\n"
                f"1. Read `{main_name}` in a PDF reader.\n"
                f"2. Edit `deliverables/{slug}_source.md` for content changes; the PDF is a fixed export.\n"
                "3. Review the course answer key/source notes when present, plus `ATTRIBUTION.md` and `LICENSE`.\n"
                "4. Rebuild with a new product version and verify the manifest and QA report.\n"
            )
            outer_readme = f"# {title} (v{version})\n\n{target}\n\nMain publication: `{main_name}` · editable Markdown source: `deliverables/{slug}_source.md`.\n"
        elif product_type == "spreadsheet_xlsx":
            usage = (
                f"# Usage Instructions — {title}\n\n"
                f"1. Open `{main_name}` in a compatible spreadsheet application.\n"
                "2. Edit only the intended input cells; leave formula cells intact.\n"
                "3. Treat the included values as samples, not actual financial or learning outcomes.\n"
                "4. Review input validation, formulas, `QA_REPORT.md`, and the owner-selected license.\n"
            )
            outer_readme = f"# {title} (v{version})\n\n{target}\n\nEditable workbook: `{main_name}`. Check the Instructions worksheet before use.\n"
        else:
            usage = (
                f"# Usage Instructions — {title}\n\n"
                "1. Read the Notion workspace blueprint.\n"
                "2. Import the included CSV files into new databases and review property types.\n"
                "3. Replace sample rows with owner-approved data.\n"
                "4. Review source notes, attribution, and licensing before team use.\n"
            )
            outer_readme = f"# {title} (v{version})\n\n{target}\n\nNotion blueprint: `{main_name}`. Import-ready databases are under `deliverables/`.\n"
        files["USAGE.md"] = usage.encode("utf-8")
        files["README.md"] = (outer_readme + "\nPreview: `preview.html` and `preview.svg`.\nQA preflight: `QA_REPORT.md`.\nProduct documentation: `documentation/PRODUCT_DOCUMENTATION.md`.\nAttribution and license: `ATTRIBUTION.md` and `LICENSE`.\nVersion history: `VERSION_HISTORY.json`.\n").encode("utf-8")

        files["preview.html"] = build_preview_html(
            title=title,
            description=desc,
            brand=brand,
            template_id=template_id,
            product_type=product_type,
            course_enabled=course is not None,
            output_names=[main_name] + sorted(files.keys()),
        )
        preflight_qa = build_qa_artifacts(
            product_type=product_type,
            format_checks=format_report,
            source_editable=bool(main_name),
            license_present=bool(files.get("LICENSE") and files.get("ATTRIBUTION.md")),
            preview_present=bool(files.get("preview.svg") and files.get("preview.html")),
            python_isolation_note=(
                "The final QA run parses sources without execution, then runs the fixed unit-test profile only in a bounded Linux user, mount, PID, and network namespace; an unavailable sandbox is reported as unverified."
                if product_type == "python_tool" else ""
            ),
        )
        files.update(preflight_qa)

        # Secret scan, accidental placeholder leak scan (including spec/binary inputs) & deterministic build manifest
        secret_hits: list[str] = []
        placeholder_hits: list[str] = []
        spec_text = json.dumps({"title": title, "description": desc, "spec": spec}, ensure_ascii=True)
        for pat in _SECRET_PATTERNS:
            if pat.search(spec_text):
                secret_hits.append("product_spec")
        if _PLACEHOLDER_LEAK_RE.search(spec_text):
            placeholder_hits.append("product_spec")
        for path_str, content in files.items():
            if not content:
                raise ProductFactoryError(f"Generated deliverable file is empty: {path_str}")
            if path_str.endswith((".md", ".py", ".html", ".css", ".js", ".toml", ".txt", ".csv", ".json", ".sql", ".example", ".svg")):
                txt = content.decode("utf-8", errors="replace")
                for pat in _SECRET_PATTERNS:
                    if pat.search(txt):
                        secret_hits.append(path_str)
                if _PLACEHOLDER_LEAK_RE.search(txt):
                    placeholder_hits.append(path_str)
        if secret_hits:
            raise ProductFactoryError(f"Secret scan failed on: {', '.join(sorted(set(secret_hits)))}")
        if placeholder_hits:
            raise ProductFactoryError(f"Placeholder leak detected on: {', '.join(sorted(set(placeholder_hits)))}")

        spec_hash = hashlib.sha256(
            json.dumps({"title": title, "version": version, "product_type": product_type, "spec": spec}, sort_keys=True, ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        file_checksums = {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())}
        files["MANIFEST.json"] = (json.dumps(
            {
                "manifest_schema_version": 2,
                "product_title": title,
                "version": version,
                "product_type": product_type,
                "design_template": template_id,
                "brand_name": brand["brand_name"],
                "spec_hash": spec_hash,
                "specification_revision": {
                    "id": specification_revision_id[:32],
                    "sha256": specification_revision_hash[:64],
                },
                "build": {
                    "deterministic": True,
                    "zip_timestamp_utc": "2026-01-01T00:00:00Z",
                    "generator": "Earn OS Product Factory",
                    "content_origin": content_origin,
                },
                "files": file_checksums,
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=True,
        ) + "\n").encode("utf-8")

        # Write deterministic ZIP (fixed timestamp for reproducible builds) and verify reopen + testzip.
        if len(files) + 1 > 128:
            raise ProductFactoryError("Generated package exceeds the 128-file QA limit.")
        buf = io.BytesIO()
        seen_arcnames: set[str] = set()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, content in sorted(files.items()):
                if ".." in arcname or arcname.startswith("/") or "\\" in arcname:
                    raise ProductFactoryError("Unsafe archive path.")
                if arcname in seen_arcnames:
                    raise ProductFactoryError(f"Duplicate archive path: {arcname}")
                seen_arcnames.add(arcname)
                info = zipfile.ZipInfo(arcname, date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, content)
        pkg_bytes = buf.getvalue()
        if len(pkg_bytes) > _MAX_PACKAGE_BYTES:
            raise ProductFactoryError("Generated package exceeds 10 MB limit.")

        with zipfile.ZipFile(io.BytesIO(pkg_bytes), "r") as check_zf:
            bad = check_zf.testzip()
            if bad is not None:
                raise ProductFactoryError(f"ZIP integrity failed on {bad}")
            archived_names = set(check_zf.namelist())
            required_meta = {
                "README.md", "USAGE.md", "DESCRIPTION.md", "VERSION", "VERSION_HISTORY.json",
                "LICENSE", "ATTRIBUTION.md", "CHANGELOG.md", "MANIFEST.json", "preview.svg", "preview.html",
                "QA_REPORT.md", "QA_REPORT.json", "documentation/PRODUCT_DOCUMENTATION.md", main_name,
            }
            missing_meta = sorted(required_meta - archived_names)
            if missing_meta:
                raise ProductFactoryError(f"Missing required package files: {missing_meta}")

        qa_report = {
            "passed": True,
            "product_type": product_type,
            "version": version,
            "spec_hash": spec_hash,
            "package_bytes": len(pkg_bytes),
            "package_sha256": hashlib.sha256(pkg_bytes).hexdigest(),
            "file_count": len(files),
            "required_files_present": True,
            "zip_reopen_verified": True,
            "secret_scan_clean": True,
            "placeholder_scan_clean": True,
            "reproducible_manifest": True,
            "broken_links": 0,
            "format_checks": format_report,
            "checks": [
                {"name": "archive_integrity", "passed": True},
                {"name": "required_files", "passed": True},
                {"name": "manifest_checksums", "passed": True},
                {"name": "secret_scan", "passed": True},
                {"name": "placeholder_scan", "passed": True},
                {"name": "format_validation", "passed": True},
            ],
        }
        return pkg_bytes, main_name, main_mime, qa_report

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "product_id": row["product_id"],
            "idea_id": row["idea_id"],
            "product_type": row["product_type"],
            "stage": row["stage"],
            "status": row["status"],
            "spec": json.loads(row["spec_json"]),
            "qa_report": json.loads(row["qa_report_json"]),
            "package_path": row["package_path"],
            "has_package": bool(row["package_path"]),
            "error_detail": row["error_detail"],
            "attempts": row["attempts"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
