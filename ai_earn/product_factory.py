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

import ast
import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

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
_MAX_JOB_ATTEMPTS = 5
_SECRET_PATTERNS = (
    re.compile(r"BEGIN\s+PRIVATE\s+KEY"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
)
_PLACEHOLDER_LEAK_RE = re.compile(r"\b(?:TODO|FIXME|TBD|XXX|LOREM\s+IPSUM|PLACEHOLDER_)\b", re.IGNORECASE)


class ProductFactoryError(Exception):
    """Invalid specification, QA failure, or unsafe path."""


def _artifacts_root() -> Path:
    return LocalArtifactStore().root_dir()


def _safe_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")
    return (slug[:40] or "digital_product")


def _pdf_escape(text: str) -> str:
    ascii_text = text.encode("latin-1", "replace").decode("latin-1")
    return ascii_text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf_ebook(title: str, spec: dict[str, Any]) -> bytes:
    """Build a valid multi-page commercial PDF 1.4 playbook with Cover, TOC, Chapters, Page numbers, Metadata."""
    subtitle = str(spec.get("target_customer") or "Independent Operators & Teams")[:120]
    problem = str(spec.get("problem") or "Structured operational workflow and monetization playbook")[:300]
    deliverable_focus = str(spec.get("focus") or title)[:120]
    custom_chapters = spec.get("chapters")
    if isinstance(custom_chapters, list) and custom_chapters:
        chapters = custom_chapters
    else:
        chapters = [
            {
                "heading": "1. Problem Diagnosis & Buyer Scope",
                "body": (
                    f"Target Buyer: {subtitle}\n"
                    f"Core Pain Point: {problem}\n\n"
                    f"Why off-the-shelf checklists fail: buyers rarely fail from a lack of theory; they fail when "
                    f"inputs, handoffs, and quality gates live in scattered notes. {deliverable_focus} consolidates "
                    f"intake, execution, pricing verification, and weekly review into one repeatable system.\n\n"
                    "Success Criteria:\n"
                    "- Cut setup overhead from ad-hoc guessing to a 30-minute repeatable workflow.\n"
                    "- Establish explicit verification checkpoints before any customer delivery or spend.\n"
                    "- Track unit economics (effort hours vs. net realized margin) every week."
                ),
            },
            {
                "heading": "2. Step-by-Step Implementation Playbook",
                "body": (
                    "Phase A — Intake & Baseline (Day 1-2):\n"
                    "1. Inventory existing tools, recurring tasks, and top 3 bottlenecks.\n"
                    "2. Define clear acceptance criteria for every deliverable before work starts.\n"
                    "3. Set baseline metrics: hours spent, revision count, and gross vs. net revenue.\n\n"
                    "Phase B — Standardization (Day 3-7):\n"
                    "1. Adopt the included checklists and naming conventions across all active projects.\n"
                    "2. Replace manual copy-paste steps with structured templates.\n"
                    "3. Require pre-delivery QA review (completeness, formatting, zero broken links)."
                ),
            },
            {
                "heading": "3. Weekly Operating Cadence & QA Gates",
                "body": (
                    "Monday Planning (20 mins):\n"
                    "- Triage inbound opportunities by margin, fit score, and turnaround risk.\n"
                    "- Lock top 3 deliverables for the week and assign target completion dates.\n\n"
                    "Mid-Week Quality Gate (15 mins):\n"
                    "- Verify intermediate artifacts against buyer spec before polishing.\n\n"
                    "Friday Reconciliation (25 mins):\n"
                    "- Log actual hours worked, marketplace/gateway fees, and pending settlements.\n"
                    "- Archive completed templates and record 1 process improvement for next week."
                ),
            },
            {
                "heading": "4. Pricing, Packaging & Margin Guardrails",
                "body": (
                    "Commercial Packaging Rules:\n"
                    "- Bundle clear outcomes (README, quick-start guide, sample data, and license).\n"
                    "- Separate base template value from custom implementation retainers.\n"
                    "- Always account for platform fees, payment gateway charges, and refund reserves.\n\n"
                    "Guardrail Formula:\n"
                    "Effective Hourly Rate = (Gross Revenue - Platform Fees - Refunds) / Total Delivery Hours.\n"
                    "Review any offer where Effective Hourly Rate drops below your target floor."
                ),
            },
            {
                "heading": "5. 30-Day Rollout Plan & Common Pitfalls",
                "body": (
                    "Week 1: Configure workspace, customize [SAMPLE] fields, run first dry-run delivery.\n"
                    "Week 2: Ship first live asset, collect structured buyer feedback, refine FAQs.\n"
                    "Week 3: Measure conversion and support friction; tighten onboarding docs.\n"
                    "Week 4: Audit verified payments vs. effort hours and package v1.1 improvements.\n\n"
                    "Pitfalls to Avoid:\n"
                    "- Publishing unverified drafts without testing packaged files.\n"
                    "- Confusing gross order volume with settled, verified net earnings."
                ),
            },
        ]

    pages_content: list[str] = []
    total_pages = 2 + len(chapters[:12])
    # Page 1: Cover page
    cover_lines = [
        ("F2", 22, 60, 720, title[:65]),
        ("F1", 13, 60, 685, f"Commercial Playbook for: {subtitle}"),
        ("F1", 11, 60, 645, f"Focus: {problem[:85]}"),
        ("F1", 10, 60, 610, f"Version {spec.get('version', '1.0.0')} | Complete Implementation & QA Edition"),
    ]
    pages_content.append(_render_pdf_page_stream(cover_lines, page_num=1, total_pages=total_pages))

    # Page 2: Table of Contents
    toc_lines: list[tuple[str, int, int, int, str]] = [("F2", 16, 60, 730, "Table of Contents")]
    y = 690
    for idx, ch in enumerate(chapters[:12], start=1):
        heading = str(ch.get("heading") if isinstance(ch, dict) else ch)[:80]
        toc_lines.append(("F1", 11, 60, y, f"{heading} ........................ Page {idx + 2}"))
        y -= 24
    pages_content.append(_render_pdf_page_stream(toc_lines, page_num=2, total_pages=total_pages))

    # Chapter pages
    for idx, ch in enumerate(chapters[:12], start=3):
        heading = str(ch.get("heading") if isinstance(ch, dict) else f"Chapter {idx - 2}")[:80]
        body = str(ch.get("body") if isinstance(ch, dict) else ch)
        wrapped = _wrap_lines(body, width=82)[:32]
        ch_lines: list[tuple[str, int, int, int, str]] = [("F2", 15, 60, 730, heading)]
        cy = 695
        for line in wrapped:
            ch_lines.append(("F1", 10, 60, cy, line))
            cy -= 18
        pages_content.append(_render_pdf_page_stream(ch_lines, page_num=idx, total_pages=total_pages))

    # Assemble PDF objects: 1=Catalog, 2=Pages, 3=FontRegular(F1), 4=FontBold(F2), 5=Info, then (Page, Content)*
    objects: list[bytes] = []
    page_ids: list[int] = []
    next_id = 6
    page_objs: list[tuple[int, bytes, int, bytes]] = []
    for stream_text in pages_content:
        p_id = next_id
        c_id = next_id + 1
        next_id += 2
        page_ids.append(p_id)
        stream_bytes = stream_text.encode("latin-1", "replace")
        c_obj = f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream"
        p_obj = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {c_id} 0 R >>".encode("ascii")
        page_objs.append((p_id, p_obj, c_id, c_obj))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii"))
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    objects.append(f"<< /Title ({_pdf_escape(title)}) /Author (Earn OS Product Factory) /Subject ({_pdf_escape(subtitle)}) >>".encode("ascii"))
    for _pid, p_obj, _cid, c_obj in page_objs:
        objects.append(p_obj)
        objects.append(c_obj)

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj_id, obj_bytes in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{obj_id} 0 obj\n".encode("ascii"))
        out.write(obj_bytes)
        out.write(b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return out.getvalue()


def _wrap_lines(text: str, *, width: int = 82) -> list[str]:
    lines: list[str] = []
    for para in (text or "").splitlines() or [""]:
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            if len(cur) + 1 + len(w) <= width:
                cur += " " + w
            else:
                lines.append(cur)
                cur = w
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
    if not pdf_bytes.startswith(b"%PDF-1.4") or b"%%EOF" not in pdf_bytes[-64:]:
        raise ProductFactoryError("Invalid PDF header or EOF trailer.")
    m = re.search(rb"/Type\s*/Pages[^>]*?/Count\s+(\d+)", pdf_bytes)
    if not m:
        raise ProductFactoryError("PDF missing /Pages /Count.")
    page_count = int(m.group(1))
    if page_count < 1 or b"xref" not in pdf_bytes:
        raise ProductFactoryError("PDF page count or xref table invalid.")
    return {"valid": True, "page_count": page_count, "bytes": len(pdf_bytes)}


def _xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def build_spreadsheet_xlsx(title: str, spec: dict[str, Any]) -> bytes:
    """Build a valid 3-sheet OOXML .xlsx commercial workbook with live formulas, KPI dashboard, and [SAMPLE] rows."""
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
    if isinstance(custom_rows, list) and custom_rows:
        sample_rows: list[tuple[str, str, int, int, int]] = []
        for r in custom_rows[:12]:
            if isinstance(r, dict):
                sample_rows.append((
                    str(r.get("item") or "[SAMPLE] Item")[:80],
                    str(r.get("category") or "Operations")[:40],
                    max(1, int(r.get("hours") or 1)),
                    max(0, int(r.get("rate") or 1000)),
                    max(0, int(r.get("cost") or 0)),
                ))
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
        f'<c r="{chr(ord("A") + col_i)}2" t="s" s="1"><v>{s_id(h)}</v></c>'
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
        f'<c r="A{tot_row}" t="s" s="1"><v>{s_id("TOTAL / AVERAGE")}</v></c>'
        f'<c r="C{tot_row}" s="1"><f>SUM(C3:C{last_data_row})</f><v>{total_hrs}</v></c>'
        f'<c r="D{tot_row}" s="1"><f>AVERAGE(D3:D{last_data_row})</f><v>{avg_rate:.2f}</v></c>'
        f'<c r="E{tot_row}" s="1"><f>SUM(E3:E{last_data_row})</f><v>{total_gross}</v></c>'
        f'<c r="F{tot_row}" s="1"><f>SUM(F3:F{last_data_row})</f><v>{total_cost}</v></c>'
        f'<c r="G{tot_row}" s="1"><f>SUM(G3:G{last_data_row})</f><v>{total_net}</v></c>'
        '</row>'
    )

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>' + "".join(sheet1_rows) + '</sheetData>'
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

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
        '<fills count="1"><fill><patternFill patternType="none"/></fill></fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/></cellXfs>'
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
        '</sheets></workbook>'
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
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
        bad = zf.testzip()
        if bad is not None:
            raise ProductFactoryError(f"Corrupt entry inside XLSX: {bad}")
        names = set(zf.namelist())
        required = {"[Content_Types].xml", "xl/workbook.xml", "xl/worksheets/sheet1.xml", "xl/sharedStrings.xml"}
        if not required.issubset(names):
            raise ProductFactoryError("XLSX missing required OOXML parts.")
        s1 = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        formulas = [el.text or "" for el in s1.iter() if el.tag.endswith("}f") or el.tag == "f"]
        if len(formulas) < 4 or not any(f.startswith("SUM(") for f in formulas):
            raise ProductFactoryError("XLSX missing expected SUM/row formulas.")
        sheet_files = [n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
        return {"valid": True, "formula_count": len(formulas), "sheets": len(sheet_files)}


def _build_preview_svg(title: str, subtitle: str, product_type: str) -> bytes:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450">'
        '<rect width="800" height="450" rx="20" fill="#0d1726"/>'
        '<rect x="32" y="32" width="736" height="386" rx="14" fill="#132238" stroke="#22d3ee" stroke-width="2"/>'
        f'<text x="64" y="110" fill="#22d3ee" font-family="sans-serif" font-size="16" font-weight="bold">{_xml_escape(product_type.upper())}</text>'
        f'<text x="64" y="168" fill="#f8fafc" font-family="sans-serif" font-size="30" font-weight="bold">{_xml_escape(title[:48])}</text>'
        f'<text x="64" y="218" fill="#94a3b8" font-family="sans-serif" font-size="18">{_xml_escape(subtitle[:65])}</text>'
        '<text x="64" y="360" fill="#34d399" font-family="sans-serif" font-size="14">Generated &amp; QA-checked by Earn OS Product Factory</text>'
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


def _factory_payload_from_specification(model: ProductSpecification, product_type: str) -> dict[str, Any]:
    """Derive a deliberately small, deterministic factory input from an approved snapshot."""
    content = model.content_dict()
    payload: dict[str, Any] = {
        "target_customer": ", ".join(content["target_customers"])[:500],
        "problem": content["customer_problem"][:500],
        "focus": content["product_name"][:120],
    }
    if product_type == "pdf_ebook":
        payload["chapters"] = [
            {
                "heading": feature["name"][:80],
                "body": (feature["description"] + "\n\n" + "\n".join(feature["requirements"]))[:2000],
            }
            for feature in content["features"] if feature["included"]
        ][:12]
    elif product_type == "website_asset":
        payload.update({
            "title": content["product_name"][:120],
            "description": content["description"][:500],
            "product_category": content["product_category"][:120],
            "target_customers": list(content["target_customers"][:4]),
            "features": [
                {"name": item["name"][:100], "description": item["description"][:240], "included": item["included"]}
                for item in content["features"] if item["included"]
            ][:8],
            "acceptance_criteria": list(content["acceptance_criteria"][:50]),
            "user_roles": [
                {"name": item["name"][:100], "description": item["description"][:180]}
                for item in content["user_roles"][:8]
            ],
            "user_journeys": [
                {"name": item["name"][:100]}
                for item in content["user_journeys"][:8]
            ],
            "technology_recommendations": {
                key: value[:120]
                for key, value in content["technology_recommendations"].items()
                if key in {"frontend", "backend", "database", "hosting"}
            },
        })
    return payload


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
            approved_payload = _factory_payload_from_specification(model, product_type)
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
            if len(spec_json) > 8000:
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
            root, _revision, approved_model = self._approved_specification_snapshot(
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
            canonical_spec = _factory_payload_from_specification(approved_model, row["product_type"])
            try:
                stored_spec = json.loads(row["spec_json"])
            except (TypeError, json.JSONDecodeError) as exc:
                raise StateStorageError("Factory job specification JSON is invalid.") from exc
            if stored_spec != canonical_spec:
                raise ProductFactoryError("Factory job payload differs from its approved specification revision.")
            if row["stage"] not in {"generation_queued", "failed"}:
                raise ProductFactoryError(f"Job in stage '{row['stage']}' cannot be started.")
            if int(row["attempts"] or 0) >= _MAX_JOB_ATTEMPTS:
                raise ProductFactoryError(f"Maximum retry attempts ({_MAX_JOB_ATTEMPTS}) reached for this job.")
            attempt_num = int(row["attempts"] or 0) + 1
            lease_id = secrets.token_hex(16)
            conn.execute(
                "UPDATE product_jobs SET stage='generating', status='running', attempts=?, lease_id=?, leased_until=?, error_detail='', updated_at=? WHERE id=? AND owner_id=?",
                (attempt_num, lease_id, now + 120, now, job_id, owner),
            )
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

        try:
            package_bytes, main_name, main_mime, extra_qa = self._build_and_qa_package(
                product=product_dict,
                product_type=job_type,
                spec=spec,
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
                conn.execute(
                    "UPDATE product_jobs SET stage='failed', status='failed', error_detail=?, updated_at=? WHERE id=? AND owner_id=? AND lease_id=?",
                    (str(exc)[:900], now2, job_id, owner_id, lease_id),
                )
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                    (now2, owner_id, "factory_job_failed", "product_factory_job", job_id),
                )
            raise ProductFactoryError(str(exc)) from exc

        # Persist package privately under owner-scoped ArtifactStore
        slug = _safe_slug(product_dict["title"])
        pkg_name = f"{slug}-v{product_dict['version']}.zip"
        pkg_ref = self._artifact_store.put_bytes(
            product_dict["owner_id"],
            product_dict["id"],
            pkg_name,
            package_bytes,
        )
        pkg_hash = hashlib.sha256(package_bytes).digest()

        # Register in ProductDeliverables + ProductFiles cleanly with deterministic per-attempt operation keys
        op_base = f"factory_{job_id[:16]}_a{attempt_num}"
        self._deliverables.add(
            token,
            product_dict["id"],
            pkg_name,
            len(package_bytes),
            "application/zip",
            operation_key=f"{op_base}_deliv"[:128],
            file_hash=pkg_hash,
        )
        self._files.add(
            token,
            product_dict["id"],
            main_name,
            len(package_bytes),
            main_mime,
            operation_key=f"{op_base}_file"[:128],
            file_hash=pkg_hash,
        )

        next_stage = "quality_review" if qa_report.get("server_passed") else "failed"
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now3):
            conn.execute(
                "UPDATE product_jobs SET stage=?, status=?, qa_report_json=?, package_path=?, updated_at=? WHERE id=? AND owner_id=? AND lease_id=?",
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
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now3, owner_id, "factory_job_completed" if qa_report.get("server_passed") else "factory_job_failed", "product_factory_job", job_id),
            )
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
            _root, _revision, model = self._approved_specification_snapshot(
                conn,
                owner,
                product_id=row["product_id"],
                product_type=row["product_type"],
                specification_id=binding["specification_id"],
                revision_id=binding["revision_id"],
                expected_hash=binding["revision_hash"],
            )
            canonical_spec = _factory_payload_from_specification(model, row["product_type"])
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
        """Return an owner-scoped, data-only preview model from the verified website package."""
        job, _owner, binding, model, _qa_json = self._bound_job_context(token, job_id)
        if not job.get("package_path"):
            raise ProductFactoryError("The generated project package is not available yet.")
        qa = job.get("qa_report", {})
        criteria_rows = qa.get("acceptance_criteria", []) if isinstance(qa, dict) else []
        if job["product_type"] != "website_asset":
            self.verify_package(token, job_id)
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
                    "template_id": "",
                    "template_name": job["product_type"].replace("_", " ").title(),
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
                "preview_mode": "format_review_no_web_preview",
                "note": "This file-based deliverable has no interactive web preview. Review the verified ZIP and record any required human-review evidence below.",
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
    ) -> dict[str, Any]:
        """Record owner-browser observations after the verified package was previewed."""
        _job, _owner, binding, model, _qa_json = self._bound_job_context(token, job_id)
        verification = self.verify_package(token, job_id)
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
            has_browser_evidence = any(
                isinstance(item, dict) and item.get("status") in {"passed", "failed"}
                for item in updated.get("browser_tests", [])
            )
            has_human_evidence = any(
                isinstance(item, dict) and item.get("id") == "human_review_plan"
                for item in updated.get("tests", [])
            )
            review_sources = []
            if row["product_type"] == "website_asset" and has_browser_evidence:
                review_sources.append("authenticated_owner_sandboxed_preview")
            if has_human_evidence:
                review_sources.append("authenticated_owner_manual_deliverable_review")
            updated["browser_review"] = {
                "source": "+".join(review_sources) or "authenticated_owner_review",
                "recorded_at": now,
                "specification_revision_id": binding["revision_id"],
                "specification_revision_hash": binding["revision_hash"],
                "package_sha256": verification["package_sha256"],
                "acceptance_hash": updated["acceptance_hash"],
                "evidence_note": (
                    "Browser checks cover only the authenticated dashboard's sandboxed, data-only preview renderer; generated project code is not executed or validated by those browser checks. Server project tests run separately in the Linux namespace sandbox. "
                    if row["product_type"] == "website_asset" and has_browser_evidence else ""
                ) + (
                    "The owner separately attests to a manual review of the verified package against the exact approved-revision criteria; this is not automated verification."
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
            if len(updated_json) > 15_000:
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
    ) -> dict[str, Any]:
        """Apply only a server-allow-listed repair after explicit owner confirmation, then retest."""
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
        new_qa = add_repair_to_report(new_qa, repair, retest_passed=bool(new_qa.get("server_passed")))
        product = self._products.get(token, job["product_id"])
        repair_number = len(new_qa.get("repair_history", []))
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
        """Verify archived ZIP integrity, required files, and MANIFEST.json SHA-256 checksums."""
        job, owner_id = self._get_job_and_owner(token, job_id)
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
        if expected_pkg_sha and actual_pkg_sha != expected_pkg_sha:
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
                required = {"README.md", "USAGE.md", "DESCRIPTION.md", "VERSION", "LICENSE", "CHANGELOG.md", "MANIFEST.json", "preview.svg"}
                missing = sorted(required - names)
                if missing:
                    raise ProductFactoryError(f"Archive missing required files: {missing}")
                try:
                    manifest = json.loads(zf.read("MANIFEST.json").decode("utf-8"))
                except Exception as exc:
                    raise ProductFactoryError("Invalid MANIFEST.json in archive.") from exc
                if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
                    raise ProductFactoryError("MANIFEST.json missing valid 'files' map.")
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
        if verify:
            self.verify_package(token, job_id)
        job, owner_id = self._get_job_and_owner(token, job_id)
        pkg_str = job.get("package_path") or ""
        if not pkg_str:
            raise ProductFactoryError("No package generated for this job.")
        try:
            return self._artifact_store.get_bytes(owner_id, pkg_str), self._artifact_store.display_name(pkg_str)
        except ArtifactStoreError as exc:
            raise ProductFactoryError(str(exc)) from exc

    def _build_and_qa_package(
        self,
        *,
        product: dict[str, Any],
        product_type: str,
        spec: dict[str, Any],
    ) -> tuple[bytes, str, str, dict[str, Any]]:
        title = product["title"]
        version = product["version"]
        desc = product["description"]
        target = str(spec.get("target_customer") or "Independent professionals & teams")
        slug = _safe_slug(title)

        files: dict[str, bytes] = {}
        format_report: dict[str, Any] = {}

        if product_type == "pdf_ebook":
            main_name = f"deliverables/{slug}.pdf"
            main_mime = "application/pdf"
            pdf_bytes = build_pdf_ebook(title, {**spec, "version": version, "problem": spec.get("problem") or desc})
            format_report["pdf"] = validate_pdf_bytes(pdf_bytes)
            files[main_name] = pdf_bytes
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
            xlsx_bytes = build_spreadsheet_xlsx(title, spec)
            format_report["xlsx"] = validate_xlsx_bytes(xlsx_bytes)
            files[main_name] = xlsx_bytes
        elif product_type == "notion_template":
            main_name = f"deliverables/{slug}_notion_template.md"
            main_mime = "text/markdown"
            md = (
                f"# {title} — Complete Notion Workspace Blueprint\n\n"
                f"**Target Buyer:** {target}\n\n"
                f"## Overview\n{desc}\n\n"
                "## Workspace Architecture\n"
                "1. **Command Center (Home):** Linked views for Active Sprint, Blocked Items, and Weekly Revenue.\n"
                "2. **Tasks & Delivery Pipeline (`tasks_database.csv`):** Track every deliverable from Intake to Verified Delivery.\n"
                "3. **KPI & Margin Ledger (`metrics_database.csv`):** Weekly review of conversion, turnaround hours, and net margin.\n"
                "4. **Standard Operating Procedures (`sop_checklist.md`):** Printable pre-ship quality gates.\n\n"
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
            files[main_name] = md.encode("utf-8")
            files["deliverables/tasks_database.csv"] = tasks_buf.getvalue().encode("utf-8")
            files["deliverables/metrics_database.csv"] = metrics_buf.getvalue().encode("utf-8")
            files["deliverables/sop_checklist.md"] = sop_md.encode("utf-8")
            format_report["notion_template"] = {"markdown_bytes": len(files[main_name]), "csv_files": 2, "csv_rows": 9}
        elif product_type == "python_tool":
            main_name = f"deliverables/{slug}/__init__.py"
            main_mime = "text/x-python"
            init_py = (
                f'"""{title} — stdlib-only analytics & report CLI toolkit."""\n\n'
                "from __future__ import annotations\n\n"
                "import csv\n"
                "import json\n"
                "from pathlib import Path\n"
                "from typing import Any\n\n"
                f'__version__ = "{version}"\n\n\n'
                "def load_records(path: Path) -> list[dict[str, Any]]:\n"
                '    """Load numeric records from a .json or .csv file."""\n'
                "    suffix = path.suffix.lower()\n"
                '    if suffix == ".json":\n'
                '        data = json.loads(path.read_text(encoding="utf-8"))\n'
                "        return [dict(r) for r in data] if isinstance(data, list) else []\n"
                '    if suffix == ".csv":\n'
                '        with path.open("r", encoding="utf-8", newline="") as fh:\n'
                "            return [dict(row) for row in csv.DictReader(fh)]\n"
                '    raise ValueError(f"Unsupported input format: {suffix}")\n\n\n'
                "def analyze_records(records: list[dict[str, Any]], *, value_key: str = \"amount\", threshold: float = 0.0) -> dict[str, Any]:\n"
                '    """Compute count, total, average, min, max, and above-threshold count."""\n'
                "    vals: list[float] = []\n"
                "    for rec in records:\n"
                "        if value_key in rec:\n"
                "            try:\n"
                "                vals.append(float(rec[value_key]))\n"
                "            except (TypeError, ValueError):\n"
                "                continue\n"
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
                f'"""Command-line entrypoint for {title}."""\n\n'
                "from __future__ import annotations\n\n"
                "import argparse\n"
                "import json\n"
                "from pathlib import Path\n"
                "from . import analyze_records, format_markdown_report, load_records\n\n\n"
                "def main(argv: list[str] | None = None) -> int:\n"
                f'    parser = argparse.ArgumentParser(description="{title} CLI analyzer")\n'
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
                '            self.assertIn("| total | 350.0 |", md)\n\n\n'
                'if __name__ == "__main__":\n'
                "    unittest.main()\n"
            )
            sample_csv = "item,amount\n[SAMPLE] Discovery,1500\n[SAMPLE] Build,4500\n[SAMPLE] QA,1200\n"
            pyproject = (
                f'[project]\nname = "{slug}"\nversion = "{version}"\n'
                'requires-python = ">=3.11"\n'
                f'description = "{title[:120]}"\n\n'
                "[project.scripts]\n"
                f'{slug} = "{slug}.cli:main"\n'
            )
            # Static AST verification (never executes generated code)
            for fname, src in ((main_name, init_py), (f"deliverables/{slug}/cli.py", cli_py), ("deliverables/tests/test_tool.py", test_py)):
                ast.parse(src)
                files[fname] = src.encode("utf-8")
            files["deliverables/sample_input.csv"] = sample_csv.encode("utf-8")
            files["deliverables/pyproject.toml"] = pyproject.encode("utf-8")
            format_report["python_tool"] = {"ast_verified_files": 3, "has_cli": True, "has_tests": True}
        else:  # website_asset
            application_spec = dict(spec)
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
            for relative_path, content in generated_app.files.items():
                files[f"{project_root}/{relative_path}"] = content
            format_report["website_asset"] = {
                "generated_application": True,
                "template_id": generated_app.template_id,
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

        # Standard package metadata & documentation files
        files["preview.svg"] = _build_preview_svg(title, target, product_type)
        files["DESCRIPTION.md"] = f"# {title}\n\n{desc}\n".encode("utf-8")
        if product_type == "website_asset":
            usage = (
                f"# Usage Instructions — {title}\n\n"
                "1. Extract the archive and enter the runnable project directory: `cd website_app`.\n"
                "2. Use Python 3.11 or newer; no third-party runtime packages are required.\n"
                "3. Run the project tests: `python -m unittest discover -s tests -v`.\n"
                "4. Start the local development server: `python app.py serve`, then open `http://127.0.0.1:8000/`.\n"
                "5. For private templates, create the first administrator with `python app.py create-admin admin@example.test`; enter a strong password at the hidden prompt.\n\n"
                "The bundled server is development-only. Read `website_app/README.md` before any deployment. Payment processing and card-data collection are not included.\n"
            )
            outer_readme = (
                f"# {title} (v{version})\n\nTarget customer: {target}\n\n"
                f"Runnable application project: `{project_root}/`\n\n"
                f"Start here: `{project_root}/README.md`. Main application entry point: `{main_name}`.\n"
            )
        else:
            usage = f"# Usage Instructions — {title}\n\n1. Extract this archive.\n2. Open `{main_name}`.\n3. Follow inline instructions.\n"
            outer_readme = f"# {title} (v{version})\n\nTarget customer: {target}\n\nMain deliverable: `{main_name}`\n"
        files["USAGE.md"] = usage.encode("utf-8")
        files["README.md"] = outer_readme.encode("utf-8")
        files["VERSION"] = f"{version}\n".encode("utf-8")
        files["LICENSE"] = b"Commercial Single-Owner Digital Product License (All Rights Reserved by Creator)\n"
        files["CHANGELOG.md"] = f"## v{version}\n- Initial generated & QA-verified release package.\n".encode("utf-8")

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
        files["MANIFEST.json"] = json.dumps(
            {
                "product_title": title,
                "version": version,
                "product_type": product_type,
                "spec_hash": spec_hash,
                "files": file_checksums,
            },
            indent=2,
            sort_keys=True,
            ensure_ascii=True,
        ).encode("utf-8")

        # Write deterministic ZIP (fixed timestamp for reproducible builds) and verify reopen + testzip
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
            required_meta = {"README.md", "USAGE.md", "DESCRIPTION.md", "VERSION", "LICENSE", "CHANGELOG.md", "MANIFEST.json", "preview.svg", main_name}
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
