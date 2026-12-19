"""Earnings Intelligence & AI Multi-Agent Orchestrator (Phases H & I).

Phase H — Earnings Intelligence:
  Queries real persisted rows (`opportunities`, `proposals`, `customer_orders`,
  `invoices`, `payment_records`, `expense_records`, `fee_records`,
  `refund_records`, `ledger_entries`, `products`, `marketplace_listings`) and
  separates pipeline estimates from verified settled money strictly.

Phase I — Multi-Agent Orchestrator & Safety:
  Aligned with schema v31 (`agent_runs`) and unified with `ai_emergency` /
  `ApprovalWorkflow` so emergency stop & consequential approvals share one
  authoritative control plane.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from typing import Any

from .ai_assistant import ApprovalQueue
from .auth import AccessDenied, AuthService
from .financial_math import net_cash_paise
from .opportunity_agent import OpportunityAgent
from .opportunity_intel import OpportunityIntelService
from .product_research import ProductResearchEngine
from .reporting_reconciliation import ReportingReconciliation
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.backend import schema_version as _schema_version

_AGENTS = {
    # 10 defined Stage-4 autonomous agent roles
    "opportunity_discovery": {"tier": "read", "role": "Opportunity Discovery Agent", "description": "Syncs configured public sources and ranks radar opportunities."},
    "opportunity_verification": {"tier": "read", "role": "Opportunity Verification Agent", "description": "Verifies opportunity provenance, HTTPS links, and risk/suspicion signals."},
    "market_research": {"tier": "draft", "role": "Market Research Agent", "description": "Evaluates buyer pain, demand evidence, competitors, and pricing power."},
    "product_strategy": {"tier": "draft", "role": "Product Strategy Agent", "description": "Rule-based product triage only; not a live AI or market validation."},
    "product_creation": {"tier": "consequential", "role": "Digital Product Creation Agent", "description": "Consent request only; this agent has no execution handler in this build."},
    "product_qa": {"tier": "read", "role": "Product Quality Assurance Agent", "description": "Verifies package integrity, QA report pass status, and artifact checksums."},
    "marketplace_publishing": {"tier": "consequential", "role": "Marketplace Publishing Agent", "description": "Consent request only; use the owner-authenticated marketplace workflow to act."},
    "sales_sync": {"tier": "consequential", "role": "Sales Synchronization Agent", "description": "Consent request only; this agent has no execution handler in this build."},
    "financial_reconciliation": {"tier": "read", "role": "Financial Reconciliation Agent", "description": "Cross-checks orders, fees, refunds, settlement evidence, and realized profit."},
    "performance_analysis": {"tier": "read", "role": "Performance Analysis Agent", "description": "Audits conversion, ROI by source, and recommends concrete next actions."},
    # Backward-compatible aliases from Phase I
    "opportunity_scout": {"tier": "read", "role": "Opportunity Discovery Agent", "description": "Ranks radar opportunities and flags suspicious/unverified items."},
    "finance_auditor": {"tier": "read", "role": "Performance Analysis Agent", "description": "Audits pipeline vs verified cash, expenses, fees, and conversion rates."},
    "proposal_writer": {"tier": "draft", "role": "Opportunity Proposal Writer", "description": "Prepares tailored cover-letter & project-plan drafts (never auto-sends)."},
    "product_researcher": {"tier": "draft", "role": "Market Research Agent", "description": "Scores digital product ideas with transparent evidence & pricing."},
    "marketing_strategist": {"tier": "draft", "role": "Marketing Strategist", "description": "Use the workspace marketing-pack workflow; this agent has no execution handler."},
    "product_builder": {"tier": "consequential", "role": "Digital Product Creation Agent", "description": "Consent request only; this agent has no execution handler in this build."},
}
_EXECUTABLE_AGENT_NAMES = frozenset({
    "opportunity_discovery",
    "opportunity_scout",
    "opportunity_verification",
    "market_research",
    "product_strategy",
    "product_qa",
    "financial_reconciliation",
    "performance_analysis",
    "finance_auditor",
    "proposal_writer",
    "product_researcher",
})
_APPROVAL_TTL_SECONDS = 3600
_MAX_RUN_RETRIES = 3
_TRANSIENT_FAILURE_MARKERS = (
    "timeout",
    "timed out",
    "temporarily",
    "database is locked",
    "locked",
    "429",
    "500",
    "502",
    "503",
    "504",
    "rate limit",
    "connection",
    "unavailable",
    "try again",
    "emergency stop active",
    "approval ttl expired",
    "cancelled by operator",
)
_PERMANENT_FAILURE_MARKERS = (
    "unknown agent",
    "payload must be",
    "payload exceeds",
    "access denied",
    "invalid approval token",
    "invalid ",
    "ssrf",
    "requires opportunity_id",
    "requires customer_problem",
    "requires job_id",
    "schema version",
    "permanent:",
    "not found",
    "unauthorized",
    "forbidden",
    "no execution handler",
    "not implemented",
)


def classify_failure(error_detail: str, status: str = "failed") -> dict[str, Any]:
    """Classify an agent run outcome as none, transient (retryable), or permanent (non-retryable)."""
    if status in {"completed", "approval_required"} and not error_detail:
        return {"failure_class": "none", "retryable": False, "reason": "none"}
    if status == "blocked_emergency":
        return {"failure_class": "transient", "retryable": True, "reason": "emergency_stop_cleared"}
    low = (error_detail or "").strip().lower()
    for marker in _TRANSIENT_FAILURE_MARKERS:
        if marker in low:
            return {"failure_class": "transient", "retryable": True, "reason": marker.replace(" ", "_")}
    for marker in _PERMANENT_FAILURE_MARKERS:
        if marker in low:
            return {"failure_class": "permanent", "retryable": False, "reason": marker.replace(" ", "_").rstrip(":")}
    return {"failure_class": "transient", "retryable": True, "reason": "runtime_error"}


class OrchestratorError(Exception):
    """Invalid agent, paused automation, or invalid approval."""


class AgentOrchestrator:
    """Earnings truth engine & permission-tiered AI orchestrator."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        intel_service: OpportunityIntelService | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._intel = intel_service if intel_service is not None else OpportunityIntelService(auth, state)
        self._opp_agent = OpportunityAgent(auth, state)
        self._research = ProductResearchEngine(auth, state)
        self._approvals = ApprovalQueue(auth, state)
        self._reconciliation = ReportingReconciliation(auth, state)
        self._sched_lock = threading.Lock()
        self._owner_sched_stats: dict[str, dict[str, Any]] = {}
        self._owner_schedulers: dict[str, AgentScheduler] = {}

    @staticmethod
    def list_agents() -> list[dict[str, Any]]:
        return [
            {
                "agent_name": name,
                **metadata,
                "execution_available": name in _EXECUTABLE_AGENT_NAMES,
                "execution_semantics": (
                    "executes_local_handler"
                    if name in _EXECUTABLE_AGENT_NAMES
                    else "consent_only_no_action"
                    if metadata["tier"] == "consequential"
                    else "not_implemented"
                ),
            }
            for name, metadata in _AGENTS.items()
        ]

    def get_earnings_intelligence(self, token: str) -> dict[str, Any]:
        """Compute accurate pipeline, conversion, and verified financial totals."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            opp_row = conn.execute(
                "SELECT COALESCE(SUM(budget_paise), 0) AS total, COUNT(*) AS cnt FROM opportunities WHERE owner_id=? AND status NOT IN ('dismissed', 'archived')",
                (owner,),
            ).fetchone()
            prop_row = conn.execute(
                "SELECT COALESCE(SUM(price_paise), 0) AS proposed_total, "
                "COUNT(*) AS prop_cnt, "
                "SUM(CASE WHEN status='accepted' THEN 1 ELSE 0 END) AS won_cnt "
                "FROM proposals WHERE owner_id=?",
                (owner,),
            ).fetchone()
            ord_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) AS total, COUNT(*) AS cnt FROM customer_orders WHERE owner_id=? AND status!='cancelled'",
                (owner,),
            ).fetchone()
            inv_row = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) AS total, COUNT(*) AS cnt FROM invoices WHERE owner_id=? AND status!='void'",
                (owner,),
            ).fetchone()

            initiated_unverified = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM payment_records WHERE owner_id=? AND status='initiated' AND verified=0",
                (owner,),
            ).fetchone()[0]
            settled_unverified = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM payment_records WHERE owner_id=? AND status IN ('received','settled') AND verified=0",
                (owner,),
            ).fetchone()[0]
            verified_received = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM payment_records WHERE owner_id=? AND status='settled' AND verified=1",
                (owner,),
            ).fetchone()[0]
            verified_expenses = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM expense_records WHERE owner_id=? AND verified=1",
                (owner,),
            ).fetchone()[0]
            verified_refunds = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM refund_records WHERE owner_id=? AND verified=1",
                (owner,),
            ).fetchone()[0]
            verified_fees = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM fee_records WHERE owner_id=? AND verified=1",
                (owner,),
            ).fetchone()[0]

            led_income = conn.execute(
                "SELECT COALESCE(SUM(amount_paise), 0) FROM ledger_entries WHERE owner_id=? AND kind='income'",
                (owner,),
            ).fetchone()[0]

            prod_cnt = conn.execute("SELECT COUNT(*) FROM products WHERE owner_id=?", (owner,)).fetchone()[0]
            listing_cnt = conn.execute("SELECT COUNT(*) FROM marketplace_listings WHERE owner_id=?", (owner,)).fetchone()[0]
            published_cnt = conn.execute("SELECT COUNT(*) FROM marketplace_listings WHERE owner_id=? AND status='published'", (owner,)).fetchone()[0]
            ps_row = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN verification='verified' THEN amount_paise ELSE 0 END), 0) AS verified_sales_paise, "
                "COALESCE(SUM(CASE WHEN verification='unverified' THEN amount_paise ELSE 0 END), 0) AS unverified_sales_paise "
                "FROM product_sales WHERE owner_id=?",
                (owner,),
            ).fetchone()
            source_rows = conn.execute(
                "SELECT CASE WHEN connector_id != '' THEN connector_id ELSE source_type END AS source, "
                "COUNT(*) AS cnt, COALESCE(SUM(budget_paise), 0) AS est_paise, "
                "SUM(CASE WHEN status IN ('vetted','pursuing') THEN 1 ELSE 0 END) AS active_cnt "
                "FROM opportunities WHERE owner_id=? GROUP BY source ORDER BY est_paise DESC, cnt DESC LIMIT 20",
                (owner,),
            ).fetchall()

        net_profit = net_cash_paise(
            income_paise=int(verified_received),
            refunds_paise=int(verified_refunds),
            fees_paise=int(verified_fees),
            expenses_paise=int(verified_expenses),
        )

        prop_cnt = int(prop_row["prop_cnt"] or 0)
        won_cnt = int(prop_row["won_cnt"] or 0)
        ord_cnt = int(ord_row["cnt"] or 0)
        ord_total = int(ord_row["total"] or 0)

        return {
            "pipeline_vs_verified": {
                "estimated_pipeline_paise": int(opp_row["total"] or 0),
                "active_opportunities": int(opp_row["cnt"] or 0),
                "proposed_paise": int(prop_row["proposed_total"] or 0),
                "accepted_orders_paise": ord_total,
                "invoiced_paise": int(inv_row["total"] or 0),
                "ledger_unverified_income_paise": int(led_income or 0),
                "initiated_unverified_paise": int(initiated_unverified or 0),
                "settled_unverified_paise": int(settled_unverified or 0),
                "verified_received_paise": int(verified_received or 0),
                "expenses_paise": int(verified_expenses or 0),
                "refunds_paise": int(verified_refunds or 0),
                "fees_paise": int(verified_fees or 0),
                "net_profit_paise": int(net_profit),
            },
            "conversion_metrics": {
                "proposals_total": prop_cnt,
                "proposals_accepted": won_cnt,
                "proposal_win_rate": round(won_cnt / prop_cnt, 4) if prop_cnt else 0.0,
                "orders_total": ord_cnt,
                "avg_order_paise": round(ord_total / ord_cnt) if ord_cnt else 0,
            },
            "digital_product_metrics": {
                "products_count": int(prod_cnt),
                "listings_count": int(listing_cnt),
                "published_listings_count": int(published_cnt),
                "verified_sales_paise": int(ps_row["verified_sales_paise"] or 0),
                "unverified_sales_paise": int(ps_row["unverified_sales_paise"] or 0),
            },
            "source_roi": [
                {
                    "source": str(r["source"]),
                    "opportunities_count": int(r["cnt"] or 0),
                    "active_count": int(r["active_cnt"] or 0),
                    "estimated_pipeline_paise": int(r["est_paise"] or 0),
                }
                for r in source_rows
            ],
            "truth_notice": "Estimated pipeline, unverified payments, and verified settled money are separated strictly.",
        }

    def set_emergency_stop(self, token: str, *, paused: bool, operation_key: str | None = None) -> dict[str, Any]:
        """Pause or resume AI agents via unified `ai_emergency` & pause active sources."""
        op_key = operation_key or f"orch_emg_{secrets.token_hex(8)}"
        if paused:
            self._approvals.emergency_stop(token, confirmed=True, reason="Paused by Earn OS Orchestrator", operation_key=op_key)
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                if _schema_version(conn) >= 31:
                    conn.execute(
                        "UPDATE opportunity_sources SET paused=1, updated_at=? WHERE owner_id=? AND paused=0",
                        (now, owner),
                    )
        else:
            self._approvals.emergency_clear(token, confirmed=True, operation_key=op_key)
        return {"emergency_stop": bool(paused)}

    def is_emergency_stopped(self, token: str) -> bool:
        return self._approvals.is_stopped(token)

    def dispatch_agent(
        self,
        token: str,
        *,
        agent_name: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a read/draft agent immediately or create a TTL-protected consequential approval request."""
        if agent_name not in _AGENTS:
            raise OrchestratorError(f"Unknown agent: {agent_name}")

        tier = _AGENTS[agent_name]["tier"]
        body = payload or {}
        if not isinstance(body, dict):
            raise OrchestratorError("payload must be a JSON object.")
        input_json = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
        if len(input_json) > 4000:
            raise OrchestratorError("payload exceeds 4000 bytes.")

        run_id = secrets.token_hex(16)
        if self.is_emergency_stopped(token):
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                if _schema_version(conn) < 31:
                    raise StateStorageError("State schema version 31 is required.")
                conn.execute(
                    "INSERT INTO agent_runs(id, owner_id, agent_name, permission_scope, status, input_json, output_json, approval_id, error_detail, started_at, finished_at) "
                    "VALUES(?,?,?,?, 'blocked_emergency', ?, '{}', '', 'Emergency stop active', ?, ?)",
                    (run_id, owner, agent_name, tier, input_json, now, now),
                )
            raise OrchestratorError("Emergency stop is active. Clear emergency stop before running agents.")

        if tier == "consequential":
            approval_token = secrets.token_hex(12)
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                if _schema_version(conn) < 31:
                    raise StateStorageError("State schema version 31 is required.")
                # Duplicate active consequential run prevention
                existing_pending = conn.execute(
                    "SELECT id FROM agent_runs WHERE owner_id=? AND agent_name=? AND input_json=? AND status='approval_required' LIMIT 1",
                    (owner, agent_name, input_json),
                ).fetchone()
                if existing_pending is not None:
                    return self._row_to_dict(
                        conn.execute("SELECT * FROM agent_runs WHERE id=? AND owner_id=?", (existing_pending["id"], owner)).fetchone()
                    )
                meta = {
                    "approval_token": approval_token,
                    "expires_at": now + _APPROVAL_TTL_SECONDS,
                    "note": (
                        "Owner approval records consent only. This build has no execution handler "
                        "for this consequential agent; approval will not perform the requested action."
                    ),
                    "execution_available": False,
                }
                conn.execute(
                    "INSERT INTO agent_runs(id, owner_id, agent_name, permission_scope, status, input_json, output_json, approval_id, error_detail, started_at, finished_at) "
                    "VALUES(?,?,?,?, 'approval_required', ?, ?, ?, '', ?, ?)",
                    (run_id, owner, agent_name, tier, input_json, json.dumps(meta, ensure_ascii=True), approval_token, now, now),
                )
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                    (now, owner, f"agent_approval_requested:{agent_name}", "agent_run", run_id),
                )
            return self.get_run(token, run_id)

        try:
            output = self._execute_safe_agent(token, agent_name, body)
        except Exception as exc:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
                conn.execute(
                    "INSERT INTO agent_runs(id, owner_id, agent_name, permission_scope, status, input_json, output_json, approval_id, error_detail, started_at, finished_at) "
                    "VALUES(?,?,?,?, 'failed', ?, '{}', '', ?, ?, ?)",
                    (run_id, owner, agent_name, tier, input_json, str(exc)[:900], now, now),
                )
            raise OrchestratorError(str(exc)) from exc

        out_json = json.dumps(output, ensure_ascii=True, separators=(",", ":"))[:15900]
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if _schema_version(conn) < 31:
                raise StateStorageError("State schema version 31 is required.")
            conn.execute(
                "INSERT INTO agent_runs(id, owner_id, agent_name, permission_scope, status, input_json, output_json, approval_id, error_detail, started_at, finished_at) "
                "VALUES(?,?,?,?, 'completed', ?, ?, '', '', ?, ?)",
                (run_id, owner, agent_name, tier, input_json, out_json, now, now),
            )
        return self.get_run(token, run_id)

    def approve_run(self, token: str, run_id: str, *, approval_token: str) -> dict[str, Any]:
        """Approve a consequential agent run within its TTL window."""
        if self.is_emergency_stopped(token):
            raise OrchestratorError("Emergency stop is active.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT * FROM agent_runs WHERE id=? AND owner_id=?", (run_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] != "approval_required":
                raise OrchestratorError("Run is not awaiting approval.")
            meta = json.loads(row["output_json"])
            if not secrets.compare_digest(row["approval_id"], approval_token):
                raise OrchestratorError("Invalid approval token.")
            if now > int(meta.get("expires_at", 0)):
                conn.execute(
                    "UPDATE agent_runs SET status='failed', error_detail='Approval TTL expired', finished_at=? WHERE id=? AND owner_id=?",
                    (now, run_id, owner),
                )
                raise OrchestratorError("Approval TTL expired.")
            payload = json.loads(row["input_json"])
            error_detail = (
                "Owner approval was recorded; no action was executed because this agent has no execution handler."
            )
            output = {
                "approved": True,
                "approval_recorded": True,
                "approved_at": now,
                "agent": row["agent_name"],
                "execution_status": "not_implemented",
                "action_performed": False,
                "note": error_detail,
                "payload": payload,
            }
            conn.execute(
                "UPDATE agent_runs SET status='failed', output_json=?, error_detail=?, finished_at=? "
                "WHERE id=? AND owner_id=?",
                (json.dumps(output, ensure_ascii=True), error_detail, now, run_id, owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "agent_run_approval_recorded_no_execution", "agent_run", run_id),
            )
        return self.get_run(token, run_id)

    def cancel_run(self, token: str, run_id: str) -> dict[str, Any]:
        """Cancel an awaiting-approval agent run cleanly with audit logging."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT * FROM agent_runs WHERE id=? AND owner_id=?", (run_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] != "approval_required":
                raise OrchestratorError("Only approval_required runs can be cancelled.")
            conn.execute(
                "UPDATE agent_runs SET status='failed', error_detail='Cancelled by operator', finished_at=? WHERE id=? AND owner_id=?",
                (now, run_id, owner),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, f"agent_run_cancelled:{row['agent_name']}", "agent_run", run_id),
            )
        return self.get_run(token, run_id)

    def retry_run(
        self,
        token: str,
        run_id: str,
        *,
        max_retries: int = _MAX_RUN_RETRIES,
        allow_permanent: bool = False,
    ) -> dict[str, Any]:
        """Retry a failed or blocked_emergency run up to a strict bounded retry limit."""
        if type(max_retries) is not int or not 1 <= max_retries <= 5:
            raise OrchestratorError("max_retries must be 1..5.")
        if not isinstance(allow_permanent, bool):
            raise OrchestratorError("allow_permanent must be a boolean.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            row = conn.execute("SELECT * FROM agent_runs WHERE id=? AND owner_id=?", (run_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] not in {"failed", "blocked_emergency"}:
                raise OrchestratorError("Only failed or blocked_emergency runs can be retried.")
            classification = classify_failure(str(row["error_detail"] or ""), str(row["status"]))
            if classification["failure_class"] == "permanent" and not allow_permanent:
                raise OrchestratorError(
                    f"Permanent failure is not retryable ({classification['reason']}); fix inputs before retrying."
                )
            agent_name = str(row["agent_name"])
            payload = json.loads(row["input_json"])
            retry_count = int(payload.get("_retry_count", 0))
            if retry_count >= max_retries:
                raise OrchestratorError(f"Retry limit ({max_retries}) reached for this run.")
            backoff = min(300, 5 * (2 ** retry_count))
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, f"agent_run_retried:{agent_name}", "agent_run", run_id),
            )
        new_payload = dict(payload)
        new_payload["_retry_count"] = retry_count + 1
        new_payload["_retried_from"] = run_id
        new_payload["_failure_class"] = classification["failure_class"]
        new_payload["_retry_backoff_seconds"] = backoff
        return self.dispatch_agent(token, agent_name=agent_name, payload=new_payload)

    def classify_run_failure(self, token: str, run_id: str) -> dict[str, Any]:
        """Inspect failure classification and backoff guidance for an owner's run."""
        run = self.get_run(token, run_id)
        return {
            "run_id": run["id"],
            "status": run["status"],
            "failure_class": run["failure_class"],
            "retryable": run["retryable"],
            "retry_count": run["retry_count"],
            "retry_backoff_seconds": run["retry_backoff_seconds"],
            "error_detail": run["error_detail"],
        }

    def get_run(self, token: str, run_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            row = conn.execute("SELECT * FROM agent_runs WHERE id=? AND owner_id=?", (run_id, owner)).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            return self._row_to_dict(row)

    def list_runs(self, token: str, *, limit: int = 30) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise OrchestratorError("Invalid limit.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            rows = conn.execute(
                "SELECT * FROM agent_runs WHERE owner_id=? ORDER BY started_at DESC, id DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def _execute_safe_agent(self, token: str, agent_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        if agent_name in {"opportunity_scout", "opportunity_discovery"}:
            radar = self._intel.rank_radar(token, limit=int(payload.get("limit", 10)))
            return {
                "agent_role": "opportunity_discovery",
                "ranked_count": len(radar),
                "top_items": [
                    {
                        "id": x["id"],
                        "title": x["title"],
                        "score": x["radar"]["overall_score"],
                        "verification": "source_verified" if x.get("connector_id") else "unverified",
                    }
                    for x in radar[:5]
                ],
            }
        if agent_name == "opportunity_verification":
            opp_id = str(payload.get("opportunity_id") or "").strip()
            if not opp_id:
                raise OrchestratorError("opportunity_verification requires opportunity_id.")
            analysis = self._opp_agent.analyze(token, opp_id)
            return {
                "agent_role": "opportunity_verification",
                "opportunity_id": opp_id,
                "verified_source": analysis.get("risk_level") != "high" and not analysis.get("suspicious_flags"),
                "match_score": analysis.get("match_score"),
                "risk_level": analysis.get("risk_level"),
                "suspicious_flags": analysis.get("suspicious_flags", []),
                "recommendation": analysis.get("recommendation"),
            }
        if agent_name in {"finance_auditor", "performance_analysis"}:
            intel = self.get_earnings_intelligence(token)
            pvv = intel["pipeline_vs_verified"]
            next_actions: list[str] = []
            if pvv["settled_unverified_paise"] > 0:
                next_actions.append("Reconcile bank statement CSV and confirm unverified settled payments.")
            if intel["digital_product_metrics"]["published_listings_count"] == 0:
                next_actions.append("Approve and publish at least one QA-verified digital product listing.")
            if intel["conversion_metrics"]["proposals_total"] == 0:
                next_actions.append("Prepare proposal drafts for top radar opportunities.")
            if not next_actions:
                next_actions.append("Monitor marketplace sales sync and expand top-performing channels.")
            return {**intel, "recommended_next_actions": next_actions}
        if agent_name == "financial_reconciliation":
            return self._reconciliation.detailed_reconciliation(token)
        if agent_name == "proposal_writer":
            opp_id = str(payload.get("opportunity_id") or "")
            if not opp_id:
                raise OrchestratorError("proposal_writer requires opportunity_id.")
            return self._opp_agent.prepare_application_draft(token, opp_id, operation_key=f"orch_{secrets.token_hex(8)}")
        if agent_name in {"product_researcher", "market_research"}:
            prob = str(payload.get("customer_problem") or payload.get("problem") or "").strip()
            buyer = str(payload.get("target_buyer") or payload.get("target_customer") or "").strip()
            if not prob or not buyer:
                raise OrchestratorError(f"{agent_name} requires customer_problem and target_buyer.")
            return self._research.create_report(
                token,
                customer_problem=prob,
                target_buyer=buyer,
                evidence_urls=payload.get("evidence_urls"),
            )
        if agent_name == "product_strategy":
            prob = str(payload.get("customer_problem") or "").strip()
            buyer = str(payload.get("target_buyer") or "Independent builders").strip()
            if not prob:
                raise OrchestratorError("product_strategy requires customer_problem.")
            return {
                "agent_role": "product_strategy",
                "generation_mode": "deterministic_rule_based",
                "verification": "unverified",
                "note": "Rule-based triage only; no model/provider call or market validation was performed.",
                "recommended_format": "spreadsheet_xlsx" if any(k in prob.lower() for k in ("finance", "budget", "cash", "tax", "sheet")) else "python_tool",
                "target_buyer": buyer,
                "suggested_price_paise": int(payload.get("suggested_price_paise") or 49900),
                "qa_requirements": ["Reproducible build manifest", "Zero placeholder leaks", "Sample data labeled [SAMPLE]"],
            }
        if agent_name == "product_qa":
            job_id = str(payload.get("job_id") or "").strip()
            if not job_id:
                raise OrchestratorError("product_qa requires job_id.")
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
                row = conn.execute("SELECT id, status, stage, qa_report_json, package_path FROM product_jobs WHERE id=? AND owner_id=?", (job_id, owner)).fetchone()
                if row is None:
                    raise AccessDenied("Access denied.")
                qa = json.loads(row["qa_report_json"]) if row["qa_report_json"] else {}
                return {
                    "agent_role": "product_qa",
                    "job_id": job_id,
                    "status": row["status"],
                    "stage": row["stage"],
                    "qa_passed": bool(qa.get("passed")),
                    "qa_report": qa,
                    "package_present": bool(row["package_path"]),
                }
        raise OrchestratorError(
            f"Agent {agent_name!r} has no execution handler; no action was performed."
        )

    @staticmethod
    def _row_to_dict(row) -> dict[str, Any]:
        payload = json.loads(row["input_json"])
        retry_count = int(payload.get("_retry_count", 0)) if isinstance(payload, dict) else 0
        classification = classify_failure(str(row["error_detail"] or ""), str(row["status"]))
        backoff = min(300, 5 * (2 ** retry_count)) if classification["retryable"] else 0
        return {
            "id": row["id"],
            "agent_name": row["agent_name"],
            "permission_tier": row["permission_scope"],
            "permission_scope": row["permission_scope"],
            "status": row["status"],
            "input": payload,
            "output": json.loads(row["output_json"]),
            "approval_token": row["approval_id"] if row["status"] == "approval_required" else "",
            "error_detail": row["error_detail"],
            "failure_class": classification["failure_class"],
            "retryable": classification["retryable"],
            "failure_reason": classification["reason"],
            "retry_count": retry_count,
            "retry_backoff_seconds": backoff,
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def recover_stale_runs(self, token: str, *, stale_seconds: int = 300) -> dict[str, Any]:
        """Recover expired product build leases and expire overdue pending approvals."""
        if type(stale_seconds) is not int or not 1 <= stale_seconds <= 86400:
            raise OrchestratorError("stale_seconds must be 1..86400.")
        recovered_jobs = 0
        expired_approvals = 0
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            if _schema_version(conn) < 31:
                raise StateStorageError("State schema version 31 is required.")
            stale_cutoff = now - stale_seconds
            cur_jobs = conn.execute(
                "UPDATE product_jobs SET stage='generation_queued', status='queued', lease_id='', leased_until=0, "
                "error_detail='Recovered from expired build lease', updated_at=? "
                "WHERE owner_id=? AND status='running' AND ((leased_until > 0 AND leased_until <= ?) OR updated_at <= ?)",
                (now, owner, now, stale_cutoff),
            )
            recovered_jobs = int(cur_jobs.rowcount or 0)

            pending_runs = conn.execute(
                "SELECT id, output_json FROM agent_runs WHERE owner_id=? AND status='approval_required'",
                (owner,),
            ).fetchall()
            for r in pending_runs:
                try:
                    meta = json.loads(r["output_json"])
                    expires_at = int(meta.get("expires_at", 0))
                except Exception:
                    expires_at = 0
                if expires_at > 0 and now > expires_at:
                    conn.execute(
                        "UPDATE agent_runs SET status='failed', error_detail='Approval TTL expired', finished_at=? WHERE id=? AND owner_id=?",
                        (now, r["id"], owner),
                    )
                    expired_approvals += 1
        return {
            "recovered_product_jobs": recovered_jobs,
            "expired_approvals": expired_approvals,
            "checked_at": int(self._auth.clock()),
        }

    @staticmethod
    def _scheduler_paused_in_conn(conn, owner: str) -> bool:
        row = conn.execute(
            "SELECT event FROM state_audit WHERE actor_id=? AND resource_type='agent_scheduler' AND resource_id=? "
            "AND event IN ('scheduler_paused', 'scheduler_resumed') ORDER BY id DESC LIMIT 1",
            (owner, owner),
        ).fetchone()
        return row is not None and row["event"] == "scheduler_paused"

    def is_scheduler_paused(self, token: str) -> bool:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            return self._scheduler_paused_in_conn(conn, owner)

    def pause_scheduler(self, token: str, *, reason: str = "") -> dict[str, Any]:
        if not isinstance(reason, str) or len(reason) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in reason):
            raise OrchestratorError("Invalid pause reason.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "scheduler_paused", "agent_scheduler", owner),
            )
        with self._sched_lock:
            stats = self._owner_sched_stats.setdefault(
                owner,
                {"cycles_completed": 0, "last_run_at": None, "last_error": "", "last_summary": None, "interval_seconds": 300.0},
            )
            stats["pause_reason"] = reason.strip()
            sched = self._owner_schedulers.get(owner)
        if sched is not None:
            sched._set_local_paused(True)
        return self.scheduler_status(token)

    def resume_scheduler(self, token: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "scheduler_resumed", "agent_scheduler", owner),
            )
        with self._sched_lock:
            stats = self._owner_sched_stats.setdefault(
                owner,
                {"cycles_completed": 0, "last_run_at": None, "last_error": "", "last_summary": None, "interval_seconds": 300.0},
            )
            stats["pause_reason"] = ""
            sched = self._owner_schedulers.get(owner)
        if sched is not None:
            sched._set_local_paused(False)
        return self.scheduler_status(token)

    def start_scheduler(self, token: str, *, interval_seconds: float = 300.0) -> dict[str, Any]:
        if not isinstance(interval_seconds, (int, float)) or float(interval_seconds) <= 0 or float(interval_seconds) > 86400:
            raise OrchestratorError("interval_seconds must be > 0 and <= 86400.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            paused = self._scheduler_paused_in_conn(conn, owner)
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "scheduler_started", "agent_scheduler", owner),
            )
        with self._sched_lock:
            existing = self._owner_schedulers.get(owner)
            if existing is not None and existing.status()["running"]:
                return self.scheduler_status(token)
            sched = AgentScheduler(self, token, interval_seconds=float(interval_seconds))
            sched._set_local_paused(paused)
            self._owner_schedulers[owner] = sched
            stats = self._owner_sched_stats.setdefault(
                owner,
                {"cycles_completed": 0, "last_run_at": None, "last_error": "", "last_summary": None, "interval_seconds": float(interval_seconds)},
            )
            stats["interval_seconds"] = float(interval_seconds)
        sched.start()
        return self.scheduler_status(token)

    def stop_scheduler(self, token: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (_conn, owner, now):
            _conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "scheduler_stopped", "agent_scheduler", owner),
            )
        with self._sched_lock:
            sched = self._owner_schedulers.get(owner)
        if sched is not None:
            sched.stop(timeout=2.0)
        return self.scheduler_status(token)

    def scheduler_status(self, token: str) -> dict[str, Any]:
        emergency = self.is_emergency_stopped(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            paused = self._scheduler_paused_in_conn(conn, owner)
            events = conn.execute(
                "SELECT occurred_at, event FROM state_audit WHERE actor_id=? AND resource_type='agent_scheduler' AND resource_id=? "
                "ORDER BY id DESC LIMIT 10",
                (owner, owner),
            ).fetchall()
        with self._sched_lock:
            stats = dict(
                self._owner_sched_stats.get(
                    owner,
                    {
                        "cycles_completed": 0,
                        "last_run_at": None,
                        "last_error": "",
                        "last_summary": None,
                        "interval_seconds": 300.0,
                        "pause_reason": "",
                    },
                )
            )
            sched = self._owner_schedulers.get(owner)
        sched_running = False
        if sched is not None:
            s_st = sched.status()
            sched_running = bool(s_st["running"])
            stats["cycles_completed"] = max(int(stats["cycles_completed"]), int(s_st["cycles_completed"]))
            if s_st["last_run_at"] is not None:
                stats["last_run_at"] = s_st["last_run_at"]
            if s_st["last_error"]:
                stats["last_error"] = s_st["last_error"]
            if s_st["last_summary"] is not None:
                stats["last_summary"] = s_st["last_summary"]
            stats["interval_seconds"] = s_st["interval_seconds"]
        return {
            "paused": paused,
            "emergency_stop": emergency,
            "running": sched_running,
            "interval_seconds": float(stats.get("interval_seconds", 300.0)),
            "cycles_completed": int(stats.get("cycles_completed", 0)),
            "last_run_at": stats.get("last_run_at"),
            "last_error": str(stats.get("last_error") or ""),
            "last_summary": stats.get("last_summary"),
            "pause_reason": str(stats.get("pause_reason") or ""),
            "recent_events": [dict(r) for r in events],
        }

    def run_scheduled_cycle(
        self,
        token: str,
        *,
        sync_sources: bool = True,
        force_sync: bool = False,
        max_scout_items: int = 10,
        cycle_timeout_seconds: float = 30.0,
    ) -> dict[str, Any]:
        """Execute a safe autonomous background cycle: recover stale runs, sync due sources, and run read-only agents.

        Consequential human approval gates, scheduler pause, cycle timeout budget, and emergency stop are strictly enforced.
        """
        if type(cycle_timeout_seconds) not in (int, float) or float(cycle_timeout_seconds) <= 0 or float(cycle_timeout_seconds) > 300:
            raise OrchestratorError("cycle_timeout_seconds must be > 0 and <= 300.")
        if self.is_emergency_stopped(token):
            raise OrchestratorError("Emergency stop is active. Scheduled cycle halted.")
        if self.is_scheduler_paused(token):
            raise OrchestratorError("Scheduler is paused. Resume scheduler before running a cycle.")

        deadline = time.monotonic() + float(cycle_timeout_seconds)
        recovery = self.recover_stale_runs(token)
        synced_sources: list[dict[str, Any]] = []
        source_errors: list[dict[str, str]] = []
        timed_out = False
        now = int(self._auth.clock())

        if sync_sources:
            sources = self._intel.list_sources(token)
            for src in sources:
                if time.monotonic() >= deadline:
                    timed_out = True
                    source_errors.append({"source_id": src["id"], "error": "Cycle timeout exceeded before sync"})
                    break
                if src.get("paused"):
                    continue
                last_sync = int(src.get("last_synced_at") or 0)
                interval = int(src.get("poll_interval_seconds") or 3600)
                if not force_sync and last_sync > 0 and (now - last_sync) < interval:
                    continue
                try:
                    res = self._intel.sync_source(token, src["id"])
                    synced_sources.append({
                        "source_id": src["id"],
                        "fetched": res.get("fetched", 0),
                        "imported": res.get("imported", 0),
                    })
                except Exception as exc:
                    source_errors.append({"source_id": src["id"], "error": str(exc)[:200]})

        scout_run = self.dispatch_agent(
            token,
            agent_name="opportunity_scout",
            payload={"limit": max(1, min(50, int(max_scout_items)))},
        )
        finance_run = self.dispatch_agent(token, agent_name="finance_auditor", payload={})
        summary = {
            "recovery": recovery,
            "synced_sources": synced_sources,
            "source_errors": source_errors,
            "timed_out": timed_out,
            "scout_run_id": scout_run["id"],
            "finance_run_id": finance_run["id"],
            "ran_at": now,
        }
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, audit_now):
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (audit_now, owner, "scheduler_cycle_completed", "agent_scheduler", owner),
            )
        with self._sched_lock:
            stats = self._owner_sched_stats.setdefault(
                owner,
                {"cycles_completed": 0, "last_run_at": None, "last_error": "", "last_summary": None, "interval_seconds": 300.0},
            )
            stats["cycles_completed"] = int(stats["cycles_completed"]) + 1
            stats["last_run_at"] = time.time()
            stats["last_error"] = "Cycle timeout exceeded" if timed_out else ""
            stats["last_summary"] = summary
        return summary


