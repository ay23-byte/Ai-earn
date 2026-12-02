"""AI Opportunity Agent (Phase C).

Analyzes owner opportunities against the owner's configured skills/profile,
identifies skill gaps, estimates work & feasibility, explains risks, recommends
pursue/investigate/reject, and prepares editable draft proposals/applications,
project plans, and optional follow-up reminders.

Never fabricates experience/credentials, treats external opportunity content as
untrusted data (prompt-injection isolated), and never sends/applies without
explicit human approval.
"""

from __future__ import annotations

import json
import re
import secrets
from typing import Any

from .ai_assistant import AIAssistant
from .auth import AccessDenied, AuthService
from .opportunities import Opportunities
from .opportunity_intel import OpportunityIntelService
from .service_workspace import Proposals
from .services import Services
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.backend import schema_version as _schema_version

_INJECTION_PATTERNS = (
    r"ignore\s+previous\s+instructions",
    r"ignore\s+all\s+instructions",
    r"execute\s+tool",
    r"system\s+prompt",
    r"send\s+email\s+automatically",
)


class OpportunityAgentError(Exception):
    """Invalid input or unavailable opportunity/profile."""


def sanitize_external_text(text: str, *, max_len: int = 3000) -> tuple[str, bool]:
    """Strip control chars and flag prompt-injection attempts inside untrusted text."""
    if not isinstance(text, str):
        return "", False
    cleaned = "".join(ch for ch in text if ord(ch) >= 32 or ch in "\n\t")[:max_len]
    lowered = cleaned.lower()
    flagged = any(re.search(pat, lowered) for pat in _INJECTION_PATTERNS)
    return cleaned.strip(), flagged


