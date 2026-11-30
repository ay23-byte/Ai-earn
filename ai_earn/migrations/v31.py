"""State schema migration v31: autonomous earning engine tables.

Adds owner-scoped storage for:
  - owner_profiles (skills, preferences, capacity)
  - opportunity_sources & opportunity_sync_runs (durable scheduled discovery)
  - opportunity_analyses (AI skill-gap, effort, risks, recommendations)
  - product_research_reports (evidence-backed product demand & scoring)
  - product_jobs (durable production pipeline, QA report, package path)
  - marketplace_listings (provider adapters, approval, manual export fallback)
  - marketing_assets (editable, owner-approved launch & promo drafts)
  - agent_runs (bounded specialized agent execution & audit history)
"""

import sqlite3
import time

_V31_OWNER_PROFILE_IDX = "CREATE UNIQUE INDEX owner_profiles_owner_idx ON owner_profiles(owner_id)"
_V31_OPP_SOURCES_ID_IDX = "CREATE UNIQUE INDEX opportunity_sources_id_owner_idx ON opportunity_sources(id, owner_id)"
_V31_OPP_SOURCES_SRC_IDX = "CREATE UNIQUE INDEX opportunity_sources_src_owner_idx ON opportunity_sources(source_id, owner_id)"
_V31_OPP_SYNC_ID_IDX = "CREATE UNIQUE INDEX opportunity_sync_runs_id_owner_idx ON opportunity_sync_runs(id, owner_id)"
_V31_OPP_SYNC_SRC_IDX = "CREATE INDEX opportunity_sync_runs_src_idx ON opportunity_sync_runs(source_row_id, owner_id)"
_V31_OPP_ANALYSIS_IDX = "CREATE INDEX opportunity_analyses_opp_idx ON opportunity_analyses(opportunity_id, owner_id)"
_V31_PROD_RESEARCH_IDX = "CREATE INDEX product_research_reports_idea_idx ON product_research_reports(idea_id, owner_id)"
_V31_PROD_JOBS_ID_IDX = "CREATE UNIQUE INDEX product_jobs_id_owner_idx ON product_jobs(id, owner_id)"
_V31_PROD_JOBS_PROD_IDX = "CREATE INDEX product_jobs_prod_idx ON product_jobs(product_id, owner_id)"
_V31_MARKETPLACE_ID_IDX = "CREATE UNIQUE INDEX marketplace_listings_id_owner_idx ON marketplace_listings(id, owner_id)"
_V31_MARKETPLACE_PROD_IDX = "CREATE INDEX marketplace_listings_prod_idx ON marketplace_listings(product_id, owner_id)"
_V31_MARKETING_PROD_IDX = "CREATE INDEX marketing_assets_prod_idx ON marketing_assets(product_id, owner_id)"
_V31_AGENT_RUNS_IDX = "CREATE INDEX agent_runs_owner_idx ON agent_runs(owner_id, started_at)"

