"""Anonymized Phase 7 pilot cohort & product-validation telemetry.

Standard-library only; computes aggregate activation funnel and workflow usage
metrics across pilot accounts without exposing usernames, contacts, invite
codes, or database paths. Fully compatible with SQLite and PostgreSQL
``FORCE ROW LEVEL SECURITY`` (``NOBYPASSRLS``) via explicit per-owner binding.
"""

from __future__ import annotations

import time
from typing import Any

from .cloud_api.security import PilotAccessConfig
from .observability import ObservabilityCollector
from .storage.backend import table_exists


def _pct(part: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round((part / total) * 100.0, 2)


def _scalar_int(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> int:
    row = conn.execute(sql, params).fetchone()
    if row is None:
        return 0
    return int(row[0] or 0)


def _bind_owner_if_supported(conn: Any, owner_id: str) -> None:
    bind_owner = getattr(conn, "bind_owner", None)
    if callable(bind_owner):
        bind_owner(owner_id)


def _count_owner_rows(conn: Any, table: str, owner_col: str, owner_id: str) -> int:
    if not table_exists(conn, table):
        return 0
    return _scalar_int(
        conn,
        f"SELECT COUNT(*) FROM {table} WHERE {owner_col} = ?",
        (owner_id,),
    )


def collect_pilot_telemetry(
    auth_storage: Any,
    state_storage: Any,
    *,
    queue_storage: Any = None,
    pilot_config: PilotAccessConfig | None = None,
    observability: ObservabilityCollector | None = None,
    now: int | None = None,
    window_days: int = 7,
    max_tenants: int = 500,
) -> dict[str, Any]:
    """Collect anonymized cohort activation and workflow validation telemetry."""
    ts = int(time.time()) if now is None else int(now)
    days = max(1, min(90, int(window_days)))
    cutoff = ts - (days * 86400)
    limit = max(1, min(2000, int(max_tenants)))

    total_accounts = 0
    new_accounts_window = 0
    active_sessions_now = 0
    active_accounts_window = 0
    owner_ids: list[str] = []

    if auth_storage is not None and callable(getattr(auth_storage, "transaction", None)):
        with auth_storage.transaction() as aconn:
            if table_exists(aconn, "accounts"):
                total_accounts = _scalar_int(aconn, "SELECT COUNT(*) FROM accounts")
                new_accounts_window = _scalar_int(
                    aconn,
                    "SELECT COUNT(*) FROM accounts WHERE created_at >= ?",
                    (cutoff,),
                )
                rows = aconn.execute(
                    "SELECT id FROM accounts ORDER BY created_at ASC, id ASC LIMIT ?",
                    (limit,),
                ).fetchall()
                owner_ids = [str(r[0]) for r in rows]
            if table_exists(aconn, "sessions"):
                active_sessions_now = _scalar_int(
                    aconn,
                    "SELECT COUNT(*) FROM sessions WHERE revoked_at IS NULL AND expires_at > ?",
                    (ts,),
                )
            if table_exists(aconn, "auth_audit"):
                active_accounts_window = _scalar_int(
                    aconn,
                    "SELECT COUNT(DISTINCT account_id) FROM auth_audit "
                    "WHERE account_id IS NOT NULL AND occurred_at >= ? AND event IN ('login', 'register')",
                    (cutoff,),
                )

    evaluated = len(owner_ids)
    funnel_counts: dict[str, int] = {
        "has_customer": 0,
        "has_offer": 0,
        "has_pipeline_activity": 0,
        "has_invoice_or_sandbox_payment": 0,
        "has_factory_or_listing": 0,
        "has_automation": 0,
        "activated_core_workflow": 0,
        "active_tenants_window": 0,
    }
    activity_totals: dict[str, int] = {
        "customers": 0,
        "services": 0,
        "proposals": 0,
        "customer_orders": 0,
        "invoices": 0,
        "payment_records": 0,
        "products": 0,
        "product_jobs": 0,
        "marketplace_listings": 0,
        "opportunities": 0,
        "worker_jobs": 0,
        "local_agents": 0,
        "state_audit_window": 0,
    }

    q_store = queue_storage if queue_storage is not None else state_storage

    if state_storage is not None and callable(getattr(state_storage, "transaction", None)):
        for owner_id in owner_ids:
            with state_storage.transaction() as sconn:
                _bind_owner_if_supported(sconn, owner_id)
                c_cnt = _count_owner_rows(sconn, "customers", "owner_id", owner_id)
                srv_cnt = _count_owner_rows(sconn, "services", "owner_id", owner_id)
                prop_cnt = _count_owner_rows(sconn, "proposals", "owner_id", owner_id)
                ord_cnt = _count_owner_rows(sconn, "customer_orders", "owner_id", owner_id)
                inv_cnt = _count_owner_rows(sconn, "invoices", "owner_id", owner_id)
                pay_cnt = _count_owner_rows(sconn, "payment_records", "owner_id", owner_id)
                prod_cnt = _count_owner_rows(sconn, "products", "owner_id", owner_id)
                job_cnt = _count_owner_rows(sconn, "product_jobs", "owner_id", owner_id)
                list_cnt = _count_owner_rows(sconn, "marketplace_listings", "owner_id", owner_id)
                opp_cnt = _count_owner_rows(sconn, "opportunities", "owner_id", owner_id)
                la_cnt = _count_owner_rows(sconn, "local_agents", "owner_id", owner_id)
                wj_cnt = 0
                if q_store is state_storage:
                    wj_cnt = _count_owner_rows(sconn, "worker_jobs", "owner_id", owner_id)
                audit_win = 0
                if table_exists(sconn, "state_audit"):
                    audit_win = _scalar_int(
                        sconn,
                        "SELECT COUNT(*) FROM state_audit WHERE actor_id = ? AND occurred_at >= ?",
                        (owner_id, cutoff),
                    )

            if q_store is not None and q_store is not state_storage and callable(getattr(q_store, "transaction", None)):
                with q_store.transaction() as qconn:
                    _bind_owner_if_supported(qconn, owner_id)
                    wj_cnt = _count_owner_rows(qconn, "worker_jobs", "owner_id", owner_id)

            activity_totals["customers"] += c_cnt
            activity_totals["services"] += srv_cnt
            activity_totals["proposals"] += prop_cnt
            activity_totals["customer_orders"] += ord_cnt
            activity_totals["invoices"] += inv_cnt
            activity_totals["payment_records"] += pay_cnt
            activity_totals["products"] += prod_cnt
            activity_totals["product_jobs"] += job_cnt
            activity_totals["marketplace_listings"] += list_cnt
            activity_totals["opportunities"] += opp_cnt
            activity_totals["worker_jobs"] += wj_cnt
            activity_totals["local_agents"] += la_cnt
            activity_totals["state_audit_window"] += audit_win

            has_customer = c_cnt > 0
            has_offer = (srv_cnt + prod_cnt) > 0
            has_pipeline = (prop_cnt + ord_cnt + opp_cnt) > 0
            has_money_doc = (inv_cnt + pay_cnt) > 0
            has_factory_or_listing = (job_cnt + list_cnt) > 0
            has_automation = (wj_cnt + la_cnt) > 0

            if has_customer:
                funnel_counts["has_customer"] += 1
            if has_offer:
                funnel_counts["has_offer"] += 1
            if has_pipeline:
                funnel_counts["has_pipeline_activity"] += 1
            if has_money_doc:
                funnel_counts["has_invoice_or_sandbox_payment"] += 1
            if has_factory_or_listing:
                funnel_counts["has_factory_or_listing"] += 1
            if has_automation:
                funnel_counts["has_automation"] += 1
            if has_customer and has_offer and has_pipeline:
                funnel_counts["activated_core_workflow"] += 1
            if audit_win > 0:
                funnel_counts["active_tenants_window"] += 1

    cfg = pilot_config if pilot_config is not None else PilotAccessConfig()
    remaining_slots: int | None = None
    if cfg.max_users is not None:
        remaining_slots = max(0, cfg.max_users - total_accounts)

    reliability: dict[str, Any] = {
        "db_ok": False,
        "storage_ok": True,
        "http_5xx_rate": 0.0,
        "http_p95_ms": 0.0,
        "critical_alerts": 0,
    }
    if observability is not None:
        snap = observability.snapshot(
            state_storage,
            queue_storage=q_store,
            now=ts,
            log_alerts=False,
        )
        reliability = {
            "db_ok": bool(snap["health"]["db_ok"]),
            "storage_ok": bool(snap["health"]["storage_ok"]),
            "http_5xx_rate": float(snap["http"]["error_5xx_rate"]),
            "http_p95_ms": float(snap["http"]["p95_ms"]),
            "critical_alerts": int(snap["alert_summary"]["critical"]),
        }

    funnel_rates = {
        f"{key}_pct": _pct(val, evaluated) for key, val in funnel_counts.items()
    }

    return {
        "timestamp": ts,
        "window_days": days,
        "cohort": {
            "total_accounts": total_accounts,
            "evaluated_accounts": evaluated,
            "truncated": total_accounts > evaluated,
            "new_accounts_window": new_accounts_window,
            "active_sessions_now": active_sessions_now,
            "active_accounts_window": active_accounts_window,
            "pilot_mode": cfg.mode,
            "invite_required": cfg.invite_required,
            "registration_open": cfg.registration_open,
            "max_users": cfg.max_users,
            "remaining_slots": remaining_slots,
        },
        "activation_funnel": {
            "tenants_evaluated": evaluated,
            "counts": funnel_counts,
            "rates_pct": funnel_rates,
        },
        "activity_totals": activity_totals,
        "reliability": reliability,
        "gates": {
            "live_blocked": True,
            "ready_for_live_payments": False,
            "anonymized_only": True,
        },
    }