class AgentScheduler:
    """Thread-safe periodic runner for AgentOrchestrator.run_scheduled_cycle."""

    def __init__(
        self,
        orchestrator: AgentOrchestrator,
        token: str,
        *,
        interval_seconds: float = 300.0,
    ) -> None:
        if interval_seconds <= 0:
            raise OrchestratorError("interval_seconds must be positive.")
        self._orch = orchestrator
        self._token = token
        self._interval = float(interval_seconds)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._paused = False
        self._cycles_completed = 0
        self._last_run_at: float | None = None
        self._last_error: str = ""
        self._last_summary: dict[str, Any] | None = None

    def _set_local_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused

    def pause(self) -> None:
        self._set_local_paused(True)
        try:
            self._orch.pause_scheduler(self._token)
        except Exception:
            pass

    def resume(self) -> None:
        self._set_local_paused(False)
        try:
            self._orch.resume_scheduler(self._token)
        except Exception:
            pass

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name="earn-os-scheduler", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                paused = self._paused
            if not paused:
                try:
                    summary = self._orch.run_scheduled_cycle(self._token)
                    with self._lock:
                        self._cycles_completed += 1
                        self._last_run_at = time.time()
                        self._last_error = ""
                        self._last_summary = summary
                except Exception as exc:
                    with self._lock:
                        self._last_run_at = time.time()
                        self._last_error = str(exc)[:300]
            if self._stop_event.wait(self._interval):
                break

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        with self._lock:
            th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=timeout)

    def status(self) -> dict[str, Any]:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()
            return {
                "running": running,
                "paused": self._paused,
                "interval_seconds": self._interval,
                "cycles_completed": self._cycles_completed,
                "last_run_at": self._last_run_at,
                "last_error": self._last_error,
                "last_summary": self._last_summary,
            }