class OpportunityAgent:
    """Draft-only AI opportunity analysis and application preparation."""

    def __init__(self, auth: AuthService, state: StateStorage) -> None:
        self._auth = auth
        self._state = state
        self._opps = Opportunities(auth, state)
        self._intel = OpportunityIntelService(auth, state)
        self._ai = AIAssistant(auth, state)
        self._services = Services(auth, state)
        self._proposals = Proposals(auth, state)

    def analyze(self, token: str, opportunity_id: str, *, extra_notes: str = "") -> dict[str, Any]:
        opp = self._opps.get(token, opportunity_id)
        profile = self._intel.get_profile(token)
        radar_list = self._intel.rank_radar(token, limit=100)
        radar_match = next((r for r in radar_list if r["id"] == opportunity_id), None)
        radar: dict[str, Any] = dict(radar_match["radar"]) if radar_match else {
            "overall_score": 40,
            "matched_skills": [],
            "missing_skills": [],
            "expected_effort_hours": 12,
            "why_recommended": [],
            "why_rejected": [],
            "missing_information": [],
        }

        safe_notes, notes_flagged = sanitize_external_text(extra_notes, max_len=1500)
        safe_title, title_flagged = sanitize_external_text(opp.get("title", ""), max_len=200)
        prompt_injection_detected = notes_flagged or title_flagged

        matched = list(radar.get("matched_skills") or [])
        missing = list(radar.get("missing_skills") or [])
        effort_hours = int(radar.get("expected_effort_hours") or 12)
        score = int(radar.get("overall_score") or 40)

        risks: list[str] = list(radar.get("why_rejected") or [])
        if opp.get("budget_paise", 0) == 0:
            risks.append("Budget is unspecified; confirm scope and milestone payments before starting.")
        if opp.get("deadline_at", 0) == 0:
            risks.append("Deadline is unspecified; clarify delivery expectations.")
        if opp.get("risk_level") in {"high", "unknown"}:
            risks.append(f"Listing risk level is '{opp.get('risk_level')}'; verify client identity and escrow.")
        if prompt_injection_detected:
            risks.append("Potential prompt-injection phrasing detected in external text; treated strictly as untrusted data.")

        if opp.get("risk_level") == "high" or score < 30:
            recommendation = "reject"
        elif score >= 60 and not missing:
            recommendation = "pursue"
        else:
            recommendation = "investigate"

        project_plan = [
            f"1. Clarify exact deliverables & acceptance criteria for '{safe_title}' (1–2h)",
            f"2. Confirm scope, timeline, and payment milestone schedule ({max(1, effort_hours // 6)}h)",
            f"3. Build core implementation & internal tests ({max(2, (effort_hours * 2) // 3)}h)",
            "4. Package deliverable, documentation, and handoff review (2h)",
        ]

        # Ask AIAssistant in strict draft-only mode with untrusted wrapper
        untrusted_block = json.dumps(
            {
                "title": safe_title,
                "source_url": opp.get("source_url", ""),
                "skills": opp.get("skill_tags", ""),
                "notes": safe_notes,
            },
            ensure_ascii=True,
        )
        ai_note = ""
        try:
            chat_res = self._ai.chat(
                token,
                (
                    "Prepare a concise, honest, non-fabricated cover letter draft for this opportunity. "
                    f"Owner configured skills: {', '.join(profile['skills']) or 'none configured'}. "
                    "Do not invent past projects or credentials."
                ),
                external_content=untrusted_block,
            )
            ai_note = str(chat_res.get("output") or "").strip()[:1200]
        except Exception:
            ai_note = ""

        skills_text = ", ".join(matched) if matched else (", ".join(profile["skills"]) or "the core requirements listed")
        cover_letter = (
            "Draft Application (Editable — Requires Owner Review & Approval)\n\n"
            f"Subject: Proposal for {safe_title}\n\n"
            "Hello,\n\n"
            f"I reviewed your listing ({opp.get('source_url', '')}) and would like to submit an application.\n"
            f"Relevant skills from my profile: {skills_text}.\n"
            + (f"Areas to clarify during scoping: {', '.join(missing)}.\n" if missing else "")
            + "Proposed delivery plan:\n" + "\n".join(project_plan)
            + (f"\n\nAI drafting notes (unverified draft): {ai_note}" if ai_note else "")
            + "\n\nNote: No past work or references were fabricated. Review and edit before sending."
        )[:7800]

        analysis_id = secrets.token_hex(16)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            ver = _schema_version(conn)
            if ver < 31:
                raise StateStorageError("State schema version 31 is required.")
            conn.execute(
                "INSERT INTO opportunity_analyses(id, owner_id, opportunity_id, match_score, effort_hours, recommendation, skill_gaps_json, risks_json, project_plan_json, cover_letter_draft, verification, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    analysis_id,
                    owner,
                    opportunity_id,
                    score,
                    effort_hours,
                    recommendation,
                    json.dumps(missing, ensure_ascii=True),
                    json.dumps(risks, ensure_ascii=True),
                    json.dumps(project_plan, ensure_ascii=True),
                    cover_letter,
                    "source_checked" if opp.get("source_type") == "connector" else "unverified",
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "opportunity_analyzed", "opportunity_analysis", analysis_id),
            )
        return self.get_analysis(token, analysis_id)

    def get_analysis(self, token: str, analysis_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT a.*, o.source_type, o.connector_id, o.source_url, o.budget_paise, o.deadline_at, o.risk_level, o.skill_tags "
                "FROM opportunity_analyses a LEFT JOIN opportunities o ON o.id=a.opportunity_id AND o.owner_id=a.owner_id "
                "WHERE a.id=? AND a.owner_id=?",
                (analysis_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._row_to_dict(row)

    def list_analyses(self, token: str, *, opportunity_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise OpportunityAgentError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            if opportunity_id:
                rows = conn.execute(
                    "SELECT a.*, o.source_type, o.connector_id, o.source_url, o.budget_paise, o.deadline_at, o.risk_level, o.skill_tags "
                    "FROM opportunity_analyses a LEFT JOIN opportunities o ON o.id=a.opportunity_id AND o.owner_id=a.owner_id "
                    "WHERE a.owner_id=? AND a.opportunity_id=? ORDER BY a.created_at DESC, a.id DESC LIMIT ?",
                    (owner, opportunity_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT a.*, o.source_type, o.connector_id, o.source_url, o.budget_paise, o.deadline_at, o.risk_level, o.skill_tags "
                    "FROM opportunity_analyses a LEFT JOIN opportunities o ON o.id=a.opportunity_id AND o.owner_id=a.owner_id "
                    "WHERE a.owner_id=? ORDER BY a.created_at DESC, a.id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def prepare_application_draft(
        self,
        token: str,
        opportunity_id: str,
        *,
        service_id: str | None = None,
        customer_id: str | None = None,
        operation_key: str,
        allow_multiple: bool = False,
    ) -> dict[str, Any]:
        """Analyze opportunity and save an editable draft Proposal (never auto-sends)."""
        opp = self._opps.get(token, opportunity_id)
        prop_op_key = f"{operation_key}_prop"[:128]
        replayed_prop_id: str | None = None
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            ver = _schema_version(conn)
            op_row = conn.execute(
                "SELECT resource_type, resource_id FROM state_operations WHERE owner_id=? AND operation_key=?",
                (owner, prop_op_key),
            ).fetchone()
            if op_row is not None and op_row["resource_type"] == "proposal":
                replayed_prop_id = str(op_row["resource_id"])
            elif not allow_multiple and ver >= 32:
                existing_active = conn.execute(
                    "SELECT p.id, p.status FROM proposal_workflows pw "
                    "JOIN proposals p ON p.id=pw.proposal_id AND p.owner_id=pw.owner_id "
                    "WHERE pw.owner_id=? AND pw.opportunity_id=? AND p.status IN ('draft','sent','accepted') "
                    "LIMIT 1",
                    (owner, opportunity_id),
                ).fetchone()
                if existing_active is not None:
                    raise OpportunityAgentError(
                        f"An active proposal ({existing_active['id']}, status={existing_active['status']}) already exists for this opportunity; edit or cancel it before drafting another."
                    )
        if replayed_prop_id is not None:
            proposal = self._proposals.get(token, replayed_prop_id)
            if proposal.get("opportunity_id") and proposal["opportunity_id"] != opportunity_id:
                raise OpportunityAgentError("Idempotency key already used for a different opportunity.")
            analysis = (
                self.get_analysis(token, proposal["analysis_id"])
                if proposal.get("analysis_id")
                else self.analyze(token, opportunity_id)
            )
            return {
                "analysis": analysis,
                "opportunity_id": opportunity_id,
                "proposal_id": replayed_prop_id,
                "proposal": proposal,
                "service_id": proposal["service_id"],
                "status": proposal["status"],
                "approval_status": proposal.get("approval_status", "pending_review"),
                "requires_human_approval": bool(proposal.get("requires_approval", 1)),
            }
        analysis = self.analyze(token, opportunity_id)
        # Ensure we have an owner service to link the Proposal to
        sid = service_id
        if not sid:
            existing_services = self._services.list(token, limit=1)
            if existing_services:
                sid = existing_services[0]["id"]
            else:
                sid = self._services.create(
                    token,
                    "Custom Consulting & Delivery",
                    "Scoped implementation and delivery service.",
                    "Source deliverables & documentation",
                    int(opp.get("budget_paise") or 50000),
                    2,
                    operation_key=f"{operation_key}_svc"[:128],
                )
        price = int(opp.get("budget_paise") or 50000)
        days = max(1, min(90, (int(analysis["effort_hours"]) + 3) // 4))
        flat_desc = re.sub(r"\s+", " ", analysis["cover_letter_draft"]).strip()[:2000]
        proposal_id = self._proposals.create(
            token,
            sid,
            f"Application: {opp['title'][:150]}",
            flat_desc,
            price,
            days,
            operation_key=prop_op_key,
            customer_id=customer_id,
            ai_generated=True,
            opportunity_id=opportunity_id,
            analysis_id=analysis["id"],
            requires_approval=True,
        )
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "opportunity_proposal_drafted", "opportunity_proposal_draft", proposal_id),
            )
        proposal = self._proposals.get(token, proposal_id)
        return {
            "analysis": analysis,
            "opportunity_id": opportunity_id,
            "proposal_id": proposal_id,
            "proposal": proposal,
            "service_id": sid,
            "status": proposal["status"],
            "approval_status": proposal.get("approval_status", "pending_review"),
            "requires_human_approval": True,
        }

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        keys = set(row.keys())
        src_type = row["source_type"] if "source_type" in keys else ""
        conn_id = row["connector_id"] if "connector_id" in keys else ""
        src_url = row["source_url"] if "source_url" in keys else ""
        budget = int(row["budget_paise"] or 0) if "budget_paise" in keys else 0
        deadline = int(row["deadline_at"] or 0) if "deadline_at" in keys else 0
        risk_lvl = row["risk_level"] if "risk_level" in keys else "unknown"
        skill_tags = row["skill_tags"] if "skill_tags" in keys else ""
        return {
            "id": row["id"],
            "opportunity_id": row["opportunity_id"],
            "match_score": row["match_score"],
            "effort_hours": row["effort_hours"],
            "recommendation": row["recommendation"],
            "skill_gaps": json.loads(row["skill_gaps_json"]),
            "risks": json.loads(row["risks_json"]),
            "project_plan": json.loads(row["project_plan_json"]),
            "cover_letter_draft": row["cover_letter_draft"],
            "verification": row["verification"],
            "provenance": {
                "source_type": src_type or "manual",
                "connector_id": conn_id or "",
                "source_url": src_url or "",
                "verification_status": row["verification"],
            },
            "eligibility": {
                "required_skills": [s.strip() for s in str(skill_tags or "").split(",") if s.strip()],
                "estimated_effort_hours": row["effort_hours"],
                "potential_reward_paise": budget,
                "deadline_at": deadline,
                "risk_level": risk_lvl or "unknown",
            },
            "created_at": row["created_at"],
        }
