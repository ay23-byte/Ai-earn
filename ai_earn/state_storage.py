"""Internal Phase 3 SQLite foundation; no business API or authorization.

This database is distinct from the authentication database. Callers must not
use raw storage as a substitute for session-bound authorization. This module
contains experimental drafts and task plans, but no customer or payment data.
"""

from contextlib import closing, contextmanager
import hashlib
import hmac
import json
import os
import re
from pathlib import Path
import sqlite3
import time
from typing import Iterator

from .auth_storage import AuthStorage, StorageError, _windows_auth_verified
from .storage.backend import schema_version as _schema_version


from .migrations import v02 as _migration_v2
from .migrations.v02 import _V2_SCHEMA
from .migrations import v03 as _migration_v3
from .migrations.v03 import _V3_SCHEMA
from .migrations import v04 as _migration_v4
from .migrations.v04 import _V4_SCHEMA
from .migrations import v05 as _migration_v5
from .migrations.v05 import _V5_SCHEMA
from .migrations import v06 as _migration_v6
from .migrations.v06 import _V6_INDEX, _V6_SCHEMA
from .migrations import v07 as _migration_v7
from .migrations.v07 import _V7_SCHEMA
from .migrations import v08 as _migration_v8
from .migrations.v08 import _V8_SCHEMA
from .migrations import v09 as _migration_v9
from .migrations.v09 import _V9_INDEX, _V9_SCHEMA
from .migrations import v10 as _migration_v10
from .migrations.v10 import _V10_INDEX, _V10_SCHEMA
from .migrations import v11 as _migration_v11
from .migrations.v11 import _V11_INDEX, _V11_SCHEMA
from .migrations import v12 as _migration_v12
from .migrations.v12 import _V12_SCHEMA
from .migrations import v13 as _migration_v13
from .migrations.v13 import _V13_SCHEMA
from .migrations import v14 as _migration_v14
from .migrations.v14 import _V14_SCHEMA
from .migrations import v15 as _migration_v15
from .migrations.v15 import _V15_SCHEMA
from .migrations import v16 as _migration_v16
from .migrations.v16 import _V16_INDEX, _V16_SCHEMA
from .migrations import v17 as _migration_v17
from .migrations.v17 import _V17_INDEX, _V17_SCHEMA
from .migrations import v18 as _migration_v18
from .migrations.v18 import _V18_INDEX, _V18_LEDGER_INDEX, _V18_SCHEMA
from .migrations import v19 as _migration_v19
from .migrations.v19 import _V19_CUSTOMER_INDEX, _V19_INDEX, _V19_SCHEMA
from .migrations import v20 as _migration_v20
from .migrations.v20 import _V20_INVOICE_INDEX, _V20_INVOICE_NUMBER_INDEX, _V20_SCHEMA
from .migrations import v21 as _migration_v21
from .migrations.v21 import (
    _V21_PROVIDER_ORDERS_ID_OWNER_IDX,
    _V21_PROVIDER_ORDERS_PROVIDER_IDX,
    _V21_PROVIDER_EVENTS_ID_IDX,
    _V21_SCHEMA,
)
from .migrations import v22 as _migration_v22
from .migrations.v22 import _V22_APPROVAL_INDEX, _V22_SCHEMA
from .migrations import v23 as _migration_v23
from .migrations.v23 import (
    _V23_PROJECT_TASKS_INDEX,
    _V23_DEPENDS_INDEX,
    _V23_LOGS_INDEX,
    _V23_SCHEMA,
)
from .migrations import v24 as _migration_v24
from .migrations.v24 import (
    _V24_SCHEMA,
)
from .migrations import v25 as _migration_v25
from .migrations.v25 import (
    _V25_PACKAGE_INDEX,
    _V25_REQUIREMENT_INDEX,
    _V25_ATTACHMENT_INDEX,
    _V25_PROPOSAL_INDEX,
    _V25_REQUEST_INDEX,
    _V25_SCHEMA,
)
from .migrations import v26 as _migration_v26
from .migrations.v26 import (
    _V26_IDEA_INDEX,
    _V26_VALIDATION_INDEX,
    _V26_RESEARCH_INDEX,
    _V26_PRICING_INDEX,
    _V26_VERSION_INDEX,
    _V26_FILE_INDEX,
    _V26_SALES_INDEX,
    _V26_DELIVERABLE_INDEX,
    _V26_DOCS_INDEX,
    _V26_SCHEMA,
)
from .migrations import v27 as _migration_v27
from .migrations.v27 import (
    _V27_NOTE_INDEX,
    _V27_REQUIREMENT_INDEX,
    _V27_ORDER_INDEX,
    _V27_ORDER_CUSTOMER_INDEX,
    _V27_PROJECT_CUSTOMER_INDEX,
    _V27_PROJECT_TASK_INDEX,
    _V27_COMM_APPROVAL_INDEX,
    _V27_COMM_APPROVAL_COMM_INDEX,
    _V27_OUTBOUND_INDEX,
    _V27_SCHEMA,
)
from .migrations import v28 as _migration_v28
from .migrations import v29 as _migration_v29
from .migrations import v30 as _migration_v30
from .migrations import v31 as _migration_v31
from .migrations import v32 as _migration_v32
from .migrations import v33 as _migration_v33
from .migrations import v34 as _migration_v34
from .migrations.v29 import (
    _V29_AI_CONFIG_INDEX,
    _V29_AI_USAGE_INDEX,
    _V29_SETTLEMENT_INDEX,
)
from .migrations.v30 import _V30_PROPOSAL_ORDER_INDEX, _V30_SCHEMA
from .migrations.v31 import (
    _V31_AGENT_RUNS_IDX,
    _V31_MARKETPLACE_ID_IDX,
    _V31_MARKETPLACE_PROD_IDX,
    _V31_MARKETING_PROD_IDX,
    _V31_OPP_ANALYSIS_IDX,
    _V31_OPP_SOURCES_ID_IDX,
    _V31_OPP_SOURCES_SRC_IDX,
    _V31_OPP_SYNC_ID_IDX,
    _V31_OPP_SYNC_SRC_IDX,
    _V31_OWNER_PROFILE_IDX,
    _V31_PROD_JOBS_ID_IDX,
    _V31_PROD_JOBS_PROD_IDX,
    _V31_PROD_RESEARCH_IDX,
    _V31_SCHEMA,
)
from .migrations.v32 import (
    _V32_OPP_ANALYSIS_ID_OWNER_IDX,
    _V32_OPP_ID_OWNER_IDX,
    _V32_OPP_LINKS_CANON_IDX,
    _V32_PROP_WORKFLOW_OPP_IDX,
    _V32_SCHEMA,
)
from .migrations.v33 import (
    _V33_CHARGEBACK_ID_OWNER_IDX,
    _V33_CHARGEBACK_PAYMENT_IDX,
    _V33_FX_DIFF_ID_OWNER_IDX,
    _V33_FX_DIFF_PAYMENT_IDX,
    _V33_SETTLEMENT_DETAIL_PAYMENT_IDX,
    _V33_SCHEMA,
)
from .migrations.v34 import (
    _V34_SPECIFICATION_PRODUCT_IDX,
    _V34_SPECIFICATION_IDEA_IDX,
    _V34_SPEC_REVISION_IDX,
    _V34_SPEC_EVENT_REVISION_IDX,
    _V34_SPEC_JOB_BINDING_REVISION_IDX,
    _V34_SCHEMA,
)
from .migrations import v35 as _migration_v35
from .migrations.v35 import (
    _V35_APPROVAL_INDEX,
    _V35_APPROVAL_SCHEMA,
    _V35_EXECUTION_OWNER_INDEX,
    _V35_EXECUTION_APPROVAL_INDEX,
    _V35_SCHEMA,
)
from .migrations import v36 as _migration_v36
from .migrations import v37 as _migration_v37
from .migrations import v38 as _migration_v38
from .migrations.v38 import _V38_SCHEMA
from .migrations import v39 as _migration_v39
from .migrations.v39 import _V39_SCHEMA
from .migrations import v40 as _migration_v40
from .migrations.v40 import _V40_SCHEMA
from .migrations import v41 as _migration_v41
from .migrations.v41 import _V41_SCHEMA
from .lifecycle_states import STATES as _PRODUCT_LIFECYCLE_STATES, is_allowed as _lifecycle_transition_allowed
from .migrations.v37 import _V37_EVENTS_SCHEMA
from .migrations.v36 import (
    _V36_APPROVAL_INDEX,
    _V36_DEPLOYMENT_INDEX,
    _V36_DEPLOYMENT_PRODUCT_INDEX,
    _V36_DEPLOYMENT_EVENTS_INDEX,
    _V36_SCHEMA,
)
from .migrations.v28 import (
    _V28_TAX_INDEX,
    _V28_BILLING_ID_INDEX,
    _V28_BILLING_CUSTOMER_INDEX,
    _V28_PAYMENT_ID_INDEX,
    _V28_PAYMENT_INVOICE_INDEX,
    _V28_PAYMENT_STATUS_INDEX,
    _V28_EXPENSE_ID_INDEX,
    _V28_REFUND_ID_INDEX,
    _V28_REFUND_PAYMENT_INDEX,
    _V28_FEE_ID_INDEX,
    _V28_FEE_PAYMENT_INDEX,
    _V28_SCHEMA,
)

_apply_v2 = _migration_v2.apply
_apply_v3 = _migration_v3.apply
_apply_v4 = _migration_v4.apply
_apply_v5 = _migration_v5.apply
_apply_v6 = _migration_v6.apply
_apply_v7 = _migration_v7.apply
_apply_v8 = _migration_v8.apply
_apply_v9 = _migration_v9.apply
_apply_v10 = _migration_v10.apply
_apply_v11 = _migration_v11.apply
_apply_v12 = _migration_v12.apply
_apply_v13 = _migration_v13.apply
_apply_v14 = _migration_v14.apply
_apply_v15 = _migration_v15.apply
_apply_v16 = _migration_v16.apply
_apply_v17 = _migration_v17.apply
_apply_v18 = _migration_v18.apply
_apply_v19 = _migration_v19.apply
_apply_v20 = _migration_v20.apply
_apply_v21 = _migration_v21.apply
_apply_v22 = _migration_v22.apply
_apply_v23 = _migration_v23.apply
_apply_v24 = _migration_v24.apply
_apply_v25 = _migration_v25.apply
_apply_v26 = _migration_v26.apply
_apply_v27 = _migration_v27.apply
_apply_v28 = _migration_v28.apply
_apply_v29 = _migration_v29.apply
_apply_v30 = _migration_v30.apply
_apply_v31 = _migration_v31.apply
_apply_v32 = _migration_v32.apply
_apply_v33 = _migration_v33.apply
_apply_v34 = _migration_v34.apply
_apply_v35 = _migration_v35.apply
_apply_v36 = _migration_v36.apply
_apply_v37 = _migration_v37.apply
_apply_v38 = _migration_v38.apply
_apply_v39 = _migration_v39.apply
_apply_v40 = _migration_v40.apply
_apply_v41 = _migration_v41.apply

APPLICATION_ID = 0x41494533  # AIE3, distinct from the auth-only database.
SCHEMA_VERSION = 1  # New files still bootstrap as version 1; upgrades are explicit.
LATEST_SCHEMA_VERSION = 41
SUPPORTED_STATE_VERSIONS = frozenset(range(1, LATEST_SCHEMA_VERSION + 1))


class StateStorageError(Exception):
    """The state database is missing, unsafe, incompatible or unavailable."""


class _PrivateFiles(AuthStorage):
    """Reuse Phase 2 file/transaction checks, without its auth schema setup."""

    def __init__(self, path: Path):
        if os.name != "posix" and not (os.name == "nt" and _windows_auth_verified()):
            raise StateStorageError("State storage is disabled on this platform.")
        self.path = Path(path).expanduser()
        if not self.path.is_absolute():
            raise StateStorageError("State database path must be absolute.")
        try:
            self._check_parent()
        except StorageError as exc:
            raise StateStorageError("State database directory is not private or unavailable.") from exc

    def create_exclusive(self) -> None:
        """Create a new private file only; never replace an existing path."""
        try:
            self._check_parent()
            # SQLite may otherwise reuse or remove stale sidecars belonging to
            # another file. Check before creating the main file; trusted
            # ancestors and OS account are still required to avoid races.
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = Path(str(self.path) + suffix)
                try:
                    sidecar.lstat()
                except FileNotFoundError:
                    continue
                raise StateStorageError("Existing SQLite sidecars require investigation; no file was created.")
            if os.name == "nt":
                # Use the Win32 creator so the database owner and DACL are
                # established explicitly. os.open(mode=0o600) does not set
                # Windows ownership and can inherit an elevated runner owner.
                from .windows_security import create_private_file
                create_private_file(self.path)
            else:
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                descriptor = os.open(self.path, flags, 0o600)
                os.close(descriptor)
            self._ensure_file()
        except (OSError, StorageError) as exc:
            # A file created before a later error is left for inspection.
            raise StateStorageError("State file could not be created safely; existing files are never overwritten.") from exc
























