_V31_SCHEMA = {
    "owner_profiles": """CREATE TABLE owner_profiles (
    owner_id TEXT PRIMARY KEY NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    skills_json TEXT NOT NULL CHECK(length(skills_json) BETWEEN 2 AND 4000),
    preferred_categories_json TEXT NOT NULL CHECK(length(preferred_categories_json) BETWEEN 2 AND 2000),
    min_budget_paise INTEGER NOT NULL CHECK(typeof(min_budget_paise)='integer' AND min_budget_paise BETWEEN 0 AND 1000000000000),
    max_hours_per_week INTEGER NOT NULL CHECK(typeof(max_hours_per_week)='integer' AND max_hours_per_week BETWEEN 1 AND 168),
    currency TEXT NOT NULL CHECK(currency='INR'),
    bio TEXT NOT NULL CHECK(length(bio) BETWEEN 0 AND 2000),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at)
)""",
    "opportunity_sources": """CREATE TABLE opportunity_sources (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    source_id TEXT NOT NULL CHECK(length(source_id) BETWEEN 1 AND 64),
    source_name TEXT NOT NULL CHECK(length(source_name) BETWEEN 1 AND 120),
    categories_json TEXT NOT NULL CHECK(length(categories_json) BETWEEN 2 AND 1000),
    config_json TEXT NOT NULL CHECK(length(config_json) BETWEEN 2 AND 4000),
    schedule_minutes INTEGER NOT NULL CHECK(typeof(schedule_minutes)='integer' AND schedule_minutes BETWEEN 5 AND 10080),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    paused INTEGER NOT NULL CHECK(paused IN (0,1)),
    status TEXT NOT NULL CHECK(status IN ('connected','not_configured','authorization_required','rate_limited','temporarily_unavailable','revoked','error')),
    last_sync_at INTEGER NOT NULL CHECK(typeof(last_sync_at)='integer' AND last_sync_at >= 0),
    last_success_at INTEGER NOT NULL CHECK(typeof(last_success_at)='integer' AND last_success_at >= 0),
    next_sync_at INTEGER NOT NULL CHECK(typeof(next_sync_at)='integer' AND next_sync_at >= 0),
    error_status TEXT NOT NULL CHECK(length(error_status) BETWEEN 0 AND 500),
    consecutive_failures INTEGER NOT NULL CHECK(typeof(consecutive_failures)='integer' AND consecutive_failures BETWEEN 0 AND 1000),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    UNIQUE(source_id, owner_id)
)""",
    "opportunity_sync_runs": """CREATE TABLE opportunity_sync_runs (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    source_row_id TEXT NOT NULL CHECK(length(source_row_id)=32 AND source_row_id NOT GLOB '*[^0-9a-f]*'),
    status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed','cancelled')),
    lease_id TEXT NOT NULL CHECK(length(lease_id) BETWEEN 1 AND 64),
    leased_until INTEGER NOT NULL CHECK(typeof(leased_until)='integer' AND leased_until >= 0),
    fetched_count INTEGER NOT NULL CHECK(typeof(fetched_count)='integer' AND fetched_count >= 0),
    imported_count INTEGER NOT NULL CHECK(typeof(imported_count)='integer' AND imported_count >= 0),
    deduplicated_count INTEGER NOT NULL CHECK(typeof(deduplicated_count)='integer' AND deduplicated_count >= 0),
    error_detail TEXT NOT NULL CHECK(length(error_detail) BETWEEN 0 AND 500),
    started_at INTEGER NOT NULL CHECK(typeof(started_at)='integer' AND started_at >= 0),
    finished_at INTEGER NOT NULL CHECK(typeof(finished_at)='integer' AND finished_at >= 0),
    FOREIGN KEY(source_row_id, owner_id) REFERENCES opportunity_sources(id, owner_id)
)""",
    "opportunity_analyses": """CREATE TABLE opportunity_analyses (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    opportunity_id TEXT NOT NULL CHECK(length(opportunity_id)=32 AND opportunity_id NOT GLOB '*[^0-9a-f]*'),
    match_score INTEGER NOT NULL CHECK(typeof(match_score)='integer' AND match_score BETWEEN 0 AND 100),
    effort_hours INTEGER NOT NULL CHECK(typeof(effort_hours)='integer' AND effort_hours BETWEEN 1 AND 10000),
    recommendation TEXT NOT NULL CHECK(recommendation IN ('pursue','investigate','reject')),
    skill_gaps_json TEXT NOT NULL CHECK(length(skill_gaps_json) BETWEEN 2 AND 2000),
    risks_json TEXT NOT NULL CHECK(length(risks_json) BETWEEN 2 AND 2000),
    project_plan_json TEXT NOT NULL CHECK(length(project_plan_json) BETWEEN 2 AND 4000),
    cover_letter_draft TEXT NOT NULL CHECK(length(cover_letter_draft) BETWEEN 1 AND 8000),
    verification TEXT NOT NULL CHECK(verification IN ('unverified','source_checked','independently_verified')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0)
)""",
    "product_research_reports": """CREATE TABLE product_research_reports (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    idea_id TEXT CHECK(idea_id IS NULL OR (length(idea_id)=32 AND idea_id NOT GLOB '*[^0-9a-f]*')),
    customer_problem TEXT NOT NULL CHECK(length(customer_problem) BETWEEN 1 AND 1000),
    target_buyer TEXT NOT NULL CHECK(length(target_buyer) BETWEEN 1 AND 500),
    alternatives_json TEXT NOT NULL CHECK(length(alternatives_json) BETWEEN 2 AND 4000),
    pricing_notes TEXT NOT NULL CHECK(length(pricing_notes) BETWEEN 1 AND 2000),
    demand_indicators TEXT NOT NULL CHECK(length(demand_indicators) BETWEEN 1 AND 2000),
    evidence_urls_json TEXT NOT NULL CHECK(length(evidence_urls_json) BETWEEN 2 AND 4000),
    effort_hours INTEGER NOT NULL CHECK(typeof(effort_hours)='integer' AND effort_hours BETWEEN 1 AND 10000),
    cost_paise INTEGER NOT NULL CHECK(typeof(cost_paise)='integer' AND cost_paise BETWEEN 0 AND 1000000000000),
    score_total INTEGER NOT NULL CHECK(typeof(score_total)='integer' AND score_total BETWEEN 0 AND 100),
    score_breakdown_json TEXT NOT NULL CHECK(length(score_breakdown_json) BETWEEN 2 AND 4000),
    recommendation TEXT NOT NULL CHECK(recommendation IN ('build_now','research_further','reject','revisit_later')),
    verification TEXT NOT NULL CHECK(verification IN ('unverified','evidence_checked')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0)
)""",
    "product_jobs": """CREATE TABLE product_jobs (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    product_id TEXT NOT NULL CHECK(length(product_id)=32 AND product_id NOT GLOB '*[^0-9a-f]*'),
    idea_id TEXT CHECK(idea_id IS NULL OR (length(idea_id)=32 AND idea_id NOT GLOB '*[^0-9a-f]*')),
    product_type TEXT NOT NULL CHECK(product_type IN ('pdf_ebook','spreadsheet_xlsx','notion_template','python_tool','website_asset')),
    stage TEXT NOT NULL CHECK(stage IN ('idea','researched','validated','generation_queued','generating','generated','quality_review','approved','ready_to_sell','listing_draft','published','archived','failed')),
    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')),
    spec_json TEXT NOT NULL CHECK(length(spec_json) BETWEEN 2 AND 8000),
    qa_report_json TEXT NOT NULL CHECK(length(qa_report_json) BETWEEN 2 AND 16000),
    package_path TEXT NOT NULL CHECK(length(package_path) BETWEEN 0 AND 1024),
    error_detail TEXT NOT NULL CHECK(length(error_detail) BETWEEN 0 AND 1000),
    attempts INTEGER NOT NULL CHECK(typeof(attempts)='integer' AND attempts BETWEEN 0 AND 100),
    lease_id TEXT NOT NULL CHECK(length(lease_id) BETWEEN 0 AND 64),
    leased_until INTEGER NOT NULL CHECK(typeof(leased_until)='integer' AND leased_until >= 0),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    FOREIGN KEY(product_id, owner_id) REFERENCES products(id, owner_id)
)""",
    "marketplace_listings": """CREATE TABLE marketplace_listings (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    product_id TEXT NOT NULL CHECK(length(product_id)=32 AND product_id NOT GLOB '*[^0-9a-f]*'),
    provider TEXT NOT NULL CHECK(provider IN ('gumroad','lemonsqueezy','etsy','shopify','manual_export')),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
    description TEXT NOT NULL CHECK(length(description) BETWEEN 1 AND 5000),
    tags_json TEXT NOT NULL CHECK(length(tags_json) BETWEEN 2 AND 1000),
    price_paise INTEGER NOT NULL CHECK(typeof(price_paise)='integer' AND price_paise BETWEEN 0 AND 1000000000000),
    status TEXT NOT NULL CHECK(status IN ('draft','approved','manual_publication_required','published','publish_failed','archived')),
    external_listing_id TEXT NOT NULL CHECK(length(external_listing_id) BETWEEN 0 AND 200),
    external_url TEXT NOT NULL CHECK(length(external_url) BETWEEN 0 AND 2048),
    manual_export_path TEXT NOT NULL CHECK(length(manual_export_path) BETWEEN 0 AND 1024),
    verification TEXT NOT NULL CHECK(verification IN ('unverified','manual_export_ready','externally_confirmed')),
    evidence_json TEXT NOT NULL CHECK(length(evidence_json) BETWEEN 2 AND 4000),
    approval_id TEXT NOT NULL CHECK(length(approval_id) BETWEEN 0 AND 64),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at),
    FOREIGN KEY(product_id, owner_id) REFERENCES products(id, owner_id)
)""",
    "marketing_assets": """CREATE TABLE marketing_assets (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    product_id TEXT CHECK(product_id IS NULL OR (length(product_id)=32 AND product_id NOT GLOB '*[^0-9a-f]*')),
    asset_type TEXT NOT NULL CHECK(asset_type IN ('description','seo_title','tags','launch_plan','promo_post','email_draft','social_thread','video_script','comparison_page','landing_page','faq','support_reply')),
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 200),
    content TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 16000),
    tags_json TEXT NOT NULL CHECK(length(tags_json) BETWEEN 2 AND 1000),
    status TEXT NOT NULL CHECK(status IN ('draft','approved','archived')),
    created_at INTEGER NOT NULL CHECK(typeof(created_at)='integer' AND created_at >= 0),
    updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at >= created_at)
)""",
    "agent_runs": """CREATE TABLE agent_runs (
    id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id NOT GLOB '*[^0-9a-f]*'),
    owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id NOT GLOB '*[^0-9a-f]*'),
    agent_name TEXT NOT NULL CHECK(length(agent_name) BETWEEN 1 AND 64),
    permission_scope TEXT NOT NULL CHECK(permission_scope IN ('read','draft','consequential')),
    status TEXT NOT NULL CHECK(status IN ('completed','approval_required','blocked_emergency','failed')),
    input_json TEXT NOT NULL CHECK(length(input_json) BETWEEN 2 AND 4000),
    output_json TEXT NOT NULL CHECK(length(output_json) BETWEEN 2 AND 16000),
    approval_id TEXT NOT NULL CHECK(length(approval_id) BETWEEN 0 AND 64),
    error_detail TEXT NOT NULL CHECK(length(error_detail) BETWEEN 0 AND 1000),
    started_at INTEGER NOT NULL CHECK(typeof(started_at)='integer' AND started_at >= 0),
    finished_at INTEGER NOT NULL CHECK(typeof(finished_at)='integer' AND finished_at >= started_at)
)""",
}


def apply(conn: sqlite3.Connection) -> None:
    for statement in _V31_SCHEMA.values():
        conn.execute(statement)
    conn.execute(_V31_OWNER_PROFILE_IDX)
    conn.execute(_V31_OPP_SOURCES_ID_IDX)
    conn.execute(_V31_OPP_SOURCES_SRC_IDX)
    conn.execute(_V31_OPP_SYNC_ID_IDX)
    conn.execute(_V31_OPP_SYNC_SRC_IDX)
    conn.execute(_V31_OPP_ANALYSIS_IDX)
    conn.execute(_V31_PROD_RESEARCH_IDX)
    conn.execute(_V31_PROD_JOBS_ID_IDX)
    conn.execute(_V31_PROD_JOBS_PROD_IDX)
    conn.execute(_V31_MARKETPLACE_ID_IDX)
    conn.execute(_V31_MARKETPLACE_PROD_IDX)
    conn.execute(_V31_MARKETING_PROD_IDX)
    conn.execute(_V31_AGENT_RUNS_IDX)
    conn.execute(
        "INSERT INTO state_migrations(version, applied_at) VALUES (?, ?)", (31, int(time.time()))
    )
    conn.execute("PRAGMA user_version = 31")
