"""Verified settlement via local bank-statement CSV reconciliation (P2-1 / PR 5).

Sandbox/HMAC settlement is never verification. A payment becomes ``verified``
only when (1) a locally imported bank-statement CSV row matches its
provider reference and amount (exact or within explicit operator-supplied
tolerance / FX adjustment), and (2) a human explicitly confirms with
``confirmed=True``. No bank connection is made; the CSV is operator-supplied
evidence, and this module makes no external authenticity claim.
"""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import secrets
import sqlite3
from typing import Any

from .auth import AccessDenied, AuthService
from .opportunity_drafts import DraftError, _digest, _key, _record_id
from .state_authorization import _authorized_transaction
from .state_storage import LATEST_SCHEMA_VERSION, StateStorage, StateStorageError

_RESOURCE = "settlement_evidence"
_MAX_CSV_BYTES = 1_000_000
_MAX_ROWS = 10_000
_ALLOWED_OPTIONAL_COLUMNS = frozenset({"source_currency", "source_amount_minor", "note"})


class SettlementError(Exception):
    """Invalid input, unmatched evidence, or a disallowed transition."""


def _input(validator, value):
    try:
        return validator(value)
    except DraftError as exc:
        raise SettlementError("Invalid settlement input.") from exc


def _version(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 29 <= version <= LATEST_SCHEMA_VERSION:
        raise StateStorageError(
            f"State schema version 29 or newer (up to {LATEST_SCHEMA_VERSION}) is required for settlement reconciliation."
        )


def _retry(conn, owner, key, digest):
    row = conn.execute(
        "SELECT request_hash, resource_type, resource_id FROM state_operations WHERE owner_id=? AND operation_key=?",
        (owner, key),
    ).fetchone()
    if row is None:
        return None
    if row["resource_type"] != _RESOURCE or not hmac.compare_digest(row["request_hash"], digest):
        raise SettlementError("Operation key was already used for a different request.")
    return row["resource_id"]


def _audit(conn, now, owner, event, ident):
    conn.execute(
        "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
        (now, owner, event, _RESOURCE, ident),
    )


def _remember(conn, owner, key, digest, ident):
    conn.execute(
        "INSERT INTO state_operations(owner_id, operation_key, request_hash, resource_type, resource_id) VALUES(?,?,?,?,?)",
        (owner, key, digest, _RESOURCE, ident),
    )


def _parse_statement(csv_text: str) -> list[dict[str, Any]]:
    if not isinstance(csv_text, str) or not csv_text or len(csv_text.encode("utf-8")) > _MAX_CSV_BYTES:
        raise SettlementError("Invalid statement CSV.")
    try:
        reader = csv.DictReader(io.StringIO(csv_text))
        rows = list(reader)
    except csv.Error as exc:
        raise SettlementError("Invalid statement CSV.") from exc
    if len(rows) > _MAX_ROWS:
        raise SettlementError("Statement CSV exceeds the row limit.")
    parsed: list[dict[str, Any]] = []
    required = {"provider_ref", "amount_paise"}
    allowed = required | _ALLOWED_OPTIONAL_COLUMNS
    for row in rows:
        if row is None or None in row:
            raise SettlementError("Statement CSV must have provider_ref,amount_paise columns.")
        cols = set(row.keys())
        if not required.issubset(cols) or not cols.issubset(allowed):
            raise SettlementError("Statement CSV must have provider_ref,amount_paise columns.")
        ref, amount = row["provider_ref"], row["amount_paise"]
        if (
            not isinstance(ref, str)
            or not 1 <= len(ref) <= 128
            or any(ord(c) < 32 or ord(c) == 127 for c in ref)
        ):
            raise SettlementError("Invalid statement reference.")
        try:
            amount_value = int(amount)
        except (TypeError, ValueError) as exc:
            raise SettlementError("Invalid statement amount.") from exc
        if str(amount_value) != str(amount).strip() or not 0 <= amount_value <= 1_000_000_000_000:
            raise SettlementError("Invalid statement amount.")
        raw_cur = (row.get("source_currency") or "INR").strip()
        if not 3 <= len(raw_cur) <= 10 or not raw_cur.isalpha() or not raw_cur.isupper():
            raise SettlementError("Invalid statement source_currency.")
        raw_minor = (row.get("source_amount_minor") or "").strip()
        if raw_minor:
            try:
                src_minor = int(raw_minor)
            except (TypeError, ValueError) as exc:
                raise SettlementError("Invalid statement source_amount_minor.") from exc
            if str(src_minor) != raw_minor or not 0 <= src_minor <= 1_000_000_000_000:
                raise SettlementError("Invalid statement source_amount_minor.")
        else:
            src_minor = 0
        note = (row.get("note") or "").strip()
        if len(note) > 500 or any(ord(c) < 32 or ord(c) == 127 for c in note):
            raise SettlementError("Invalid statement note.")
        parsed.append(
            {
                "provider_ref": ref,
                "amount_paise": amount_value,
                "source_currency": raw_cur,
                "source_amount_minor": src_minor,
                "note": note,
            }
        )
    return parsed


class SettlementReconciliation:
    """Match settled payments to statement rows; verify only on human confirm."""

    def __init__(self, auth: AuthService, state: StateStorage):
        self._auth = auth
        self._state = state

    def reconcile_statement(
        self,
        token: str,
        csv_text: str,
        *,
        operation_key: str,
        include_details: bool = False,
        tolerance_paise: int = 0,
        tolerance_bps: int = 0,
        allow_fx_adjustment: bool = False,
    ) -> dict:
        """Record match evidence for settled, unverified payments. Never verifies."""
        key = _input(_key, operation_key)
        if type(tolerance_paise) is not int or not 0 <= tolerance_paise <= 1_000_000:
            raise SettlementError("Invalid tolerance_paise (expected integer 0..1000000).")
        if type(tolerance_bps) is not int or not 0 <= tolerance_bps <= 1_000:
            raise SettlementError("Invalid tolerance_bps (expected integer 0..1000).")
        if not isinstance(allow_fx_adjustment, bool):
            raise SettlementError("Invalid allow_fx_adjustment flag.")
        rows = _parse_statement(csv_text)
        csv_sha = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
        digest = _digest(
            "settlement_reconcile",
            f"{csv_sha}:{tolerance_paise}:{tolerance_bps}:{int(allow_fx_adjustment)}",
        )
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version(conn)
            existing = _retry(conn, owner, key, digest)
            if existing is not None:
                if include_details:
                    return {
                        "matched": 0,
                        "unmatched": 0,
                        "replayed": True,
                        "duplicates": [],
                        "mismatches": [],
                        "unmatched_refs": [],
                        "tolerance_matched": 0,
                        "fx_adjusted_count": 0,
                        "match_details": [],
                    }
                return {"matched": 0, "unmatched": 0, "replayed": True}
            has_v33 = conn.execute("PRAGMA user_version").fetchone()[0] >= 33
            matched = unmatched = tolerance_matched = fx_adjusted_count = 0
            seen_csv_refs: set[str] = set()
            duplicates: list[dict] = []
            mismatches: list[dict] = []
            unmatched_refs: list[str] = []
            match_details: list[dict] = []
            for item in rows:
                ref = item["provider_ref"]
                amount = item["amount_paise"]
                source_currency = item["source_currency"]
                source_amount_minor = item["source_amount_minor"]
                note = item["note"]
                if ref in seen_csv_refs:
                    duplicates.append({"source": "csv", "provider_ref": ref, "amount_paise": amount})
                    unmatched += 1
                    continue
                seen_csv_refs.add(ref)
                payments = conn.execute(
                    "SELECT id, amount_paise, status, verified FROM payment_records WHERE owner_id=? AND provider_ref=?",
                    (owner, ref),
                ).fetchall()
                if not payments:
                    unmatched += 1
                    unmatched_refs.append(ref)
                    continue
                if len(payments) > 1:
                    duplicates.append(
                        {"source": "database", "provider_ref": ref, "count": len(payments)}
                    )
                    unmatched += 1
                    continue
                payment = payments[0]
                if payment["status"] != "settled":
                    mismatches.append(
                        {
                            "provider_ref": ref,
                            "payment_id": payment["id"],
                            "reason": "status_not_settled",
                            "status": payment["status"],
                            "statement_amount_paise": amount,
                            "recorded_amount_paise": payment["amount_paise"],
                        }
                    )
                    unmatched += 1
                    continue
                variance = amount - payment["amount_paise"]
                allowed_tol = max(
                    tolerance_paise, (payment["amount_paise"] * tolerance_bps) // 10_000
                )
                if variance == 0:
                    match_mode = "exact"
                elif abs(variance) <= allowed_tol:
                    if source_currency != "INR":
                        if not allow_fx_adjustment:
                            mismatches.append(
                                {
                                    "provider_ref": ref,
                                    "payment_id": payment["id"],
                                    "reason": "fx_adjustment_not_enabled",
                                    "status": payment["status"],
                                    "statement_amount_paise": amount,
                                    "recorded_amount_paise": payment["amount_paise"],
                                    "variance_paise": variance,
                                    "source_currency": source_currency,
                                }
                            )
                            unmatched += 1
                            continue
                        match_mode = "fx_adjusted"
                    else:
                        match_mode = "tolerance"
                else:
                    mismatches.append(
                        {
                            "provider_ref": ref,
                            "payment_id": payment["id"],
                            "reason": "amount_mismatch",
                            "status": payment["status"],
                            "statement_amount_paise": amount,
                            "recorded_amount_paise": payment["amount_paise"],
                            "variance_paise": variance,
                            "allowed_tolerance_paise": allowed_tol,
                        }
                    )
                    unmatched += 1
                    continue

                evidence = conn.execute(
                    "SELECT id FROM settlement_evidence WHERE payment_id=? AND owner_id=?",
                    (payment["id"], owner),
                ).fetchone()
                newly_created = False
                if evidence is None:
                    ident = secrets.token_hex(16)
                    conn.execute(
                        "INSERT INTO settlement_evidence(id, owner_id, payment_id, statement_ref, amount_paise, matched, confirmed, created_at, updated_at) VALUES(?,?,?,?,?,1,0,?,?)",
                        (ident, owner, payment["id"], ref, amount, now, now),
                    )
                    _audit(conn, now, owner, "settlement_matched", ident)
                    newly_created = True
                else:
                    ident = evidence["id"]

                if has_v33 and newly_created:
                    conn.execute(
                        "INSERT INTO settlement_reconciliation_details("
                        "settlement_evidence_id, owner_id, payment_id, recorded_amount_paise, "
                        "statement_amount_paise, tolerance_paise, variance_paise, match_mode, source_currency, created_at"
                        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            ident,
                            owner,
                            payment["id"],
                            payment["amount_paise"],
                            amount,
                            allowed_tol,
                            variance,
                            match_mode,
                            source_currency,
                            now,
                        ),
                    )
                    if match_mode == "fx_adjusted" and variance != 0:
                        fx_id = secrets.token_hex(16)
                        conn.execute(
                            "INSERT INTO fx_differences("
                            "id, owner_id, payment_id, source_currency, source_amount_minor, expected_inr_paise, "
                            "settled_inr_paise, fx_diff_paise, note, verified, created_at, updated_at"
                            ") VALUES(?,?,?,?,?,?,?,?,?,0,?,?)",
                            (
                                fx_id,
                                owner,
                                payment["id"],
                                source_currency,
                                source_amount_minor,
                                payment["amount_paise"],
                                amount,
                                variance,
                                note or f"CSV settlement FX variance ({ref})",
                                now,
                                now,
                            ),
                        )
                        conn.execute(
                            "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                            (now, owner, "fx_diff_recorded", "fx_difference", fx_id),
                        )
                        conn.execute(
                            "INSERT INTO state_operations(owner_id, operation_key, request_hash, resource_type, resource_id) VALUES(?,?,?,?,?)",
                            (
                                owner,
                                f"settlement_fx:{fx_id}",
                                _digest("fx_diff_auto", fx_id),
                                "fx_difference",
                                fx_id,
                            ),
                        )

                if match_mode == "tolerance":
                    tolerance_matched += 1
                elif match_mode == "fx_adjusted":
                    fx_adjusted_count += 1
                match_details.append(
                    {
                        "payment_id": payment["id"],
                        "provider_ref": ref,
                        "match_mode": match_mode,
                        "recorded_amount_paise": payment["amount_paise"],
                        "statement_amount_paise": amount,
                        "variance_paise": variance,
                        "allowed_tolerance_paise": allowed_tol,
                        "source_currency": source_currency,
                    }
                )
                matched += 1
            _remember(conn, owner, key, digest, owner)
            if include_details:
                return {
                    "matched": matched,
                    "unmatched": unmatched,
                    "replayed": False,
                    "duplicates": duplicates,
                    "mismatches": mismatches,
                    "unmatched_refs": unmatched_refs,
                    "tolerance_matched": tolerance_matched,
                    "fx_adjusted_count": fx_adjusted_count,
                    "match_details": match_details,
                }
            return {"matched": matched, "unmatched": unmatched, "replayed": False}

    def confirm_verified(
        self, token: str, payment_id: str, *, confirmed: bool, operation_key: str
    ) -> str:
        """Human sign-off: mark a matched settled payment verified. Idempotent."""
        pid = _input(_record_id, payment_id)
        key = _input(_key, operation_key)
        if confirmed is not True:
            raise SettlementError("Explicit human confirmation is required to verify a settlement.")
        digest = _digest("settlement_confirm_verified", pid)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version(conn)
            existing = _retry(conn, owner, key, digest)
            if existing is not None:
                return pid
            payment = conn.execute(
                "SELECT status, verified FROM payment_records WHERE id=? AND owner_id=?",
                (pid, owner),
            ).fetchone()
            if payment is None:
                raise AccessDenied("Access denied.")
            evidence = conn.execute(
                "SELECT id, matched FROM settlement_evidence WHERE payment_id=? AND owner_id=?",
                (pid, owner),
            ).fetchone()
            if evidence is None or evidence["matched"] != 1:
                raise SettlementError("No matching statement evidence; settlement cannot be verified.")
            if payment["status"] != "settled":
                raise SettlementError("Only settled payments can be verified.")
            conn.execute(
                "UPDATE payment_records SET verified=1, updated_at=? WHERE id=? AND owner_id=?",
                (now, pid, owner),
            )
            conn.execute(
                "UPDATE settlement_evidence SET confirmed=1, updated_at=? WHERE id=?",
                (now, evidence["id"]),
            )
            _audit(conn, now, owner, "settlement_verified", evidence["id"])
            _remember(conn, owner, key, digest, pid)
            return pid

    def evidence(self, token: str, payment_id: str) -> dict | None:
        pid = _input(_record_id, payment_id)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version(conn)
            if (
                conn.execute(
                    "SELECT 1 FROM payment_records WHERE id=? AND owner_id=?", (pid, owner)
                ).fetchone()
                is None
            ):
                raise AccessDenied("Access denied.")
            row = conn.execute(
                "SELECT payment_id, statement_ref, amount_paise, matched, confirmed FROM settlement_evidence WHERE payment_id=? AND owner_id=?",
                (pid, owner),
            ).fetchone()
            if row is None:
                return None
            out = dict(row)
            if conn.execute("PRAGMA user_version").fetchone()[0] >= 33:
                detail = conn.execute(
                    "SELECT recorded_amount_paise, statement_amount_paise, tolerance_paise, variance_paise, match_mode, source_currency "
                    "FROM settlement_reconciliation_details WHERE payment_id=? AND owner_id=?",
                    (pid, owner),
                ).fetchone()
                if detail is not None:
                    out["reconciliation_detail"] = dict(detail)
            return out
