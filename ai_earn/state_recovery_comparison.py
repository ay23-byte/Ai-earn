"""Internal owner-scoped comparison for disposable state copies.

This is not reconciliation, tamper evidence, a public API or an OS boundary.
Trusted code must select a fixed auth database and two trusted state files.
"""
from contextlib import contextmanager
import hmac
import os

from .auth import AccessDenied, AuthService, _token_hash
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError, _check_integrity
from .storage.backend import schema_version as _schema_version


def _ordered_operations(conn, owner):
    # The schema's owner/key primary key supports ordered streaming; do not
    # materialize all operation records or expose keys or hashes to the caller.
    return iter(conn.execute(
        "SELECT operation_key, request_hash, resource_type, resource_id FROM state_operations "
        "WHERE owner_id=? ORDER BY operation_key COLLATE BINARY", (owner,),
    ))


def _compare_operations(current, candidate, owner):
    left, right = _ordered_operations(current, owner), _ordered_operations(candidate, owner)
    a, b = next(left, None), next(right, None)
    result = {"matching": 0, "current_only": 0, "candidate_only": 0, "conflicts": 0}
    while a is not None or b is not None:
        if b is None or (a is not None and a["operation_key"] < b["operation_key"]):
            result["current_only"] += 1
            a = next(left, None)
        elif a is None or b["operation_key"] < a["operation_key"]:
            result["candidate_only"] += 1
            b = next(right, None)
        else:
            same = (hmac.compare_digest(a["request_hash"], b["request_hash"])
                    and a["resource_type"] == b["resource_type"]
                    and a["resource_id"] == b["resource_id"])
            result["matching" if same else "conflicts"] += 1
            a, b = next(left, None), next(right, None)
    return result


# Fixed schema-versioned table names: never interpolate caller-provided SQL.
# All these recognized tables have a lowercase-hex ID and an owner_id column.
# payment_provider_events uses event_id, not id, and is compared via _compare_provider_events.
_RECORD_TABLES = (
    (3, "opportunity_drafts"), (4, "task_plans"), (5, "order_drafts"),
    (6, "invoice_drafts"), (7, "task_queue"), (7, "queue_leases"),
    (8, "task_workflows"), (9, "payment_observations"), (10, "task_associations"), (11, "paired_completions"), (12, "managed_task_pairs"), (13, "financial_assertions"), (14, "sandbox_payments"), (15, "opportunities"), (16, "services"), (16, "portfolio_items"), (17, "products"), (17, "customers"), (18, "communications"), (18, "ledger_entries"), (19, "followups"), (20, "invoices"), (21, "payment_provider_orders"), (22, "ai_approvals"), (35, "ai_tool_executions"), (36, "distribution_approvals"), (36, "deployment_releases"), (36, "deployment_events"),
)


def _ordered_records(conn, owner, table):
    # payment_provider_events is handled separately via _compare_provider_events; generic path uses id
    return iter(conn.execute(
        f"SELECT * FROM {table} WHERE owner_id=? ORDER BY id COLLATE BINARY", (owner,),
    ))


def _compare_ai_approvals(current, candidate, owner):
    def rows(conn):
        return iter(conn.execute(
            "SELECT id,tool_name,args_json,status,created_at,expires_at FROM ai_approvals "
            "WHERE owner_id=? ORDER BY id COLLATE BINARY", (owner,)))
    left, right = rows(current), rows(candidate)
    a, b = next(left, None), next(right, None)
    counts = {"matching": 0, "current_only": 0, "candidate_only": 0, "conflicts": 0}
    while a is not None or b is not None:
        if b is None or (a is not None and a["id"] < b["id"]):
            counts["current_only"] += 1
            a = next(left, None)
        elif a is None or b["id"] < a["id"]:
            counts["candidate_only"] += 1
            b = next(right, None)
        else:
            same = (a["tool_name"] == b["tool_name"] and a["args_json"] == b["args_json"] and a["status"] == b["status"] and a["created_at"] == b["created_at"] and a["expires_at"] == b["expires_at"])
            counts["matching" if same else "conflicts"] += 1
            a, b = next(left, None), next(right, None)
    return counts


def _compare_provider_events(current, candidate, owner):
    def rows(conn):
        return iter(conn.execute(
            "SELECT event_id,order_id,event_type,amount_paise,raw_body_hash FROM payment_provider_events "
            "WHERE owner_id=? ORDER BY event_id COLLATE BINARY", (owner,)))
    left, right = rows(current), rows(candidate)
    a, b = next(left, None), next(right, None)
    counts = {"matching": 0, "current_only": 0, "candidate_only": 0, "conflicts": 0}
    while a is not None or b is not None:
        if b is None or (a is not None and a["event_id"] < b["event_id"]):
            counts["current_only"] += 1
            a = next(left, None)
        elif a is None or b["event_id"] < a["event_id"]:
            counts["candidate_only"] += 1
            b = next(right, None)
        else:
            same = (a["order_id"] == b["order_id"] and a["event_type"] == b["event_type"]
                    and a["amount_paise"] == b["amount_paise"] and hmac.compare_digest(a["raw_body_hash"], b["raw_body_hash"]))
            counts["matching" if same else "conflicts"] += 1
            a, b = next(left, None), next(right, None)
    return counts