def _validate_schema(conn: sqlite3.Connection) -> int:
    application_id = conn.execute("PRAGMA application_id").fetchone()[0]
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if application_id != APPLICATION_ID or version not in SUPPORTED_STATE_VERSIONS:
        raise StateStorageError("Unsupported or uninitialized state database; no migration was performed.")
    expected_columns = {
        "state_meta": [("key", "TEXT", 0, 1), ("value", "TEXT", 1, 0)],
        "state_migrations": [("version", "INTEGER", 0, 1), ("applied_at", "INTEGER", 1, 0)],
    }
    if version >= 2:
        expected_columns.update({
            "state_audit": [("id", "INTEGER", 0, 1), ("occurred_at", "INTEGER", 1, 0),
                            ("actor_id", "TEXT", 1, 0), ("event", "TEXT", 1, 0),
                            ("resource_type", "TEXT", 1, 0), ("resource_id", "TEXT", 1, 0)],
            "state_operations": [("owner_id", "TEXT", 1, 1), ("operation_key", "TEXT", 1, 2),
                                 ("request_hash", "BLOB", 1, 0), ("resource_type", "TEXT", 1, 0),
                                 ("resource_id", "TEXT", 1, 0)],
        })
    if version >= 3:
        expected_columns["opportunity_drafts"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 4:
        expected_columns["task_plans"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 5:
        expected_columns["order_drafts"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("proposed_amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 6:
        expected_columns["invoice_drafts"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("order_id", "TEXT", 1, 0),
            ("proposed_amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 7:
        expected_columns["task_queue"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("priority", "INTEGER", 1, 0),
            ("max_attempts", "INTEGER", 1, 0), ("attempts", "INTEGER", 1, 0),
            ("backoff_seconds", "INTEGER", 1, 0), ("available_at", "INTEGER", 1, 0),
            ("deadline_at", "INTEGER", 1, 0), ("current_lease_id", "TEXT", 0, 0),
            ("lease_until", "INTEGER", 0, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["queue_leases"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("queue_id", "TEXT", 1, 0),
            ("attempt", "INTEGER", 1, 0), ("lease_until", "INTEGER", 1, 0),
        ]
    if version >= 8:
        expected_columns["task_workflows"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("output_hash", "BLOB", 0, 0),
            ("output_size", "INTEGER", 0, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 9:
        expected_columns["payment_observations"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("invoice_id", "TEXT", 1, 0),
            ("proposed_amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 10:
        expected_columns["task_associations"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("queue_id", "TEXT", 1, 0),
            ("workflow_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 11:
        expected_columns["paired_completions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("queue_id", "TEXT", 1, 0),
            ("workflow_id", "TEXT", 1, 0), ("lease_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 12:
        expected_columns["managed_task_pairs"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 13:
        expected_columns["financial_assertions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
            ("stage", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 14:
        expected_columns["sandbox_payments"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0),
            ("currency", "TEXT", 1, 0), ("key_fingerprint", "BLOB", 1, 0), ("stage", "TEXT", 1, 0), ("sequence", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["sandbox_payment_events"] = [
            ("owner_id", "TEXT", 1, 1), ("event_id", "TEXT", 1, 2), ("payment_id", "TEXT", 1, 0),
            ("event_type", "TEXT", 1, 0), ("sequence", "INTEGER", 1, 0), ("body_hash", "BLOB", 1, 0),
        ]
    if version >= 15:
        expected_columns["opportunities"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("source_url", "TEXT", 1, 0), ("source_type", "TEXT", 1, 0), ("connector_id", "TEXT", 0, 0),
            ("budget_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("deadline_at", "INTEGER", 1, 0),
            ("risk_level", "TEXT", 1, 0), ("skill_tags", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 16:
        expected_columns["services"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("scope", "TEXT", 1, 0), ("deliverable", "TEXT", 1, 0), ("price_paise", "INTEGER", 1, 0),
            ("currency", "TEXT", 1, 0), ("revisions", "INTEGER", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["portfolio_items"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 1, 0),
            ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 17:
        expected_columns["products"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0),
            ("description", "TEXT", 1, 0), ("version", "TEXT", 1, 0), ("price_paise", "INTEGER", 1, 0),
            ("currency", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["customers"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("name", "TEXT", 1, 0),
            ("contact", "TEXT", 1, 0), ("source", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 18:
        expected_columns["communications"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0),
            ("channel", "TEXT", 1, 0), ("body", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["ledger_entries"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("kind", "TEXT", 1, 0),
            ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("note", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 19:
        expected_columns["followups"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0),
            ("due_at", "INTEGER", 1, 0), ("note", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 21:
        expected_columns["payment_provider_orders"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("provider", "TEXT", 1, 0), ("mode", "TEXT", 1, 0),
            ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("provider_order_id", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["payment_provider_events"] = [
            ("owner_id", "TEXT", 1, 0), ("event_id", "TEXT", 1, 1), ("order_id", "TEXT", 1, 0),
            ("event_type", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("raw_body_hash", "BLOB", 1, 0), ("received_at", "INTEGER", 1, 0),
        ]
    if version >= 22:
        expected_columns["ai_approvals"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("tool_name", "TEXT", 1, 0), ("args_json", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("expires_at", "INTEGER", 1, 0), ("decided_at", "INTEGER", 0, 0),
        ]
        expected_columns["ai_emergency"] = [
            ("owner_id", "TEXT", 1, 1), ("stopped", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0), ("reason", "TEXT", 1, 0),
        ]
    if version >= 23:
        expected_columns["project_tasks"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("opportunity_id", "TEXT", 0, 0), ("parent_task_id", "TEXT", 0, 0),
            ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("priority", "INTEGER", 1, 0), ("deadline_at", "INTEGER", 1, 0),
            ("estimated_duration_seconds", "INTEGER", 1, 0), ("actual_duration_seconds", "INTEGER", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["task_dependencies"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("task_id", "TEXT", 1, 0), ("depends_on_task_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["task_execution_logs"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("task_id", "TEXT", 1, 0), ("message", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 24:
        # v24 adds lease and retry columns to project_tasks
        expected_columns["project_tasks"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("opportunity_id", "TEXT", 0, 0), ("parent_task_id", "TEXT", 0, 0),
            ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("priority", "INTEGER", 1, 0), ("deadline_at", "INTEGER", 1, 0),
            ("estimated_duration_seconds", "INTEGER", 1, 0), ("actual_duration_seconds", "INTEGER", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0), ("lease_id", "TEXT", 0, 0), ("lease_until", "INTEGER", 0, 0),
            ("attempts", "INTEGER", 1, 0), ("max_attempts", "INTEGER", 1, 0), ("backoff_seconds", "INTEGER", 1, 0), ("available_at", "INTEGER", 1, 0),
        ]
    if version >= 25:
        expected_columns["service_packages"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0),
            ("price_paise", "INTEGER", 1, 0), ("delivery_days", "INTEGER", 1, 0), ("revisions", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["service_requirements"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 1, 0), ("requirement", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["service_attachments"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 0, 0), ("portfolio_item_id", "TEXT", 0, 0),
            ("file_name", "TEXT", 1, 0), ("file_hash", "BLOB", 0, 0), ("file_size", "INTEGER", 1, 0), ("mime_type", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["proposals"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 1, 0), ("customer_id", "TEXT", 0, 0),
            ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("price_paise", "INTEGER", 1, 0), ("delivery_days", "INTEGER", 1, 0),
            ("status", "TEXT", 1, 0), ("ai_generated", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["customer_requests"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("service_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0),
            ("message", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 26:
        expected_columns["product_ideas"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_validations"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("criteria", "TEXT", 1, 0), ("result", "TEXT", 1, 0), ("evidence", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["market_research"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("query", "TEXT", 1, 0), ("findings", "TEXT", 1, 0), ("evidence_url", "TEXT", 1, 0), ("ai_generated", "INTEGER", 1, 0), ("verification", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["pricing_suggestions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("price_paise", "INTEGER", 1, 0), ("rationale", "TEXT", 1, 0), ("ai_generated", "INTEGER", 1, 0), ("evidence", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_versions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("version", "TEXT", 1, 0), ("notes", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_files"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("file_name", "TEXT", 1, 0), ("file_hash", "BLOB", 0, 0), ("file_size", "INTEGER", 1, 0), ("mime_type", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_sales"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("quantity", "INTEGER", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("sale_at", "INTEGER", 1, 0), ("evidence_url", "TEXT", 1, 0), ("verification", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_deliverables"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("file_name", "TEXT", 1, 0), ("file_hash", "BLOB", 0, 0), ("file_size", "INTEGER", 1, 0), ("mime_type", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_documentation"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("content", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 27:
        expected_columns["customer_notes"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("note", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["customer_requirements"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("requirement", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        if version >= 28:
            expected_columns["customer_orders"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0), ("due_at", "INTEGER", 0, 0), ("billing_name", "TEXT", 0, 0), ("billing_address", "TEXT", 0, 0), ("tax_rate_bps", "INTEGER", 0, 0), ("tax_amount_paise", "INTEGER", 0, 0),
            ]
        else:
            expected_columns["customer_orders"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
        expected_columns["customer_projects"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("project_task_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["crm_communication_approvals"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("communication_id", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("expires_at", "INTEGER", 1, 0), ("decided_at", "INTEGER", 0, 0),
        ]
        expected_columns["crm_outbound_configs"] = [
            ("owner_id", "TEXT", 1, 1), ("enabled", "INTEGER", 1, 0), ("allowed_channels", "TEXT", 1, 0), ("daily_limit", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        if version >= 28:
            expected_columns["tax_configs"] = [
                ("owner_id", "TEXT", 1, 1), ("jurisdiction", "TEXT", 1, 0), ("rate_bps", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["billing_profiles"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("customer_id", "TEXT", 1, 0), ("billing_name", "TEXT", 1, 0), ("billing_contact", "TEXT", 1, 0), ("billing_address", "TEXT", 1, 0), ("tax_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["payment_records"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("invoice_id", "TEXT", 0, 0), ("order_id", "TEXT", 0, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("provider", "TEXT", 1, 0), ("provider_ref", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["expense_records"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("category", "TEXT", 1, 0), ("note", "TEXT", 1, 0), ("incurred_at", "INTEGER", 1, 0), ("verified", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["refund_records"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("payment_id", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("reason", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["fee_records"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("payment_id", "TEXT", 0, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0), ("fee_type", "TEXT", 1, 0), ("note", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
    if version >= 30:
        expected_columns["proposal_orders"] = [
            ("order_id", "TEXT", 1, 1), ("proposal_id", "TEXT", 1, 0),
            ("owner_id", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 31:
        expected_columns["owner_profiles"] = [
            ("owner_id", "TEXT", 1, 1), ("skills_json", "TEXT", 1, 0),
            ("preferred_categories_json", "TEXT", 1, 0), ("min_budget_paise", "INTEGER", 1, 0),
            ("max_hours_per_week", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
            ("bio", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["opportunity_sources"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("source_id", "TEXT", 1, 0),
            ("source_name", "TEXT", 1, 0), ("categories_json", "TEXT", 1, 0), ("config_json", "TEXT", 1, 0),
            ("schedule_minutes", "INTEGER", 1, 0), ("enabled", "INTEGER", 1, 0), ("paused", "INTEGER", 1, 0),
            ("status", "TEXT", 1, 0), ("last_sync_at", "INTEGER", 1, 0), ("last_success_at", "INTEGER", 1, 0),
            ("next_sync_at", "INTEGER", 1, 0), ("error_status", "TEXT", 1, 0), ("consecutive_failures", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["opportunity_sync_runs"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("source_row_id", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("lease_id", "TEXT", 1, 0), ("leased_until", "INTEGER", 1, 0),
            ("fetched_count", "INTEGER", 1, 0), ("imported_count", "INTEGER", 1, 0),
            ("deduplicated_count", "INTEGER", 1, 0), ("error_detail", "TEXT", 1, 0),
            ("started_at", "INTEGER", 1, 0), ("finished_at", "INTEGER", 1, 0),
        ]
        expected_columns["opportunity_analyses"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("opportunity_id", "TEXT", 1, 0),
            ("match_score", "INTEGER", 1, 0), ("effort_hours", "INTEGER", 1, 0), ("recommendation", "TEXT", 1, 0),
            ("skill_gaps_json", "TEXT", 1, 0), ("risks_json", "TEXT", 1, 0), ("project_plan_json", "TEXT", 1, 0),
            ("cover_letter_draft", "TEXT", 1, 0), ("verification", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_research_reports"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("idea_id", "TEXT", 0, 0),
            ("customer_problem", "TEXT", 1, 0), ("target_buyer", "TEXT", 1, 0), ("alternatives_json", "TEXT", 1, 0),
            ("pricing_notes", "TEXT", 1, 0), ("demand_indicators", "TEXT", 1, 0), ("evidence_urls_json", "TEXT", 1, 0),
            ("effort_hours", "INTEGER", 1, 0), ("cost_paise", "INTEGER", 1, 0), ("score_total", "INTEGER", 1, 0),
            ("score_breakdown_json", "TEXT", 1, 0), ("recommendation", "TEXT", 1, 0), ("verification", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_jobs"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0),
            ("idea_id", "TEXT", 0, 0), ("product_type", "TEXT", 1, 0), ("stage", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("spec_json", "TEXT", 1, 0), ("qa_report_json", "TEXT", 1, 0),
            ("package_path", "TEXT", 1, 0), ("error_detail", "TEXT", 1, 0), ("attempts", "INTEGER", 1, 0),
            ("lease_id", "TEXT", 1, 0), ("leased_until", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["marketplace_listings"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0),
            ("provider", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("description", "TEXT", 1, 0),
            ("tags_json", "TEXT", 1, 0), ("price_paise", "INTEGER", 1, 0), ("status", "TEXT", 1, 0),
            ("external_listing_id", "TEXT", 1, 0), ("external_url", "TEXT", 1, 0), ("manual_export_path", "TEXT", 1, 0),
            ("verification", "TEXT", 1, 0), ("evidence_json", "TEXT", 1, 0), ("approval_id", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["marketing_assets"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 0, 0),
            ("asset_type", "TEXT", 1, 0), ("title", "TEXT", 1, 0), ("content", "TEXT", 1, 0),
            ("tags_json", "TEXT", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["agent_runs"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("agent_name", "TEXT", 1, 0),
            ("permission_scope", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("input_json", "TEXT", 1, 0),
            ("output_json", "TEXT", 1, 0), ("approval_id", "TEXT", 1, 0), ("error_detail", "TEXT", 1, 0),
            ("started_at", "INTEGER", 1, 0), ("finished_at", "INTEGER", 1, 0),
        ]
    if version >= 32:
        expected_columns["opportunity_links"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("opportunity_id", "TEXT", 1, 0),
            ("canonical_opportunity_id", "TEXT", 1, 0), ("canonical_url", "TEXT", 1, 0),
            ("normalized_title", "TEXT", 1, 0), ("match_reason", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["proposal_workflows"] = [
            ("proposal_id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("opportunity_id", "TEXT", 0, 0),
            ("analysis_id", "TEXT", 0, 0), ("requires_approval", "INTEGER", 1, 0),
            ("approval_status", "TEXT", 1, 0), ("approved_at", "INTEGER", 1, 0),
            ("approval_note", "TEXT", 1, 0), ("submission_status", "TEXT", 1, 0),
            ("submission_channel", "TEXT", 1, 0), ("submission_ref", "TEXT", 1, 0),
            ("submission_url", "TEXT", 1, 0), ("submitted_at", "INTEGER", 1, 0),
            ("follow_up_at", "INTEGER", 1, 0), ("submission_notes", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 33:
        expected_columns["chargeback_records"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("payment_id", "TEXT", 1, 0),
            ("amount_paise", "INTEGER", 1, 0), ("fee_paise", "INTEGER", 1, 0),
            ("currency", "TEXT", 1, 0), ("reason", "TEXT", 1, 0), ("provider_ref", "TEXT", 1, 0),
            ("status", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["fx_differences"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("payment_id", "TEXT", 1, 0),
            ("source_currency", "TEXT", 1, 0), ("source_amount_minor", "INTEGER", 1, 0),
            ("expected_inr_paise", "INTEGER", 1, 0), ("settled_inr_paise", "INTEGER", 1, 0),
            ("fx_diff_paise", "INTEGER", 1, 0), ("note", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["settlement_reconciliation_details"] = [
            ("settlement_evidence_id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0),
            ("payment_id", "TEXT", 1, 0), ("recorded_amount_paise", "INTEGER", 1, 0),
            ("statement_amount_paise", "INTEGER", 1, 0), ("tolerance_paise", "INTEGER", 1, 0),
            ("variance_paise", "INTEGER", 1, 0), ("match_mode", "TEXT", 1, 0),
            ("source_currency", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 34:
        expected_columns["product_specifications"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 0, 0),
            ("idea_id", "TEXT", 0, 0), ("product_type", "TEXT", 1, 0),
            ("current_revision_number", "INTEGER", 1, 0), ("status", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_specification_revisions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("specification_id", "TEXT", 1, 0),
            ("revision_number", "INTEGER", 1, 0), ("schema_version", "INTEGER", 1, 0),
            ("content_json", "TEXT", 1, 0), ("provenance_json", "TEXT", 1, 0),
            ("locked_fields_json", "TEXT", 1, 0), ("content_hash", "TEXT", 1, 0),
            ("generation_json", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_specification_events"] = [
            ("id", "INTEGER", 0, 1), ("owner_id", "TEXT", 1, 0),
            ("specification_id", "TEXT", 1, 0), ("revision_id", "TEXT", 1, 0),
            ("event_type", "TEXT", 1, 0), ("content_hash", "TEXT", 1, 0),
            ("operation_key", "TEXT", 1, 0), ("request_hash", "BLOB", 1, 0),
            ("details_json", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["product_specification_job_bindings"] = [
            ("job_id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 2),
            ("specification_id", "TEXT", 1, 0), ("revision_id", "TEXT", 1, 0),
            ("revision_hash", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 35:
        expected_columns["ai_tool_executions"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("approval_id", "TEXT", 0, 0),
            ("tool_name", "TEXT", 1, 0), ("args_json", "TEXT", 1, 0), ("operation_key", "TEXT", 1, 0),
            ("request_hash", "BLOB", 1, 0), ("status", "TEXT", 1, 0), ("cancel_requested", "INTEGER", 1, 0),
            ("timeout_seconds", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("started_at", "INTEGER", 1, 0),
            ("finished_at", "INTEGER", 0, 0), ("result_json", "TEXT", 0, 0), ("error_code", "TEXT", 1, 0),
            ("error_message", "TEXT", 1, 0),
        ]
    if version >= 36:
        expected_columns["distribution_approvals"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("action", "TEXT", 1, 0),
            ("target_type", "TEXT", 1, 0), ("target_id", "TEXT", 1, 0), ("request_hash", "BLOB", 1, 0),
            ("operation_key", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("created_at", "INTEGER", 1, 0),
            ("expires_at", "INTEGER", 1, 0), ("decided_at", "INTEGER", 1, 0), ("consumed_at", "INTEGER", 0, 0),
        ]
        if version >= 38:
            expected_columns["product_generations"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("specification_id", "TEXT", 1, 0),
                ("revision_id", "TEXT", 1, 0), ("revision_hash", "TEXT", 1, 0), ("operation_key", "TEXT", 1, 0),
                ("request_hash", "BLOB", 1, 0), ("job_id", "TEXT", 0, 0), ("status", "TEXT", 1, 0),
                ("mode", "TEXT", 1, 0), ("provider", "TEXT", 1, 0), ("model", "TEXT", 0, 0),
                ("generation_mode", "TEXT", 1, 0), ("verified", "INTEGER", 1, 0),
                ("max_repair_attempts", "INTEGER", 1, 0), ("cancellation_requested_at", "INTEGER", 0, 0),
                ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["product_generation_attempts"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("generation_id", "TEXT", 1, 0),
                ("attempt_number", "INTEGER", 1, 0), ("kind", "TEXT", 1, 0), ("outcome", "TEXT", 1, 0),
                ("error_class", "TEXT", 1, 0), ("duration_ms", "INTEGER", 1, 0), ("detail", "TEXT", 1, 0),
                ("created_at", "INTEGER", 1, 0),
            ]
        if version >= 39:
            expected_columns["product_lifecycles"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("idea_id", "TEXT", 1, 0),
                ("state", "TEXT", 1, 0), ("requirements_json", "TEXT", 1, 0),
                ("specification_id", "TEXT", 0, 0), ("revision_id", "TEXT", 0, 0),
                ("revision_hash", "TEXT", 0, 0), ("fit_evaluation_hash", "TEXT", 0, 0),
                ("factory_job_id", "TEXT", 0, 0), ("generation_id", "TEXT", 0, 0),
                ("artifact_sha256", "TEXT", 0, 0),
                ("repair_attempts", "INTEGER", 1, 0), ("max_repair_attempts", "INTEGER", 1, 0),
                ("failure_code", "TEXT", 1, 0), ("failure_detail", "TEXT", 1, 0),
                ("version", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0),
                ("updated_at", "INTEGER", 1, 0),
            ]
            expected_columns["product_lifecycle_events"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0),
                ("lifecycle_id", "TEXT", 1, 0), ("sequence", "INTEGER", 1, 0),
                ("from_state", "TEXT", 0, 0), ("to_state", "TEXT", 1, 0),
                ("action", "TEXT", 1, 0), ("operation_key", "TEXT", 1, 0),
                ("request_hash", "BLOB", 1, 0), ("actor_type", "TEXT", 1, 0),
                ("actor_id", "TEXT", 0, 0), ("revision_id", "TEXT", 0, 0),
                ("revision_hash", "TEXT", 0, 0), ("artifact_sha256", "TEXT", 0, 0),
                ("repair_number", "INTEGER", 0, 0), ("details_json", "TEXT", 1, 0),
                ("occurred_at", "INTEGER", 1, 0),
            ]
        if version >= 40:
            expected_columns["product_generation_provider_events"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0),
                ("generation_id", "TEXT", 1, 0), ("revision_id", "TEXT", 1, 0),
                ("revision_hash", "TEXT", 1, 0), ("provider_call_id", "TEXT", 1, 0),
                ("stage", "TEXT", 1, 0), ("event_kind", "TEXT", 1, 0),
                ("provider", "TEXT", 1, 0), ("model", "TEXT", 1, 0),
                ("mode", "TEXT", 1, 0), ("request_sha256", "TEXT", 1, 0),
                ("response_sha256", "TEXT", 0, 0), ("usage_json", "TEXT", 1, 0),
                ("correlation_id", "TEXT", 0, 0), ("error_code", "TEXT", 1, 0),
                ("occurred_at", "INTEGER", 1, 0),
            ]
        if version >= 41:
            expected_columns["product_generation_provider_consents"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0),
                ("generation_id", "TEXT", 1, 0), ("revision_id", "TEXT", 1, 0),
                ("revision_hash", "TEXT", 1, 0), ("provider", "TEXT", 1, 0),
                ("model", "TEXT", 1, 0), ("mode", "TEXT", 1, 0),
                ("provider_config_sha256", "TEXT", 1, 0), ("disclosure_version", "TEXT", 1, 0),
                ("disclosure_text", "TEXT", 1, 0), ("disclosure_sha256", "TEXT", 1, 0),
                ("consented_at", "INTEGER", 1, 0), ("revoked_at", "INTEGER", 0, 0),
                ("revocation_code", "TEXT", 1, 0),
            ]
        expected_columns["deployment_releases"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("product_id", "TEXT", 1, 0),
            ("factory_job_id", "TEXT", 1, 0), ("action", "TEXT", 1, 0), ("target", "TEXT", 1, 0),
            ("provider", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("verification", "TEXT", 1, 0),
            ("artifact_sha256", "TEXT", 1, 0), ("specification_revision_id", "TEXT", 1, 0),
            ("specification_revision_hash", "TEXT", 1, 0), ("domain", "TEXT", 1, 0),
            ("https_required", "INTEGER", 1, 0), ("public_env_json", "TEXT", 1, 0),
            ("secret_env_json", "TEXT", 1, 0), ("cost_estimate_minor", "INTEGER", 0, 0),
            ("cost_currency", "TEXT", 1, 0), ("cost_period", "TEXT", 1, 0), ("cost_basis", "TEXT", 1, 0),
            ("deployment_url", "TEXT", 1, 0), ("external_deployment_id", "TEXT", 1, 0),
            ("external_transaction_id", "TEXT", 1, 0), ("health_status", "TEXT", 1, 0),
            ("health_checked_at", "INTEGER", 0, 0), ("rollback_of", "TEXT", 0, 0),
            ("approval_id", "TEXT", 0, 0), ("export_ref", "TEXT", 1, 0),
            ("operation_key", "TEXT", 1, 0), ("request_hash", "BLOB", 1, 0),
            ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["deployment_events"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("deployment_id", "TEXT", 1, 0),
            ("event", "TEXT", 1, 0), ("status", "TEXT", 1, 0), ("details_json", "TEXT", 1, 0),
            ("created_at", "INTEGER", 1, 0),
        ]
    if version >= 29:
        expected_columns["ai_provider_configs"] = [
            ("owner_id", "TEXT", 1, 1), ("provider", "TEXT", 1, 0), ("model", "TEXT", 1, 0), ("base_url", "TEXT", 1, 0), ("api_key_hash", "BLOB", 0, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
        expected_columns["ai_token_usage"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("provider", "TEXT", 1, 0), ("model", "TEXT", 1, 0), ("prompt_tokens", "INTEGER", 1, 0), ("completion_tokens", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0),
        ]
        expected_columns["settlement_evidence"] = [
            ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("payment_id", "TEXT", 1, 0), ("statement_ref", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("matched", "INTEGER", 1, 0), ("confirmed", "INTEGER", 1, 0), ("created_at", "INTEGER", 1, 0), ("updated_at", "INTEGER", 1, 0),
        ]
    if version >= 20:
        if version >= 28:
            expected_columns["invoices"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("order_id", "TEXT", 1, 0),
                ("invoice_number", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
                ("status", "TEXT", 1, 0), ("pdf_hash", "BLOB", 0, 0), ("created_at", "INTEGER", 1, 0),
                ("updated_at", "INTEGER", 1, 0), ("due_at", "INTEGER", 0, 0),
                ("billing_name", "TEXT", 0, 0), ("billing_contact", "TEXT", 0, 0), ("billing_address", "TEXT", 0, 0),
                ("tax_rate_bps", "INTEGER", 0, 0), ("tax_amount_paise", "INTEGER", 0, 0),
            ]
        else:
            expected_columns["invoices"] = [
                ("id", "TEXT", 1, 1), ("owner_id", "TEXT", 1, 0), ("order_id", "TEXT", 1, 0),
                ("invoice_number", "TEXT", 1, 0), ("amount_paise", "INTEGER", 1, 0), ("currency", "TEXT", 1, 0),
                ("status", "TEXT", 1, 0), ("pdf_hash", "BLOB", 0, 0), ("created_at", "INTEGER", 1, 0),
                ("updated_at", "INTEGER", 1, 0),
            ]
    objects = conn.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    expected_objects = [("table", name) for name in expected_columns]
    if version >= 6:
        expected_objects.append(("index", "order_drafts_id_owner_idx"))
    if version >= 9:
        expected_objects.append(("index", "invoice_drafts_id_owner_idx"))
    if version >= 10:
        expected_objects.append(("index", "task_workflows_id_owner_idx"))
    if version >= 11:
        expected_objects.append(("index", "task_associations_id_owner_idx"))
    if version >= 16:
        expected_objects.append(("index", "services_id_owner_idx"))
    if version >= 17:
        expected_objects.append(("index", "products_id_owner_idx"))
    if version >= 18:
        expected_objects.append(("index", "communications_id_owner_idx"))
        expected_objects.append(("index", "ledger_entries_id_owner_idx"))
    if version >= 19:
        expected_objects.append(("index", "customers_id_owner_idx"))
        expected_objects.append(("index", "followups_id_owner_idx"))
    if version >= 21:
        expected_objects.append(("index", "payment_provider_orders_id_owner_idx"))
        expected_objects.append(("index", "payment_provider_orders_provider_order_idx"))
        expected_objects.append(("index", "payment_provider_events_id_owner_idx"))
    if version >= 22:
        expected_objects.append(("index", "ai_approvals_id_owner_idx"))
    if version >= 23:
        expected_objects.append(("index", "project_tasks_id_owner_idx"))
        expected_objects.append(("index", "task_dependencies_task_idx"))
        expected_objects.append(("index", "task_execution_logs_task_idx"))
    if version >= 25:
        expected_objects.append(("index", "service_packages_id_owner_idx"))
        expected_objects.append(("index", "service_requirements_service_idx"))
        expected_objects.append(("index", "service_attachments_service_idx"))
        expected_objects.append(("index", "proposals_id_owner_idx"))
        expected_objects.append(("index", "customer_requests_id_owner_idx"))
    if version >= 26:
        expected_objects.append(("index", "product_ideas_id_owner_idx"))
        expected_objects.append(("index", "product_validations_product_idx"))
        expected_objects.append(("index", "market_research_product_idx"))
        expected_objects.append(("index", "pricing_suggestions_product_idx"))
        expected_objects.append(("index", "product_versions_product_idx"))
        expected_objects.append(("index", "product_files_product_idx"))
        expected_objects.append(("index", "product_sales_product_idx"))
        expected_objects.append(("index", "product_deliverables_product_idx"))
        expected_objects.append(("index", "product_documentation_product_idx"))
    if version >= 27:
        expected_objects.append(("index", "customer_notes_customer_idx"))
        expected_objects.append(("index", "customer_requirements_customer_idx"))
        expected_objects.append(("index", "customer_orders_id_owner_idx"))
        expected_objects.append(("index", "customer_orders_customer_idx"))
        expected_objects.append(("index", "customer_projects_customer_idx"))
        expected_objects.append(("index", "customer_projects_task_idx"))
        expected_objects.append(("index", "crm_communication_approvals_id_owner_idx"))
        expected_objects.append(("index", "crm_communication_approvals_comm_idx"))
        expected_objects.append(("index", "crm_outbound_configs_owner_idx"))
    if version >= 28:
        expected_objects.append(("index", "tax_configs_owner_idx"))
        expected_objects.append(("index", "billing_profiles_id_owner_idx"))
        expected_objects.append(("index", "billing_profiles_customer_idx"))
        expected_objects.append(("index", "payment_records_id_owner_idx"))
        expected_objects.append(("index", "payment_records_invoice_idx"))
        expected_objects.append(("index", "payment_records_status_idx"))
        expected_objects.append(("index", "expense_records_id_owner_idx"))
        expected_objects.append(("index", "refund_records_id_owner_idx"))
        expected_objects.append(("index", "refund_records_payment_idx"))
        expected_objects.append(("index", "fee_records_id_owner_idx"))
        expected_objects.append(("index", "fee_records_payment_idx"))
    if version >= 30:
        expected_objects.append(("index", "proposal_orders_proposal_idx"))
    if version >= 31:
        expected_objects.extend([
            ("index", "owner_profiles_owner_idx"),
            ("index", "opportunity_sources_id_owner_idx"),
            ("index", "opportunity_sources_src_owner_idx"),
            ("index", "opportunity_sync_runs_id_owner_idx"),
            ("index", "opportunity_sync_runs_src_idx"),
            ("index", "opportunity_analyses_opp_idx"),
            ("index", "product_research_reports_idea_idx"),
            ("index", "product_jobs_id_owner_idx"),
            ("index", "product_jobs_prod_idx"),
            ("index", "marketplace_listings_id_owner_idx"),
            ("index", "marketplace_listings_prod_idx"),
            ("index", "marketing_assets_prod_idx"),
            ("index", "agent_runs_owner_idx"),
        ])
    if version >= 32:
        expected_objects.extend([
            ("index", "opportunities_id_owner_idx"),
            ("index", "opportunity_analyses_id_owner_idx"),
            ("index", "opportunity_links_canonical_idx"),
            ("index", "proposal_workflows_opp_idx"),
        ])
    if version >= 33:
        expected_objects.extend([
            ("index", "chargeback_records_id_owner_idx"),
            ("index", "chargeback_records_payment_idx"),
            ("index", "fx_differences_id_owner_idx"),
            ("index", "fx_differences_payment_idx"),
            ("index", "settlement_recon_details_payment_idx"),
        ])
    if version >= 34:
        expected_objects.extend([
            ("index", "product_specifications_product_idx"),
            ("index", "product_specifications_idea_idx"),
            ("index", "product_spec_revisions_spec_idx"),
            ("index", "product_spec_events_revision_idx"),
            ("index", "product_spec_job_bindings_revision_idx"),
        ])
    if version >= 35:
        expected_objects.extend([
            ("index", "ai_tool_executions_owner_idx"),
            ("index", "ai_tool_executions_approval_idx"),
        ])
    if version >= 36:
        expected_objects.extend([
            ("index", "distribution_approvals_owner_idx"),
            ("index", "deployment_releases_owner_idx"),
            ("index", "deployment_releases_product_idx"),
            ("index", "deployment_events_history_idx"),
        ])
    if version >= 38:
        # The tables themselves are enumerated from _V38_SCHEMA; only explicit
        # indexes need adding to the schema inventory here.
        expected_objects.append(("index", "product_generation_attempts_generation_idx"))
        expected_objects.append(("index", "product_generations_owner_idx"))
        expected_objects.append(("index", "product_generations_spec_idx"))
    if version >= 39:
        expected_objects.extend([
            ("index", "product_lifecycles_owner_state_idx"),
            ("index", "product_lifecycles_idea_idx"),
            ("index", "product_lifecycles_generation_idx"),
            ("index", "product_lifecycle_events_history_idx"),
        ])
    if version >= 40:
        expected_objects.extend([
            ("index", "product_generation_provider_events_history_idx"),
            ("index", "product_generation_provider_events_call_idx"),
        ])
    if version >= 41:
        expected_objects.append(("index", "product_generation_provider_consents_owner_idx"))
    if version >= 29:
        expected_objects.append(("index", "ai_provider_configs_owner_idx"))
        expected_objects.append(("index", "ai_token_usage_owner_idx"))
        expected_objects.append(("index", "settlement_evidence_payment_idx"))
    if version >= 20:
        expected_objects.append(("index", "invoices_id_owner_idx"))
        expected_objects.append(("index", "invoices_number_owner_idx"))
    if [tuple(row) for row in objects] != sorted(expected_objects, key=lambda item: item[1]):
        raise StateStorageError("State database schema is incompatible.")
    if version >= 30:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='proposal_orders_proposal_idx'").fetchone()
        if row is None or row[0] != _V30_PROPOSAL_ORDER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 31:
        for idx_name, idx_sql in (
            ("owner_profiles_owner_idx", _V31_OWNER_PROFILE_IDX),
            ("opportunity_sources_id_owner_idx", _V31_OPP_SOURCES_ID_IDX),
            ("opportunity_sources_src_owner_idx", _V31_OPP_SOURCES_SRC_IDX),
            ("opportunity_sync_runs_id_owner_idx", _V31_OPP_SYNC_ID_IDX),
            ("opportunity_sync_runs_src_idx", _V31_OPP_SYNC_SRC_IDX),
            ("opportunity_analyses_opp_idx", _V31_OPP_ANALYSIS_IDX),
            ("product_research_reports_idea_idx", _V31_PROD_RESEARCH_IDX),
            ("product_jobs_id_owner_idx", _V31_PROD_JOBS_ID_IDX),
            ("product_jobs_prod_idx", _V31_PROD_JOBS_PROD_IDX),
            ("marketplace_listings_id_owner_idx", _V31_MARKETPLACE_ID_IDX),
            ("marketplace_listings_prod_idx", _V31_MARKETPLACE_PROD_IDX),
            ("marketing_assets_prod_idx", _V31_MARKETING_PROD_IDX),
            ("agent_runs_owner_idx", _V31_AGENT_RUNS_IDX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 32:
        for idx_name, idx_sql in (
            ("opportunities_id_owner_idx", _V32_OPP_ID_OWNER_IDX),
            ("opportunity_analyses_id_owner_idx", _V32_OPP_ANALYSIS_ID_OWNER_IDX),
            ("opportunity_links_canonical_idx", _V32_OPP_LINKS_CANON_IDX),
            ("proposal_workflows_opp_idx", _V32_PROP_WORKFLOW_OPP_IDX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 33:
        for idx_name, idx_sql in (
            ("chargeback_records_id_owner_idx", _V33_CHARGEBACK_ID_OWNER_IDX),
            ("chargeback_records_payment_idx", _V33_CHARGEBACK_PAYMENT_IDX),
            ("fx_differences_id_owner_idx", _V33_FX_DIFF_ID_OWNER_IDX),
            ("fx_differences_payment_idx", _V33_FX_DIFF_PAYMENT_IDX),
            ("settlement_recon_details_payment_idx", _V33_SETTLEMENT_DETAIL_PAYMENT_IDX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 34:
        for idx_name, idx_sql in (
            ("product_specifications_product_idx", _V34_SPECIFICATION_PRODUCT_IDX),
            ("product_specifications_idea_idx", _V34_SPECIFICATION_IDEA_IDX),
            ("product_spec_revisions_spec_idx", _V34_SPEC_REVISION_IDX),
            ("product_spec_events_revision_idx", _V34_SPEC_EVENT_REVISION_IDX),
            ("product_spec_job_bindings_revision_idx", _V34_SPEC_JOB_BINDING_REVISION_IDX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 35:
        for idx_name, idx_sql in (
            ("ai_approvals_id_owner_idx", _V35_APPROVAL_INDEX),
            ("ai_tool_executions_owner_idx", _V35_EXECUTION_OWNER_INDEX),
            ("ai_tool_executions_approval_idx", _V35_EXECUTION_APPROVAL_INDEX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 36:
        for idx_name, idx_sql in (
            ("distribution_approvals_owner_idx", _V36_APPROVAL_INDEX),
            ("deployment_releases_owner_idx", _V36_DEPLOYMENT_INDEX),
            ("deployment_releases_product_idx", _V36_DEPLOYMENT_PRODUCT_INDEX),
            ("deployment_events_history_idx", _V36_DEPLOYMENT_EVENTS_INDEX),
        ):
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (idx_name,)).fetchone()
            if row is None or row[0] != idx_sql:
                raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 6:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='order_drafts_id_owner_idx'").fetchone()
        if row is None or row[0] != _V6_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 9:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='invoice_drafts_id_owner_idx'").fetchone()
        if row is None or row[0] != _V9_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 10:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='task_workflows_id_owner_idx'").fetchone()
        if row is None or row[0] != _V10_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 11:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='task_associations_id_owner_idx'").fetchone()
        if row is None or row[0] != _V11_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 16:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='services_id_owner_idx'").fetchone()
        if row is None or row[0] != _V16_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 17:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='products_id_owner_idx'").fetchone()
        if row is None or row[0] != _V17_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 18:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='communications_id_owner_idx'").fetchone()
        if row is None or row[0] != _V18_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='ledger_entries_id_owner_idx'").fetchone()
        if row is None or row[0] != _V18_LEDGER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 19:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customers_id_owner_idx'").fetchone()
        if row is None or row[0] != _V19_CUSTOMER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='followups_id_owner_idx'").fetchone()
        if row is None or row[0] != _V19_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 21:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='payment_provider_orders_id_owner_idx'").fetchone()
        if row is None or row[0] != _V21_PROVIDER_ORDERS_ID_OWNER_IDX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='payment_provider_orders_provider_order_idx'").fetchone()
        if row is None or row[0] != _V21_PROVIDER_ORDERS_PROVIDER_IDX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='payment_provider_events_id_owner_idx'").fetchone()
        if row is None or row[0] != _V21_PROVIDER_EVENTS_ID_IDX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 22:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='ai_approvals_id_owner_idx'").fetchone()
        if row is None or row[0] != _V22_APPROVAL_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 23:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='project_tasks_id_owner_idx'").fetchone()
        if row is None or row[0] != _V23_PROJECT_TASKS_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='task_dependencies_task_idx'").fetchone()
        if row is None or row[0] != _V23_DEPENDS_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='task_execution_logs_task_idx'").fetchone()
        if row is None or row[0] != _V23_LOGS_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 25:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='service_packages_id_owner_idx'").fetchone()
        if row is None or row[0] != _V25_PACKAGE_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='service_requirements_service_idx'").fetchone()
        if row is None or row[0] != _V25_REQUIREMENT_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='service_attachments_service_idx'").fetchone()
        if row is None or row[0] != _V25_ATTACHMENT_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='proposals_id_owner_idx'").fetchone()
        if row is None or row[0] != _V25_PROPOSAL_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_requests_id_owner_idx'").fetchone()
        if row is None or row[0] != _V25_REQUEST_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 26:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_ideas_id_owner_idx'").fetchone()
        if row is None or row[0] != _V26_IDEA_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_validations_product_idx'").fetchone()
        if row is None or row[0] != _V26_VALIDATION_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='market_research_product_idx'").fetchone()
        if row is None or row[0] != _V26_RESEARCH_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='pricing_suggestions_product_idx'").fetchone()
        if row is None or row[0] != _V26_PRICING_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_versions_product_idx'").fetchone()
        if row is None or row[0] != _V26_VERSION_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_files_product_idx'").fetchone()
        if row is None or row[0] != _V26_FILE_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_sales_product_idx'").fetchone()
        if row is None or row[0] != _V26_SALES_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_deliverables_product_idx'").fetchone()
        if row is None or row[0] != _V26_DELIVERABLE_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='product_documentation_product_idx'").fetchone()
        if row is None or row[0] != _V26_DOCS_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 27:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_notes_customer_idx'").fetchone()
        if row is None or row[0] != _V27_NOTE_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_requirements_customer_idx'").fetchone()
        if row is None or row[0] != _V27_REQUIREMENT_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_orders_id_owner_idx'").fetchone()
        if row is None or row[0] != _V27_ORDER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_orders_customer_idx'").fetchone()
        if row is None or row[0] != _V27_ORDER_CUSTOMER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_projects_customer_idx'").fetchone()
        if row is None or row[0] != _V27_PROJECT_CUSTOMER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='customer_projects_task_idx'").fetchone()
        if row is None or row[0] != _V27_PROJECT_TASK_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='crm_communication_approvals_id_owner_idx'").fetchone()
        if row is None or row[0] != _V27_COMM_APPROVAL_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='crm_communication_approvals_comm_idx'").fetchone()
        if row is None or row[0] != _V27_COMM_APPROVAL_COMM_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='crm_outbound_configs_owner_idx'").fetchone()
        if row is None or row[0] != _V27_OUTBOUND_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        if version >= 28:
            for name, sql in [
                ("tax_configs_owner_idx", _V28_TAX_INDEX),
                ("billing_profiles_id_owner_idx", _V28_BILLING_ID_INDEX),
                ("billing_profiles_customer_idx", _V28_BILLING_CUSTOMER_INDEX),
                ("payment_records_id_owner_idx", _V28_PAYMENT_ID_INDEX),
                ("payment_records_invoice_idx", _V28_PAYMENT_INVOICE_INDEX),
                ("payment_records_status_idx", _V28_PAYMENT_STATUS_INDEX),
                ("expense_records_id_owner_idx", _V28_EXPENSE_ID_INDEX),
                ("refund_records_id_owner_idx", _V28_REFUND_ID_INDEX),
                ("refund_records_payment_idx", _V28_REFUND_PAYMENT_INDEX),
                ("fee_records_id_owner_idx", _V28_FEE_ID_INDEX),
                ("fee_records_payment_idx", _V28_FEE_PAYMENT_INDEX),
            ]:
                row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
                if row is None or row[0] != sql:
                    raise StateStorageError("State database schema constraints are incompatible.")
        if version >= 29:
            for name, sql in [
                ("ai_provider_configs_owner_idx", _V29_AI_CONFIG_INDEX),
                ("ai_token_usage_owner_idx", _V29_AI_USAGE_INDEX),
                ("settlement_evidence_payment_idx", _V29_SETTLEMENT_INDEX),
            ]:
                row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
                if row is None or row[0] != sql:
                    raise StateStorageError("State database schema constraints are incompatible.")
    if version >= 20:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='invoices_id_owner_idx'").fetchone()
        if row is None or row[0] != _V20_INVOICE_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name='invoices_number_owner_idx'").fetchone()
        if row is None or row[0] != _V20_INVOICE_NUMBER_INDEX:
            raise StateStorageError("State database schema constraints are incompatible.")
    for table, expected in expected_columns.items():
        columns = conn.execute(f"PRAGMA table_info({table})").fetchall()
        if [(row[1], row[2], row[3], row[5]) for row in columns] != expected:
            raise StateStorageError("State database schema is incompatible.")
    schemas = []
    if version >= 2:
        schemas.append(_V2_SCHEMA)
    if version >= 3:
        schemas.append(_V3_SCHEMA)
    if version >= 4:
        schemas.append(_V4_SCHEMA)
    if version >= 5:
        schemas.append(_V5_SCHEMA)
    if version >= 6:
        schemas.append(_V6_SCHEMA)
    if version >= 7:
        schemas.append(_V7_SCHEMA)
    if version >= 8:
        schemas.append(_V8_SCHEMA)
    if version >= 9:
        schemas.append(_V9_SCHEMA)
    if version >= 10:
        schemas.append(_V10_SCHEMA)
    if version >= 11:
        schemas.append(_V11_SCHEMA)
    if version >= 12:
        schemas.append(_V12_SCHEMA)
    if version >= 13:
        schemas.append(_V13_SCHEMA)
    if version >= 14:
        schemas.append(_V14_SCHEMA)
    if version >= 15:
        schemas.append(_V15_SCHEMA)
    if version >= 16:
        schemas.append(_V16_SCHEMA)
    if version >= 17:
        schemas.append(_V17_SCHEMA)
    if version >= 18:
        schemas.append(_V18_SCHEMA)
    if version >= 19:
        schemas.append(_V19_SCHEMA)
    if version >= 20:
        schemas.append(_V20_SCHEMA)
    if version >= 21:
        schemas.append(_V21_SCHEMA)
    if version >= 22:
        schemas.append(
            {
                "ai_approvals": _V35_APPROVAL_SCHEMA,
                "ai_emergency": _V22_SCHEMA["ai_emergency"],
            }
            if version >= 35
            else _V22_SCHEMA
        )
    if version >= 23:
        schemas.append(_V23_SCHEMA)
    if version >= 24:
        schemas.append(_V24_SCHEMA)
    if version >= 25:
        schemas.append(_V25_SCHEMA)
    if version >= 26:
        schemas.append(_V26_SCHEMA)
    if version >= 27:
        schemas.append(_V27_SCHEMA)
    if version >= 28:
        schemas.append(_V28_SCHEMA)
    if version >= 30:
        schemas.append(_V30_SCHEMA)
    if version >= 31:
        schemas.append(_V31_SCHEMA)
    if version >= 32:
        schemas.append(_V32_SCHEMA)
    if version >= 33:
        schemas.append(_V33_SCHEMA)
    if version >= 34:
        schemas.append(
            {**_V34_SCHEMA, "product_specification_events": _V37_EVENTS_SCHEMA}
            if version >= 37
            else _V34_SCHEMA
        )
    if version >= 35:
        schemas.append(_V35_SCHEMA)
    if version >= 36:
        schemas.append(_V36_SCHEMA)
    if version >= 38:
        schemas.append(_V38_SCHEMA)
    if version >= 39:
        schemas.append(_V39_SCHEMA)
    if version >= 40:
        schemas.append(_V40_SCHEMA)
    if version >= 41:
        schemas.append(_V41_SCHEMA)
    for schema in schemas:
        for name, statement in schema.items():
            # v24 alters project_tasks via ALTER TABLE; sql formatting differs from CREATE literal, so rely on PRAGMA table_info instead
            if version >= 24 and name == "project_tasks":
                continue
            if version >= 24 and name == "project_tasks" and statement == _V23_SCHEMA.get("project_tasks"):
                continue
            # v28 alters invoices/customer_orders via ALTER TABLE; rely on PRAGMA table_info instead
            if version >= 28 and name in ("invoices", "customer_orders"):
                continue
            row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
            if row is None or row[0] != statement:
                raise StateStorageError("State database schema constraints are incompatible.")
    versions = conn.execute("SELECT version FROM state_migrations ORDER BY version").fetchall()
    if [row[0] for row in versions] != list(range(1, version + 1)):
        raise StateStorageError("State migration history is incomplete or unsupported.")
    return version
























































def _check_managed_pairs(conn: sqlite3.Connection, owner=None, queue_id=None, workflow_id=None, association_id=None) -> None:
    """Check managed-parent state combinations, not history authenticity."""
    filters: list[str] = []
    params: list[str] = []
    for col, val in (
        ("m.owner_id", owner),
        ("a.queue_id", queue_id),
        ("a.workflow_id", workflow_id),
        ("m.id", association_id),
    ):
        if val is not None:
            filters.append(f"{col}=?")
            params.append(val)
    where_prefix = (" AND ".join(filters) + " AND ") if filters else ""
    invalid = conn.execute(f"""
        SELECT 1 FROM managed_task_pairs m
        LEFT JOIN task_associations a ON a.id=m.id AND a.owner_id=m.owner_id
        LEFT JOIN task_queue q ON q.id=a.queue_id AND q.owner_id=m.owner_id
        LEFT JOIN task_workflows w ON w.id=a.workflow_id AND w.owner_id=m.owner_id
        LEFT JOIN paired_completions c ON c.id=m.id AND c.owner_id=m.owner_id
        WHERE {where_prefix}(a.id IS NULL OR q.id IS NULL OR w.id IS NULL OR m.created_at!=a.created_at
               OR NOT (
                    (q.status='queued' AND w.status IN ('planned','in_progress','pending_review') AND c.id IS NULL)
                 OR (q.status='leased' AND w.status IN ('in_progress','pending_review') AND c.id IS NULL)
                 OR (q.status='leased' AND w.status='completed' AND c.id IS NOT NULL)
                 OR (q.status='exhausted' AND w.status IN ('in_progress','pending_review','cancelled') AND c.id IS NULL)
                 OR (q.status='cancelled' AND w.status='cancelled' AND c.id IS NULL)
               )) LIMIT 1
    """, tuple(params)).fetchone()
    if invalid is not None:
        raise StateStorageError("Managed pair state is inconsistent.")


def _is_managed_pair(conn: sqlite3.Connection, owner: str, *, queue_id=None, workflow_id=None, association_id=None) -> bool:
    """Check an owned marker; not a defense against direct SQLite access."""
    if _schema_version(conn) < 12:
        return False
    _check_managed_pairs(conn, owner, queue_id, workflow_id, association_id)
    filters: list[str] = []
    params: list[str] = [owner]
    for col, val in (("a.queue_id", queue_id), ("a.workflow_id", workflow_id), ("a.id", association_id)):
        if val is not None:
            filters.append(f"{col}=?")
            params.append(val)
    extra_where = (" AND " + " AND ".join(filters)) if filters else ""
    orphan = conn.execute(f"""
        SELECT 1 FROM task_associations a
        LEFT JOIN managed_task_pairs m ON m.id=a.id AND m.owner_id=a.owner_id
        WHERE a.owner_id=?{extra_where}
          AND m.id IS NULL AND (
              EXISTS (SELECT 1 FROM state_operations o WHERE o.owner_id=a.owner_id
                      AND o.resource_id=a.id AND o.resource_type='managed_task_pair')
              OR EXISTS (SELECT 1 FROM state_audit e WHERE e.actor_id=a.owner_id
                         AND e.resource_id=a.id AND e.resource_type='managed_task_pair')
          ) LIMIT 1
    """, tuple(params)).fetchone()
    if orphan is not None:
        raise StateStorageError("Managed pair marker is unavailable.")
    return conn.execute(f"""
        SELECT 1 FROM managed_task_pairs m JOIN task_associations a
          ON a.id=m.id AND a.owner_id=m.owner_id
        WHERE m.owner_id=?{extra_where} LIMIT 1
    """, tuple(params)).fetchone() is not None


def _check_queue_integrity(conn: sqlite3.Connection, *, owner: str | None = None, record_id: str | None = None) -> None:
    """Reject inconsistent queue/lease metadata; never modify the source.

    SQLite's foreign keys do not enforce attempt history or agreement between
    the two lease expiry values. Scoped checks do not inspect unrelated owners.
    """
    filters: list[str] = []
    params: list[str] = []
    if owner is not None:
        filters.append("t.owner_id=?")
        params.append(owner)
    if record_id is not None:
        filters.append("t.id=?")
        params.append(record_id)
    where_prefix = (" AND ".join(filters) + " AND ") if filters else ""
    bad = conn.execute(f"""
        SELECT t.id FROM task_queue AS t
        WHERE {where_prefix}(
            t.attempts != (SELECT COUNT(*) FROM queue_leases l WHERE l.queue_id=t.id)
            OR t.attempts != COALESCE((SELECT MAX(l.attempt) FROM queue_leases l WHERE l.queue_id=t.id), 0)
            OR EXISTS (SELECT 1 FROM queue_leases l WHERE l.queue_id=t.id AND l.owner_id!=t.owner_id)
            OR (t.status='queued' AND (t.attempts>=t.max_attempts
                OR (t.deadline_at!=0 AND t.available_at>=t.deadline_at)))
            OR (t.status='exhausted' AND t.attempts=0)
            OR (t.status='leased' AND (t.lease_until<=t.updated_at
                OR (t.deadline_at!=0 AND t.lease_until>t.deadline_at)))
            OR (t.status='leased' AND NOT EXISTS (
                SELECT 1 FROM queue_leases l WHERE l.id=t.current_lease_id
                AND l.queue_id=t.id AND l.owner_id=t.owner_id
                AND l.attempt=t.attempts AND l.lease_until=t.lease_until
            ))
        ) LIMIT 1
    """, tuple(params)).fetchone()
    if bad is not None:
        raise StateStorageError("Queue state and lease history are inconsistent.")


# Fixed, versioned internal mappings only: do not interpolate caller input.
_OPERATION_RESULTS = (
    (3, "opportunity_draft", "opportunity_drafts"),
    (4, "task_plan", "task_plans"),
    (5, "order_draft", "order_drafts"),
    (6, "invoice_draft", "invoice_drafts"),
    (7, "task_queue", "task_queue"),
    (7, "queue_lease", "queue_leases"),
    (8, "task_workflow", "task_workflows"),
    (9, "payment_observation", "payment_observations"),
    (10, "task_association", "task_associations"),
    (11, "paired_completion", "paired_completions"),
    (12, "managed_task_pair", "managed_task_pairs"),
    (13, "financial_assertion", "financial_assertions"),
    (14, "sandbox_payment", "sandbox_payments"),
    (15, "opportunity", "opportunities"),
    (16, "service", "services"),
    (16, "portfolio_item", "portfolio_items"),
    (17, "product", "products"),
    (17, "customer", "customers"),
    (18, "communication", "communications"),
    (18, "ledger_entry", "ledger_entries"),
    (19, "followup", "followups"),
    (20, "invoice", "invoices"),
    (21, "provider_order", "payment_provider_orders"),
    (22, "ai_approval", "ai_approvals"),
)


def _check_operation_results(conn: sqlite3.Connection, version: int) -> None:
    """Check known retry results belong to their operation owner, not authenticity.

    Unknown resource types remain outside this check. A valid reference does
    not prove the result matches the original request or that rows are complete.
    """
    for minimum, kind, table in _OPERATION_RESULTS:
        if version < minimum:
            continue
        missing = conn.execute(
            f"SELECT 1 FROM state_operations AS o WHERE o.resource_type=? "
            f"AND NOT EXISTS (SELECT 1 FROM {table} AS r "
            "WHERE r.id=o.resource_id AND r.owner_id=o.owner_id) LIMIT 1", (kind,)
        ).fetchone()
        if missing is not None:
            raise StateStorageError("State operation result is missing or has a different owner.")


def _check_audit_operation_balance(conn: sqlite3.Connection, version: int) -> None:
    """Compare recognized mutations per owner/result, without asserting authenticity.

    A queue claim remembers a lease ID but audits its parent queue ID. Matching
    counts do not prove entries are correct or that entire pairs were retained.
    """
    for minimum, kind, _table in _OPERATION_RESULTS:
        if version < minimum or kind == "queue_lease":
            continue
        lease_rows = ""
        if kind == "task_queue":
            lease_rows = (
                " UNION ALL SELECT o.owner_id, l.queue_id, 1 FROM state_operations o "
                "JOIN queue_leases l ON l.id=o.resource_id AND l.owner_id=o.owner_id "
                "WHERE o.resource_type='queue_lease'"
            )
        mismatch = conn.execute(
            "SELECT 1 FROM ("
            "SELECT owner_id AS owner, resource_id AS ident, 1 AS delta FROM state_operations WHERE resource_type=? "
            "UNION ALL SELECT actor_id, resource_id, -1 FROM state_audit WHERE resource_type=?"
            + lease_rows + ") GROUP BY owner, ident HAVING SUM(delta) != 0 LIMIT 1",
            (kind, kind),
        ).fetchone()
        if mismatch is not None:
            raise StateStorageError("State audit and operation counts are inconsistent.")


# Each supported service writes exactly one creation event for each record.
# Queue leases are checked separately: their audit identifies the parent queue.
_CREATION_EVENTS = (
    (3, "opportunity_drafts", "opportunity_draft", "draft_created"),
    (4, "task_plans", "task_plan", "task_planned"),
    (5, "order_drafts", "order_draft", "order_draft_created"),
    (6, "invoice_drafts", "invoice_draft", "invoice_draft_created"),
    (7, "task_queue", "task_queue", "queue_enqueued"),
    (8, "task_workflows", "task_workflow", "workflow_created"),
    (9, "payment_observations", "payment_observation", "payment_observation_created"),
    (10, "task_associations", "task_association", "task_association_created"),
    (11, "paired_completions", "paired_completion", "paired_completion_created"),
    (12, "managed_task_pairs", "managed_task_pair", "managed_task_pair_created"),
    (13, "financial_assertions", "financial_assertion", "financial_assertion_created"),
    (14, "sandbox_payments", "sandbox_payment", "sandbox_payment_created"),
    (15, "opportunities", "opportunity", "opportunity_created"),
    (16, "services", "service", "service_created"),
    (16, "portfolio_items", "portfolio_item", "portfolio_item_created"),
    (17, "products", "product", "product_created"),
    (17, "customers", "customer", "customer_created"),
    (18, "communications", "communication", "communication_created"),
    (18, "ledger_entries", "ledger_entry", "ledger_entry_created"),
    (19, "followups", "followup", "followup_created"),
    (20, "invoices", "invoice", "invoice_created"),
    (21, "payment_provider_orders", "provider_order", "provider_order_created"),
    (22, "ai_approvals", "ai_approval", "ai_approval_created"),
    (35, "ai_tool_executions", "ai_tool_execution", "ai_tool_execution_started"),
)


def _check_creation_events(conn: sqlite3.Connection, version: int) -> None:
    """Check selected audit history consistency, not authenticity or completeness."""
    for minimum, table, kind, event in _CREATION_EVENTS:
        if version < minimum:
            continue
        missing_or_duplicate = conn.execute(
            f"SELECT 1 FROM {table} AS r LEFT JOIN "
            "(SELECT actor_id, resource_id, COUNT(*) AS n FROM state_audit "
            "WHERE resource_type=? AND event=? GROUP BY actor_id, resource_id) AS a "
            "ON a.actor_id=r.owner_id AND a.resource_id=r.id "
            "WHERE COALESCE(a.n, 0) != 1 LIMIT 1", (kind, event),
        ).fetchone()
        if missing_or_duplicate is not None:
            raise StateStorageError("State record creation audit is inconsistent.")
    if version >= 7:
        inconsistent_leases = conn.execute("""
            SELECT 1 FROM task_queue AS q
            LEFT JOIN (SELECT owner_id, queue_id, COUNT(*) AS n FROM queue_leases
                       GROUP BY owner_id, queue_id) AS l
                ON l.owner_id=q.owner_id AND l.queue_id=q.id
            LEFT JOIN (SELECT actor_id, resource_id, COUNT(*) AS n FROM state_audit
                       WHERE resource_type='task_queue' AND event='queue_leased'
                       GROUP BY actor_id, resource_id) AS a
                ON a.actor_id=q.owner_id AND a.resource_id=q.id
            WHERE COALESCE(l.n, 0) != COALESCE(a.n, 0) LIMIT 1
        """).fetchone()
        if inconsistent_leases is not None:
            raise StateStorageError("Queue lease audit history is inconsistent.")


# These four services have exactly one irreversible transition, with no edits.
# Preserve version-specific semantics if a future service adds transitions.
_TERMINAL_TRANSITIONS = (
    (3, "opportunity_drafts", "opportunity_draft", "draft_created", "draft_archived", "archived"),
    (4, "task_plans", "task_plan", "task_planned", "task_cancelled", "cancelled"),
    (5, "order_drafts", "order_draft", "order_draft_created", "order_draft_cancelled", "cancelled"),
    (6, "invoice_drafts", "invoice_draft", "invoice_draft_created", "invoice_draft_cancelled", "cancelled"),
)


def _check_terminal_transition_events(conn: sqlite3.Connection, version: int) -> None:
    """Check selected one-way status/audit consistency, not authenticity.

    Audit IDs establish insertion order; wall clocks can repeat or move. This
    cannot prove history if record and events are consistently altered together.
    """
    for minimum, table, kind, created, terminal, final_status in _TERMINAL_TRANSITIONS:
        if version < minimum:
            continue
        inconsistent = conn.execute(
            f"SELECT 1 FROM {table} AS r LEFT JOIN ("
            "SELECT actor_id, resource_id, "
            "SUM(CASE WHEN event=? THEN 1 ELSE 0 END) AS n, "
            "MIN(CASE WHEN event=? THEN id END) AS terminal_id, "
            "MIN(CASE WHEN event=? THEN id END) AS creation_id "
            "FROM state_audit WHERE resource_type=? AND event IN (?,?) "
            "GROUP BY actor_id, resource_id) AS a "
            "ON a.actor_id=r.owner_id AND a.resource_id=r.id "
            "WHERE COALESCE(a.n, 0) != CASE WHEN r.status=? THEN 1 ELSE 0 END "
            "OR (r.status=? AND (a.creation_id IS NULL OR a.terminal_id<=a.creation_id)) LIMIT 1",
            (terminal, terminal, created, kind, created, terminal, final_status, final_status),
        ).fetchone()
        if inconsistent is not None:
            raise StateStorageError("State terminal transition audit is inconsistent.")


# Versioned service-event transitions. These are consistency checks only; audit
# events are not authenticated and identical cycles can be erased undetected.
_MULTI_STEP_HISTORIES = (
    (35, "ai_tool_executions", "ai_tool_execution", {
        (None, "ai_tool_execution_started"): "running",
        ("running", "ai_tool_execution_cancel_requested"): "running",
        ("running", "ai_tool_execution_succeeded"): "succeeded",
        ("running", "ai_tool_execution_failed"): "failed",
        ("running", "ai_tool_execution_cancelled"): "cancelled",
        ("running", "ai_tool_execution_timed_out"): "timed_out",
        ("succeeded", "ai_tool_execution_cancel_requested"): "succeeded",
    }),
    (7, "task_queue", "task_queue", {
        (None, "queue_enqueued"): "queued",
        ("queued", "queue_leased"): "leased",
        ("leased", "queue_retry"): "queued",
        ("leased", "queue_recovered"): "queued",
        ("leased", "queue_exhausted"): "exhausted",
        ("queued", "queue_cancelled"): "cancelled",
    }),
    (8, "task_workflows", "task_workflow", {
        (None, "workflow_created"): "planned",
        ("planned", "workflow_started"): "in_progress",
        ("planned", "workflow_cancelled"): "cancelled",
        ("in_progress", "workflow_cancelled"): "cancelled",
        ("pending_review", "workflow_cancelled"): "cancelled",
        ("in_progress", "workflow_submitted"): "pending_review",
        ("pending_review", "workflow_rejected"): "in_progress",
        ("pending_review", "workflow_approved"): "completed",
    }),
    (13, "financial_assertions", "financial_assertion", {  # type: ignore[misc]
        (None, "financial_assertion_created"): "potential",
        ("potential", "financial_assertion_bound"): "potential",
        ("potential", "financial_assertion_quote_asserted"): "quote_asserted",
        ("quote_asserted", "financial_assertion_contract_asserted"): "contract_asserted",
        ("contract_asserted", "financial_assertion_invoice_asserted"): "invoice_asserted",
        ("invoice_asserted", "financial_assertion_initiated_asserted"): "initiated_asserted",
        **{(stage, "financial_assertion_withdrawn"): "withdrawn" for stage in (
            "potential", "quote_asserted", "contract_asserted", "invoice_asserted", "initiated_asserted")},
    }),
    (9, "payment_observations", "payment_observation", {
        (None, "payment_observation_created"): "unverified",
        ("unverified", "payment_observation_flag"): "flagged",
        ("flagged", "payment_observation_unflag"): "unverified",
        ("unverified", "payment_observation_discard"): "discarded",
        ("flagged", "payment_observation_discard"): "discarded",
    }),
    (15, "opportunities", "opportunity", {
        (None, "opportunity_created"): "discovered",
        ("discovered", "opportunity_vetted"): "vetted",
        ("discovered", "opportunity_dismissed"): "dismissed",
        ("discovered", "opportunity_archived"): "archived",
        ("vetted", "opportunity_pursuing"): "pursuing",
        ("vetted", "opportunity_dismissed"): "dismissed",
        ("vetted", "opportunity_archived"): "archived",
        ("pursuing", "opportunity_archived"): "archived",
        ("pursuing", "opportunity_dismissed"): "dismissed",
    }),
    (16, "services", "service", {
        (None, "service_created"): "draft",
        ("draft", "service_published"): "published",
        ("draft", "service_archived"): "archived",
        ("published", "service_archived"): "archived",
    }),
    (17, "products", "product", {
        (None, "product_created"): "draft",
        ("draft", "product_published"): "published",
        ("draft", "product_archived"): "archived",
        ("published", "product_archived"): "archived",
    }),
    (17, "customers", "customer", {
        (None, "customer_created"): "lead",
        ("lead", "customer_contacted"): "contacted",
        ("lead", "customer_rejected"): "rejected",
        ("contacted", "customer_converted"): "converted",
        ("contacted", "customer_rejected"): "rejected",
    }),
    (18, "communications", "communication", {
        (None, "communication_created"): "draft",
        ("draft", "communication_sent"): "sent",
        ("draft", "communication_archived"): "archived",
        ("sent", "communication_archived"): "archived",
    }),
    (19, "followups", "followup", {
        (None, "followup_created"): "pending",
        ("pending", "followup_completed"): "completed",
        ("pending", "followup_cancelled"): "cancelled",
    }),
    (20, "invoices", "invoice", {
        (None, "invoice_created"): "draft",
        ("draft", "invoice_issued"): "issued",
        ("draft", "invoice_voided"): "void",
        ("issued", "invoice_paid"): "paid",
        ("issued", "invoice_overdue"): "overdue",
        ("issued", "invoice_voided"): "void",
        ("overdue", "invoice_paid"): "paid",
        ("overdue", "invoice_voided"): "void",
    }),
    (21, "payment_provider_orders", "provider_order", {
        (None, "provider_order_created"): "created",
        ("created", "provider_order_authorized"): "authorized",
        ("created", "provider_order_failed"): "failed",
        ("authorized", "provider_order_captured"): "captured",
        ("authorized", "provider_order_failed"): "failed",
        ("captured", "provider_order_settled"): "settled",
        ("captured", "provider_order_refunded"): "refunded",
        ("settled", "provider_order_refunded"): "refunded",
        ("captured", "provider_order_failed"): "failed",
    }),
    (22, "ai_approvals", "ai_approval", {
        (None, "ai_approval_created"): "pending",
        ("pending", "ai_approval_approved"): "approved",
        ("pending", "ai_approval_rejected"): "rejected",
        ("pending", "ai_approval_expired"): "expired",
        ("pending", "ai_approval_revoked"): "revoked",
        ("approved", "ai_approval_revoked"): "revoked",
    }),
)


def _check_multistep_histories(conn: sqlite3.Connection, version: int) -> None:
    """Replay recognized event sequences in insertion order, not wall time.

    This checks every owner's records at snapshot/migration checkpoints. It
    does not authenticate events, verify request hashes, or detect erased cycles.
    The fixed table names and transition maps must change with future schemas.
    """
    for minimum, table, kind, transitions in _MULTI_STEP_HISTORIES:
        if version < minimum:
            continue
        status_column = "stage" if table == "financial_assertions" else "status"
        rows = conn.execute(
            f"SELECT r.id, r.{status_column}, a.event FROM {table} AS r "
            "LEFT JOIN state_audit AS a ON a.actor_id=r.owner_id AND a.resource_id=r.id "
            "AND a.resource_type=? ORDER BY r.id, a.id", (kind,),
        )
        previous_id, expected_status, replayed = None, None, None
        for ident, status, event in rows:
            if ident != previous_id:
                if previous_id is not None and replayed != expected_status:
                    raise StateStorageError("State transition history is inconsistent.")
                previous_id, expected_status, replayed = ident, status, None
            step = (replayed, event)
            if step not in transitions:
                raise StateStorageError("State transition history is inconsistent.")
            replayed = transitions[step]
        if previous_id is not None and replayed != expected_status:
            raise StateStorageError("State transition history is inconsistent.")


def _check_proposed_amount_snapshots(conn: sqlite3.Connection, version: int) -> None:
    """Compare immutable draft snapshots; these are not financial evidence.

    Current services cannot edit draft amounts. If that changes, snapshot
    semantics and this version-aware check must be redesigned together.
    Parent status is intentionally independent and does not cascade.
    """
    if version >= 6:
        bad_invoice = conn.execute("""
            SELECT 1 FROM invoice_drafts i JOIN order_drafts o
            ON o.id=i.order_id AND o.owner_id=i.owner_id
            WHERE i.proposed_amount_paise != o.proposed_amount_paise OR i.currency != o.currency
            LIMIT 1
        """).fetchone()
        if bad_invoice is not None:
            raise StateStorageError("Invoice draft amount snapshot is inconsistent.")
    if version >= 9:
        bad_observation = conn.execute("""
            SELECT 1 FROM payment_observations p JOIN invoice_drafts i
            ON i.id=p.invoice_id AND i.owner_id=p.owner_id
            WHERE p.proposed_amount_paise != i.proposed_amount_paise OR p.currency != i.currency
            LIMIT 1
        """).fetchone()
        if bad_observation is not None:
            raise StateStorageError("Unverified placeholder amount snapshot is inconsistent.")


def _check_paired_completions(conn: sqlite3.Connection, owner=None, queue_id=None) -> None:
    """Check local completion relationships, not actual work or audit authenticity."""
    filters: list[str] = []
    params: list[str] = []
    if owner is not None:
        filters.append("c.owner_id=?")
        params.append(owner)
    if queue_id is not None:
        filters.append("c.queue_id=?")
        params.append(queue_id)
    where_prefix = (" AND ".join(filters) + " AND ") if filters else ""
    bad = conn.execute(f"""
        SELECT 1 FROM paired_completions c
        LEFT JOIN task_associations a ON a.id=c.id AND a.owner_id=c.owner_id
        LEFT JOIN task_queue q ON q.id=c.queue_id AND q.owner_id=c.owner_id
        LEFT JOIN task_workflows w ON w.id=c.workflow_id AND w.owner_id=c.owner_id
        LEFT JOIN queue_leases l ON l.id=c.lease_id AND l.queue_id=c.queue_id AND l.owner_id=c.owner_id
        WHERE {where_prefix}(a.id IS NULL OR q.id IS NULL OR w.id IS NULL OR l.id IS NULL
               OR a.queue_id!=c.queue_id OR a.workflow_id!=c.workflow_id
               OR q.status!='leased' OR q.current_lease_id!=c.lease_id
               OR w.status!='completed' OR w.updated_at!=c.created_at
               OR c.created_at>=l.lease_until) LIMIT 1
    """, tuple(params)).fetchone()
    if bad is not None:
        raise StateStorageError("Paired completion state is inconsistent.")


def _has_paired_completion(conn: sqlite3.Connection, owner: str, queue_id: str) -> bool:
    """Validate the requested v11 queue completion before treating it as closed."""
    if _schema_version(conn) < 11:
        return False
    _check_paired_completions(conn, owner, queue_id)
    return conn.execute("SELECT 1 FROM paired_completions WHERE owner_id=? AND queue_id=?", (owner, queue_id)).fetchone() is not None


def _financial_assertion_request(action: str, values: list) -> bytes:
    value = json.dumps(values, ensure_ascii=True, separators=(",", ":"))
    payload = json.dumps([action, value], ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).digest()


def _check_financial_assertion_binding(conn: sqlite3.Connection, owner: str, ident: str, title: str, amount: int) -> None:
    """Detect selected mismatches, not coordinated database forgery."""
    creation = _financial_assertion_request("financial_assertion_create", [title, amount, "INR"])
    keys = conn.execute("SELECT operation_key FROM state_operations WHERE owner_id=? AND resource_type='financial_assertion' "
                        "AND resource_id=? AND request_hash=? LIMIT 2", (owner, ident, creation)).fetchall()
    if len(keys) != 1:
        raise StateStorageError("Financial assertion creation binding is inconsistent.")
    binding = _financial_assertion_request("financial_assertion_create_binding", [keys[0][0], ident, title, amount])
    bound = conn.execute("SELECT count(*) FROM state_operations WHERE owner_id=? AND resource_type='financial_assertion' "
                         "AND resource_id=? AND request_hash=?", (owner, ident, binding)).fetchone()[0]
    events = conn.execute("SELECT count(*) FROM state_audit WHERE actor_id=? AND resource_type='financial_assertion' "
                          "AND resource_id=? AND event='financial_assertion_bound'", (owner, ident)).fetchone()[0]
    if bound != 1 or events != 1:
        raise StateStorageError("Financial assertion creation binding is inconsistent.")


_SANDBOX_TRANSITIONS = {
    ("sandbox_awaiting", "confirmation"): "sandbox_confirmed",
    ("sandbox_awaiting", "failure"): "sandbox_failed",
    ("sandbox_confirmed", "settlement"): "sandbox_settled",
    ("sandbox_settled", "refund"): "sandbox_refunded",
}


def _check_sandbox_payment_integrity(conn: sqlite3.Connection, owner=None, ident=None) -> None:
    """Check selected synthetic journal links, not signatures or authenticity."""
    filters: list[str] = []
    params: list[str] = []
    if owner is not None:
        filters.append("owner_id=?")
        params.append(owner)
    if ident is not None:
        filters.append("id=?")
        params.append(ident)
    where_clause = (" WHERE " + " AND ".join(filters)) if filters else ""
    payments = conn.execute(
        f"SELECT id,owner_id,amount_paise,key_fingerprint,stage,sequence FROM sandbox_payments{where_clause}",
        tuple(params),
    ).fetchall()
    for payment_id, actor, amount, fingerprint, stage, sequence in payments:
        created = _financial_assertion_request("sandbox_payment_create", [amount, fingerprint.hex()])
        keys = conn.execute("SELECT operation_key FROM state_operations WHERE owner_id=? AND resource_type='sandbox_payment' "
                            "AND resource_id=? AND request_hash=? LIMIT 2", (actor, payment_id, created)).fetchall()
        if len(keys) != 1:
            raise StateStorageError("Synthetic payment creation is inconsistent.")
        binding = _financial_assertion_request("sandbox_payment_binding", [keys[0][0], payment_id, amount, fingerprint.hex()])
        if conn.execute("SELECT count(*) FROM state_operations WHERE owner_id=? AND resource_type='sandbox_payment' "
                        "AND resource_id=? AND request_hash=?", (actor, payment_id, binding)).fetchone()[0] != 1:
            raise StateStorageError("Synthetic payment binding is inconsistent.")
        events = conn.execute("SELECT event_id,event_type,sequence,body_hash FROM sandbox_payment_events "
                              "WHERE owner_id=? AND payment_id=? ORDER BY sequence", (actor, payment_id)).fetchall()
        audits = [r[0] for r in conn.execute("SELECT event FROM state_audit WHERE actor_id=? AND resource_type='sandbox_payment' "
                                             "AND resource_id=? ORDER BY id", (actor, payment_id))]
        expected = ["sandbox_payment_created", "sandbox_payment_bound"]
        state = "sandbox_awaiting"
        for index, (event_id, kind, seq, digest) in enumerate(events, 1):
            state = _SANDBOX_TRANSITIONS.get((state, kind))  # type: ignore[assignment]
            if state is None or seq != index:
                raise StateStorageError("Synthetic payment event history is inconsistent.")
            request = _financial_assertion_request("sandbox_payment_event", [payment_id, event_id, digest.hex()])
            if conn.execute("SELECT count(*) FROM state_operations WHERE owner_id=? AND resource_type='sandbox_payment' "
                            "AND resource_id=? AND request_hash=?", (actor, payment_id, request)).fetchone()[0] != 1:
                raise StateStorageError("Synthetic payment event operation is inconsistent.")
            expected.append("sandbox_payment_" + kind)
        count = conn.execute("SELECT count(*) FROM state_operations WHERE owner_id=? AND resource_type='sandbox_payment' "
                             "AND resource_id=?", (actor, payment_id)).fetchone()[0]
        if sequence != len(events) or state != stage or audits != expected or count != len(expected):
            raise StateStorageError("Synthetic payment event history is inconsistent.")


def _check_invoice_withdraw_binding(conn: sqlite3.Connection, owner: str, ident: str) -> None:
    """Check selected local withdrawal operation/audit bindings, not authenticity."""
    payload = json.dumps(["financial_invoice_withdraw", ident], ensure_ascii=True, separators=(",", ":")).encode("ascii")
    digest = hashlib.sha256(payload).digest()
    operation_count = conn.execute(
        "SELECT count(*) FROM state_operations WHERE owner_id=? AND resource_type='invoice_draft' "
        "AND resource_id=? AND request_hash=?", (owner, ident, digest)).fetchone()[0]
    audit_count = conn.execute(
        "SELECT count(*) FROM state_audit WHERE actor_id=? AND resource_type='invoice_draft' "
        "AND resource_id=? AND event='financial_invoice_withdrawn'", (owner, ident)).fetchone()[0]
    if operation_count != audit_count or audit_count > 1:
        raise StateStorageError("Invoice draft withdrawal binding is inconsistent.")


def _check_product_specification_integrity(conn: sqlite3.Connection) -> None:
    """Check revision hashes, current pointers, event bindings and build approvals."""
    from .product_specification_model import legacy_revision_hash, revision_hash

    for row in conn.execute(
        "SELECT id,owner_id,current_revision_number FROM product_specifications ORDER BY id"
    ):
        specification_id, owner_id, current_number = row
        revisions = conn.execute(
            "SELECT id,revision_number,schema_version,content_json,provenance_json,locked_fields_json,generation_json,content_hash "
            "FROM product_specification_revisions WHERE specification_id=? AND owner_id=? ORDER BY revision_number",
            (specification_id, owner_id),
        ).fetchall()
        if len(revisions) != current_number or [item[1] for item in revisions] != list(range(1, current_number + 1)):
            raise StateStorageError("Product specification revision history is inconsistent.")
        for revision in revisions:
            revision_id, revision_number, schema_version, content_json, provenance_json, locked_json, generation_json, stored_hash = revision
            try:
                content = json.loads(content_json)
                provenance = json.loads(provenance_json)
                locked_fields = json.loads(locked_json)
                generation = json.loads(generation_json)
                if not isinstance(content, dict) or not isinstance(provenance, dict) or not isinstance(locked_fields, list) or not isinstance(generation, dict):
                    raise ValueError("invalid revision payload")
                calculated = revision_hash(
                    content,
                    provenance,
                    locked_fields,
                    schema_version=schema_version,
                    generation=generation,
                )
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise StateStorageError("Product specification revision payload is invalid.") from exc
            if calculated != stored_hash and legacy_revision_hash(
                content,
                provenance,
                locked_fields,
                schema_version=schema_version,
            ) != stored_hash:
                raise StateStorageError("Product specification revision hash is inconsistent.")
            if revision_number == current_number and not revision_id:
                raise StateStorageError("Product specification current revision is missing.")

    invalid_events = conn.execute(
        "SELECT 1 FROM product_specification_events e "
        "JOIN product_specification_revisions r ON r.id=e.revision_id AND r.owner_id=e.owner_id AND r.specification_id=e.specification_id "
        "WHERE e.content_hash!=r.content_hash LIMIT 1"
    ).fetchone()
    if invalid_events is not None:
        raise StateStorageError("Product specification event hash is inconsistent.")

    invalid_bindings = conn.execute(
        "SELECT 1 FROM product_specification_job_bindings b "
        "JOIN product_specifications s ON s.id=b.specification_id AND s.owner_id=b.owner_id "
        "JOIN product_specification_revisions r ON r.id=b.revision_id AND r.owner_id=b.owner_id AND r.specification_id=b.specification_id "
        "JOIN product_jobs j ON j.id=b.job_id AND j.owner_id=b.owner_id "
        "WHERE b.revision_hash!=r.content_hash OR j.product_type!=s.product_type "
        "OR s.product_id IS NULL OR j.product_id!=s.product_id "
        "OR NOT EXISTS (SELECT 1 FROM product_specification_events e WHERE e.owner_id=b.owner_id "
        "AND e.specification_id=b.specification_id AND e.revision_id=b.revision_id "
        "AND e.event_type='revision_approved' AND e.content_hash=b.revision_hash) LIMIT 1"
    ).fetchone()
    if invalid_bindings is not None:
        raise StateStorageError("Product specification factory binding is inconsistent.")


def _check_ai_tool_execution_integrity(conn: sqlite3.Connection) -> None:
    """Validate execution status/result/audit consistency, not audit authenticity."""
    rows = conn.execute(
        "SELECT id,owner_id,tool_name,args_json,operation_key,request_hash,status,started_at,"
        "finished_at,result_json,error_code,error_message "
        "FROM ai_tool_executions"
    )
    for (ident, owner_id, tool_name, args_json, operation_key, request_hash, status,
         started_at, finished_at, result_json, error_code, error_message) in rows:
        try:
            args = json.loads(args_json)
            canonical_args = json.dumps(
                args, ensure_ascii=True, separators=(",", ":"), sort_keys=True, allow_nan=False
            )
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise StateStorageError("AI tool execution arguments are invalid.") from exc
        if not isinstance(args, dict) or canonical_args != args_json:
            raise StateStorageError("AI tool execution arguments are inconsistent.")
        request_value = json.dumps(
            [tool_name, canonical_args, None], ensure_ascii=True, separators=(",", ":")
        )
        request_payload = json.dumps(
            ["ai_tool_execution", request_value], ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        expected_hash = hashlib.sha256(request_payload).digest()
        if expected_hash != request_hash:
            raise StateStorageError("AI tool execution request binding is inconsistent.")
        operation = conn.execute(
            "SELECT request_hash,resource_type,resource_id FROM state_operations "
            "WHERE owner_id=? AND operation_key=?",
            (owner_id, operation_key),
        ).fetchone()
        # Early v35 development snapshots did not yet write the shared operation
        # record; execute() repairs those rows on a same-key replay. If present,
        # the record must exactly match the execution, not just its ID.
        if operation is not None and (
            operation["resource_type"] != "ai_tool_execution"
            or operation["resource_id"] != ident
            or operation["request_hash"] != expected_hash
        ):
            raise StateStorageError("AI tool execution operation binding is inconsistent.")
        if status == "running":
            if finished_at is not None or result_json is not None or error_code or error_message:
                raise StateStorageError("AI tool execution state is inconsistent.")
        else:
            if finished_at is None or finished_at < started_at or result_json is None:
                raise StateStorageError("AI tool execution result is inconsistent.")
            try:
                result = json.loads(result_json)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise StateStorageError("AI tool execution result is invalid.") from exc
            if not isinstance(result, dict) or result.get("status") != status:
                raise StateStorageError("AI tool execution result is inconsistent.")
            stored_error = result.get("error")
            if status in {"failed", "timed_out"}:
                if (
                    not error_code
                    or not error_message
                    or not isinstance(stored_error, dict)
                    or stored_error.get("code") != error_code
                    or stored_error.get("message") != error_message
                ):
                    raise StateStorageError("AI tool execution failure details are inconsistent.")
            elif error_code or error_message or stored_error is not None:
                raise StateStorageError("AI tool execution has unexpected failure details.")
        audit_count = conn.execute(
            "SELECT COUNT(*) FROM state_audit WHERE actor_id=? AND resource_type='ai_tool_execution' "
            "AND resource_id=? AND event='ai_tool_execution_started'",
            (owner_id, ident),
        ).fetchone()[0]
        cancel_count = conn.execute(
            "SELECT COUNT(*) FROM state_audit WHERE actor_id=? AND resource_type='ai_tool_execution' "
            "AND resource_id=? AND event='ai_tool_execution_cancel_requested'",
            (owner_id, ident),
        ).fetchone()[0]
        if audit_count != 1 or cancel_count != int(
            conn.execute(
                "SELECT cancel_requested FROM ai_tool_executions WHERE id=? AND owner_id=?",
                (ident, owner_id),
            ).fetchone()[0]
        ):
            raise StateStorageError("AI tool execution audit is inconsistent.")
    cancellations = conn.execute(
        "SELECT owner_id,request_hash,resource_id FROM state_operations "
        "WHERE resource_type='ai_tool_execution_cancel'"
    )
    for owner_id, request_hash, execution_id in cancellations:
        request_value = json.dumps([execution_id], ensure_ascii=True, separators=(",", ":"))
        request_payload = json.dumps(
            ["ai_tool_execution_cancel", request_value], ensure_ascii=True, separators=(",", ":")
        ).encode("ascii")
        if hashlib.sha256(request_payload).digest() != request_hash:
            raise StateStorageError("AI tool cancellation request binding is inconsistent.")
        if conn.execute(
            "SELECT 1 FROM ai_tool_executions WHERE id=? AND owner_id=?",
            (execution_id, owner_id),
        ).fetchone() is None:
            raise StateStorageError("AI tool cancellation target is unavailable.")


def _check_distribution_integrity(conn: sqlite3.Connection) -> None:
    """Check safe deployment snapshots, approval targets, and provider-verified states."""
    approval_rows = conn.execute(
        "SELECT id,owner_id,target_type,target_id,action,status,request_hash,consumed_at "
        "FROM distribution_approvals"
    )
    for ident, owner, target_type, target_id, action, status, request_hash, consumed_at in approval_rows:
        if not isinstance(request_hash, bytes) or len(request_hash) != 32:
            raise StateStorageError("Distribution approval request binding is invalid.")
        if (target_type, action) == ("deployment_release", "marketplace_publish"):
            raise StateStorageError("Distribution approval target/action binding is invalid.")
        if target_type == "deployment_release":
            target = conn.execute(
                "SELECT action,approval_id FROM deployment_releases WHERE id=? AND owner_id=?",
                (target_id, owner),
            ).fetchone()
            if target is None or target["approval_id"] != ident:
                raise StateStorageError("Deployment approval target binding is inconsistent.")
            expected_action = "deployment_rollback" if target["action"] == "rollback" else "deployment_publish"
            if action != expected_action:
                raise StateStorageError("Deployment approval action does not match its target.")
        elif target_type == "marketplace_listing":
            target = conn.execute(
                "SELECT approval_id FROM marketplace_listings WHERE id=? AND owner_id=?",
                (target_id, owner),
            ).fetchone()
            if target is None or action != "marketplace_publish":
                raise StateStorageError("Marketplace approval target binding is inconsistent.")
            # Older consumed approvals remain immutable audit history after a
            # listing is re-approved for changed content or a new package.
            if target["approval_id"] == ident and status != "consumed":
                raise StateStorageError("Current marketplace approval is not consumed.")
        else:
            raise StateStorageError("Distribution approval target type is invalid.")
        if status == "consumed" and consumed_at is None:
            raise StateStorageError("Consumed distribution approval is missing its timestamp.")
        if status != "consumed" and consumed_at is not None:
            raise StateStorageError("Unused distribution approval has a consumed timestamp.")

    for listing in conn.execute(
        "SELECT id,owner_id,approval_id FROM marketplace_listings WHERE approval_id<>''"
    ):
        approval_id = listing["approval_id"]
        approval = conn.execute(
            "SELECT target_id,target_type,action,status,consumed_at FROM distribution_approvals "
            "WHERE id=? AND owner_id=?",
            (approval_id, listing["owner_id"]),
        ).fetchone()
        if approval is None:
            has_v36_history = conn.execute(
                "SELECT 1 FROM distribution_approvals WHERE owner_id=? "
                "AND target_type='marketplace_listing' AND target_id=? LIMIT 1",
                (listing["owner_id"], listing["id"]),
            ).fetchone()
            if has_v36_history is None:
                # Preserve an unbound pre-v36 legacy marker, but never treat it
                # as evidence of a distribution approval.
                continue
            raise StateStorageError("Current marketplace approval is missing from distribution history.")
        if (
            approval["target_id"] != listing["id"]
            or approval["target_type"] != "marketplace_listing"
            or approval["action"] != "marketplace_publish"
            or approval["status"] != "consumed"
            or approval["consumed_at"] is None
        ):
            raise StateStorageError("Current marketplace approval is not bound to its listing.")

    for row in conn.execute("SELECT * FROM deployment_releases"):
        try:
            public_env = json.loads(row["public_env_json"])
            secret_env = json.loads(row["secret_env_json"])
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise StateStorageError("Deployment environment-name snapshot is invalid.") from exc
        valid_name = re.compile(r"[A-Z_][A-Z0-9_]{0,63}\Z")
        if (
            not isinstance(public_env, list)
            or not isinstance(secret_env, list)
            or any(not isinstance(name, str) or valid_name.fullmatch(name) is None for name in public_env + secret_env)
            or len(set(public_env)) != len(public_env)
            or len(set(secret_env)) != len(secret_env)
            or set(public_env) & set(secret_env)
        ):
            raise StateStorageError("Deployment environment snapshot contains values or invalid names.")
        if row["action"] == "rollback" and not row["rollback_of"]:
            raise StateStorageError("Deployment rollback is missing its target release.")
        if row["action"] == "deploy" and row["rollback_of"] is not None:
            raise StateStorageError("Deployment action has an unexpected rollback target.")
        if row["target"] == "preview":
            if row["status"] != "local_preview_only" or row["verification"] != "local_only":
                raise StateStorageError("Local preview cannot be represented as a remote deployment.")
        elif row["verification"] == "local_only":
            raise StateStorageError("Only preview records may use local-only verification.")
        if row["status"] in {"manual_export_ready", "manual_rollback_ready"}:
            if not row["export_ref"] or row["verification"] != "manual_export_ready":
                raise StateStorageError("Manual deployment export status is inconsistent.")
            if row["external_deployment_id"] or row["external_transaction_id"]:
                raise StateStorageError("A manual export cannot contain provider-confirmed identifiers.")
        if row["status"] == "provider_confirmed":
            if (
                row["verification"] != "provider_confirmed"
                or not row["external_deployment_id"]
                or not row["deployment_url"].startswith("https://")
            ):
                raise StateStorageError("Provider-confirmed deployment is missing verified provider evidence.")
        if (row["target"] == "production" or row["action"] == "rollback") and row["status"] != "awaiting_approval":
            if not row["approval_id"]:
                raise StateStorageError("Production deployment or rollback is missing owner approval.")
        if row["approval_id"]:
            approval = conn.execute(
                "SELECT request_hash,target_id,target_type,action,status,expires_at,consumed_at FROM distribution_approvals "
                "WHERE id=? AND owner_id=?",
                (row["approval_id"], row["owner_id"]),
            ).fetchone()
            expected_action = "deployment_rollback" if row["action"] == "rollback" else "deployment_publish"
            approval_payload = json.dumps(
                ["distribution_approval", expected_action, row["id"], bytes(row["request_hash"]).hex()],
                ensure_ascii=True,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("ascii")
            expected_approval_hash = hashlib.sha256(approval_payload).digest()
            if (
                approval is None
                or approval["target_id"] != row["id"]
                or approval["target_type"] != "deployment_release"
                or approval["action"] != expected_action
                or approval["status"] != "consumed"
                or approval["consumed_at"] is None
                or not hmac.compare_digest(bytes(approval["request_hash"]), expected_approval_hash)
            ):
                raise StateStorageError("Deployment approval is not bound to this release.")
        if row["health_status"] in {"passed", "failed"} and row["health_checked_at"] is None:
            raise StateStorageError("Deployment health result is missing its timestamp.")


def _check_product_lifecycle_integrity(conn: sqlite3.Connection) -> None:
    """Replay the append-only lifecycle ledger and compare it with its snapshot."""
    rows = conn.execute(
        "SELECT id,owner_id,state,version,repair_attempts,max_repair_attempts,"
        "specification_id,revision_id,revision_hash,fit_evaluation_hash,generation_id,"
        "factory_job_id,artifact_sha256 FROM product_lifecycles ORDER BY id"
    ).fetchall()
    revision_states = {
        "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED",
        "GENERATING", "BUILT", "TESTED", "REPAIRING", "PREVIEW_READY",
        "OWNER_RELEASE_APPROVED",
    }
    generation_states = {
        "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "REPAIRING",
        "PREVIEW_READY", "OWNER_RELEASE_APPROVED",
    }
    artifact_states = {
        "BUILT", "TESTED", "REPAIRING", "PREVIEW_READY", "OWNER_RELEASE_APPROVED",
    }
    for lifecycle in rows:
        events = conn.execute(
            "SELECT owner_id,lifecycle_id,sequence,from_state,to_state,repair_number,"
            "revision_id,revision_hash,artifact_sha256 "
            "FROM product_lifecycle_events WHERE lifecycle_id=? ORDER BY sequence",
            (lifecycle["id"],),
        ).fetchall()
        if len(events) != int(lifecycle["version"]):
            raise StateStorageError("Product lifecycle version does not match its event history.")
        previous: str | None = None
        repairs = 0
        bound_revision: tuple[str, str] | None = None
        artifact_hash: str | None = None
        for expected_sequence, event in enumerate(events, start=1):
            target = str(event["to_state"])
            if (
                event["owner_id"] != lifecycle["owner_id"]
                or event["lifecycle_id"] != lifecycle["id"]
                or int(event["sequence"]) != expected_sequence
                or event["from_state"] != previous
                or target not in _PRODUCT_LIFECYCLE_STATES
                or not _lifecycle_transition_allowed(previous, target)
            ):
                raise StateStorageError("Product lifecycle event history is invalid.")
            if target in revision_states:
                revision_pair = (str(event["revision_id"] or ""), str(event["revision_hash"] or ""))
                if not revision_pair[0] or not revision_pair[1]:
                    raise StateStorageError("Product lifecycle event is missing its revision binding.")
                if bound_revision is not None and bound_revision != revision_pair:
                    raise StateStorageError("Product lifecycle revision binding changed mid-flow.")
                bound_revision = revision_pair
            elif target in {"REJECTED", "FAILED", "CANCELLED"} and bound_revision is not None:
                revision_pair = (str(event["revision_id"] or ""), str(event["revision_hash"] or ""))
                if revision_pair != bound_revision:
                    raise StateStorageError("Product lifecycle terminal event changed its revision binding.")
            elif event["revision_id"] is not None or event["revision_hash"] is not None:
                raise StateStorageError("Product lifecycle event has an unexpected revision binding.")
            if target == "REPAIRING":
                repairs += 1
                if int(event["repair_number"] or 0) != repairs:
                    raise StateStorageError("Product lifecycle repair history is inconsistent.")
            elif event["repair_number"] is not None:
                raise StateStorageError("Product lifecycle event has an unexpected repair number.")
            if event["artifact_sha256"] is not None:
                artifact_hash = str(event["artifact_sha256"])
            if target in artifact_states and artifact_hash is None:
                raise StateStorageError("Product lifecycle artifact evidence is missing.")
            previous = target
        if previous != lifecycle["state"] or repairs != int(lifecycle["repair_attempts"]):
            raise StateStorageError("Product lifecycle snapshot does not match its event history.")
        if int(lifecycle["repair_attempts"]) > int(lifecycle["max_repair_attempts"]):
            raise StateStorageError("Product lifecycle repair limit was exceeded.")
        snapshot_revision = None
        if lifecycle["revision_id"] is not None and lifecycle["revision_hash"] is not None:
            snapshot_revision = (str(lifecycle["revision_id"]), str(lifecycle["revision_hash"]))
        if snapshot_revision != bound_revision:
            raise StateStorageError("Product lifecycle snapshot revision does not match its event history.")
        if (str(lifecycle["artifact_sha256"]) if lifecycle["artifact_sha256"] is not None else None) != artifact_hash:
            raise StateStorageError("Product lifecycle artifact snapshot does not match its event history.")
        if lifecycle["state"] in {
            "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED", "GENERATING",
            "BUILT", "TESTED", "REPAIRING", "PREVIEW_READY", "OWNER_RELEASE_APPROVED",
        } and not lifecycle["fit_evaluation_hash"]:
            raise StateStorageError("Product lifecycle is missing its fit-evaluation binding.")
        if lifecycle["state"] in generation_states and not (
            lifecycle["generation_id"] or lifecycle["factory_job_id"]
        ):
            raise StateStorageError("Product lifecycle is missing its generation job binding.")
        if lifecycle["factory_job_id"] and lifecycle["generation_id"]:
            raise StateStorageError("Product lifecycle has conflicting generation job bindings.")
        if lifecycle["state"] == "OWNER_RELEASE_APPROVED" and not lifecycle["artifact_sha256"]:
            raise StateStorageError("Product lifecycle release approval is missing its artifact hash.")


def _check_provider_consent_integrity(conn: sqlite3.Connection) -> None:
    bad = conn.execute(
        "SELECT c.id FROM product_generation_provider_consents c "
        "LEFT JOIN product_generations g ON g.id=c.generation_id "
        "WHERE g.id IS NULL OR g.owner_id<>c.owner_id OR g.revision_id<>c.revision_id "
        "OR g.revision_hash<>c.revision_hash OR g.provider<>c.provider OR g.model<>c.model "
        "OR g.generation_mode<>c.mode LIMIT 1"
    ).fetchone()
    if bad is not None:
        raise StateStorageError("Provider consent is not bound to its exact generation configuration.")


def _check_integrity(conn: sqlite3.Connection) -> None:
    # Integrity validators use named columns; backup/recovery connections may
    # be opened outside StateStorage.transaction and otherwise return tuples.
    conn.row_factory = sqlite3.Row
    rows = conn.execute("PRAGMA quick_check").fetchall()
    if len(rows) != 1 or rows[0][0] != "ok":
        raise StateStorageError("State database integrity check failed.")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise StateStorageError("State database foreign key check failed.")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= 35:
        _check_ai_tool_execution_integrity(conn)
    if version >= 36:
        _check_distribution_integrity(conn)
    if version >= 39:
        _check_product_lifecycle_integrity(conn)
    if version >= 41:
        _check_provider_consent_integrity(conn)
    if version >= 34:
        _check_product_specification_integrity(conn)
    if version >= 3:
        _check_operation_results(conn, version)
        _check_audit_operation_balance(conn, version)
    if version >= 6:
        _check_proposed_amount_snapshots(conn, version)
    if version >= 9:
        for ident, owner in conn.execute("SELECT id,owner_id FROM invoice_drafts"):
            _check_invoice_withdraw_binding(conn, owner, ident)
    if version >= 7:
        _check_queue_integrity(conn)
    if version >= 3:
        _check_creation_events(conn, version)
        _check_terminal_transition_events(conn, version)
    if version >= 7:
        _check_multistep_histories(conn, version)
    if version >= 11:
        _check_paired_completions(conn)
    if version >= 12:
        _check_managed_pairs(conn)
    if version >= 13:
        for row in conn.execute("SELECT id,owner_id,title,amount_paise FROM financial_assertions"):
            _check_financial_assertion_binding(conn, row[1], row[0], row[2], row[3])
    if version >= 14:
        _check_sandbox_payment_integrity(conn)


def _copy_database(source: sqlite3.Connection, destination: sqlite3.Connection) -> None:
    source.backup(destination)


class StateStorage:
    """Explicitly initialize or open a distinct, private state database.

    No existing file is initialized or overwritten. This low-level object is
    internal and must not be exposed as an authenticated application service.
    """

    def __init__(self, path: Path, *, create: bool = False, confirmed: bool = False):
        if not isinstance(create, bool):
            raise StateStorageError("Create must be a boolean.")
        if create and confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to create a state database.")
        self._files = _PrivateFiles(path)
        self.path = self._files.path
        if create:
            self._files.create_exclusive()
        try:
            if create:
                with self._files.transaction() as conn:
                    conn.execute("CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
                    conn.execute("CREATE TABLE state_migrations (version INTEGER PRIMARY KEY, applied_at INTEGER NOT NULL)")
                    conn.execute("INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (SCHEMA_VERSION, int(time.time())))
                    conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            else:
                # Inspect unknown files read-only, before any write transaction.
                self._files._ensure_file()
                with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=5)) as conn:
                    _validate_schema(conn)
        except (StorageError, sqlite3.Error, OSError) as exc:
            raise StateStorageError("State database is unavailable or incompatible; no migration was performed.") from exc

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialize internal writes; recheck identity/version and roll back errors."""
        try:
            with self._files.transaction() as conn:
                _validate_schema(conn)
                yield conn
        except (StorageError, sqlite3.Error, OSError) as exc:
            raise StateStorageError("State transaction could not be completed.") from exc

    def migrate_to_v2(self, backup: Path, *, confirmed: bool = False) -> None:
        """Explicitly upgrade version 1 after a verified non-overwriting backup.

        A write lock is held from validation through backup and commit, so no
        other writer can advance the source between its snapshot and upgrade.
        Backup uses a separate read-only connection before any writes start.
        """
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 1:
                raise StateStorageError("Only version 1 can be upgraded to version 2.")
            self.backup_to(backup, confirmed=True)
            _apply_v2(conn)
            if _validate_schema(conn) != 2:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v3(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 2 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 2:
                raise StateStorageError("Only version 2 can be upgraded to version 3.")
            self.backup_to(backup, confirmed=True)
            _apply_v3(conn)
            if _validate_schema(conn) != 3:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v4(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 3 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 3:
                raise StateStorageError("Only version 3 can be upgraded to version 4.")
            self.backup_to(backup, confirmed=True)
            _apply_v4(conn)
            if _validate_schema(conn) != 4:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v5(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 4 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 4:
                raise StateStorageError("Only version 4 can be upgraded to version 5.")
            self.backup_to(backup, confirmed=True)
            _apply_v5(conn)
            if _validate_schema(conn) != 5:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v6(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 5 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 5:
                raise StateStorageError("Only version 5 can be upgraded to version 6.")
            self.backup_to(backup, confirmed=True)
            _apply_v6(conn)
            if _validate_schema(conn) != 6:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v7(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 6 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 6:
                raise StateStorageError("Only version 6 can be upgraded to version 7.")
            self.backup_to(backup, confirmed=True)
            _apply_v7(conn)
            if _validate_schema(conn) != 7:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v8(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 7 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 7:
                raise StateStorageError("Only version 7 can be upgraded to version 8.")
            self.backup_to(backup, confirmed=True)
            _apply_v8(conn)
            if _validate_schema(conn) != 8:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v9(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 8 only, after a checked backup while holding its write lock."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 8:
                raise StateStorageError("Only version 8 can be upgraded to version 9.")
            self.backup_to(backup, confirmed=True)
            _apply_v9(conn)
            if _validate_schema(conn) != 9:
                raise StateStorageError("Migration produced an incompatible schema.")
            # Validate the new version before committing its DDL and history.
            _check_integrity(conn)

    def migrate_to_v10(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 9 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 9:
                raise StateStorageError("Only version 9 can be upgraded to version 10.")
            self.backup_to(backup, confirmed=True)
            _apply_v10(conn)
            if _validate_schema(conn) != 10:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v11(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 10 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 10:
                raise StateStorageError("Only version 10 can be upgraded to version 11.")
            self.backup_to(backup, confirmed=True)
            _apply_v11(conn)
            if _validate_schema(conn) != 11:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v12(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 11 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 11:
                raise StateStorageError("Only version 11 can be upgraded to version 12.")
            self.backup_to(backup, confirmed=True)
            _apply_v12(conn)
            if _validate_schema(conn) != 12:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v13(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 12 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 12:
                raise StateStorageError("Only version 12 can be upgraded to version 13.")
            self.backup_to(backup, confirmed=True)
            _apply_v13(conn)
            if _validate_schema(conn) != 13:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v14(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 13 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 13:
                raise StateStorageError("Only version 13 can be upgraded to version 14.")
            self.backup_to(backup, confirmed=True)
            _apply_v14(conn)
            if _validate_schema(conn) != 14:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v15(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 14 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 14:
                raise StateStorageError("Only version 14 can be upgraded to version 15.")
            self.backup_to(backup, confirmed=True)
            _apply_v15(conn)
            if _validate_schema(conn) != 15:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v16(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 15 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 15:
                raise StateStorageError("Only version 15 can be upgraded to version 16.")
            self.backup_to(backup, confirmed=True)
            _apply_v16(conn)
            if _validate_schema(conn) != 16:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v17(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 16 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 16:
                raise StateStorageError("Only version 16 can be upgraded to version 17.")
            self.backup_to(backup, confirmed=True)
            _apply_v17(conn)
            if _validate_schema(conn) != 17:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v18(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 17 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 17:
                raise StateStorageError("Only version 17 can be upgraded to version 18.")
            self.backup_to(backup, confirmed=True)
            _apply_v18(conn)
            if _validate_schema(conn) != 18:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v19(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 18 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 18:
                raise StateStorageError("Only version 18 can be upgraded to version 19.")
            self.backup_to(backup, confirmed=True)
            _apply_v19(conn)
            if _validate_schema(conn) != 19:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v20(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 19 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 19:
                raise StateStorageError("Only version 19 can be upgraded to version 20.")
            self.backup_to(backup, confirmed=True)
            _apply_v20(conn)
            if _validate_schema(conn) != 20:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v21(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 20 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 20:
                raise StateStorageError("Only version 20 can be upgraded to version 21.")
            self.backup_to(backup, confirmed=True)
            _apply_v21(conn)
            if _validate_schema(conn) != 21:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v22(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 21 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 21:
                raise StateStorageError("Only version 21 can be upgraded to version 22.")
            self.backup_to(backup, confirmed=True)
            _apply_v22(conn)
            if _validate_schema(conn) != 22:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v23(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 22 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 22:
                raise StateStorageError("Only version 22 can be upgraded to version 23.")
            self.backup_to(backup, confirmed=True)
            _apply_v23(conn)
            if _validate_schema(conn) != 23:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v24(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 23 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 23:
                raise StateStorageError("Only version 23 can be upgraded to version 24.")
            self.backup_to(backup, confirmed=True)
            _apply_v24(conn)
            if _validate_schema(conn) != 24:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v25(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 24 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 24:
                raise StateStorageError("Only version 24 can be upgraded to version 25.")
            self.backup_to(backup, confirmed=True)
            _apply_v25(conn)
            if _validate_schema(conn) != 25:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v26(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 25 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 25:
                raise StateStorageError("Only version 25 can be upgraded to version 26.")
            self.backup_to(backup, confirmed=True)
            _apply_v26(conn)
            if _validate_schema(conn) != 26:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v27(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 26 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 26:
                raise StateStorageError("Only version 26 can be upgraded to version 27.")
            self.backup_to(backup, confirmed=True)
            _apply_v27(conn)
            if _validate_schema(conn) != 27:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v29(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 28 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 28:
                raise StateStorageError("Only version 28 can be upgraded to version 29.")
            self.backup_to(backup, confirmed=True)
            _apply_v29(conn)
            if _validate_schema(conn) != 29:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v28(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 27 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 27:
                raise StateStorageError("Only version 27 can be upgraded to version 28.")
            self.backup_to(backup, confirmed=True)
            _apply_v28(conn)
            if _validate_schema(conn) != 28:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v30(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 29 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 29:
                raise StateStorageError("Only version 29 can be upgraded to version 30.")
            self.backup_to(backup, confirmed=True)
            _apply_v30(conn)
            if _validate_schema(conn) != 30:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v31(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 30 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 30:
                raise StateStorageError("Only version 30 can be upgraded to version 31.")
            self.backup_to(backup, confirmed=True)
            _apply_v31(conn)
            if _validate_schema(conn) != 31:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v32(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 31 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 31:
                raise StateStorageError("Only version 31 can be upgraded to version 32.")
            self.backup_to(backup, confirmed=True)
            _apply_v32(conn)
            if _validate_schema(conn) != 32:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v33(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 32 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 32:
                raise StateStorageError("Only version 32 can be upgraded to version 33.")
            self.backup_to(backup, confirmed=True)
            _apply_v33(conn)
            if _validate_schema(conn) != 33:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v34(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 33 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 33:
                raise StateStorageError("Only version 33 can be upgraded to version 34.")
            self.backup_to(backup, confirmed=True)
            _apply_v34(conn)
            if _validate_schema(conn) != 34:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v35(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 34 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 34:
                raise StateStorageError("Only version 34 can be upgraded to version 35.")
            self.backup_to(backup, confirmed=True)
            _apply_v35(conn)
            if _validate_schema(conn) != 35:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v36(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 35 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 35:
                raise StateStorageError("Only version 35 can be upgraded to version 36.")
            self.backup_to(backup, confirmed=True)
            _apply_v36(conn)
            if _validate_schema(conn) != 36:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v37(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 36 only after a checked non-overwriting backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 36:
                raise StateStorageError("Only version 36 can be upgraded to version 37.")
            self.backup_to(backup, confirmed=True)
            _apply_v37(conn)
            if _validate_schema(conn) != 37:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v38(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 37 only after a checked non-overwriting backup.

        v38 is create-only and leaves existing rows untouched, so a failed upgrade
        rolls back cleanly and the pre-migration backup restores the prior state.
        """
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 37:
                raise StateStorageError("Only version 37 can be upgraded to version 38.")
            self.backup_to(backup, confirmed=True)
            _apply_v38(conn)
            if _validate_schema(conn) != 38:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v39(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 38 to the durable M2 product lifecycle after backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 38:
                raise StateStorageError("Only version 38 can be upgraded to version 39.")
            self.backup_to(backup, confirmed=True)
            _apply_v39(conn)
            if _validate_schema(conn) != 39:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v40(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 39 to provider-call evidence after a verified backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 39:
                raise StateStorageError("Only version 39 can be upgraded to version 40.")
            self.backup_to(backup, confirmed=True)
            _apply_v40(conn)
            if _validate_schema(conn) != 40:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def migrate_to_v41(self, backup: Path, *, confirmed: bool = False) -> None:
        """Upgrade version 40 to durable owner-bound provider consent after backup."""
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to migrate state.")
        with self.transaction() as conn:
            if _validate_schema(conn) != 40:
                raise StateStorageError("Only version 40 can be upgraded to version 41.")
            self.backup_to(backup, confirmed=True)
            _apply_v41(conn)
            if _validate_schema(conn) != 41:
                raise StateStorageError("Migration produced an incompatible schema.")
            _check_integrity(conn)

    def backup_to(self, destination: Path, *, confirmed: bool = False) -> None:
        """Create a verified SQLite copy at a new private path, never overwrite.

        The same operation copies a verified backup to a new restore path.
        Failed operations leave any newly created partial file for inspection.
        """
        if confirmed is not True:
            raise StateStorageError("Explicit confirmation is required to create a backup or restore copy.")
        target = _PrivateFiles(destination)
        try:
            self._files._ensure_file()
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, isolation_level=None, timeout=5)) as source:
                source.execute("BEGIN")
                _validate_schema(source)
                _check_integrity(source)
                target.create_exclusive()
                with closing(sqlite3.connect(target.path.as_uri() + "?mode=rw", uri=True, timeout=5)) as output:
                    _copy_database(source, output)
                    _validate_schema(output)
                    _check_integrity(output)
        except (StorageError, sqlite3.Error, OSError) as exc:
            raise StateStorageError("State backup or restore failed; do not use an incomplete copy.") from exc
