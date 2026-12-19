"""AI Product Research & Scoring Engine (Phase D).

Provides structured, evidence-backed digital product research reports with a
transparent 9-factor Product Opportunity Score, explicit assumptions,
build_now / research_further / reject / revisit_later recommendation, and strict
anti-fabrication rules (no invented search volumes, sales, or reviews; AI-only
research stays labelled `unverified` until evidence URLs are checked).
"""

from __future__ import annotations

import html
import json
import re
import secrets
import time
import urllib.parse
import urllib.request
from typing import Any, Callable

from .ai_assistant import AIAssistant
from .auth import AccessDenied, AuthService
from .connectors.safe_http import open_request
from .connectors.sources import canonicalize_url, validate_public_fetch_url
from .product_workspace import ProductIdeas
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.backend import schema_version as _schema_version

_HTTP_TIMEOUT_SECONDS = 10
_MAX_EVIDENCE_BYTES = 128 * 1024
_STALE_EVIDENCE_SECONDS = 14 * 86400
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _default_research_opener(req: urllib.request.Request, timeout: int = _HTTP_TIMEOUT_SECONDS) -> Any:
    """Use the DNS-pinned no-proxy transport; urllib's implicit redirects are unsafe here."""
    return open_request(req, timeout=timeout)


class ProductResearchError(Exception):
    """Invalid research inputs or scoring configuration."""


def _bounded_int(val: Any, lo: int, hi: int, name: str) -> int:
    if type(val) is not int or not lo <= val <= hi:
        raise ProductResearchError(f"{name} must be an integer {lo}..{hi}.")
    return val