def _compare_records(current, candidate, owner, version):
    # Streaming comparison keeps two rows in Python memory per table. SQLite
    # may still allocate temporary resources for sorting and integrity checks.
    results = {}
    for minimum, table in _RECORD_TABLES:
        if version < minimum:
            continue
        left = _ordered_records(current, owner, table)
        right = _ordered_records(candidate, owner, table)
        a, b = next(left, None), next(right, None)
        counts = {"matching": 0, "current_only": 0, "candidate_only": 0, "conflicts": 0}
        while a is not None or b is not None:
            if b is None or (a is not None and a["id"] < b["id"]):
                counts["current_only"] += 1
                a = next(left, None)
            elif a is None or b["id"] < a["id"]:
                counts["candidate_only"] += 1
                b = next(right, None)
            else:
                counts["matching" if tuple(a) == tuple(b) else "conflicts"] += 1
                a, b = next(left, None), next(right, None)
        results[table] = counts
    return results


def _compare_sandbox_events(current, candidate, owner):
    def rows(conn):
        return iter(conn.execute(
            "SELECT event_id,payment_id,event_type,sequence,body_hash FROM sandbox_payment_events "
            "WHERE owner_id=? ORDER BY event_id COLLATE BINARY", (owner,)))
    left, right = rows(current), rows(candidate)
    a, b = next(left, None), next(right, None)
    counts = {"matching": 0, "current_only": 0, "candidate_only": 0, "conflicts": 0}
    while a is not None or b is not None:
        if b is None or (a is not None and a["event_id"] < b["event_id"]):
            counts["current_only"] += 1
            a = next(left, None)
        elif a is None or b["event_id"] < a["event_id"]:
            counts["candidate_only"] += 1
            b = next(right, None)
        else:
            same = (a["payment_id"] == b["payment_id"] and a["event_type"] == b["event_type"]
                    and a["sequence"] == b["sequence"] and hmac.compare_digest(a["body_hash"], b["body_hash"]))
            counts["matching" if same else "conflicts"] += 1
            a, b = next(left, None), next(right, None)
    return counts


class StateRecoveryComparison:
    """Compare a session owner's records or operation keys across copies.

    No state is merged or repaired. Matching counts don't establish that
    records, audit contents, history or external effects are equal or valid.
    This holds write-intent SQLite locks and may block other local operations.
    """

    def __init__(self, auth: AuthService, current: StateStorage, candidate: StateStorage):
        self._auth = auth
        self._current = current
        self._candidate = candidate

    @contextmanager
    def _validated_copies(self, token: str):
        if _token_hash(token) is None:
            raise AccessDenied("Authentication required.")
        try:
            if (os.path.samefile(self._current.path, self._candidate.path)
                    or os.path.samefile(self._auth.storage.path, self._current.path)
                    or os.path.samefile(self._auth.storage.path, self._candidate.path)):
                raise StateStorageError("Authentication and state copies must be distinct files.")
            # Every comparison uses the same state-file order after the auth lock.
            current_path = os.path.normcase(str(self._current.path.resolve(strict=True)))
            candidate_path = os.path.normcase(str(self._candidate.path.resolve(strict=True)))
        except OSError as exc:
            raise StateStorageError("A required database is unavailable.") from exc
        if current_path == candidate_path:
            raise StateStorageError("Authentication and state copies must be distinct files.")
        current_first = current_path < candidate_path
        first, second = ((self._current, self._candidate) if current_first
                         else (self._candidate, self._current))
        # _authorized_transaction holds auth first, validates the session, and
        # rechecks expiry after both state transactions have finished.
        with _authorized_transaction(self._auth, first, token) as (first_conn, owner, _now):
            with second.transaction() as second_conn:
                current, candidate = ((first_conn, second_conn) if current_first
                                      else (second_conn, first_conn))
                version = _schema_version(current)
                if version < 2 or version != _schema_version(candidate):
                    raise StateStorageError("State copies must have the same supported schema version.")
                # Validate both full copies, not just the requesting owner's rows.
                _check_integrity(current)
                _check_integrity(candidate)
                yield current, candidate, owner, version

    def compare(self, token: str) -> dict[str, int]:
        """Compare operation history counts; not record or audit equality."""
        with self._validated_copies(token) as (current, candidate, owner, version):
            return {"schema_version": version, **_compare_operations(current, candidate, owner)}

    def compare_records(self, token: str) -> dict:
        """Compare recognized owned rows, not audit, freshness or authenticity."""
        with self._validated_copies(token) as (current, candidate, owner, version):
            return {"schema_version": version, "tables": _compare_records(current, candidate, owner, version)}

    def compare_snapshot(self, token: str) -> dict:
        """Compare owned recognized rows and operations in one locked observation.

        Synthetic event counts are absent before v14. This is not an audit
        comparison, authenticity check, freshness proof or restore approval.
        """
        with self._validated_copies(token) as (current, candidate, owner, version):
            return {"schema_version": version,
                    "operations": _compare_operations(current, candidate, owner),
                    "tables": _compare_records(current, candidate, owner, version),
                    "sandbox_payment_events": _compare_sandbox_events(current, candidate, owner) if version >= 14 else None,
                    "provider_events": _compare_provider_events(current, candidate, owner) if version >= 21 else None,
                    "ai_approvals": _compare_ai_approvals(current, candidate, owner) if version >= 22 else None,
                    "ai_emergency": {
                        "current": dict(current.execute("SELECT stopped, updated_at, reason FROM ai_emergency WHERE owner_id=?", (owner,)).fetchone() or {}),
                        "candidate": dict(candidate.execute("SELECT stopped, updated_at, reason FROM ai_emergency WHERE owner_id=?", (owner,)).fetchone() or {}),
                    } if version >= 22 else None}
