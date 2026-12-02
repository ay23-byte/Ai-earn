"""Opportunity Intelligence Engine (Phase B).

Provides owner-scoped:
  1. Owner skill & preference profile (`owner_profiles`).
  2. Permitted source registration, pause/resume, revoke, and durable
     lease-fenced scheduled synchronization (`opportunity_sources` +
     `opportunity_sync_runs`) with isolated per-source error handling and
     exponential backoff.
  3. Canonical URL + normalized-title deduplication before importing into
     `Opportunities`.
  4. Transparent multi-factor ranking & explicit verification states
     (`discovered`, `source_checked`, `independently_verified`, `suspicious`,
     `expired`, `pursuing`, `rejected`, `archived`) that never confuse a
     numerical score with external verification.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from typing import Any, Callable

from .auth import AccessDenied, AuthService
from .connectors.base import ConnectorError, _connector_id
from .connectors.sources import (
    GitHubPublicBountySource,
    ManualURLSource,
    RSSJobFeedSource,
    SourceAdapter,
    canonicalize_url,
    validate_public_fetch_url,
)
from .opportunities import Opportunities, OpportunityError
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError

_MIN_SCHEDULE_MINUTES = 5
_MAX_SCHEDULE_MINUTES = 10080
_LEASE_SECONDS = 120
_VALID_CATEGORIES = frozenset({
    "freelance",
    "software_contract",
    "research_internship",
    "paid_competition",
    "hackathon",
    "grant_fellowship",
    "bug_bounty",
    "public_tender",
    "remote_contract",
    "digital_services",
})
_HIGH_CREDIBILITY_HOSTS = frozenset({
    "github.com",
    "api.github.com",
    "grants.gov",
    "europa.eu",
})


class OpportunityIntelError(Exception):
    """Invalid source config, profile validation error, or sync failure."""


def _clean_str_list(items: Any, *, max_items: int = 40, max_len: int = 80) -> list[str]:
    if not isinstance(items, list):
        raise OpportunityIntelError("Expected a list of strings.")
    out: list[str] = []
    for item in items[:max_items]:
        if not isinstance(item, str):
            raise OpportunityIntelError("List items must be strings.")
        val = item.strip()
        if not val:
            continue
        if len(val) > max_len or any(ord(c) < 32 or ord(c) == 127 for c in val):
            raise OpportunityIntelError("Invalid string entry.")
        if val not in out:
            out.append(val)
    return out


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _version_check(conn) -> None:
    ver = conn.execute("PRAGMA user_version").fetchone()[0]
    if ver < 31:
        raise StateStorageError("State schema version 31 is required for Opportunity Intelligence.")


class OpportunityIntelService:
    """Owner-scoped discovery scheduler, deduplicator, and ranking engine."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._opportunities = Opportunities(auth, state)
        self._opener = opener

    # ---- Owner Skill & Preference Profile ---------------------------------

    def get_profile(self, token: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version_check(conn)
            row = conn.execute(
                "SELECT * FROM owner_profiles WHERE owner_id=?",
                (owner,),
            ).fetchone()
            if row is None:
                return {
                    "configured": False,
                    "skills": [],
                    "preferred_categories": [],
                    "min_budget_paise": 0,
                    "max_hours_per_week": 20,
                    "currency": "INR",
                    "bio": "",
                }
            return {
                "configured": True,
                "skills": json.loads(row["skills_json"]),
                "preferred_categories": json.loads(row["preferred_categories_json"]),
                "min_budget_paise": row["min_budget_paise"],
                "max_hours_per_week": row["max_hours_per_week"],
                "currency": row["currency"],
                "bio": row["bio"],
                "updated_at": row["updated_at"],
            }

    def update_profile(
        self,
        token: str,
        *,
        skills: list[str],
        preferred_categories: list[str] | None = None,
        min_budget_paise: int = 0,
        max_hours_per_week: int = 20,
        bio: str = "",
    ) -> dict[str, Any]:
        clean_skills = _clean_str_list(skills)
        clean_cats = _clean_str_list(preferred_categories or [])
        for cat in clean_cats:
            if cat not in _VALID_CATEGORIES:
                raise OpportunityIntelError(f"Unsupported category: {cat}")
        if type(min_budget_paise) is not int or not 0 <= min_budget_paise <= 1_000_000_000_000:
            raise OpportunityIntelError("Invalid minimum budget.")
        if type(max_hours_per_week) is not int or not 1 <= max_hours_per_week <= 168:
            raise OpportunityIntelError("max_hours_per_week must be 1..168.")
        if not isinstance(bio, str) or len(bio) > 2000 or any(ord(c) < 32 and c not in "\n\t" for c in bio):
            raise OpportunityIntelError("Invalid profile bio.")

        skills_json = json.dumps(clean_skills, ensure_ascii=True)
        cats_json = json.dumps(clean_cats, ensure_ascii=True)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            existing = conn.execute(
                "SELECT created_at FROM owner_profiles WHERE owner_id=?",
                (owner,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT INTO owner_profiles(owner_id, skills_json, preferred_categories_json, min_budget_paise, max_hours_per_week, currency, bio, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,'INR',?,?,?)",
                    (owner, skills_json, cats_json, min_budget_paise, max_hours_per_week, bio.strip(), now, now),
                )
            else:
                conn.execute(
                    "UPDATE owner_profiles SET skills_json=?, preferred_categories_json=?, min_budget_paise=?, max_hours_per_week=?, bio=?, updated_at=? WHERE owner_id=?",
                    (skills_json, cats_json, min_budget_paise, max_hours_per_week, bio.strip(), now, owner),
                )
        return self.get_profile(token)

    # ---- Source Configuration & Scheduled Sync ----------------------------

    def register_source(
        self,
        token: str,
        *,
        source_id: str,
        source_name: str,
        source_kind: str,
        config: dict[str, Any] | None = None,
        categories: list[str] | None = None,
        schedule_minutes: int = 60,
    ) -> dict[str, Any]:
        try:
            _connector_id(source_id)
        except ConnectorError as exc:
            raise OpportunityIntelError(str(exc)) from exc
        if not isinstance(source_name, str) or not 1 <= len(source_name.strip()) <= 120:
            raise OpportunityIntelError("Invalid source_name.")
        if source_kind not in {"github_public", "rss_feed", "manual_url"}:
            raise OpportunityIntelError("source_kind must be github_public, rss_feed, or manual_url.")
        if type(schedule_minutes) is not int or not _MIN_SCHEDULE_MINUTES <= schedule_minutes <= _MAX_SCHEDULE_MINUTES:
            raise OpportunityIntelError("schedule_minutes must be 5..10080.")
        cfg = dict(config or {})
        cfg["kind"] = source_kind
        if source_kind == "rss_feed":
            feed_url = cfg.get("feed_url")
            if not isinstance(feed_url, str) or not feed_url.strip():
                raise OpportunityIntelError("rss_feed requires config.feed_url.")
            try:
                cfg["feed_url"] = validate_public_fetch_url(feed_url)
            except ConnectorError as exc:
                raise OpportunityIntelError(str(exc)) from exc
        elif source_kind == "github_public":
            query = str(cfg.get("query") or 'is:issue is:open (bounty OR "help wanted" OR paid) sort:updated-desc').strip()
            if not 1 <= len(query) <= 256:
                raise OpportunityIntelError("Invalid GitHub query.")
            cfg["query"] = query
        elif source_kind == "manual_url":
            if "entries" not in cfg and isinstance(cfg.get("url"), str) and cfg["url"].strip():
                try:
                    valid_url = validate_public_fetch_url(cfg["url"])
                except ConnectorError as exc:
                    raise OpportunityIntelError(str(exc)) from exc
                cfg["entries"] = [{"title": source_name.strip(), "source_url": valid_url}]
                cfg["url"] = valid_url

        cats = _clean_str_list(categories or (["software_contract", "bug_bounty"] if source_kind == "github_public" else ["remote_contract"]))
        for c in cats:
            if c not in _VALID_CATEGORIES:
                raise OpportunityIntelError(f"Unsupported category: {c}")
        cfg_json = json.dumps(cfg, ensure_ascii=True, separators=(",", ":"))
        if len(cfg_json) > 4000:
            raise OpportunityIntelError("Source configuration is too large.")
        cats_json = json.dumps(cats, ensure_ascii=True, separators=(",", ":"))

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            existing = conn.execute(
                "SELECT id FROM opportunity_sources WHERE source_id=? AND owner_id=?",
                (source_id, owner),
            ).fetchone()
            if existing is not None:
                row_id = existing["id"]
                conn.execute(
                    "UPDATE opportunity_sources SET source_name=?, categories_json=?, config_json=?, schedule_minutes=?, enabled=1, paused=0, status='connected', error_status='', updated_at=? WHERE id=? AND owner_id=?",
                    (source_name.strip(), cats_json, cfg_json, schedule_minutes, now, row_id, owner),
                )
            else:
                row_id = secrets.token_hex(16)
                conn.execute(
                    "INSERT INTO opportunity_sources(id, owner_id, source_id, source_name, categories_json, config_json, schedule_minutes, enabled, paused, status, last_sync_at, last_success_at, next_sync_at, error_status, consecutive_failures, created_at, updated_at) "
                    "VALUES(?,?,?,?,?,?,?,1,0,'connected',0,0,?,'',0,?,?)",
                    (row_id, owner, source_id, source_name.strip(), cats_json, cfg_json, schedule_minutes, now, now, now),
                )
            row = conn.execute("SELECT * FROM opportunity_sources WHERE id=? AND owner_id=?", (row_id, owner)).fetchone()
            return self._row_to_source_dict(row)

    def list_sources(self, token: str) -> list[dict[str, Any]]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version_check(conn)
            rows = conn.execute(
                "SELECT * FROM opportunity_sources WHERE owner_id=? ORDER BY created_at, id",
                (owner,),
            ).fetchall()
            return [self._row_to_source_dict(r) for r in rows]

    def set_source_state(self, token: str, source_row_id: str, action: str) -> dict[str, Any]:
        if action not in {"pause", "resume", "revoke"}:
            raise OpportunityIntelError("Action must be pause, resume, or revoke.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            row = conn.execute(
                "SELECT * FROM opportunity_sources WHERE id=? AND owner_id=?",
                (source_row_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if action == "pause":
                conn.execute(
                    "UPDATE opportunity_sources SET paused=1, updated_at=? WHERE id=? AND owner_id=?",
                    (now, source_row_id, owner),
                )
            elif action == "resume":
                if row["status"] == "revoked":
                    raise OpportunityIntelError("Revoked source cannot be resumed; re-register to authorize.")
                conn.execute(
                    "UPDATE opportunity_sources SET paused=0, enabled=1, status='connected', error_status='', next_sync_at=?, updated_at=? WHERE id=? AND owner_id=?",
                    (now, now, source_row_id, owner),
                )
            else:
                conn.execute(
                    "UPDATE opportunity_sources SET enabled=0, paused=1, status='revoked', error_status='revoked_by_owner', updated_at=? WHERE id=? AND owner_id=?",
                    (now, source_row_id, owner),
                )
            updated = conn.execute("SELECT * FROM opportunity_sources WHERE id=? AND owner_id=?", (source_row_id, owner)).fetchone()
            return self._row_to_source_dict(updated)

    def _build_adapter(self, source_row: dict[str, Any]) -> SourceAdapter:
        cfg = source_row["config"]
        kind = cfg.get("kind")
        if kind == "github_public":
            return GitHubPublicBountySource(query=cfg.get("query") or "is:issue is:open bounty", opener=self._opener)
        if kind == "rss_feed":
            return RSSJobFeedSource(
                feed_url=cfg["feed_url"],
                source_id=source_row["source_id"],
                source_name=source_row["source_name"],
                category=(source_row["categories"][0] if source_row["categories"] else "remote_contract"),
                opener=self._opener,
            )
        if kind == "manual_url":
            return ManualURLSource(cfg.get("entries") or [])
        raise OpportunityIntelError("Unsupported source kind.")

    def sync_source(
        self,
        token: str,
        source_row_id: str,
        *,
        limit: int = 15,
        adapter_override: SourceAdapter | None = None,
    ) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise OpportunityIntelError("limit must be 1..50.")

        # 1) Claim durable lease inside transaction
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            row = conn.execute(
                "SELECT * FROM opportunity_sources WHERE id=? AND owner_id=?",
                (source_row_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] == "revoked" or row["enabled"] == 0:
                raise OpportunityIntelError("Source is disabled or revoked.")
            if row["paused"] == 1:
                raise OpportunityIntelError("Source is paused.")
            active = conn.execute(
                "SELECT id FROM opportunity_sync_runs WHERE source_row_id=? AND owner_id=? AND status='running' AND leased_until>?",
                (source_row_id, owner, now),
            ).fetchone()
            if active is not None:
                raise OpportunityIntelError("A sync run is already active for this source.")
            src_dict = self._row_to_source_dict(row)
            run_id = secrets.token_hex(16)
            lease_id = secrets.token_hex(16)
            conn.execute(
                "INSERT INTO opportunity_sync_runs(id, owner_id, source_row_id, status, lease_id, leased_until, fetched_count, imported_count, deduplicated_count, error_detail, started_at, finished_at) "
                "VALUES(?,?,?,'running',?,?,0,0,0,'',?,0)",
                (run_id, owner, source_row_id, lease_id, now + _LEASE_SECONDS, now),
            )
            existing_rows = conn.execute(
                "SELECT title, source_url FROM opportunities WHERE owner_id=?",
                (owner,),
            ).fetchall()
            existing_urls: set[str] = set()
            existing_titles: set[str] = set()
            for ex in existing_rows:
                try:
                    existing_urls.add(canonicalize_url(ex["source_url"]))
                except Exception:
                    existing_urls.add(ex["source_url"])
                nt = _norm_title(ex["title"])
                if nt:
                    existing_titles.add(nt)

        # 2) Perform bounded network/adapter fetch outside SQLite write lock
        adapter = adapter_override or self._build_adapter(src_dict)
        fetched: list[dict[str, Any]] = []
        fetch_error: str | None = None
        try:
            fetched = adapter.fetch_opportunities(owner_id=owner, limit=limit)
        except Exception as exc:
            fetch_error = str(exc)[:450] or "Source fetch failed."

        if fetch_error is not None:
            with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now2):
                _version_check(conn)
                row2 = conn.execute(
                    "SELECT consecutive_failures, schedule_minutes FROM opportunity_sources WHERE id=? AND owner_id=?",
                    (source_row_id, owner_id),
                ).fetchone()
                failures = int(row2["consecutive_failures"]) + 1 if row2 else 1
                backoff_sec = min(int(row2["schedule_minutes"]) * 60 * (2 ** min(failures - 1, 5)), 86400 * 7) if row2 else 300
                status_val = "rate_limited" if "rate limit" in fetch_error.lower() else "temporarily_unavailable"
                conn.execute(
                    "UPDATE opportunity_sources SET status=?, error_status=?, consecutive_failures=?, last_sync_at=?, next_sync_at=?, updated_at=? WHERE id=? AND owner_id=?",
                    (status_val, fetch_error, failures, now2, now2 + backoff_sec, now2, source_row_id, owner_id),
                )
                conn.execute(
                    "UPDATE opportunity_sync_runs SET status='failed', error_detail=?, finished_at=? WHERE id=? AND owner_id=? AND lease_id=?",
                    (fetch_error, now2, run_id, owner_id, lease_id),
                )
            return {
                "run_id": run_id,
                "source_id": src_dict["source_id"],
                "status": "failed",
                "error": fetch_error,
                "fetched": 0,
                "imported": 0,
                "deduplicated": 0,
            }

        # 3) Deduplicate and import via existing Opportunities.create
        imported_ids: list[str] = []
        deduped_count = 0
        for item in fetched:
            canon = item.get("canonical_url") or canonicalize_url(item["source_url"])
            nt = _norm_title(item.get("title", ""))
            if canon in existing_urls or (nt and nt in existing_titles):
                deduped_count += 1
                continue
            existing_urls.add(canon)
            if nt:
                existing_titles.add(nt)
            op_key = f"sync_{src_dict['source_id'][:20]}_{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:16]}"
            try:
                created_id = self._opportunities.create(
                    token,
                    item["title"],
                    canon,
                    int(item.get("budget_paise") or 0),
                    operation_key=op_key,
                    deadline_at=int(item.get("deadline_at") or 0),
                    risk_level=str(item.get("risk_level")) if item.get("risk_level") in {"low", "medium", "high", "unknown"} else "unknown",
                    skill_tags=str(item.get("required_skills") or "")[:500],
                    source_type="connector",
                    connector_id=src_dict["source_id"][:64],
                )
                imported_ids.append(created_id)
            except OpportunityError:
                deduped_count += 1

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner_id, now3):
            _version_check(conn)
            sched_min = int(
                conn.execute(
                    "SELECT schedule_minutes FROM opportunity_sources WHERE id=? AND owner_id=?",
                    (source_row_id, owner_id),
                ).fetchone()["schedule_minutes"]
            )
            conn.execute(
                "UPDATE opportunity_sources SET status='connected', error_status='', consecutive_failures=0, last_sync_at=?, last_success_at=?, next_sync_at=?, updated_at=? WHERE id=? AND owner_id=?",
                (now3, now3, now3 + sched_min * 60, now3, source_row_id, owner_id),
            )
            conn.execute(
                "UPDATE opportunity_sync_runs SET status='succeeded', fetched_count=?, imported_count=?, deduplicated_count=?, finished_at=? WHERE id=? AND owner_id=? AND lease_id=?",
                (len(fetched), len(imported_ids), deduped_count, now3, run_id, owner_id, lease_id),
            )
        return {
            "run_id": run_id,
            "source_id": src_dict["source_id"],
            "status": "succeeded",
            "fetched": len(fetched),
            "imported": len(imported_ids),
            "deduplicated": deduped_count,
            "imported_ids": imported_ids,
        }

    def run_due_syncs(self, token: str, *, limit_per_source: int = 10) -> list[dict[str, Any]]:
        """Run all enabled, unpaused sources whose next_sync_at <= now; isolate failures."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            due = conn.execute(
                "SELECT id FROM opportunity_sources WHERE owner_id=? AND enabled=1 AND paused=0 AND status!='revoked' AND next_sync_at<=? ORDER BY next_sync_at, id",
                (owner, now),
            ).fetchall()
        results: list[dict[str, Any]] = []
        for row in due:
            try:
                results.append(self.sync_source(token, row["id"], limit=limit_per_source))
            except Exception as exc:
                results.append({"source_row_id": row["id"], "status": "failed", "error": str(exc)})
        return results

    def list_sync_runs(self, token: str, *, limit: int = 20) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise OpportunityIntelError("limit must be 1..100.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version_check(conn)
            rows = conn.execute(
                "SELECT r.*, s.source_id, s.source_name FROM opportunity_sync_runs r "
                "JOIN opportunity_sources s ON s.id=r.source_row_id AND s.owner_id=r.owner_id "
                "WHERE r.owner_id=? ORDER BY r.started_at DESC, r.id DESC LIMIT ?",
                (owner, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def cancel_sync_run(self, token: str, run_id: str) -> dict[str, Any]:
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            row = conn.execute(
                "SELECT * FROM opportunity_sync_runs WHERE id=? AND owner_id=?",
                (run_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            if row["status"] != "running":
                raise OpportunityIntelError("Only running syncs can be cancelled.")
            conn.execute(
                "UPDATE opportunity_sync_runs SET status='cancelled', error_detail='cancelled_by_owner', finished_at=? WHERE id=? AND owner_id=?",
                (now, run_id, owner),
            )
            return dict(conn.execute("SELECT * FROM opportunity_sync_runs WHERE id=? AND owner_id=?", (run_id, owner)).fetchone())

    # ---- Manual URL Import with Canonical Deduplication -------------------

    def import_manual_url(
        self,
        token: str,
        *,
        title: str,
        source_url: str,
        budget_paise: int = 0,
        deadline_at: int = 0,
        risk_level: str = "unknown",
        skill_tags: str = "",
        allow_title_duplicate: bool = False,
    ) -> dict[str, Any]:
        try:
            canon = canonicalize_url(source_url)
        except ConnectorError as exc:
            raise OpportunityIntelError(str(exc)) from exc
        norm_title = _norm_title(title)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version_check(conn)
            rows = conn.execute("SELECT id, title, source_url FROM opportunities WHERE owner_id=? ORDER BY created_at ASC, id ASC", (owner,)).fetchall()
            for r in rows:
                try:
                    existing_canon = canonicalize_url(r["source_url"])
                except Exception:
                    existing_canon = r["source_url"]
                if existing_canon == canon:
                    return {"id": r["id"], "deduplicated": True, "match_reason": "canonical_url", "canonical_url": canon}
                if not allow_title_duplicate and norm_title and _norm_title(r["title"]) == norm_title:
                    return {"id": r["id"], "deduplicated": True, "match_reason": "normalized_title", "canonical_url": canon}
        op_key = f"manual_{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:20]}"
        created = self._opportunities.create(
            token,
            title,
            canon,
            budget_paise,
            operation_key=op_key,
            deadline_at=deadline_at,
            risk_level=risk_level,
            skill_tags=skill_tags,
            source_type="manual",
        )
        return {"id": created, "deduplicated": False, "match_reason": None, "canonical_url": canon}

    def find_duplicates(self, token: str) -> dict[str, Any]:
        """Detect canonical-URL and normalized-title duplicates across owner opportunities."""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            _version_check(conn)
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            rows = conn.execute(
                "SELECT id, title, source_url, source_type, status, created_at FROM opportunities WHERE owner_id=? ORDER BY created_at ASC, id ASC",
                (owner,),
            ).fetchall()
            links: list[dict[str, Any]] = []
            linked_ids: set[str] = set()
            if ver >= 32:
                link_rows = conn.execute(
                    "SELECT * FROM opportunity_links WHERE owner_id=? ORDER BY created_at ASC, id ASC",
                    (owner,),
                ).fetchall()
                links = [dict(lr) for lr in link_rows]
                linked_ids = {lr["opportunity_id"] for lr in link_rows}

        by_url: dict[str, list[dict[str, Any]]] = {}
        by_title: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            item = dict(r)
            try:
                canon = canonicalize_url(item["source_url"])
            except Exception:
                canon = item["source_url"]
            item["canonical_url"] = canon
            item["normalized_title"] = _norm_title(item["title"])
            item["linked"] = item["id"] in linked_ids
            by_url.setdefault(canon, []).append(item)
            if item["normalized_title"]:
                by_title.setdefault(item["normalized_title"], []).append(item)

        groups: list[dict[str, Any]] = []
        seen_pairs: set[tuple[str, str]] = set()
        for reason, bucket in (("canonical_url", by_url), ("normalized_title", by_title)):
            for key_val, items in bucket.items():
                if len(items) < 2:
                    continue
                canonical = items[0]
                for dup in items[1:]:
                    pair = (canonical["id"], dup["id"])
                    if pair in seen_pairs:
                        continue
                    seen_pairs.add(pair)
                    groups.append({
                        "match_reason": reason,
                        "match_key": key_val,
                        "canonical_opportunity_id": canonical["id"],
                        "duplicate_opportunity_id": dup["id"],
                        "canonical_title": canonical["title"],
                        "duplicate_title": dup["title"],
                        "already_linked": dup["id"] in linked_ids,
                    })
        return {
            "duplicate_groups": groups,
            "linked_duplicates": links,
            "total_candidates": len(groups),
        }

    def link_duplicate(
        self,
        token: str,
        opportunity_id: str,
        canonical_opportunity_id: str,
        *,
        match_reason: str = "manual_merge",
    ) -> dict[str, Any]:
        """Persist an owner-scoped duplicate relationship between two opportunities."""
        if match_reason not in {"canonical_url", "normalized_title", "manual_merge"}:
            raise OpportunityIntelError("match_reason must be canonical_url, normalized_title, or manual_merge.")
        if opportunity_id == canonical_opportunity_id:
            raise OpportunityIntelError("Cannot link an opportunity to itself.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            _version_check(conn)
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            if ver < 32:
                raise StateStorageError("State schema version 32 is required for duplicate linking.")
            dup = conn.execute("SELECT * FROM opportunities WHERE id=? AND owner_id=?", (opportunity_id, owner)).fetchone()
            canon = conn.execute("SELECT * FROM opportunities WHERE id=? AND owner_id=?", (canonical_opportunity_id, owner)).fetchone()
            if dup is None or canon is None:
                raise AccessDenied("Access denied.")
            try:
                canon_url = canonicalize_url(canon["source_url"])
            except Exception:
                canon_url = canon["source_url"]
            norm_title = (_norm_title(canon["title"]) or canon["title"])[:200]
            existing = conn.execute(
                "SELECT id FROM opportunity_links WHERE opportunity_id=? AND owner_id=?",
                (opportunity_id, owner),
            ).fetchone()
            if existing is not None:
                link_id = existing["id"]
                conn.execute(
                    "UPDATE opportunity_links SET canonical_opportunity_id=?, canonical_url=?, normalized_title=?, match_reason=? WHERE id=? AND owner_id=?",
                    (canonical_opportunity_id, canon_url, norm_title, match_reason, link_id, owner),
                )
            else:
                link_id = secrets.token_hex(16)
                conn.execute(
                    "INSERT INTO opportunity_links(id, owner_id, opportunity_id, canonical_opportunity_id, canonical_url, normalized_title, match_reason, created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (link_id, owner, opportunity_id, canonical_opportunity_id, canon_url, norm_title, match_reason, now),
                )
            conn.execute(
                "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "opportunity_duplicate_linked", "opportunity_link", link_id),
            )
            row = conn.execute("SELECT * FROM opportunity_links WHERE id=? AND owner_id=?", (link_id, owner)).fetchone()
            return dict(row)

    def select_for_proposal(
        self,
        token: str,
        opportunity_id: str,
        *,
        operation_key: str,
    ) -> dict[str, Any]:
        """Validate, evaluate, and advance an opportunity to pursuing for proposal drafting."""
        opp = self._opportunities.get(token, opportunity_id)
        if opp["status"] in {"dismissed", "archived"}:
            raise OpportunityIntelError(f"Cannot select a {opp['status']} opportunity.")
        now = int(time.time())
        deadline = int(opp.get("deadline_at") or 0)
        if deadline > 0 and deadline < now:
            raise OpportunityIntelError("Cannot select an expired opportunity.")
        from .opportunities import verify_source_tos
        verify_source_tos(opp["source_url"])
        status = opp["status"]
        if status == "discovered":
            self._opportunities.vetted(token, opportunity_id, operation_key=f"{operation_key}_vet"[:128])
            status = "vetted"
        if status == "vetted":
            self._opportunities.pursuing(token, opportunity_id, operation_key=f"{operation_key}_pursue"[:128])
        updated = self._opportunities.get(token, opportunity_id)
        radar_list = self.rank_radar(token, limit=100)
        radar_match = next((r.get("radar") for r in radar_list if r["id"] == opportunity_id), None)
        return {
            "opportunity": updated,
            "radar": radar_match,
            "selected_for_proposal": updated["status"] == "pursuing",
        }

    # ---- Transparent Multi-Factor Scoring & Verification Engine -----------

    def rank_radar(self, token: str, *, limit: int = 30) -> list[dict[str, Any]]:
        """Score & rank owner opportunities transparently without conflating score with verification."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise OpportunityIntelError("limit must be 1..100.")
        profile = self.get_profile(token)
        owner_skills = {s.lower() for s in profile["skills"]}
        min_budget = int(profile["min_budget_paise"])
        items = self._opportunities.explain_ranking(token, limit=100)
        now = int(time.time())
        enriched: list[dict[str, Any]] = []
        for item in items:
            raw_tags = [t.strip().lower() for t in str(item.get("skill_tags") or "").split(",") if t.strip()]
            matched_skills = [t for t in raw_tags if t in owner_skills]
            missing_skills = [t for t in raw_tags if owner_skills and t not in owner_skills]
            if not raw_tags:
                skill_score = 10
                skill_match_pct = 0
            elif not owner_skills:
                skill_score = 12
                skill_match_pct = 50
            else:
                skill_match_pct = int(round((len(matched_skills) / max(len(raw_tags), 1)) * 100))
                skill_score = min(25, int(round((len(matched_skills) / len(raw_tags)) * 25)))

            budget = int(item.get("budget_paise") or 0)
            if budget <= 0:
                budget_score = 4
            elif min_budget > 0 and budget >= min_budget:
                budget_score = 20
            elif min_budget > 0:
                budget_score = max(5, int(round((budget / min_budget) * 16)))
            else:
                budget_score = min(20, 8 + (budget // 250_000))

            # Effort & deadline feasibility
            est_hours = max(4, min(80, 8 + (budget // 100_000) * 4 if budget > 0 else 12))
            deadline = int(item.get("deadline_at") or 0)
            expired = deadline > 0 and deadline < now
            if expired:
                deadline_score = 0
                effort_fit = 0
            elif deadline == 0:
                deadline_score = 7
                effort_fit = 12
            else:
                days = (deadline - now) / 86400
                deadline_score = 10 if days >= 14 else (6 if days >= 3 else 2)
                effort_fit = 15 if days * 4 >= est_hours else 6

            # Source credibility & risk
            url = str(item.get("source_url") or "")
            host = ""
            try:
                from urllib.parse import urlsplit
                host = (urlsplit(url).hostname or "").lower()
            except Exception:
                host = ""
            source_cred = 9 if host in _HIGH_CREDIBILITY_HOSTS or any(host.endswith("." + h) for h in _HIGH_CREDIBILITY_HOSTS) else 6
            risk_map = {"low": 10, "medium": 6, "unknown": 4, "high": 1}
            risk_score = risk_map.get(str(item.get("risk_level")), 4)
            eligibility_score = 8 if item.get("source_type") == "connector" else 6

            overall = min(100, skill_score + budget_score + effort_fit + deadline_score + source_cred + eligibility_score + risk_score)

            # Distinct verification state (never equal to score!)
            status = item.get("status", "discovered")
            if expired:
                ver_state = "expired"
            elif status == "pursuing":
                ver_state = "pursuing"
            elif status == "dismissed":
                ver_state = "rejected"
            elif status == "archived":
                ver_state = "archived"
            elif item.get("risk_level") == "high":
                ver_state = "suspicious"
            elif item.get("source_type") == "connector" and item.get("evidence_score", 0) >= 60:
                ver_state = "source_checked"
            else:
                ver_state = "discovered"

            reasons_for: list[str] = []
            reasons_against: list[str] = []
            missing_info: list[str] = []
            if matched_skills:
                reasons_for.append(f"Matches owner skills: {', '.join(matched_skills)}")
            if budget >= max(min_budget, 1):
                reasons_for.append(f"Budget ({budget // 100} INR) meets threshold")
            if source_cred >= 8:
                reasons_for.append(f"Retrieved from established host ({host})")
            if budget == 0:
                missing_info.append("Budget not specified in listing")
            if deadline == 0:
                missing_info.append("Deadline not specified")
            if not raw_tags:
                missing_info.append("Skill tags missing")
            if missing_skills:
                reasons_against.append(f"Unmatched skills: {', '.join(missing_skills[:5])}")
            if item.get("risk_level") == "high":
                reasons_against.append("Marked high payment/listing risk")
            if expired:
                reasons_against.append("Deadline has passed")

            out = dict(item)
            out["radar"] = {
                "overall_score": overall,
                "score_not_verification_note": "Score is a local prioritization heuristic, NOT external verification.",
                "verification_state": ver_state,
                "skill_match_pct": skill_match_pct,
                "matched_skills": matched_skills,
                "missing_skills": missing_skills,
                "expected_effort_hours": est_hours,
                "evidence_quality": "moderate" if item.get("evidence_score", 0) >= 60 else "low",
                "competition_note": "Competition unknown (no verified applicant count from source)",
                "breakdown": {
                    "skill_compatibility_25": skill_score,
                    "budget_attractiveness_20": budget_score,
                    "effort_fit_15": effort_fit,
                    "deadline_feasibility_10": deadline_score,
                    "source_credibility_10": source_cred,
                    "eligibility_10": eligibility_score,
                    "payment_risk_10": risk_score,
                },
                "why_recommended": reasons_for or ["Manual review recommended before pursuing"],
                "why_rejected": reasons_against,
                "missing_information": missing_info,
                "last_checked_at": item.get("updated_at") or item.get("created_at") or now,
            }
            enriched.append(out)
        enriched.sort(key=lambda x: (-x["radar"]["overall_score"], -int(x.get("budget_paise") or 0), x["id"]))
        return enriched[:limit]

    @staticmethod
    def _row_to_source_dict(row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "source_name": row["source_name"],
            "categories": json.loads(row["categories_json"]),
            "config": json.loads(row["config_json"]),
            "schedule_minutes": row["schedule_minutes"],
            "enabled": bool(row["enabled"]),
            "paused": bool(row["paused"]),
            "status": row["status"],
            "last_sync_at": row["last_sync_at"],
            "last_success_at": row["last_success_at"],
            "next_sync_at": row["next_sync_at"],
            "error_status": row["error_status"],
            "consecutive_failures": row["consecutive_failures"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
