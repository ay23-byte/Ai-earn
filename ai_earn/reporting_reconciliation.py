"""Cross-report reconciliation (P1-3 & Stage 3): finance records vs ledger vs sales vs settlement.

Compares owner-scoped totals computed across product_sales, payment_records,
fee_records, refund_records, expense_records, settlement_evidence, and
ledger_entries, surfacing exact paise discrepancies, duplicate references,
missing settlement evidence, and audit history. Read-only; never mutates state.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .auth import AuthService
from .json_utils import exact_int
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.backend import schema_version as _schema_version


class ReportingReconciliationError(Exception):
    """Reconciliation could not be performed."""


def _version(conn: sqlite3.Connection) -> None:
    if _schema_version(conn) < 28:
        raise StateStorageError("State schema version 28 or later is required for reporting reconciliation.")


class ReportingReconciliation:
    def __init__(self, auth: AuthService, state: StateStorage):
        self._auth = auth
        self._state = state

    def reconcile(self, token: str) -> dict:
        """Return per-source verified totals and any exact discrepancies."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version(conn)
            settled_verified = exact_int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM payment_records WHERE owner_id=? AND status='settled' AND verified=1",
                    (owner,),
                ).fetchone()[0]
            )
            ledger_income = exact_int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE owner_id=? AND kind='income'",
                    (owner,),
                ).fetchone()[0]
            )
            ledger_expense = exact_int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE owner_id=? AND kind='expense'",
                    (owner,),
                ).fetchone()[0]
            )
            discrepancies = []
            if settled_verified != ledger_income:
                discrepancies.append(
                    {
                        "field": "verified_income_paise",
                        "payment_records_paise": settled_verified,
                        "ledger_paise": ledger_income,
                        "difference_paise": settled_verified - ledger_income,
                    }
                )
            return {
                "settled_verified_paise": settled_verified,
                "ledger_income_paise": ledger_income,
                "ledger_expense_paise": ledger_expense,
                "discrepancies": discrepancies,
                "consistent": not discrepancies,
            }

    def detailed_reconciliation(self, token: str) -> dict[str, Any]:
        """Full financial verification & discrepancy report across orders, fees, refunds, settlement & profit."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version(conn)

            # 1. Orders / Product Sales
            sales_row = conn.execute(
                "SELECT COUNT(*), "
                "COALESCE(SUM(CASE WHEN verification='verified' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(amount_paise),0), "
                "COALESCE(SUM(CASE WHEN verification='verified' THEN amount_paise ELSE 0 END),0) "
                "FROM product_sales WHERE owner_id=?",
                (owner,),
            ).fetchone()
            orders_summary = {
                "total_count": int(sales_row[0]),
                "verified_count": int(sales_row[1]),
                "unverified_count": int(sales_row[0]) - int(sales_row[1]),
                "gross_sales_paise": int(sales_row[2]),
                "verified_sales_paise": int(sales_row[3]),
            }

            # 2. Payments & Settlement
            pay_row = conn.execute(
                "SELECT COUNT(*), "
                "COALESCE(SUM(CASE WHEN status='settled' AND verified=1 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='settled' AND verified=0 THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status IN ('initiated','received') THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='refunded' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END),0), "
                "COALESCE(SUM(amount_paise),0), "
                "COALESCE(SUM(CASE WHEN status='settled' AND verified=1 THEN amount_paise ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN status='settled' AND verified=0 THEN amount_paise ELSE 0 END),0) "
                "FROM payment_records WHERE owner_id=?",
                (owner,),
            ).fetchone()
            payments_summary = {
                "total_count": int(pay_row[0]),
                "settled_verified_count": int(pay_row[1]),
                "settled_unverified_count": int(pay_row[2]),
                "pending_count": int(pay_row[3]),
                "refunded_count": int(pay_row[4]),
                "failed_count": int(pay_row[5]),
                "gross_paise": int(pay_row[6]),
                "settled_verified_paise": int(pay_row[7]),
                "settled_unverified_paise": int(pay_row[8]),
            }

            # 3. Fees & Taxes (separated by fee_type: platform, gateway, other/tax)
            fee_row = conn.execute(
                "SELECT "
                "COALESCE(SUM(CASE WHEN fee_type='platform' THEN amount_paise ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN fee_type='gateway' THEN amount_paise ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN fee_type='other' THEN amount_paise ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN verified=1 THEN amount_paise ELSE 0 END),0), "
                "COALESCE(SUM(CASE WHEN verified=0 THEN amount_paise ELSE 0 END),0) "
                "FROM fee_records WHERE owner_id=?",
                (owner,),
            ).fetchone()
            fees_summary = {
                "marketplace_fees_paise": int(fee_row[0]),
                "payment_processing_fees_paise": int(fee_row[1]),
                "taxes_and_other_paise": int(fee_row[2]),
                "verified_fees_paise": int(fee_row[3]),
                "unverified_fees_paise": int(fee_row[4]),
                "total_fees_paise": int(fee_row[0]) + int(fee_row[1]) + int(fee_row[2]),
            }

            # 4. Refunds (including partial vs full payment breakdown)
            ref_row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount_paise),0), COALESCE(SUM(CASE WHEN verified=1 THEN amount_paise ELSE 0 END),0) "
                "FROM refund_records WHERE owner_id=?",
                (owner,),
            ).fetchone()
            ref_pay_rows = conn.execute(
                "SELECT r.payment_id, COALESCE(SUM(r.amount_paise),0) AS refunded, p.amount_paise AS paid "
                "FROM refund_records r JOIN payment_records p ON p.id=r.payment_id AND p.owner_id=r.owner_id "
                "WHERE r.owner_id=? GROUP BY r.payment_id, p.amount_paise",
                (owner,),
            ).fetchall()
            partial_ref_payments = sum(1 for r in ref_pay_rows if 0 < int(r["refunded"]) < int(r["paid"]))
            full_ref_payments = sum(1 for r in ref_pay_rows if int(r["refunded"]) >= int(r["paid"]) > 0)
            refunds_summary = {
                "count": int(ref_row[0]),
                "total_refunds_paise": int(ref_row[1]),
                "verified_refunds_paise": int(ref_row[2]),
                "partial_refund_payments_count": partial_ref_payments,
                "full_refund_payments_count": full_ref_payments,
            }

            # 4b. Chargebacks & FX differences (v33+)
            has_v33 = _schema_version(conn) >= 33
            if has_v33:
                cb_row = conn.execute(
                    "SELECT "
                    "COALESCE(SUM(CASE WHEN status='open' THEN 1 ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='open' THEN amount_paise ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='won' THEN 1 ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='lost' THEN 1 ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='lost' THEN amount_paise ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='lost' THEN fee_paise ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN status='lost' AND verified=1 THEN amount_paise + fee_paise ELSE 0 END),0) "
                    "FROM chargeback_records WHERE owner_id=?",
                    (owner,),
                ).fetchone()
                fx_row = conn.execute(
                    "SELECT COUNT(*), "
                    "COALESCE(SUM(fx_diff_paise),0), "
                    "COALESCE(SUM(CASE WHEN verified=1 THEN fx_diff_paise ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN fx_diff_paise > 0 THEN fx_diff_paise ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN fx_diff_paise < 0 THEN -fx_diff_paise ELSE 0 END),0) "
                    "FROM fx_differences WHERE owner_id=?",
                    (owner,),
                ).fetchone()
                sdet_row = conn.execute(
                    "SELECT "
                    "COALESCE(SUM(CASE WHEN match_mode='tolerance' THEN 1 ELSE 0 END),0), "
                    "COALESCE(SUM(CASE WHEN match_mode='fx_adjusted' THEN 1 ELSE 0 END),0), "
                    "COALESCE(SUM(variance_paise),0) "
                    "FROM settlement_reconciliation_details WHERE owner_id=?",
                    (owner,),
                ).fetchone()
            else:
                cb_row = (0, 0, 0, 0, 0, 0, 0)
                fx_row = (0, 0, 0, 0, 0)
                sdet_row = (0, 0, 0)

            chargebacks_summary = {
                "open_count": int(cb_row[0]),
                "open_amount_paise": int(cb_row[1]),
                "won_count": int(cb_row[2]),
                "lost_count": int(cb_row[3]),
                "lost_amount_paise": int(cb_row[4]),
                "lost_fee_paise": int(cb_row[5]),
                "verified_lost_total_paise": int(cb_row[6]),
            }
            fx_summary = {
                "count": int(fx_row[0]),
                "total_fx_diff_paise": int(fx_row[1]),
                "verified_fx_diff_paise": int(fx_row[2]),
                "gain_paise": int(fx_row[3]),
                "loss_paise": int(fx_row[4]),
            }

            # 5. Business Expenses
            exp_row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(amount_paise),0), COALESCE(SUM(CASE WHEN verified=1 THEN amount_paise ELSE 0 END),0) "
                "FROM expense_records WHERE owner_id=?",
                (owner,),
            ).fetchone()
            expenses_summary = {
                "count": int(exp_row[0]),
                "total_expenses_paise": int(exp_row[1]),
                "verified_expenses_paise": int(exp_row[2]),
            }

            # 6. Settlement Evidence vs Settled Payments
            ev_row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(CASE WHEN confirmed=1 THEN 1 ELSE 0 END),0) "
                "FROM settlement_evidence WHERE owner_id=?",
                (owner,),
            ).fetchone()
            missing_ev_rows = conn.execute(
                "SELECT p.id FROM payment_records p "
                "LEFT JOIN settlement_evidence s ON s.payment_id=p.id AND s.owner_id=p.owner_id "
                "WHERE p.owner_id=? AND p.status='settled' AND s.id IS NULL ORDER BY p.created_at DESC LIMIT 50",
                (owner,),
            ).fetchall()
            missing_ev_ids: list[str] = [str(r[0]) for r in missing_ev_rows]
            settlement_summary: dict[str, Any] = {
                "matched_evidence_count": int(ev_row[0]),
                "confirmed_evidence_count": int(ev_row[1]),
                "settled_without_evidence_ids": missing_ev_ids,
                "tolerance_matched_count": int(sdet_row[0]),
                "fx_adjusted_count": int(sdet_row[1]),
                "total_variance_paise": int(sdet_row[2]),
            }

            # 7. Duplicate external payment reference detection
            dup_rows = conn.execute(
                "SELECT provider_ref, COUNT(*) AS cnt, COALESCE(SUM(amount_paise),0) AS total_amt "
                "FROM payment_records WHERE owner_id=? AND provider_ref != '' "
                "GROUP BY provider_ref HAVING COUNT(*) > 1",
                (owner,),
            ).fetchall()
            duplicates = [
                {"provider_ref": str(r["provider_ref"]), "count": int(r["cnt"]), "total_amount_paise": int(r["total_amt"])}
                for r in dup_rows
            ]

            # 8. Ledger cross-check
            ledger_income = int(
                conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE owner_id=? AND kind='income'", (owner,)).fetchone()[0]
            )
            ledger_expense = int(
                conn.execute("SELECT COALESCE(SUM(amount_paise),0) FROM ledger_entries WHERE owner_id=? AND kind='expense'", (owner,)).fetchone()[0]
            )

            discrepancies: list[dict[str, Any]] = []
            warnings: list[str] = []

            if payments_summary["settled_verified_paise"] != ledger_income:
                discrepancies.append({
                    "field": "verified_income_paise",
                    "payment_records_paise": payments_summary["settled_verified_paise"],
                    "ledger_paise": ledger_income,
                    "difference_paise": payments_summary["settled_verified_paise"] - ledger_income,
                })
            if duplicates:
                discrepancies.append({
                    "field": "duplicate_provider_refs",
                    "count": len(duplicates),
                    "details": duplicates,
                })
                warnings.append(f"Detected {len(duplicates)} duplicate payment provider_ref group(s).")

            if payments_summary["settled_unverified_count"] > 0:
                warnings.append(
                    f"{payments_summary['settled_unverified_count']} settled payment(s) ({payments_summary['settled_unverified_paise']} paise) await human bank-statement verification."
                )
            if missing_ev_ids:
                warnings.append(
                    f"{len(missing_ev_ids)} settled payment(s) have no matched bank-statement CSV row yet."
                )
            if fees_summary["unverified_fees_paise"] > 0:
                warnings.append(
                    f"Unverified fee records total {fees_summary['unverified_fees_paise']} paise."
                )
            if chargebacks_summary["open_count"] > 0:
                warnings.append(
                    f"{chargebacks_summary['open_count']} open chargeback dispute(s) ({chargebacks_summary['open_amount_paise']} paise) require resolution."
                )
            if settlement_summary["total_variance_paise"] != 0:
                warnings.append(
                    f"Tolerance/FX settlement matching recorded net variance of {settlement_summary['total_variance_paise']} paise."
                )

            settled_all = payments_summary["settled_verified_paise"] + payments_summary["settled_unverified_paise"]
            cb_lost_all = chargebacks_summary["lost_amount_paise"] + chargebacks_summary["lost_fee_paise"]
            net_estimated = max(
                0,
                settled_all
                - fees_summary["total_fees_paise"]
                - refunds_summary["total_refunds_paise"]
                - cb_lost_all
                + fx_summary["total_fx_diff_paise"],
            )
            settled_verified_proceeds = max(
                0,
                payments_summary["settled_verified_paise"]
                - fees_summary["verified_fees_paise"]
                - refunds_summary["verified_refunds_paise"]
                - chargebacks_summary["verified_lost_total_paise"]
                + fx_summary["verified_fx_diff_paise"],
            )
            realized_profit = settled_verified_proceeds - expenses_summary["verified_expenses_paise"]

            audit_rows = conn.execute(
                "SELECT occurred_at, event, resource_type, resource_id FROM state_audit "
                "WHERE actor_id=? AND resource_type IN ('payment_record','fee_record','refund_record','expense_record','settlement_evidence','marketplace_sync','chargeback_record','fx_difference') "
                "ORDER BY occurred_at DESC, id DESC LIMIT 25",
                (owner,),
            ).fetchall()

            return {
                "currency": "INR",
                "orders": orders_summary,
                "payments": payments_summary,
                "fees": fees_summary,
                "refunds": refunds_summary,
                "chargebacks": chargebacks_summary,
                "fx_differences": fx_summary,
                "expenses": expenses_summary,
                "settlement": settlement_summary,
                "ledger": {"income_paise": ledger_income, "expense_paise": ledger_expense},
                "summary": {
                    "gross_orders_paise": orders_summary["gross_sales_paise"],
                    "marketplace_fees_paise": fees_summary["marketplace_fees_paise"],
                    "payment_processing_fees_paise": fees_summary["payment_processing_fees_paise"],
                    "taxes_and_other_paise": fees_summary["taxes_and_other_paise"],
                    "refunds_paise": refunds_summary["total_refunds_paise"],
                    "chargebacks_lost_paise": cb_lost_all,
                    "fx_difference_paise": fx_summary["total_fx_diff_paise"],
                    "net_proceeds_estimated_paise": net_estimated,
                    "settled_verified_proceeds_paise": settled_verified_proceeds,
                    "verified_business_expenses_paise": expenses_summary["verified_expenses_paise"],
                    "realized_profit_paise": realized_profit,
                },
                "duplicate_provider_refs": duplicates,
                "discrepancies": discrepancies,
                "warnings": warnings,
                "consistent": not discrepancies,
                "audit_history": [dict(r) for r in audit_rows],
            }
