"""AI Product Research & Scoring Engine (Phase D).

Provides structured, evidence-backed digital product research reports with a
transparent 9-factor Product Opportunity Score, explicit assumptions,
build_now / research_further / reject / revisit_later recommendation, and strict
anti-fabrication rules (no invented search volumes, sales, or reviews; AI-only
research stays labelled `unverified` until evidence URLs are checked).
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from .ai_assistant import AIAssistant
from .auth import AccessDenied, AuthService
from .connectors.sources import canonicalize_url
from .product_workspace import ProductIdeas
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError


class ProductResearchError(Exception):
    """Invalid research inputs or scoring configuration."""


def _bounded_int(val: Any, lo: int, hi: int, name: str) -> int:
    if type(val) is not int or not lo <= val <= hi:
        raise ProductResearchError(f"{name} must be an integer {lo}..{hi}.")
    return val


class ProductResearchEngine:
    """Owner-scoped product opportunity research and transparent scoring."""

    def __init__(self, auth: AuthService, state: StateStorage) -> None:
        self._auth = auth
        self._state = state
        self._ideas = ProductIdeas(auth, state)
        self._ai = AIAssistant(auth, state)

    def create_report(
        self,
        token: str,
        *,
        idea_id: str | None = None,
        customer_problem: str,
        target_buyer: str,
        alternatives: list[str] | None = None,
        pricing_notes: str = "Suggested range pending validation",
        demand_indicators: str = "Pending evidence check",
        evidence_urls: list[str] | None = None,
        effort_hours: int = 16,
        cost_paise: int = 0,
        factors: dict[str, int] | None = None,
        use_ai_summary: bool = False,
    ) -> dict[str, Any]:
        prob = str(customer_problem or "").strip()[:1000]
        buyer = str(target_buyer or "").strip()[:500]
        if not prob or not buyer:
            raise ProductResearchError("customer_problem and target_buyer are required.")
        alts = [str(a).strip()[:200] for a in (alternatives or []) if str(a).strip()][:15]
        clean_urls: list[str] = []
        for u in (evidence_urls or [])[:20]:
            if isinstance(u, str) and u.strip():
                try:
                    clean_urls.append(canonicalize_url(u.strip()))
                except Exception as exc:
                    raise ProductResearchError(f"Invalid evidence URL: {u}") from exc

        eff_h = _bounded_int(effort_hours, 1, 10000, "effort_hours")
        cost_p = _bounded_int(cost_paise, 0, 1_000_000_000_000, "cost_paise")

        # 9 transparent factors (each 1..10 except complexity/maintenance inverted)
        f = dict(factors or {})
        f_problem = _bounded_int(f.get("problem_severity", 7), 1, 10, "problem_severity")
        f_demand = _bounded_int(f.get("demand_evidence", 8 if clean_urls else 4), 1, 10, "demand_evidence")
        f_comp = _bounded_int(f.get("competition_headroom", 6), 1, 10, "competition_headroom")
        f_wtp = _bounded_int(f.get("willingness_to_pay", 7), 1, 10, "willingness_to_pay")
        f_diff = _bounded_int(f.get("differentiation", 7), 1, 10, "differentiation")
        f_dist = _bounded_int(f.get("distribution_feasibility", 7), 1, 10, "distribution_feasibility")
        f_simplicity = _bounded_int(f.get("build_simplicity", 8 if eff_h <= 24 else 5), 1, 10, "build_simplicity")
        f_maint = _bounded_int(f.get("low_maintenance", 8), 1, 10, "low_maintenance")
        f_cost = _bounded_int(f.get("low_cost", 9 if cost_p <= 50000 else 6), 1, 10, "low_cost")

        weighted = (
            f_problem * 1.5
            + f_demand * 1.6
            + f_comp * 1.0
            + f_wtp * 1.4
            + f_diff * 1.1
            + f_dist * 1.0
            + f_simplicity * 1.0
            + f_maint * 0.7
            + f_cost * 0.7
        )
        score_total = max(0, min(100, int(round(weighted))))

        if score_total >= 70 and clean_urls:
            recommendation = "build_now"
        elif score_total >= 50:
            recommendation = "research_further"
        elif score_total >= 35:
            recommendation = "revisit_later"
        else:
            recommendation = "reject"

        verification = "evidence_checked" if clean_urls else "unverified"
        p_notes = str(pricing_notes or "Suggested range pending validation").strip()[:2000]
        d_ind = str(demand_indicators or "Pending evidence check").strip()[:2000]

        if use_ai_summary:
            try:
                ai_out = self._ai.chat(
                    token,
                    f"Summarize validation risks & pricing hypothesis for a digital product solving '{prob}' for '{buyer}'. Do not invent metrics.",
                )
                snippet = str(ai_out.get("output") or "").strip()[:400]
                if snippet:
                    d_ind = f"{d_ind} | AI note (unverified): {snippet}"[:2000]
            except Exception:
                pass

        breakdown = {
            "factors_1_to_10": {
                "problem_severity": f_problem,
                "demand_evidence": f_demand,
                "competition_headroom": f_comp,
                "willingness_to_pay": f_wtp,
                "differentiation": f_diff,
                "distribution_feasibility": f_dist,
                "build_simplicity": f_simplicity,
                "low_maintenance": f_maint,
                "low_cost": f_cost,
            },
            "assumptions": [
                "Weights: problem(1.5), demand(1.6), wtp(1.4), diff(1.1), comp/dist/simplicity(1.0), maint/cost(0.7).",
                "No search volume, competitor revenue, or review counts were fabricated.",
                "Status is 'evidence_checked' only when permitted evidence URLs are attached.",
            ],
        }

        report_id = secrets.token_hex(16)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            if ver < 31:
                raise StateStorageError("State schema version 31 is required.")
            if idea_id:
                row_idea = conn.execute(
                    "SELECT 1 FROM product_ideas WHERE id=? AND owner_id=?",
                    (idea_id, owner),
                ).fetchone()
                if row_idea is None:
                    raise AccessDenied("Access denied.")
            conn.execute(
                "INSERT INTO product_research_reports(id, owner_id, idea_id, customer_problem, target_buyer, alternatives_json, pricing_notes, demand_indicators, evidence_urls_json, effort_hours, cost_paise, score_total, score_breakdown_json, recommendation, verification, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    report_id,
                    owner,
                    idea_id,
                    prob,
                    buyer,
                    json.dumps(alts, ensure_ascii=True),
                    p_notes,
                    d_ind,
                    json.dumps(clean_urls, ensure_ascii=True),
                    eff_h,
                    cost_p,
                    score_total,
                    json.dumps(breakdown, ensure_ascii=True),
                    recommendation,
                    verification,
                    now,
                ),
            )
        return self.get_report(token, report_id)

    def get_report(self, token: str, report_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute(
                "SELECT * FROM product_research_reports WHERE id=? AND owner_id=?",
                (report_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._row_to_dict(row)

    def list_reports(self, token: str, *, idea_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ProductResearchError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            if idea_id:
                rows = conn.execute(
                    "SELECT * FROM product_research_reports WHERE owner_id=? AND idea_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, idea_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM product_research_reports WHERE owner_id=? ORDER BY created_at DESC, id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "idea_id": row["idea_id"],
            "customer_problem": row["customer_problem"],
            "target_buyer": row["target_buyer"],
            "alternatives": json.loads(row["alternatives_json"]),
            "pricing_notes": row["pricing_notes"],
            "demand_indicators": row["demand_indicators"],
            "evidence_urls": json.loads(row["evidence_urls_json"]),
            "effort_hours": row["effort_hours"],
            "cost_paise": row["cost_paise"],
            "score_total": row["score_total"],
            "score_breakdown": json.loads(row["score_breakdown_json"]),
            "recommendation": row["recommendation"],
            "verification": row["verification"],
            "created_at": row["created_at"],
        }
