"""Private SQLite metadata store for versions, jobs, approvals, and audit events.

This store is intentionally separate from the product's business/state databases.
It contains no credentials and all project/job reads require an explicit tenant.
"""

from __future__ import annotations

from contextlib import contextmanager
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any, Iterator, Mapping, Sequence

from ..storage.development_sqlite_backend import DevelopmentSQLiteBackend
from .models import (
    BuildJobState,
    IdempotencyConflictError,
    InputPolicyError,
    InvalidTransitionError,
    JOB_TRANSITIONS,
    ProjectNotFoundError,
)
from .policy import validate_actor_id, validate_identifier, validate_idempotency_key
from .secret_scan import contains_secret_material


_PROPOSAL_TTL_SECONDS = 15 * 60
_TERMINAL_STATES = {BuildJobState.COMPLETED.value, BuildJobState.FAILED.value, BuildJobState.CANCELLED.value}
_ACTIVE_STATES = {
    BuildJobState.PREPARING.value,
    BuildJobState.BUILDING.value,
    BuildJobState.TESTING.value,
}


class DevelopmentStore:
    """Transactional job/version store using owner-scoped queries and append-only events."""

    def __init__(self, database_path: str | Path, *, max_versions_per_project: int = 50) -> None:
        path = Path(database_path).expanduser()
        if not path.is_absolute():
            raise InputPolicyError("Development-engine database path must be absolute.")
        if type(max_versions_per_project) is not int or not 2 <= max_versions_per_project <= 500:
            raise InputPolicyError("Version history retention is outside the allowed bounds.")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.parent.is_symlink() or (path.exists() and path.is_symlink()):
            raise InputPolicyError("Development-engine database cannot be a symlink.")
        os.chmod(path.parent, 0o700)
        if path.exists() and not path.is_file():
            raise InputPolicyError("Development-engine database must be a regular file.")
        self.path = path
        self.max_versions_per_project = max_versions_per_project
        self._sqlite_backend = DevelopmentSQLiteBackend(path)
        self._initialize()
        if self.path.exists():
            os.chmod(self.path, 0o600)

    def _connect(self) -> sqlite3.Connection:
        return self._sqlite_backend.connect()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            self._sqlite_backend.enable_write_ahead_logging(connection)
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS development_projects (
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (tenant_id, project_id)
                );
                CREATE TABLE IF NOT EXISTS development_versions (
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    actor_id TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    snapshot BLOB NOT NULL,
                    created_at INTEGER NOT NULL,
                    PRIMARY KEY (tenant_id, project_id, revision),
                    FOREIGN KEY (tenant_id, project_id)
                        REFERENCES development_projects(tenant_id, project_id)
                        ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS development_jobs (
                    id TEXT PRIMARY KEY NOT NULL,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    profiles_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    workspace_revision INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    worker_id TEXT,
                    lease_until INTEGER,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    diagnostics_json TEXT NOT NULL DEFAULT '[]',
                    error_code TEXT,
                    repair_proposal_id TEXT,
                    UNIQUE (tenant_id, idempotency_key),
                    FOREIGN KEY (tenant_id, project_id)
                        REFERENCES development_projects(tenant_id, project_id)
                        ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS development_jobs_claim_idx
                    ON development_jobs(state, created_at, id);
                CREATE INDEX IF NOT EXISTS development_jobs_tenant_idx
                    ON development_jobs(tenant_id, project_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS development_job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    occurred_at INTEGER NOT NULL,
                    actor_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    from_state TEXT,
                    to_state TEXT,
                    details_json TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES development_jobs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS development_job_events_job_idx
                    ON development_job_events(tenant_id, job_id, id);
                CREATE TABLE IF NOT EXISTS development_proposals (
                    id TEXT PRIMARY KEY NOT NULL,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    job_id TEXT,
                    proposal_type TEXT NOT NULL CHECK(proposal_type IN ('repair', 'delete')),
                    status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected')),
                    created_by TEXT NOT NULL,
                    approved_by TEXT,
                    workspace_revision INTEGER NOT NULL,
                    changes_json TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL DEFAULT 0,
                    revoked_at INTEGER,
                    revoked_by TEXT,
                    FOREIGN KEY (tenant_id, project_id)
                        REFERENCES development_projects(tenant_id, project_id)
                        ON DELETE CASCADE,
                    FOREIGN KEY (job_id) REFERENCES development_jobs(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS development_proposals_owner_idx
                    ON development_proposals(tenant_id, project_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS development_audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    occurred_at INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    resource_id TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS development_audit_project_idx
                    ON development_audit_events(tenant_id, project_id, id);
                CREATE TABLE IF NOT EXISTS development_engine_meta (
                    key TEXT PRIMARY KEY NOT NULL,
                    value TEXT NOT NULL
                );
                INSERT OR IGNORE INTO development_engine_meta(key, value) VALUES('emergency_stop', '0');
                """
            )
            for definition in (
                "expires_at INTEGER NOT NULL DEFAULT 0",
                "revoked_at INTEGER",
                "revoked_by TEXT",
            ):
                try:
                    connection.execute(
                        f"ALTER TABLE development_proposals ADD COLUMN {definition}"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc).lower():
                        raise
        finally:
            connection.close()

    @staticmethod
    def _compact_json(value: Any, *, maximum: int = 65_536) -> str:
        try:
            result = json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise InputPolicyError("Development-engine metadata is not JSON serializable.") from exc
        if len(result) > maximum:
            raise InputPolicyError("Development-engine metadata exceeds its size limit.")
        return result

    @staticmethod
    def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "project_id": row["project_id"],
            "state": row["state"],
            "profiles": json.loads(row["profiles_json"]),
            "created_by": row["created_by"],
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
            "workspace_revision": int(row["workspace_revision"]),
            "attempts": int(row["attempts"]),
            "max_attempts": int(row["max_attempts"]),
            "worker_id": row["worker_id"],
            "lease_until": row["lease_until"],
            "cancel_requested": bool(row["cancel_requested"]),
            "result": json.loads(row["result_json"]),
            "diagnostics": json.loads(row["diagnostics_json"]),
            "error_code": row["error_code"],
            "repair_proposal_id": row["repair_proposal_id"],
        }

    @staticmethod
    def _project_ids(tenant_id: str, project_id: str) -> tuple[str, str]:
        return (
            validate_identifier(tenant_id, "tenant id"),
            validate_identifier(project_id, "project id"),
        )

    def _audit_in_transaction(
        self,
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        action: str,
        resource_id: str = "",
        details: Mapping[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        if not action or len(action) > 80 or any(ord(char) < 32 for char in action):
            raise InputPolicyError("Invalid audit action.")
        connection.execute(
            "INSERT INTO development_audit_events"
            "(tenant_id,project_id,actor_id,occurred_at,action,resource_id,details_json) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                tenant_id,
                project_id,
                validate_actor_id(actor_id),
                int(time.time()) if now is None else now,
                action,
                resource_id[:128],
                self._compact_json(details or {}, maximum=8192),
            ),
        )

    def register_project(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        manifest: Mapping[str, Any],
        snapshot: bytes,
        *,
        now: int | None = None,
    ) -> int:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        manifest_json = self._compact_json(manifest)
        with self._transaction() as connection:
            try:
                connection.execute(
                    "INSERT INTO development_projects(tenant_id,project_id,revision,created_at,updated_at) "
                    "VALUES(?,?,1,?,?)",
                    (tenant_id, project_id, timestamp, timestamp),
                )
            except sqlite3.IntegrityError as exc:
                raise InputPolicyError("Project already exists.") from exc
            connection.execute(
                "INSERT INTO development_versions"
                "(tenant_id,project_id,revision,actor_id,summary_json,manifest_json,snapshot,created_at) "
                "VALUES(?,?,1,?,?,?, ?,?)",
                (
                    tenant_id,
                    project_id,
                    actor_id,
                    self._compact_json({"added": [], "modified": [], "deleted": [], "summary": "Project created."}),
                    manifest_json,
                    sqlite3.Binary(snapshot),
                    timestamp,
                ),
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action="project_created",
                details={"revision": 1, "file_count": len(manifest)},
                now=timestamp,
            )
        return 1

    def project_revision(self, tenant_id: str, project_id: str) -> int:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT revision FROM development_projects WHERE tenant_id=? AND project_id=?",
                (tenant_id, project_id),
            ).fetchone()
        if row is None:
            raise ProjectNotFoundError("Project not found.")
        return int(row["revision"])

    def audit(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        action: str,
        *,
        resource_id: str = "",
        details: Mapping[str, Any] | None = None,
        now: int | None = None,
    ) -> None:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        with self._transaction() as connection:
            exists = connection.execute(
                "SELECT 1 FROM development_projects WHERE tenant_id=? AND project_id=?",
                (tenant_id, project_id),
            ).fetchone()
            if exists is None:
                raise ProjectNotFoundError("Project not found.")
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action=action,
                resource_id=resource_id,
                details=details,
                now=now,
            )

    def latest_manifest(self, tenant_id: str, project_id: str) -> dict[str, Any]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        with self._connect() as connection:
            row = connection.execute(
                "SELECT v.manifest_json FROM development_projects p "
                "JOIN development_versions v ON v.tenant_id=p.tenant_id "
                "AND v.project_id=p.project_id AND v.revision=p.revision "
                "WHERE p.tenant_id=? AND p.project_id=?",
                (tenant_id, project_id),
            ).fetchone()
        if row is None:
            raise ProjectNotFoundError("Project not found.")
        return json.loads(row["manifest_json"])

    def _insert_version(
        self,
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        expected_revision: int,
        manifest: Mapping[str, Any],
        snapshot: bytes,
        summary: Mapping[str, Any],
        now: int,
    ) -> int:
        row = connection.execute(
            "SELECT revision FROM development_projects WHERE tenant_id=? AND project_id=?",
            (tenant_id, project_id),
        ).fetchone()
        if row is None:
            raise ProjectNotFoundError("Project not found.")
        current_revision = int(row["revision"])
        if current_revision != expected_revision:
            raise InvalidTransitionError("Workspace revision changed; refresh before applying changes.")
        revision = current_revision + 1
        connection.execute(
            "INSERT INTO development_versions"
            "(tenant_id,project_id,revision,actor_id,summary_json,manifest_json,snapshot,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (
                tenant_id,
                project_id,
                revision,
                validate_actor_id(actor_id),
                self._compact_json(summary),
                self._compact_json(manifest),
                sqlite3.Binary(snapshot),
                now,
            ),
        )
        connection.execute(
            "UPDATE development_projects SET revision=?,updated_at=? WHERE tenant_id=? AND project_id=?",
            (revision, now, tenant_id, project_id),
        )
        connection.execute(
            "DELETE FROM development_versions WHERE tenant_id=? AND project_id=? "
            "AND revision NOT IN (SELECT revision FROM development_versions "
            "WHERE tenant_id=? AND project_id=? ORDER BY revision DESC LIMIT ?)",
            (tenant_id, project_id, tenant_id, project_id, self.max_versions_per_project),
        )
        return revision

    def save_version(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        *,
        expected_revision: int,
        manifest: Mapping[str, Any],
        snapshot: bytes,
        summary: Mapping[str, Any],
        now: int | None = None,
    ) -> int:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            revision = self._insert_version(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                expected_revision=expected_revision,
                manifest=manifest,
                snapshot=snapshot,
                summary=summary,
                now=timestamp,
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action="workspace_version_created",
                details={"revision": revision, "summary": summary},
                now=timestamp,
            )
        return revision

    def version_history(self, tenant_id: str, project_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        if type(limit) is not int or not 1 <= limit <= 200:
            raise InputPolicyError("Invalid version-history limit.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT revision,actor_id,summary_json,manifest_json,created_at "
                "FROM development_versions WHERE tenant_id=? AND project_id=? "
                "ORDER BY revision DESC LIMIT ?",
                (tenant_id, project_id, limit),
            ).fetchall()
        if not rows:
            raise ProjectNotFoundError("Project not found.")
        return [
            {
                "revision": int(row["revision"]),
                "actor_id": row["actor_id"],
                "summary": json.loads(row["summary_json"]),
                "manifest": json.loads(row["manifest_json"]),
                "created_at": int(row["created_at"]),
            }
            for row in rows
        ]

    def create_job(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        idempotency_key: str,
        request_hash: str,
        profiles: Sequence[str],
        *,
        max_attempts: int = 3,
        now: int | None = None,
    ) -> dict[str, Any]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        actor_id = validate_actor_id(actor_id)
        key = validate_idempotency_key(idempotency_key)
        if not isinstance(request_hash, str) or len(request_hash) != 64:
            raise InputPolicyError("Invalid build request digest.")
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise InputPolicyError("Build retry count is outside the allowed bounds.")
        timestamp = int(time.time()) if now is None else now
        profiles_json = self._compact_json(list(profiles), maximum=512)
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT * FROM development_jobs WHERE tenant_id=? AND idempotency_key=?",
                (tenant_id, key),
            ).fetchone()
            if existing is not None:
                if not hmac.compare_digest(existing["request_hash"], request_hash):
                    raise IdempotencyConflictError("Idempotency key was already used for a different build request.")
                return self._job_dict(existing)
            project = connection.execute(
                "SELECT revision FROM development_projects WHERE tenant_id=? AND project_id=?",
                (tenant_id, project_id),
            ).fetchone()
            if project is None:
                raise ProjectNotFoundError("Project not found.")
            if self._emergency_stopped(connection):
                raise InputPolicyError("Development-engine emergency stop is active.")
            job_id = secrets.token_hex(16)
            revision = int(project["revision"])
            connection.execute(
                "INSERT INTO development_jobs"
                "(id,tenant_id,project_id,idempotency_key,request_hash,profiles_json,state,created_by,"
                "created_at,updated_at,workspace_revision,attempts,max_attempts) "
                "VALUES(?,?,?,?,?,?,'queued',?,?,?,?,0,?)",
                (
                    job_id,
                    tenant_id,
                    project_id,
                    key,
                    request_hash,
                    profiles_json,
                    actor_id,
                    timestamp,
                    timestamp,
                    revision,
                    max_attempts,
                ),
            )
            self._job_event(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                job_id=job_id,
                actor_id=actor_id,
                event="job_queued",
                from_state=None,
                to_state=BuildJobState.QUEUED.value,
                details={"profiles": list(profiles), "workspace_revision": revision},
                now=timestamp,
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action="build_job_queued",
                resource_id=job_id,
                details={"profiles": list(profiles), "workspace_revision": revision},
                now=timestamp,
            )
            row = connection.execute("SELECT * FROM development_jobs WHERE id=?", (job_id,)).fetchone()
            assert row is not None
            return self._job_dict(row)

    def _job_event(
        self,
        connection: sqlite3.Connection,
        *,
        tenant_id: str,
        project_id: str,
        job_id: str,
        actor_id: str,
        event: str,
        from_state: str | None,
        to_state: str | None,
        details: Mapping[str, Any] | None,
        now: int,
    ) -> None:
        connection.execute(
            "INSERT INTO development_job_events"
            "(tenant_id,project_id,job_id,occurred_at,actor_id,event,from_state,to_state,details_json) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                tenant_id,
                project_id,
                job_id,
                now,
                actor_id,
                event,
                from_state,
                to_state,
                self._compact_json(details or {}, maximum=16_384),
            ),
        )

    def get_job(self, tenant_id: str, job_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        if not isinstance(job_id, str) or len(job_id) != 32 or any(char not in "0123456789abcdef" for char in job_id):
            raise InputPolicyError("Invalid build job identifier.")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM development_jobs WHERE id=? AND tenant_id=?", (job_id, tenant_id)
            ).fetchone()
        if row is None:
            raise ProjectNotFoundError("Build job not found.")
        return self._job_dict(row)

    def list_jobs(self, tenant_id: str, project_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        if type(limit) is not int or not 1 <= limit <= 200:
            raise InputPolicyError("Invalid build-job limit.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM development_jobs WHERE tenant_id=? AND project_id=? "
                "ORDER BY created_at DESC LIMIT ?",
                (tenant_id, project_id, limit),
            ).fetchall()
        return [self._job_dict(row) for row in rows]

    def active_attempts(self) -> set[tuple[str, int]]:
        """Return attempt identifiers with a currently leased worker."""
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id,attempts FROM development_jobs WHERE state IN ('preparing','building','testing')"
            ).fetchall()
        return {(row["id"], int(row["attempts"])) for row in rows}

    def claim_next(self, worker_id: str, *, now: int, lease_seconds: int) -> dict[str, Any] | None:
        worker_id = validate_actor_id(worker_id)
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 1800:
            raise InputPolicyError("Invalid worker lease duration.")
        with self._transaction() as connection:
            if self._emergency_stopped(connection):
                return None
            row = connection.execute(
                "SELECT * FROM development_jobs WHERE state='queued' AND attempts<max_attempts "
                "ORDER BY created_at,id LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job_id = row["id"]
            old_state = row["state"]
            until = now + lease_seconds
            connection.execute(
                "UPDATE development_jobs SET state='preparing',attempts=attempts+1,worker_id=?,"
                "lease_until=?,cancel_requested=0,updated_at=? WHERE id=? AND state='queued'",
                (worker_id, until, now, job_id),
            )
            self._job_event(
                connection,
                tenant_id=row["tenant_id"],
                project_id=row["project_id"],
                job_id=job_id,
                actor_id=worker_id,
                event="job_claimed",
                from_state=old_state,
                to_state=BuildJobState.PREPARING.value,
                details={"attempt": int(row["attempts"]) + 1, "lease_until": until},
                now=now,
            )
            result = connection.execute("SELECT * FROM development_jobs WHERE id=?", (job_id,)).fetchone()
            assert result is not None
            return self._job_dict(result)

    def transition_job(
        self,
        tenant_id: str,
        job_id: str,
        new_state: BuildJobState,
        *,
        actor_id: str,
        worker_id: str | None = None,
        result: Mapping[str, Any] | None = None,
        diagnostics: Sequence[Mapping[str, Any]] | None = None,
        error_code: str | None = None,
        details: Mapping[str, Any] | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM development_jobs WHERE id=? AND tenant_id=?", (job_id, tenant_id)
            ).fetchone()
            if row is None:
                raise ProjectNotFoundError("Build job not found.")
            current = BuildJobState(row["state"])
            if new_state not in JOB_TRANSITIONS[current]:
                raise InvalidTransitionError(f"Cannot transition build job from {current.value} to {new_state.value}.")
            if worker_id is not None and row["worker_id"] != worker_id:
                raise InvalidTransitionError("Worker lease is stale.")
            if new_state in {BuildJobState.PREPARING, BuildJobState.BUILDING, BuildJobState.TESTING} and worker_id is None:
                raise InvalidTransitionError("Active build stages require the current worker lease.")
            keep_lease = new_state in {BuildJobState.PREPARING, BuildJobState.BUILDING, BuildJobState.TESTING}
            connection.execute(
                "UPDATE development_jobs SET state=?,updated_at=?,result_json=?,diagnostics_json=?,error_code=?,"
                "worker_id=?,lease_until=? WHERE id=? AND tenant_id=?",
                (
                    new_state.value,
                    timestamp,
                    self._compact_json(result or {}),
                    self._compact_json(list(diagnostics or [])),
                    error_code,
                    row["worker_id"] if keep_lease else None,
                    row["lease_until"] if keep_lease else None,
                    job_id,
                    tenant_id,
                ),
            )
            self._job_event(
                connection,
                tenant_id=tenant_id,
                project_id=row["project_id"],
                job_id=job_id,
                actor_id=actor_id,
                event="job_state_changed",
                from_state=current.value,
                to_state=new_state.value,
                details=details,
                now=timestamp,
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=row["project_id"],
                actor_id=actor_id,
                action="build_job_state_changed",
                resource_id=job_id,
                details={"from": current.value, "to": new_state.value, "error_code": error_code},
                now=timestamp,
            )
            updated = connection.execute("SELECT * FROM development_jobs WHERE id=?", (job_id,)).fetchone()
            assert updated is not None
            return self._job_dict(updated)

    def heartbeat(self, job_id: str, worker_id: str, *, now: int, lease_seconds: int) -> bool:
        if type(lease_seconds) is not int or not 1 <= lease_seconds <= 1800:
            raise InputPolicyError("Invalid worker lease duration.")
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE development_jobs SET lease_until=?,updated_at=? WHERE id=? AND worker_id=? "
                "AND state IN ('preparing','building','testing') AND cancel_requested=0",
                (now + lease_seconds, now, job_id, validate_actor_id(worker_id)),
            )
            return cursor.rowcount == 1

    def cancellation_requested(self, job_id: str, worker_id: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT cancel_requested FROM development_jobs WHERE id=? AND worker_id=?",
                (job_id, validate_actor_id(worker_id)),
            ).fetchone()
            return row is None or bool(row["cancel_requested"]) or self._emergency_stopped(connection)

    def request_cancel(self, tenant_id: str, job_id: str, actor_id: str, *, now: int | None = None) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM development_jobs WHERE id=? AND tenant_id=?", (job_id, tenant_id)
            ).fetchone()
            if row is None:
                raise ProjectNotFoundError("Build job not found.")
            state = BuildJobState(row["state"])
            if state in {BuildJobState.QUEUED, BuildJobState.REPAIR_REQUIRED, BuildJobState.AWAITING_APPROVAL}:
                connection.execute(
                    "UPDATE development_jobs SET state='cancelled',updated_at=?,cancel_requested=1 "
                    "WHERE id=? AND tenant_id=?",
                    (timestamp, job_id, tenant_id),
                )
                self._job_event(
                    connection,
                    tenant_id=tenant_id,
                    project_id=row["project_id"],
                    job_id=job_id,
                    actor_id=actor_id,
                    event="job_cancelled",
                    from_state=state.value,
                    to_state=BuildJobState.CANCELLED.value,
                    details={},
                    now=timestamp,
                )
            elif state in {BuildJobState.PREPARING, BuildJobState.BUILDING, BuildJobState.TESTING}:
                connection.execute(
                    "UPDATE development_jobs SET cancel_requested=1,updated_at=? WHERE id=? AND tenant_id=?",
                    (timestamp, job_id, tenant_id),
                )
                self._job_event(
                    connection,
                    tenant_id=tenant_id,
                    project_id=row["project_id"],
                    job_id=job_id,
                    actor_id=actor_id,
                    event="job_cancel_requested",
                    from_state=state.value,
                    to_state=state.value,
                    details={},
                    now=timestamp,
                )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=row["project_id"],
                actor_id=actor_id,
                action="build_job_cancel_requested",
                resource_id=job_id,
                details={"state": state.value},
                now=timestamp,
            )
            updated = connection.execute("SELECT * FROM development_jobs WHERE id=?", (job_id,)).fetchone()
            assert updated is not None
            return self._job_dict(updated)

    def recover_expired(self, *, now: int) -> list[dict[str, Any]]:
        recovered: list[dict[str, Any]] = []
        with self._transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM development_jobs WHERE state IN ('preparing','building','testing') "
                "AND lease_until IS NOT NULL AND lease_until<=? ORDER BY lease_until,id",
                (now,),
            ).fetchall()
            emergency = self._emergency_stopped(connection)
            for row in rows:
                current = BuildJobState(row["state"])
                if emergency or bool(row["cancel_requested"]):
                    target = BuildJobState.CANCELLED
                else:
                    target = BuildJobState.QUEUED if int(row["attempts"]) < int(row["max_attempts"]) else BuildJobState.FAILED
                if target not in JOB_TRANSITIONS[current]:
                    raise InvalidTransitionError("Stale job cannot be recovered from its current state.")
                connection.execute(
                    "UPDATE development_jobs SET state=?,worker_id=NULL,lease_until=NULL,updated_at=?,"
                    "error_code=?,cancel_requested=? WHERE id=?",
                    (
                        target.value,
                        now,
                        "worker_lost" if target is BuildJobState.FAILED else None,
                        1 if target is BuildJobState.CANCELLED else 0,
                        row["id"],
                    ),
                )
                self._job_event(
                    connection,
                    tenant_id=row["tenant_id"],
                    project_id=row["project_id"],
                    job_id=row["id"],
                    actor_id="engine:recovery",
                    event="worker_lease_recovered",
                    from_state=current.value,
                    to_state=target.value,
                    details={"attempt": int(row["attempts"]), "orphan_attempt": int(row["attempts"])},
                    now=now,
                )
                recovered.append(
                    {
                        "job_id": row["id"],
                        "attempt": int(row["attempts"]),
                        "tenant_id": row["tenant_id"],
                        "project_id": row["project_id"],
                        "state": target.value,
                    }
                )
        return recovered

    def retry_failed(self, tenant_id: str, job_id: str, actor_id: str, *, now: int | None = None) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM development_jobs WHERE id=? AND tenant_id=?", (job_id, tenant_id)
            ).fetchone()
            if row is None:
                raise ProjectNotFoundError("Build job not found.")
            if row["state"] != BuildJobState.FAILED.value or int(row["attempts"]) >= int(row["max_attempts"]):
                raise InvalidTransitionError("Only retryable failed jobs can be retried.")
            if self._emergency_stopped(connection):
                raise InputPolicyError("Development-engine emergency stop is active.")
            connection.execute(
                "UPDATE development_jobs SET state='queued',updated_at=?,error_code=NULL,result_json='{}',"
                "diagnostics_json='[]',cancel_requested=0 WHERE id=? AND tenant_id=?",
                (timestamp, job_id, tenant_id),
            )
            self._job_event(
                connection,
                tenant_id=tenant_id,
                project_id=row["project_id"],
                job_id=job_id,
                actor_id=actor_id,
                event="job_retry_queued",
                from_state=BuildJobState.FAILED.value,
                to_state=BuildJobState.QUEUED.value,
                details={"attempts": int(row["attempts"])},
                now=timestamp,
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=row["project_id"],
                actor_id=actor_id,
                action="build_job_retried",
                resource_id=job_id,
                details={"attempts": int(row["attempts"])},
                now=timestamp,
            )
            updated = connection.execute("SELECT * FROM development_jobs WHERE id=?", (job_id,)).fetchone()
            assert updated is not None
            return self._job_dict(updated)

    def _emergency_stopped(self, connection: sqlite3.Connection) -> bool:
        row = connection.execute(
            "SELECT value FROM development_engine_meta WHERE key='emergency_stop'"
        ).fetchone()
        return bool(row and row["value"] == "1")

    def emergency_stopped(self) -> bool:
        with self._connect() as connection:
            return self._emergency_stopped(connection)

    def set_emergency_stop(self, actor_id: str, enabled: bool, *, now: int | None = None) -> None:
        actor_id = validate_actor_id(actor_id)
        if type(enabled) is not bool:
            raise InputPolicyError("Emergency-stop state must be boolean.")
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            connection.execute(
                "UPDATE development_engine_meta SET value=? WHERE key='emergency_stop'",
                ("1" if enabled else "0",),
            )
            self._audit_in_transaction(
                connection,
                tenant_id="system",
                project_id="engine",
                actor_id=actor_id,
                action="emergency_stop_enabled" if enabled else "emergency_stop_disabled",
                details={},
                now=timestamp,
            )
            if enabled:
                queued = connection.execute(
                    "SELECT * FROM development_jobs WHERE state IN ('queued','repair_required','awaiting_approval')"
                ).fetchall()
                for row in queued:
                    state = BuildJobState(row["state"])
                    connection.execute(
                        "UPDATE development_jobs SET state='cancelled',cancel_requested=1,updated_at=? WHERE id=?",
                        (timestamp, row["id"]),
                    )
                    self._job_event(
                        connection,
                        tenant_id=row["tenant_id"],
                        project_id=row["project_id"],
                        job_id=row["id"],
                        actor_id=actor_id,
                        event="emergency_job_cancelled",
                        from_state=state.value,
                        to_state=BuildJobState.CANCELLED.value,
                        details={},
                        now=timestamp,
                    )
                connection.execute(
                    "UPDATE development_jobs SET cancel_requested=1,updated_at=? "
                    "WHERE state IN ('preparing','building','testing')",
                    (timestamp,),
                )

    def propose_repair(
        self,
        tenant_id: str,
        project_id: str,
        job_id: str,
        actor_id: str,
        changes: Sequence[Mapping[str, Any]],
        summary: str,
        *,
        expected_revision: int,
        now: int | None = None,
    ) -> dict[str, Any]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        actor_id = validate_actor_id(actor_id)
        if not 1 <= len(changes) <= 200 or not isinstance(summary, str) or not 1 <= len(summary) <= 1000:
            raise InputPolicyError("Repair proposal is empty or exceeds its size limit.")
        if contains_secret_material(summary):
            raise InputPolicyError("Credential-like material cannot be stored in a repair proposal.")
        timestamp = int(time.time()) if now is None else now
        changes_json = self._compact_json(list(changes), maximum=8 * 1024 * 1024)
        if contains_secret_material(changes_json):
            raise InputPolicyError("Credential-like material cannot be stored in a repair proposal.")
        with self._transaction() as connection:
            job = connection.execute(
                "SELECT * FROM development_jobs WHERE id=? AND tenant_id=? AND project_id=?",
                (job_id, tenant_id, project_id),
            ).fetchone()
            if job is None:
                raise ProjectNotFoundError("Build job not found.")
            if job["state"] != BuildJobState.REPAIR_REQUIRED.value:
                raise InvalidTransitionError("Repair proposals require a repair_required job.")
            if int(job["workspace_revision"]) != expected_revision:
                raise InvalidTransitionError("Workspace revision changed since the failed build.")
            proposal_id = secrets.token_hex(16)
            connection.execute(
                "INSERT INTO development_proposals"
                "(id,tenant_id,project_id,job_id,proposal_type,status,created_by,workspace_revision,"
                "changes_json,summary,created_at,updated_at,expires_at) "
                "VALUES(?,?,?,?,'repair','pending',?,?,?,?,?,?,?)",
                (
                    proposal_id,
                    tenant_id,
                    project_id,
                    job_id,
                    actor_id,
                    expected_revision,
                    changes_json,
                    summary[:1000],
                    timestamp,
                    timestamp,
                    timestamp + _PROPOSAL_TTL_SECONDS,
                ),
            )
            connection.execute(
                "UPDATE development_jobs SET state='awaiting_approval',repair_proposal_id=?,updated_at=? "
                "WHERE id=? AND tenant_id=?",
                (proposal_id, timestamp, job_id, tenant_id),
            )
            self._job_event(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                job_id=job_id,
                actor_id=actor_id,
                event="repair_proposed",
                from_state=BuildJobState.REPAIR_REQUIRED.value,
                to_state=BuildJobState.AWAITING_APPROVAL.value,
                details={"proposal_id": proposal_id, "change_count": len(changes)},
                now=timestamp,
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action="repair_proposed",
                resource_id=proposal_id,
                details={"job_id": job_id, "change_count": len(changes)},
                now=timestamp,
            )
            return self._proposal_dict(
                connection.execute("SELECT * FROM development_proposals WHERE id=?", (proposal_id,)).fetchone(),
                now=timestamp,
            )

    def request_delete(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        change: Mapping[str, Any],
        *,
        expected_revision: int,
        now: int | None = None,
    ) -> dict[str, Any]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        changes_json = self._compact_json([change], maximum=1_000_000)
        with self._transaction() as connection:
            project = connection.execute(
                "SELECT revision FROM development_projects WHERE tenant_id=? AND project_id=?",
                (tenant_id, project_id),
            ).fetchone()
            if project is None:
                raise ProjectNotFoundError("Project not found.")
            if int(project["revision"]) != expected_revision:
                raise InvalidTransitionError("Workspace revision changed; refresh before requesting deletion.")
            proposal_id = secrets.token_hex(16)
            connection.execute(
                "INSERT INTO development_proposals"
                "(id,tenant_id,project_id,job_id,proposal_type,status,created_by,workspace_revision,"
                "changes_json,summary,created_at,updated_at,expires_at) "
                "VALUES(?,?,?,NULL,'delete','pending',?,?,?,?,?,?,?)",
                (
                    proposal_id,
                    tenant_id,
                    project_id,
                    actor_id,
                    expected_revision,
                    changes_json,
                    "File deletion requested; explicit operator approval is required.",
                    timestamp,
                    timestamp,
                    timestamp + _PROPOSAL_TTL_SECONDS,
                ),
            )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=project_id,
                actor_id=actor_id,
                action="file_deletion_requested",
                resource_id=proposal_id,
                details={"path": change.get("path"), "expected_revision": expected_revision},
                now=timestamp,
            )
            return self._proposal_dict(
                connection.execute("SELECT * FROM development_proposals WHERE id=?", (proposal_id,)).fetchone(),
                now=timestamp,
            )

    @staticmethod
    def _proposal_dict(
        row: sqlite3.Row | None, *, now: int | None = None
    ) -> dict[str, Any]:
        if row is None:
            raise ProjectNotFoundError("Approval proposal not found.")
        changes = json.loads(row["changes_json"])
        expires_at = int(row["expires_at"])
        current_time = int(time.time()) if now is None else int(now)
        effective_status = row["status"]
        if row["revoked_at"] is not None:
            effective_status = "revoked"
        elif row["status"] == "pending" and current_time > expires_at:
            effective_status = "expired"
        return {
            "id": row["id"],
            "tenant_id": row["tenant_id"],
            "project_id": row["project_id"],
            "job_id": row["job_id"],
            "proposal_type": row["proposal_type"],
            "action": "apply_repair" if row["proposal_type"] == "repair" else "delete_file",
            "status": row["status"],
            "effective_status": effective_status,
            "created_by": row["created_by"],
            "approved_by": row["approved_by"],
            "revoked_by": row["revoked_by"],
            "workspace_revision": int(row["workspace_revision"]),
            "changes": changes,
            "expected_changes": changes,
            "summary": row["summary"],
            "external_services": [],
            "estimated_cost_paise": 0,
            "risks": [
                "Applies only to the exact stored change set and workspace revision.",
                "Approval is rejected if the workspace changes or the request expires.",
            ],
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
            "expires_at": expires_at,
            "revoked_at": row["revoked_at"],
        }

    def list_proposals(self, tenant_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise InputPolicyError("Invalid proposal-history limit.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM development_proposals WHERE tenant_id=? "
                "ORDER BY created_at DESC,id DESC LIMIT ?",
                (tenant_id, limit),
            ).fetchall()
        return [self._proposal_dict(row) for row in rows]

    def get_proposal(self, tenant_id: str, proposal_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        if not isinstance(proposal_id, str) or len(proposal_id) != 32 or any(
            char not in "0123456789abcdef" for char in proposal_id
        ):
            raise InputPolicyError("Invalid approval proposal identifier.")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM development_proposals WHERE id=? AND tenant_id=?",
                (proposal_id, tenant_id),
            ).fetchone()
        return self._proposal_dict(row)

    def reject_proposal(self, tenant_id: str, proposal_id: str, actor_id: str, *, now: int | None = None) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            proposal = connection.execute(
                "SELECT * FROM development_proposals WHERE id=? AND tenant_id=?",
                (proposal_id, tenant_id),
            ).fetchone()
            if proposal is None:
                raise ProjectNotFoundError("Approval proposal not found.")
            if proposal["status"] != "pending" or proposal["revoked_at"] is not None:
                raise InvalidTransitionError("Only active pending proposals can be rejected.")
            if timestamp > int(proposal["expires_at"]):
                raise InvalidTransitionError("Approval proposal has expired.")
            connection.execute(
                "UPDATE development_proposals SET status='rejected',approved_by=?,updated_at=? WHERE id=?",
                (actor_id, timestamp, proposal_id),
            )
            if proposal["proposal_type"] == "repair" and proposal["job_id"]:
                job = connection.execute(
                    "SELECT state FROM development_jobs WHERE id=? AND tenant_id=?",
                    (proposal["job_id"], tenant_id),
                ).fetchone()
                if job is not None and job["state"] == BuildJobState.AWAITING_APPROVAL.value:
                    connection.execute(
                        "UPDATE development_jobs SET state='repair_required',repair_proposal_id=NULL,updated_at=? "
                        "WHERE id=? AND tenant_id=?",
                        (timestamp, proposal["job_id"], tenant_id),
                    )
                    self._job_event(
                        connection,
                        tenant_id=tenant_id,
                        project_id=proposal["project_id"],
                        job_id=proposal["job_id"],
                        actor_id=actor_id,
                        event="repair_rejected",
                        from_state=BuildJobState.AWAITING_APPROVAL.value,
                        to_state=BuildJobState.REPAIR_REQUIRED.value,
                        details={"proposal_id": proposal_id},
                        now=timestamp,
                    )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=proposal["project_id"],
                actor_id=actor_id,
                action="proposal_rejected",
                resource_id=proposal_id,
                details={"proposal_type": proposal["proposal_type"]},
                now=timestamp,
            )
            updated = connection.execute("SELECT * FROM development_proposals WHERE id=?", (proposal_id,)).fetchone()
            return self._proposal_dict(updated, now=timestamp)

    def revoke_proposal(
        self, tenant_id: str, proposal_id: str, actor_id: str, *, now: int | None = None
    ) -> dict[str, Any]:
        """Withdraw a pending repair/deletion proposal without applying it."""
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            proposal = connection.execute(
                "SELECT * FROM development_proposals WHERE id=? AND tenant_id=?",
                (proposal_id, tenant_id),
            ).fetchone()
            if proposal is None:
                raise ProjectNotFoundError("Approval proposal not found.")
            if proposal["status"] != "pending" or proposal["revoked_at"] is not None:
                raise InvalidTransitionError("Only active pending proposals can be revoked.")
            connection.execute(
                "UPDATE development_proposals SET revoked_at=?,revoked_by=?,updated_at=? WHERE id=? AND tenant_id=?",
                (timestamp, actor_id, timestamp, proposal_id, tenant_id),
            )
            if proposal["proposal_type"] == "repair" and proposal["job_id"]:
                job = connection.execute(
                    "SELECT state FROM development_jobs WHERE id=? AND tenant_id=?",
                    (proposal["job_id"], tenant_id),
                ).fetchone()
                if job is not None and job["state"] == BuildJobState.AWAITING_APPROVAL.value:
                    connection.execute(
                        "UPDATE development_jobs SET state='repair_required',repair_proposal_id=NULL,updated_at=? "
                        "WHERE id=? AND tenant_id=?",
                        (timestamp, proposal["job_id"], tenant_id),
                    )
                    self._job_event(
                        connection,
                        tenant_id=tenant_id,
                        project_id=proposal["project_id"],
                        job_id=proposal["job_id"],
                        actor_id=actor_id,
                        event="repair_proposal_revoked",
                        from_state=BuildJobState.AWAITING_APPROVAL.value,
                        to_state=BuildJobState.REPAIR_REQUIRED.value,
                        details={"proposal_id": proposal_id},
                        now=timestamp,
                    )
            self._audit_in_transaction(
                connection,
                tenant_id=tenant_id,
                project_id=proposal["project_id"],
                actor_id=actor_id,
                action="proposal_revoked",
                resource_id=proposal_id,
                details={"proposal_type": proposal["proposal_type"]},
                now=timestamp,
            )
            updated = connection.execute(
                "SELECT * FROM development_proposals WHERE id=? AND tenant_id=?",
                (proposal_id, tenant_id),
            ).fetchone()
            return self._proposal_dict(updated, now=timestamp)

    def approve_proposal(
        self,
        tenant_id: str,
        proposal_id: str,
        approver_id: str,
        *,
        expected_revision: int,
        manifest: Mapping[str, Any],
        snapshot: bytes,
        change_summary: Mapping[str, Any],
        now: int | None = None,
    ) -> tuple[dict[str, Any], int, dict[str, Any] | None]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        approver_id = validate_actor_id(approver_id)
        timestamp = int(time.time()) if now is None else now
        with self._transaction() as connection:
            proposal = connection.execute(
                "SELECT * FROM development_proposals WHERE id=? AND tenant_id=?",
                (proposal_id, tenant_id),
            ).fetchone()
            if proposal is None:
                raise ProjectNotFoundError("Approval proposal not found.")
            if self._emergency_stopped(connection):
                raise InputPolicyError("Development-engine emergency stop is active.")
            if proposal["status"] != "pending" or proposal["revoked_at"] is not None:
                raise InvalidTransitionError("Only active pending proposals can be approved.")
            if timestamp > int(proposal["expires_at"]):
                raise InvalidTransitionError("Approval proposal has expired.")
            if proposal["created_by"] == approver_id:
                raise InputPolicyError("A second, distinct approver is required.")
            if int(proposal["workspace_revision"]) != expected_revision:
                raise InvalidTransitionError("Proposal revision is stale.")
            new_revision = self._insert_version(
                connection,
                tenant_id=proposal["tenant_id"],
                project_id=proposal["project_id"],
                actor_id=approver_id,
                expected_revision=expected_revision,
                manifest=manifest,
                snapshot=snapshot,
                summary=change_summary,
                now=timestamp,
            )
            connection.execute(
                "UPDATE development_proposals SET status='approved',approved_by=?,updated_at=? WHERE id=?",
                (approver_id, timestamp, proposal_id),
            )
            job_result: dict[str, Any] | None = None
            if proposal["proposal_type"] == "repair" and proposal["job_id"]:
                job = connection.execute(
                    "SELECT * FROM development_jobs WHERE id=? AND tenant_id=?",
                    (proposal["job_id"], tenant_id),
                ).fetchone()
                if job is None or job["state"] != BuildJobState.AWAITING_APPROVAL.value:
                    raise InvalidTransitionError("Repair job is no longer awaiting approval.")
                connection.execute(
                    "UPDATE development_jobs SET state='queued',workspace_revision=?,attempts=0,"
                    "updated_at=?,result_json='{}',diagnostics_json='[]',error_code=NULL,"
                    "repair_proposal_id=NULL,cancel_requested=0 WHERE id=? AND tenant_id=?",
                    (new_revision, timestamp, proposal["job_id"], tenant_id),
                )
                self._job_event(
                    connection,
                    tenant_id=tenant_id,
                    project_id=proposal["project_id"],
                    job_id=proposal["job_id"],
                    actor_id=approver_id,
                    event="repair_approved_and_requeued",
                    from_state=BuildJobState.AWAITING_APPROVAL.value,
                    to_state=BuildJobState.QUEUED.value,
                    details={"proposal_id": proposal_id, "workspace_revision": new_revision},
                    now=timestamp,
                )
                row = connection.execute(
                    "SELECT * FROM development_jobs WHERE id=?", (proposal["job_id"],)
                ).fetchone()
                assert row is not None
                job_result = self._job_dict(row)
            self._audit_in_transaction(
                connection,
                tenant_id=proposal["tenant_id"],
                project_id=proposal["project_id"],
                actor_id=approver_id,
                action="proposal_approved",
                resource_id=proposal_id,
                details={"proposal_type": proposal["proposal_type"], "revision": new_revision},
                now=timestamp,
            )
            updated = connection.execute(
                "SELECT * FROM development_proposals WHERE id=?", (proposal_id,)
            ).fetchone()
            return self._proposal_dict(updated, now=timestamp), new_revision, job_result

    def audit_history(
        self, tenant_id: str, project_id: str, *, limit: int = 200
    ) -> list[dict[str, Any]]:
        tenant_id, project_id = self._project_ids(tenant_id, project_id)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise InputPolicyError("Invalid audit-history limit.")
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT actor_id,occurred_at,action,resource_id,details_json "
                "FROM development_audit_events WHERE tenant_id=? AND project_id=? "
                "ORDER BY id DESC LIMIT ?",
                (tenant_id, project_id, limit),
            ).fetchall()
        return [
            {
                "actor_id": row["actor_id"],
                "occurred_at": int(row["occurred_at"]),
                "action": row["action"],
                "resource_id": row["resource_id"],
                "details": json.loads(row["details_json"]),
            }
            for row in rows
        ]

    def job_events(self, tenant_id: str, job_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise InputPolicyError("Invalid build-event limit.")
        with self._connect() as connection:
            job = connection.execute(
                "SELECT id,project_id FROM development_jobs WHERE id=? AND tenant_id=?",
                (job_id, tenant_id),
            ).fetchone()
            if job is None:
                raise ProjectNotFoundError("Build job not found.")
            rows = connection.execute(
                "SELECT occurred_at,actor_id,event,from_state,to_state,details_json "
                "FROM development_job_events WHERE tenant_id=? AND job_id=? ORDER BY id DESC LIMIT ?",
                (tenant_id, job_id, limit),
            ).fetchall()
        return [
            {
                "occurred_at": int(row["occurred_at"]),
                "actor_id": row["actor_id"],
                "event": row["event"],
                "from_state": row["from_state"],
                "to_state": row["to_state"],
                "details": json.loads(row["details_json"]),
            }
            for row in rows
        ]
