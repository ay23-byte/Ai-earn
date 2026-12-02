"""State schema migration v33: chargebacks, FX differences, and tolerance-aware settlement details.

Adds owner-scoped tables and supporting indexes for:
  - chargeback_records (open/won/lost disputes + dispute fees linked to payment_records)
  - fx_differences (foreign currency expected vs settled INR differences linked to payment_records)
  - settlement_reconciliation_details (tolerance/FX variance metadata linked to settlement_evidence)
"""

import sqlite3
import time

_V33_CHARGEBACK_ID_OWNER_IDX = (
    "CREATE UNIQUE INDEX chargeback_records_id_owner_idx ON chargeback_records(id, owner_id)"
)
_V33_CHARGEBACK_PAYMENT_IDX = (
    "CREATE INDEX chargeback_records_payment_idx ON chargeback_records(payment_id, owner_id)"
)
_V33_FX_DIFF_ID_OWNER_IDX = (
    "CREATE UNIQUE INDEX fx_differences_id_owner_idx ON fx_differences(id, owner_id)"
)
_V33_FX_DIFF_PAYMENT_IDX = (
    "CREATE INDEX fx_differences_payment_idx ON fx_differences(payment_id, owner_id)"
)
_V33_SETTLEMENT_DETAIL_PAYMENT_IDX = (
    "CREATE UNIQUE INDEX settlement_recon_details_payment_idx "
    "ON settlement_reconciliation_details(payment_id, owner_id)"
)

_V33_SCHEMA: dict[str, str] = {
    "chargeback_records": """CREATE TABLE chargeback_records (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    payment_id TEXT NOT NULL CHECK(length(payment_id)=32 AND payment_id NOT GLOB '*[^0-9a-f]*'),
    amount_paise INTEGER NOT NULL CHECK(typeof(amount_paise)='integer' AND amount_paise BETWEEN 1 AND 1000000000000),
    fee_paise INTEGER NOT NULL CHECK(typeof(fee_paise)='integer' AND fee_paise BETWEEN 0 AND 1000000000000),
    currency TEXT NOT NULL CHECK(currency='INR'),
    reason TEXT NOT NULL CHECK(length(reason) BETWEEN 0 AND 500),
    provider_ref TEXT NOT NULL CHECK(length(provider_ref) BETWEEN 0 AND 128),
    status TEXT NOT NULL CHECK(status IN ('open','won','lost')),
    verified INTEGER NOT NULL CHECK(verified IN (0,1)),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    FOREIGN KEY(payment_id, owner_id) REFERENCES payment_records(id, owner_id)
)""",
    "fx_differences": """CREATE TABLE fx_differences (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    payment_id TEXT NOT NULL CHECK(length(payment_id)=32 AND payment_id NOT GLOB '*[^0-9a-f]*'),
    source_currency TEXT NOT NULL CHECK(length(source_currency) BETWEEN 3 AND 10 AND source_currency NOT GLOB '*[^A-Z]*'),
    source_amount_minor INTEGER NOT NULL CHECK(typeof(source_amount_minor)='integer' AND source_amount_minor BETWEEN 0 AND 1000000000000),
    expected_inr_paise INTEGER NOT NULL CHECK(typeof(expected_inr_paise)='integer' AND expected_inr_paise BETWEEN 0 AND 1000000000000),
    settled_inr_paise INTEGER NOT NULL CHECK(typeof(settled_inr_paise)='integer' AND settled_inr_paise BETWEEN 0 AND 1000000000000),
    fx_diff_paise INTEGER NOT NULL CHECK(typeof(fx_diff_paise)='integer' AND fx_diff_paise BETWEEN -1000000000000 AND 1000000000000),
    note TEXT NOT NULL CHECK(length(note) BETWEEN 0 AND 500),
    verified INTEGER NOT NULL CHECK(verified IN (0,1)),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    FOREIGN KEY(payment_id, owner_id) REFERENCES payment_records(id, owner_id)
)""",
    "settlement_reconciliation_details": """CREATE TABLE settlement_reconciliation_details (
    settlement_evidence_id TEXT PRIMARY KEY NOT NULL CHECK(length(settlement_evidence_id)=32 AND settlement_evidence_id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    payment_id TEXT NOT NULL CHECK(length(payment_id)=32 AND payment_id NOT GLOB '*[^0-9a-f]*'),
    recorded_amount_paise INTEGER NOT NULL CHECK(typeof(recorded_amount_paise)='integer' AND recorded_amount_paise BETWEEN 0 AND 1000000000000),
    statement_amount_paise INTEGER NOT NULL CHECK(typeof(statement_amount_paise)='integer' AND statement_amount_paise BETWEEN 0 AND 1000000000000),
    tolerance_paise INTEGER NOT NULL CHECK(typeof(tolerance_paise)='integer' AND tolerance_paise BETWEEN 0 AND 1000000),
    variance_paise INTEGER NOT NULL CHECK(typeof(variance_paise)='integer' AND variance_paise BETWEEN -1000000000000 AND 1000000000000),
    match_mode TEXT NOT NULL CHECK(match_mode IN ('exact','tolerance','fx_adjusted')),
    source_currency TEXT NOT NULL CHECK(length(source_currency) BETWEEN 3 AND 10 AND source_currency NOT GLOB '*[^A-Z]*'),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(payment_id, owner_id),
    FOREIGN KEY(settlement_evidence_id) REFERENCES settlement_evidence(id),
    FOREIGN KEY(payment_id, owner_id) REFERENCES payment_records(id, owner_id)
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    for statement in _V33_SCHEMA.values():
        conn.execute(statement)
    conn.execute(_V33_CHARGEBACK_ID_OWNER_IDX)
    conn.execute(_V33_CHARGEBACK_PAYMENT_IDX)
    conn.execute(_V33_FX_DIFF_ID_OWNER_IDX)
    conn.execute(_V33_FX_DIFF_PAYMENT_IDX)
    conn.execute(_V33_SETTLEMENT_DETAIL_PAYMENT_IDX)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (33, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 33")
