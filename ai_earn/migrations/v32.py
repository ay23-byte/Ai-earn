"""State schema migration v32: opportunity-to-proposal workflow & duplicate linking.

Adds owner-scoped tables and supporting composite indexes for:
  - opportunities_id_owner_idx & opportunity_analyses_id_owner_idx
  - opportunity_links (cross-source & manual duplicate tracking)
  - proposal_workflows (opportunity/analysis linkage, pre-send human approval,
    and external submission tracking)
"""

import sqlite3
import time

_V32_OPP_ID_OWNER_IDX = "CREATE UNIQUE INDEX opportunities_id_owner_idx ON opportunities(id, owner_id)"
_V32_OPP_ANALYSIS_ID_OWNER_IDX = "CREATE UNIQUE INDEX opportunity_analyses_id_owner_idx ON opportunity_analyses(id, owner_id)"
_V32_OPP_LINKS_CANON_IDX = "CREATE INDEX opportunity_links_canonical_idx ON opportunity_links(canonical_opportunity_id, owner_id)"
_V32_PROP_WORKFLOW_OPP_IDX = "CREATE INDEX proposal_workflows_opp_idx ON proposal_workflows(opportunity_id, owner_id)"

_V32_SCHEMA = {
    "opportunity_links": """CREATE TABLE opportunity_links (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    opportunity_id TEXT NOT NULL CHECK(length(opportunity_id)=32 AND opportunity_id NOT GLOB '*[^0-9a-f]*'),
    canonical_opportunity_id TEXT NOT NULL CHECK(length(canonical_opportunity_id)=32 AND canonical_opportunity_id NOT GLOB '*[^0-9a-f]*'),
    canonical_url TEXT NOT NULL CHECK(length(canonical_url) BETWEEN 1 AND 2048),
    normalized_title TEXT NOT NULL CHECK(length(normalized_title) BETWEEN 1 AND 200),
    match_reason TEXT NOT NULL CHECK(match_reason IN ('canonical_url','normalized_title','manual_merge')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    UNIQUE(opportunity_id, owner_id),
    FOREIGN KEY(opportunity_id, owner_id) REFERENCES opportunities(id, owner_id),
    FOREIGN KEY(canonical_opportunity_id, owner_id) REFERENCES opportunities(id, owner_id)
)""",
    "proposal_workflows": """CREATE TABLE proposal_workflows (
    proposal_id TEXT PRIMARY KEY NOT NULL CHECK(length(proposal_id)=32 AND proposal_id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    opportunity_id TEXT CHECK(opportunity_id IS NULL OR (length(opportunity_id)=32 AND opportunity_id NOT GLOB '*[^0-9a-f]*')),
    analysis_id TEXT CHECK(analysis_id IS NULL OR (length(analysis_id)=32 AND analysis_id NOT GLOB '*[^0-9a-f]*')),
    requires_approval INTEGER NOT NULL CHECK(requires_approval IN (0,1)),
    approval_status TEXT NOT NULL CHECK(approval_status IN ('pending_review','approved','changes_requested','rejected')),
    approved_at INTEGER NOT NULL CHECK(typeof(approved_at)='integer' AND approved_at >= 0),
    approval_note TEXT NOT NULL CHECK(length(approval_note) BETWEEN 0 AND 1000),
    submission_status TEXT NOT NULL CHECK(submission_status IN ('not_submitted','submitted','acknowledged','won','lost','withdrawn')),
    submission_channel TEXT NOT NULL CHECK(length(submission_channel) BETWEEN 0 AND 64),
    submission_ref TEXT NOT NULL CHECK(length(submission_ref) BETWEEN 0 AND 200),
    submission_url TEXT NOT NULL CHECK(length(submission_url) BETWEEN 0 AND 2048),
    submitted_at INTEGER NOT NULL CHECK(typeof(submitted_at)='integer' AND submitted_at >= 0),
    follow_up_at INTEGER NOT NULL CHECK(typeof(follow_up_at)='integer' AND follow_up_at >= 0),
    submission_notes TEXT NOT NULL CHECK(length(submission_notes) BETWEEN 0 AND 2000),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    UNIQUE(proposal_id, owner_id),
    FOREIGN KEY(proposal_id, owner_id) REFERENCES proposals(id, owner_id),
    FOREIGN KEY(opportunity_id, owner_id) REFERENCES opportunities(id, owner_id),
    FOREIGN KEY(analysis_id, owner_id) REFERENCES opportunity_analyses(id, owner_id)
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    conn.execute(_V32_OPP_ID_OWNER_IDX)
    conn.execute(_V32_OPP_ANALYSIS_ID_OWNER_IDX)
    for statement in _V32_SCHEMA.values():
        conn.execute(statement)
    conn.execute(_V32_OPP_LINKS_CANON_IDX)
    conn.execute(_V32_PROP_WORKFLOW_OPP_IDX)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (32, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 32")