class ProductResearchEngine:
    """Owner-scoped product opportunity research and transparent scoring."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._ideas = ProductIdeas(auth, state)
        self._ai = AIAssistant(auth, state)
        self._opener: Callable[..., Any] = opener if opener is not None else _default_research_opener

    def _fetch_evidence_url(self, url: str) -> dict[str, Any]:
        try:
            validate_public_fetch_url(url)
        except Exception as exc:
            return {"url": url, "ok": False, "status": 0, "title": "", "checked_at": int(time.time()), "error": f"Blocked URL: {exc}"[:200]}
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ai-earn-research/1.0", "Accept": "text/html,application/json,text/plain;q=0.8"},
            method="GET",
        )
        try:
            resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                raw = resp.read(_MAX_EVIDENCE_BYTES)
            finally:
                resp.close()
            if type(status) is not int or not 200 <= status < 300:
                return {"url": url, "ok": False, "status": int(status or 0), "title": "", "checked_at": int(time.time()), "error": f"HTTP {status}"}
            if not isinstance(raw, (bytes, bytearray)) or len(raw) == 0:
                return {"url": url, "ok": False, "status": status, "title": "", "checked_at": int(time.time()), "error": "Empty or invalid response body"}
            text = bytes(raw).decode("utf-8", errors="replace")
            m = _TITLE_RE.search(text)
            title = html.unescape(re.sub(r"\s+", " ", m.group(1)).strip())[:160] if m else ""
            return {"url": url, "ok": True, "status": status, "title": title, "checked_at": int(time.time()), "bytes": len(raw)}
        except Exception as exc:
            return {"url": url, "ok": False, "status": 0, "title": "", "checked_at": int(time.time()), "error": str(exc)[:200]}

    def _fetch_competitor_signals(self, query: str) -> list[dict[str, Any]]:
        clean_q = re.sub(r"\s+", " ", query).strip()[:120]
        if not clean_q:
            return []
        url = "https://api.github.com/search/repositories?sort=stars&per_page=5&q=" + urllib.parse.quote(clean_q)
        try:
            validate_public_fetch_url(url)
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "ai-earn-research/1.0", "Accept": "application/vnd.github+json"},
                method="GET",
            )
            resp = self._opener(req, timeout=_HTTP_TIMEOUT_SECONDS)
            try:
                status = resp.getcode()
                raw = resp.read(_MAX_EVIDENCE_BYTES)
            finally:
                resp.close()
            if type(status) is not int or not 200 <= status < 300 or not isinstance(raw, (bytes, bytearray)):
                return []
            payload = json.loads(bytes(raw).decode("utf-8", errors="replace"))
            if not isinstance(payload, dict):
                return []
            items = payload.get("items") or []
            if not isinstance(items, list):
                return []
            signals: list[dict[str, Any]] = []
            for item in items[:5]:
                if not isinstance(item, dict):
                    continue
                try:
                    stars = int(item.get("stargazers_count") or 0)
                except (TypeError, ValueError):
                    stars = 0
                signals.append({
                    "name": str(item.get("full_name") or "")[:120],
                    "url": str(item.get("html_url") or "")[:300],
                    "stars": max(0, stars),
                    "description": str(item.get("description") or "")[:200],
                })
            return signals
        except Exception:
            return []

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
        competitor_query: str = "",
        verify_evidence: bool = True,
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
                    canon = canonicalize_url(u.strip())
                    validate_public_fetch_url(canon)
                    clean_urls.append(canon)
                except Exception as exc:
                    raise ProductResearchError(f"Invalid or unsafe evidence URL: {u}") from exc

        evidence_checks: list[dict[str, Any]] = []
        verified_urls: list[str] = []
        if clean_urls and verify_evidence:
            for u in clean_urls[:10]:
                chk = self._fetch_evidence_url(u)
                evidence_checks.append(chk)
                if chk.get("ok"):
                    verified_urls.append(u)

        competitor_signals = self._fetch_competitor_signals(competitor_query) if competitor_query.strip() else []
        for sig in competitor_signals:
            label = f"{sig['name']} ({sig['stars']} stars)"
            if label not in alts and len(alts) < 15:
                alts.append(label[:200])

        eff_h = _bounded_int(effort_hours, 1, 10000, "effort_hours")
        cost_p = _bounded_int(cost_paise, 0, 1_000_000_000_000, "cost_paise")

        # 9 transparent factors (each 1..10 except complexity/maintenance inverted)
        f = dict(factors or {})
        f_problem = _bounded_int(f.get("problem_severity", 7), 1, 10, "problem_severity")
        f_demand = _bounded_int(f.get("demand_evidence", 8 if verified_urls else 4), 1, 10, "demand_evidence")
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

        if score_total >= 70 and verified_urls:
            recommendation = "build_now"
        elif score_total >= 50:
            recommendation = "research_further"
        elif score_total >= 35:
            recommendation = "revisit_later"
        else:
            recommendation = "reject"

        verification = "evidence_checked" if verified_urls else "unverified"
        p_notes = str(pricing_notes or "Suggested range pending validation").strip()[:2000]
        d_ind = str(demand_indicators or ("Verified via live HTTP fetch" if verified_urls else "Pending evidence check")).strip()[:2000]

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

        confidence_score = min(100, 15 + len(verified_urls) * 25 + min(3, len(competitor_signals)) * 10)
        warnings: list[str] = []
        if not verified_urls:
            warnings.append("No live HTTP 2xx evidence verified yet; demand remains a hypothesis.")
        if any(not chk.get("ok") for chk in evidence_checks):
            warnings.append("One or more evidence URLs failed live verification.")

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
            "evidence_checks": evidence_checks,
            "competitor_signals": competitor_signals,
            "verified_facts": {
                "verified_evidence_urls": verified_urls,
                "competitor_repositories": len(competitor_signals),
            },
            "hypotheses": {
                "pricing_notes": p_notes,
                "estimated_effort_hours": eff_h,
                "target_buyer": buyer,
            },
            "confidence_score": confidence_score,
            "warnings": warnings,
            "assumptions": [
                "Weights: problem(1.5), demand(1.6), wtp(1.4), diff(1.1), comp/dist/simplicity(1.0), maint/cost(0.7).",
                "No search volume, competitor revenue, or review counts were fabricated.",
                "Status is 'evidence_checked' only after SSRF-validated evidence URLs return HTTP 2xx.",
            ],
        }

        breakdown_json = json.dumps(breakdown, ensure_ascii=True, separators=(",", ":"))
        if len(breakdown_json) > 4000:
            breakdown["evidence_checks"] = evidence_checks[:5]
            breakdown["competitor_signals"] = competitor_signals[:3]
            breakdown_json = json.dumps(breakdown, ensure_ascii=True, separators=(",", ":"))[:4000]

        report_id = secrets.token_hex(16)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            ver = _schema_version(conn)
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
                    breakdown_json,
                    recommendation,
                    verification,
                    now,
                ),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "product_research_created", "product_research_report", report_id),
            )
        return self.get_report(token, report_id)

    def verify_report_evidence(self, token: str, report_id: str) -> dict[str, Any]:
        """Re-fetch attached evidence URLs and update verification/score/recommendation honestly."""
        rep = self.get_report(token, report_id)
        urls = list(rep.get("evidence_urls") or [])
        checks: list[dict[str, Any]] = []
        verified_urls: list[str] = []
        for u in urls[:10]:
            chk = self._fetch_evidence_url(str(u))
            checks.append(chk)
            if chk.get("ok"):
                verified_urls.append(str(u))
        breakdown = dict(rep.get("score_breakdown") or {})
        breakdown["evidence_checks"] = checks[:5]
        factors = dict(breakdown.get("factors_1_to_10") or {})
        if verified_urls:
            factors["demand_evidence"] = max(8, int(factors.get("demand_evidence", 4)))
        else:
            factors["demand_evidence"] = min(4, int(factors.get("demand_evidence", 4)))
        breakdown["factors_1_to_10"] = factors
        comp_count = len(breakdown.get("competitor_signals") or [])
        breakdown["confidence_score"] = min(100, 15 + len(verified_urls) * 25 + min(3, comp_count) * 10)
        warnings: list[str] = []
        if not verified_urls:
            warnings.append("No live HTTP 2xx evidence verified yet; demand remains a hypothesis.")
        if any(not chk.get("ok") for chk in checks):
            warnings.append("One or more evidence URLs failed live verification.")
        breakdown["warnings"] = warnings
        breakdown["verified_facts"] = {"verified_evidence_urls": verified_urls, "competitor_repositories": comp_count}
        weighted = (
            int(factors.get("problem_severity", 7)) * 1.5
            + int(factors.get("demand_evidence", 4)) * 1.6
            + int(factors.get("competition_headroom", 6)) * 1.0
            + int(factors.get("willingness_to_pay", 7)) * 1.4
            + int(factors.get("differentiation", 7)) * 1.1
            + int(factors.get("distribution_feasibility", 7)) * 1.0
            + int(factors.get("build_simplicity", 7)) * 1.0
            + int(factors.get("low_maintenance", 8)) * 0.7
            + int(factors.get("low_cost", 8)) * 0.7
        )
        score_total = max(0, min(100, int(round(weighted))))
        verification = "evidence_checked" if verified_urls else "unverified"
        if score_total >= 70 and verified_urls:
            rec = "build_now"
        elif score_total >= 50:
            rec = "research_further"
        elif score_total >= 35:
            rec = "revisit_later"
        else:
            rec = "reject"
        breakdown_json = json.dumps(breakdown, ensure_ascii=True, separators=(",", ":"))
        if len(breakdown_json) > 4000:
            breakdown["evidence_checks"] = checks[:3]
            breakdown["competitor_signals"] = list(breakdown.get("competitor_signals") or [])[:2]
            breakdown_json = json.dumps(breakdown, ensure_ascii=True, separators=(",", ":"))[:4000]
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            conn.execute(
                "UPDATE product_research_reports SET score_total=?, score_breakdown_json=?, verification=?, recommendation=? WHERE id=? AND owner_id=?",
                (score_total, breakdown_json, verification, rec, report_id, owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "product_research_verified", "product_research_report", report_id),
            )
        return self.get_report(token, report_id)

    def check_freshness(
        self,
        token: str,
        report_id: str,
        *,
        max_age_seconds: int = _STALE_EVIDENCE_SECONDS,
    ) -> dict[str, Any]:
        """Evaluate whether a research report's evidence checks remain within freshness bounds."""
        if type(max_age_seconds) is not int or max_age_seconds <= 0:
            raise ProductResearchError("max_age_seconds must be a positive integer.")
        rep = self.get_report(token, report_id)
        checks = list((rep.get("score_breakdown") or {}).get("evidence_checks") or [])
        now = int(time.time())
        checked_times = [int(c["checked_at"]) for c in checks if c.get("ok") and c.get("checked_at")]
        age = max(0, now - min(checked_times)) if checked_times else None
        is_verified = rep["verification"] == "evidence_checked" and bool(checked_times)
        stale = (not is_verified) or (age is not None and age > max_age_seconds)
        status = "unverified" if not is_verified else ("stale" if stale else "fresh")
        return {
            "report_id": report_id,
            "fresh": not stale,
            "freshness_status": status,
            "verification": rep["verification"],
            "evidence_age_seconds": age,
            "max_age_seconds": max_age_seconds,
            "warnings": rep["warnings"],
        }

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
        breakdown = json.loads(row["score_breakdown_json"])
        checks = list(breakdown.get("evidence_checks") or [])
        now = int(time.time())
        checked_times = [
            int(c["checked_at"])
            for c in checks
            if c.get("ok") and c.get("checked_at")
        ]
        evidence_age_seconds = max(0, now - min(checked_times)) if checked_times else None
        stale_urls = [
            c.get("url")
            for c in checks
            if c.get("ok") and c.get("checked_at") and (now - int(c["checked_at"])) > _STALE_EVIDENCE_SECONDS
        ]
        stale_evidence = bool(stale_urls) or (row["verification"] != "evidence_checked")
        freshness_status = (
            "unverified"
            if row["verification"] != "evidence_checked" or not checked_times
            else ("stale" if stale_urls else "fresh")
        )
        warnings = list(breakdown.get("warnings") or [])
        if stale_urls:
            warnings.append(f"Evidence older than 14 days needs re-verification: {', '.join(str(u) for u in stale_urls[:3])}")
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
            "confidence_score": int(breakdown.get("confidence_score") or (60 if row["verification"] == "evidence_checked" else 15)),
            "stale_evidence": stale_evidence,
            "freshness_status": freshness_status,
            "evidence_age_seconds": evidence_age_seconds,
            "warnings": warnings,
            "score_breakdown": breakdown,
            "recommendation": row["recommendation"],
            "verification": row["verification"],
            "created_at": row["created_at"],
        }
