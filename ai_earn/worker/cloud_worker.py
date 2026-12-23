"""Durable, lease-fenced Cloud Worker independent of browser tokens and local_server."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import threading
import time
from typing import Any, Callable, Iterator

from ..agent_orchestrator import AgentOrchestrator, classify_failure
from ..ai_assistant import ApprovalQueue
from ..auth import _token_hash
from ..observability import ObservabilityCollector
from ..opportunity_intel import OpportunityIntelService
from ..product_factory import ProductFactory
from ..reporting_reconciliation import ReportingReconciliation
from ..storage.artifact_store import ArtifactStore, LocalArtifactStore
from ..structured_logging import get_logger

SUPPORTED_JOB_TYPES = frozenset(
    {
        "opportunity_sync",
        "financial_reconciliation",
        "product_build",
        "scheduled_cycle",
        # Feature 004 (PR A): AI-authored project generation. Dispatched by
        # _run_job_action; the generation record owns status and cancellation.
        "product_generation",
    }
)
# CloudWorker has no direct external-publish action. Product builds already
# require an exact owner-approved specification; marketplace publication stays
# on the owner-authenticated, package-bound publication workflow.
CONSEQUENTIAL_JOB_TYPES: frozenset[str] = frozenset()

_SQLITE_WORKER_DDL = (
    """CREATE TABLE IF NOT EXISTS agent_schedules (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32),
        job_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        interval_seconds INTEGER NOT NULL CHECK(interval_seconds BETWEEN 10 AND 86400),
        paused INTEGER NOT NULL DEFAULT 0 CHECK(paused IN (0, 1)),
        next_run_at INTEGER NOT NULL,
        last_run_at INTEGER,
        last_status TEXT NOT NULL DEFAULT 'idle',
        last_error TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS agent_schedules_due_idx ON agent_schedules(paused, next_run_at)",
    """CREATE TABLE IF NOT EXISTS worker_jobs (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32),
        schedule_id TEXT,
        job_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued', 'leased', 'completed', 'approval_required', 'blocked_emergency', 'failed')),
        lease_id TEXT,
        lease_until INTEGER,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts BETWEEN 1 AND 10),
        available_at INTEGER NOT NULL,
        approval_id TEXT,
        failure_class TEXT NOT NULL DEFAULT 'none',
        error_detail TEXT NOT NULL DEFAULT '',
        result_json TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS worker_jobs_claim_idx ON worker_jobs(status, available_at, created_at)",
)

_POSTGRES_WORKER_DDL = (
    """CREATE TABLE IF NOT EXISTS agent_schedules (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id ~ '^[0-9a-f]*$'),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id ~ '^[0-9a-f]*$'),
        job_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        interval_seconds BIGINT NOT NULL CHECK(interval_seconds BETWEEN 10 AND 86400),
        paused BIGINT NOT NULL DEFAULT 0 CHECK(paused IN (0, 1)),
        next_run_at BIGINT NOT NULL,
        last_run_at BIGINT,
        last_status TEXT NOT NULL DEFAULT 'idle',
        last_error TEXT NOT NULL DEFAULT '',
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS agent_schedules_due_idx ON agent_schedules(paused, next_run_at)",
    """CREATE TABLE IF NOT EXISTS worker_jobs (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id ~ '^[0-9a-f]*$'),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id ~ '^[0-9a-f]*$'),
        schedule_id TEXT,
        job_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued', 'leased', 'completed', 'approval_required', 'blocked_emergency', 'failed')),
        lease_id TEXT,
        lease_until BIGINT,
        attempts INTEGER NOT NULL DEFAULT 0,
        max_attempts INTEGER NOT NULL DEFAULT 3 CHECK(max_attempts BETWEEN 1 AND 10),
        available_at BIGINT NOT NULL,
        approval_id TEXT,
        failure_class TEXT NOT NULL DEFAULT 'none',
        error_detail TEXT NOT NULL DEFAULT '',
        result_json TEXT NOT NULL DEFAULT '{}',
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS worker_jobs_claim_idx ON worker_jobs(status, available_at, created_at)",
)

_POSTGRES_WORKER_RLS = (
    "ALTER TABLE agent_schedules ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE agent_schedules FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS owner_isolation ON agent_schedules",
    (
        "CREATE POLICY owner_isolation ON agent_schedules "
        "USING (owner_id = NULLIF(current_setting('app.owner_id', true), '')) "
        "WITH CHECK (owner_id = NULLIF(current_setting('app.owner_id', true), ''))"
    ),
    "ALTER TABLE worker_jobs ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE worker_jobs FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS owner_isolation ON worker_jobs",
    (
        "CREATE POLICY owner_isolation ON worker_jobs "
        "USING (owner_id = NULLIF(current_setting('app.owner_id', true), '')) "
        "WITH CHECK (owner_id = NULLIF(current_setting('app.owner_id', true), ''))"
    ),
    (
        "CREATE OR REPLACE FUNCTION ai_earn_enqueue_due_schedules(p_ts BIGINT) "
        "RETURNS TABLE(job_id TEXT) "
        "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$ "
        "DECLARE sched RECORD; v_job_id TEXT; "
        "BEGIN "
        "FOR sched IN "
        "SELECT id, owner_id, job_type, payload_json, interval_seconds "
        "FROM agent_schedules WHERE paused = 0 AND next_run_at <= p_ts "
        "ORDER BY next_run_at ASC, id ASC FOR UPDATE OF agent_schedules SKIP LOCKED "
        "LOOP "
        "IF NOT EXISTS (SELECT 1 FROM worker_jobs w WHERE w.schedule_id = sched.id "
        "AND w.owner_id = sched.owner_id AND w.status IN ('queued', 'leased')) THEN "
        "v_job_id := replace(gen_random_uuid()::text, '-', ''); "
        "INSERT INTO worker_jobs(id, owner_id, schedule_id, job_type, payload_json, status, "
        "lease_id, lease_until, attempts, max_attempts, available_at, approval_id, "
        "failure_class, error_detail, result_json, created_at, updated_at) "
        "VALUES (v_job_id, sched.owner_id, sched.id, sched.job_type, sched.payload_json, 'queued', "
        "NULL, NULL, 0, 3, p_ts, NULL, 'none', '', '{}', p_ts, p_ts); "
        "UPDATE agent_schedules SET next_run_at = p_ts + sched.interval_seconds, "
        "last_run_at = p_ts, updated_at = p_ts WHERE id = sched.id AND owner_id = sched.owner_id; "
        "job_id := v_job_id; RETURN NEXT; "
        "END IF; "
        "END LOOP; "
        "END; $$"
    ),
    (
        "CREATE OR REPLACE FUNCTION ai_earn_claim_next_worker_job("
        "p_ts BIGINT, p_lease_id TEXT, p_lease_until BIGINT) "
        "RETURNS SETOF worker_jobs "
        "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$ "
        "DECLARE v_id TEXT; v_owner_id TEXT; "
        "BEGIN "
        "UPDATE worker_jobs SET status = 'failed', lease_id = NULL, lease_until = NULL, "
        "failure_class = 'transient', error_detail = 'worker lease expired after max attempts', updated_at = p_ts "
        "WHERE status = 'leased' AND lease_until IS NOT NULL AND lease_until <= p_ts AND attempts >= max_attempts; "
        "UPDATE worker_jobs SET status = 'queued', lease_id = NULL, lease_until = NULL, "
        "available_at = p_ts, failure_class = 'transient', error_detail = 'worker lease expired; recovered', updated_at = p_ts "
        "WHERE status = 'leased' AND lease_until IS NOT NULL AND lease_until <= p_ts AND attempts < max_attempts; "
        "SELECT w.id, w.owner_id INTO v_id, v_owner_id FROM worker_jobs w "
        "WHERE w.status = 'queued' AND w.available_at <= p_ts AND w.attempts < w.max_attempts "
        "ORDER BY w.available_at ASC, w.created_at ASC, w.id ASC "
        "FOR UPDATE OF w SKIP LOCKED LIMIT 1; "
        "IF NOT FOUND THEN RETURN; END IF; "
        "RETURN QUERY UPDATE worker_jobs w SET status = 'leased', lease_id = p_lease_id, "
        "lease_until = p_lease_until, attempts = w.attempts + 1, updated_at = p_ts "
        "WHERE w.id = v_id AND w.owner_id = v_owner_id AND w.status = 'queued' RETURNING w.*; "
        "END; $$"
    ),
    "REVOKE ALL ON FUNCTION ai_earn_enqueue_due_schedules(BIGINT) FROM PUBLIC",
    "REVOKE ALL ON FUNCTION ai_earn_claim_next_worker_job(BIGINT, TEXT, BIGINT) FROM PUBLIC",
)


class CloudWorkerError(RuntimeError):
    """Raised on invalid CloudWorker configuration, job payload, or state error."""


def _is_postgres_store(state_storage: Any) -> bool:
    return callable(getattr(state_storage, "claim_next_queued_task", None))


def _validate_owner_id(owner_id: str) -> str:
    if not isinstance(owner_id, str) or len(owner_id) != 32 or any(c not in "0123456789abcdef" for c in owner_id):
        raise CloudWorkerError("Invalid owner_id.")
    return owner_id


def _validate_job_type(job_type: str) -> str:
    if not isinstance(job_type, str) or job_type not in SUPPORTED_JOB_TYPES:
        raise CloudWorkerError("Unsupported worker job_type.")
    return job_type


class _SqliteWorkerStore:
    """Dedicated companion SQLite store for worker tables (keeps state.sqlite3 schema isolated)."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path).expanduser()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        # Do not let sqlite3 create a permissively-mode'd file or follow a
        # substituted symlink. Worker job payloads and results are sensitive,
        # so use the same owner-only file checks as the primary state DB.
        from ..auth_storage import StorageError, _current_euid
        from ..state_storage import StateStorageError, _PrivateFiles

        files = _PrivateFiles(self._path)
        try:
            try:
                files.path.lstat()
            except FileNotFoundError:
                try:
                    files.create_exclusive()
                except StateStorageError:
                    # Another process may have won the first-create race. Only
                    # accept that outcome if the resulting file independently
                    # passes the complete private-path verification below.
                    files.path.lstat()
            if os.name == "posix":
                info = files.path.lstat()
                current_euid = _current_euid()
                if current_euid is None:
                    raise StateStorageError("Worker database owner cannot be verified.")
                if not stat.S_ISREG(info.st_mode) or info.st_uid != current_euid:
                    raise StateStorageError("Worker database must be a regular file owned by the current user.")
                if stat.S_IMODE(info.st_mode) != 0o600:
                    # Existing versions used sqlite3's default creation mode.
                    # The parent directory was already validated as private;
                    # tighten this regular, user-owned file before opening it.
                    os.chmod(files.path, 0o600, follow_symlinks=False)
            files._ensure_file()
            conn = sqlite3.connect(
                files.path.as_uri() + "?mode=rw", uri=True, timeout=30.0, isolation_level="IMMEDIATE"
            )
        except (StateStorageError, StorageError, OSError, sqlite3.Error) as exc:
            raise CloudWorkerError("Worker database is unavailable or not private.") from exc
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _resolve_worker_store(state_storage: Any) -> tuple[Any, bool]:
    if _is_postgres_store(state_storage):
        return state_storage, True
    state_path = getattr(state_storage, "path", None)
    if state_path is not None:
        worker_path = Path(state_path).with_suffix(".worker.sqlite3")
        return _SqliteWorkerStore(worker_path), False
    return state_storage, False


def ensure_worker_schema(state_storage: Any, *, apply_rls: bool = True) -> None:
    """Idempotently provision agent_schedules and worker_jobs on companion SQLite or PostgreSQL."""
    worker_store, is_pg = _resolve_worker_store(state_storage)
    statements = _POSTGRES_WORKER_DDL if is_pg else _SQLITE_WORKER_DDL
    with worker_store.transaction() as conn:
        for stmt in statements:
            conn.execute(stmt)
        if is_pg and apply_rls:
            for stmt in _POSTGRES_WORKER_RLS:
                conn.execute(stmt)


class _EphemeralWorkerConn:
    """In-memory Auth DB adapter scoped strictly to a single leased worker job."""

    def __init__(self, owner_id: str, token_digest: bytes, expires_at: int) -> None:
        self._owner_id = owner_id
        self._token_digest = token_digest
        self._expires_at = expires_at

    def execute(self, _sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        matched = len(params) >= 2 and params[0] == self._token_digest and self._expires_at > int(params[1])
        row = {"id": self._owner_id, "expires_at": self._expires_at} if matched else None

        class _Cursor:
            def fetchone(self_inner) -> Any:
                return row

        return _Cursor()


class _EphemeralWorkerAuthStorage:
    def __init__(self, owner_id: str, token_digest: bytes, expires_at: int) -> None:
        self._conn = _EphemeralWorkerConn(owner_id, token_digest, expires_at)

    @contextmanager
    def transaction(self) -> Iterator[_EphemeralWorkerConn]:
        yield self._conn


class _WorkerAuthContext:
    """Single-lease AuthService-compatible bridge; never stores browser tokens."""

    def __init__(self, owner_id: str, clock: Callable[[], float]) -> None:
        self._owner_id = owner_id
        self.clock = clock
        self._token = secrets.token_urlsafe(32)
        digest = _token_hash(self._token)
        assert digest is not None
        expires_at = int(clock()) + 300
        self.storage = _EphemeralWorkerAuthStorage(owner_id, digest, expires_at)

    @property
    def token(self) -> str:
        return self._token

    def profile(self, token: str) -> dict[str, Any]:
        if token != self._token:
            raise CloudWorkerError("Worker auth context mismatch.")
        return {"id": self._owner_id, "username": f"worker:{self._owner_id[:8]}", "display_name": "CloudWorker"}


class CloudWorker:
    """Durable multi-tenant Cloud Worker driven by DB leases and SKIP LOCKED."""

    def __init__(
        self,
        state_storage: Any,
        *,
        artifact_store: ArtifactStore | None = None,
        generation_provider: object | None = None,
        clock: Callable[[], float] | None = None,
        lease_seconds: int = 120,
        poll_interval_seconds: float = 5.0,
        observability: ObservabilityCollector | None = None,
    ) -> None:
        if not isinstance(lease_seconds, int) or not 10 <= lease_seconds <= 3600:
            raise CloudWorkerError("lease_seconds must be between 10 and 3600.")
        self._state = state_storage
        self._worker_store, self._is_pg = _resolve_worker_store(state_storage)
        self._artifact_store: ArtifactStore = (
            artifact_store if artifact_store is not None else LocalArtifactStore()
        )
        self._generation_provider = generation_provider
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._lease_seconds = lease_seconds
        self._poll_interval = float(poll_interval_seconds)
        self._obs = observability if observability is not None else ObservabilityCollector()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def ensure_schema(self, *, apply_rls: bool = True) -> None:
        ensure_worker_schema(self._state, apply_rls=apply_rls)

    def _worker_tx(self, owner_id: str | None = None):
        if self._is_pg:
            return self._worker_store.transaction(owner_id=owner_id)
        return self._worker_store.transaction()

    def _audit_worker_event(self, owner_id: str, ts: int, event: str, resource_type: str, resource_id: str) -> None:
        if self._is_pg:
            with self._state.transaction(owner_id=owner_id) as conn:
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (ts, owner_id, event, resource_type, resource_id),
                )
        else:
            with self._state.transaction() as conn:
                conn.execute(
                    "INSERT INTO state_audit(occurred_at, actor_id, event, resource_type, resource_id) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (ts, owner_id, event, resource_type, resource_id),
                )

    def create_schedule(
        self,
        owner_id: str,
        job_type: str,
        *,
        interval_seconds: int = 300,
        payload: dict[str, Any] | None = None,
        now: int | None = None,
    ) -> str:
        owner = _validate_owner_id(owner_id)
        jtype = _validate_job_type(job_type)
        if type(interval_seconds) is not int or not 10 <= interval_seconds <= 86400:
            raise CloudWorkerError("interval_seconds must be between 10 and 86400.")
        body = payload or {}
        if not isinstance(body, dict):
            raise CloudWorkerError("payload must be a JSON object.")
        encoded = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
        ts = int(self._clock()) if now is None else int(now)
        schedule_id = secrets.token_hex(16)
        with self._worker_tx(owner) as conn:
            conn.execute(
                "INSERT INTO agent_schedules(id, owner_id, job_type, payload_json, interval_seconds, paused, "
                "next_run_at, last_run_at, last_status, last_error, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, NULL, 'idle', '', ?, ?)",
                (schedule_id, owner, jtype, encoded, interval_seconds, ts, ts, ts),
            )
        self._audit_worker_event(owner, ts, "worker_schedule_created", "agent_schedule", schedule_id)
        return schedule_id

    def set_schedule_paused(self, owner_id: str, schedule_id: str, *, paused: bool) -> dict[str, Any]:
        owner = _validate_owner_id(owner_id)
        sid = _validate_owner_id(schedule_id)
        ts = int(self._clock())
        with self._worker_tx(owner) as conn:
            cur = conn.execute(
                "UPDATE agent_schedules SET paused=?, updated_at=? WHERE id=? AND owner_id=?",
                (1 if paused else 0, ts, sid, owner),
            )
            if cur.rowcount == 0:
                raise CloudWorkerError("Schedule not found.")
            row = conn.execute(
                "SELECT * FROM agent_schedules WHERE id=? AND owner_id=?",
                (sid, owner),
            ).fetchone()
        return dict(row)

    def list_schedules(self, owner_id: str) -> list[dict[str, Any]]:
        owner = _validate_owner_id(owner_id)
        with self._worker_tx(owner) as conn:
            rows = conn.execute(
                "SELECT * FROM agent_schedules WHERE owner_id=? ORDER BY created_at DESC, id ASC",
                (owner,),
            ).fetchall()
        return [dict(r) for r in rows]

    def enqueue_job(
        self,
        owner_id: str,
        job_type: str,
        *,
        payload: dict[str, Any] | None = None,
        approval_id: str | None = None,
        max_attempts: int = 3,
        available_at: int | None = None,
        schedule_id: str | None = None,
    ) -> str:
        owner = _validate_owner_id(owner_id)
        jtype = _validate_job_type(job_type)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
            raise CloudWorkerError("max_attempts must be between 1 and 10.")
        body = payload or {}
        if not isinstance(body, dict):
            raise CloudWorkerError("payload must be a JSON object.")
        if approval_id is not None:
            raise CloudWorkerError(
                "Generic AI consent records cannot authorize CloudWorker jobs. Product builds require an owner-approved specification; external publishing requires the owner-authenticated publication workflow."
            )
        encoded = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
        ts = int(self._clock())
        avail = ts if available_at is None else int(available_at)
        job_id = secrets.token_hex(16)
        with self._worker_tx(owner) as conn:
            conn.execute(
                "INSERT INTO worker_jobs(id, owner_id, schedule_id, job_type, payload_json, status, "
                "lease_id, lease_until, attempts, max_attempts, available_at, approval_id, "
                "failure_class, error_detail, result_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, 0, ?, ?, ?, 'none', '', '{}', ?, ?)",
                (job_id, owner, schedule_id, jtype, encoded, max_attempts, avail, approval_id, ts, ts),
            )
        self._audit_worker_event(owner, ts, "worker_job_enqueued", "worker_job", job_id)
        return job_id

    def list_jobs(self, owner_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        owner = _validate_owner_id(owner_id)
        if type(limit) is not int or not 1 <= limit <= 200:
            raise CloudWorkerError("limit must be between 1 and 200.")
        with self._worker_tx(owner) as conn:
            rows = conn.execute(
                "SELECT * FROM worker_jobs WHERE owner_id=? ORDER BY created_at DESC, id ASC LIMIT ?",
                (owner, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def enqueue_due_schedules(self, *, now: int | None = None, owner_id: str | None = None) -> list[str]:
        ts = int(self._clock()) if now is None else int(now)
        if owner_id is not None:
            _validate_owner_id(owner_id)
        if self._is_pg and owner_id is None:
            with self._worker_tx(None) as conn:
                rows = conn.execute(
                    "SELECT job_id FROM ai_earn_enqueue_due_schedules(?)",
                    (ts,),
                ).fetchall()
            return [str(r["job_id"]) for r in rows]
        created_jobs: list[str] = []
        with self._worker_tx(owner_id) as conn:
            if owner_id is not None:
                due = conn.execute(
                    "SELECT * FROM agent_schedules WHERE owner_id=? AND paused=0 AND next_run_at <= ? "
                    "ORDER BY next_run_at ASC, id ASC",
                    (owner_id, ts),
                ).fetchall()
            else:
                due = conn.execute(
                    "SELECT * FROM agent_schedules WHERE paused=0 AND next_run_at <= ? "
                    "ORDER BY next_run_at ASC, id ASC",
                    (ts,),
                ).fetchall()
            for sched in due:
                sched_id = str(sched["id"])
                sched_owner = str(sched["owner_id"])
                interval = int(sched["interval_seconds"])
                existing_active = conn.execute(
                    "SELECT 1 FROM worker_jobs WHERE schedule_id=? AND owner_id=? "
                    "AND status IN ('queued', 'leased') LIMIT 1",
                    (sched_id, sched_owner),
                ).fetchone()
                if existing_active is not None:
                    continue
                job_id = secrets.token_hex(16)
                conn.execute(
                    "INSERT INTO worker_jobs(id, owner_id, schedule_id, job_type, payload_json, status, "
                    "lease_id, lease_until, attempts, max_attempts, available_at, approval_id, "
                    "failure_class, error_detail, result_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'queued', NULL, NULL, 0, 3, ?, NULL, 'none', '', '{}', ?, ?)",
                    (job_id, sched_owner, sched_id, str(sched["job_type"]), str(sched["payload_json"]), ts, ts, ts),
                )
                conn.execute(
                    "UPDATE agent_schedules SET next_run_at=?, last_run_at=?, updated_at=? WHERE id=? AND owner_id=?",
                    (ts + interval, ts, ts, sched_id, sched_owner),
                )
                created_jobs.append(job_id)
        return created_jobs

    def requeue_expired_leases(
        self,
        *,
        now: int | None = None,
        owner_id: str | None = None,
    ) -> int:
        """Recover expired worker leases by re-queuing retryable jobs or failing exhausted ones."""
        ts = int(self._clock()) if now is None else int(now)
        if owner_id is not None:
            _validate_owner_id(owner_id)
        if _is_postgres_store(self._state) and owner_id is None:
            return 0
        with self._worker_tx(owner_id) as conn:
            if owner_id is not None:
                conn.execute(
                    "UPDATE worker_jobs SET status='failed', lease_id=NULL, lease_until=NULL, "
                    "failure_class='transient', error_detail='worker lease expired after max attempts', updated_at=? "
                    "WHERE owner_id=? AND status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts >= max_attempts",
                    (ts, owner_id, ts),
                )
                cur = conn.execute(
                    "UPDATE worker_jobs SET status='queued', lease_id=NULL, lease_until=NULL, "
                    "available_at=?, failure_class='transient', error_detail='worker lease expired; recovered', updated_at=? "
                    "WHERE owner_id=? AND status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts < max_attempts",
                    (ts, ts, owner_id, ts),
                )
            else:
                conn.execute(
                    "UPDATE worker_jobs SET status='failed', lease_id=NULL, lease_until=NULL, "
                    "failure_class='transient', error_detail='worker lease expired after max attempts', updated_at=? "
                    "WHERE status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts >= max_attempts",
                    (ts, ts),
                )
                cur = conn.execute(
                    "UPDATE worker_jobs SET status='queued', lease_id=NULL, lease_until=NULL, "
                    "available_at=?, failure_class='transient', error_detail='worker lease expired; recovered', updated_at=? "
                    "WHERE status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts < max_attempts",
                    (ts, ts, ts),
                )
            recovered = int(cur.rowcount)
            if recovered > 0:
                get_logger().warning(
                    "worker_lease_recovered",
                    message=f"Recovered {recovered} expired worker lease(s)",
                    fields={"recovered_leases": recovered},
                )
            return recovered

    def claim_next_job(
        self,
        *,
        now: int | None = None,
        lease_seconds: int | None = None,
        owner_id: str | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Lease the next runnable job, or only ``job_id`` when one is named.

        A caller holding authorization for one job must not lease a different one,
        so naming a job never falls through to the rest of the queue.
        """
        ts = int(self._clock()) if now is None else int(now)
        lease_dur = self._lease_seconds if lease_seconds is None else int(lease_seconds)
        if owner_id is not None:
            _validate_owner_id(owner_id)
        if job_id is not None:
            _validate_owner_id(job_id)
            if owner_id is None:
                raise CloudWorkerError("Claiming a named job requires its owner.")
        is_pg = _is_postgres_store(self._state)
        if is_pg and owner_id is None:
            lease_id = secrets.token_hex(16)
            lease_until = ts + lease_dur
            with self._worker_tx(None) as conn:
                row = conn.execute(
                    "SELECT * FROM ai_earn_claim_next_worker_job(?, ?, ?)",
                    (ts, lease_id, lease_until),
                ).fetchone()
            return dict(row) if row is not None else None
        with self._worker_tx(owner_id) as conn:
            if owner_id is not None:
                conn.execute(
                    "UPDATE worker_jobs SET status='failed', lease_id=NULL, lease_until=NULL, "
                    "failure_class='transient', error_detail='worker lease expired after max attempts', updated_at=? "
                    "WHERE owner_id=? AND status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts >= max_attempts",
                    (ts, owner_id, ts),
                )
                conn.execute(
                    "UPDATE worker_jobs SET status='queued', lease_id=NULL, lease_until=NULL, "
                    "available_at=?, failure_class='transient', error_detail='worker lease expired; recovered', updated_at=? "
                    "WHERE owner_id=? AND status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts < max_attempts",
                    (ts, ts, owner_id, ts),
                )
            else:
                conn.execute(
                    "UPDATE worker_jobs SET status='failed', lease_id=NULL, lease_until=NULL, "
                    "failure_class='transient', error_detail='worker lease expired after max attempts', updated_at=? "
                    "WHERE status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts >= max_attempts",
                    (ts, ts),
                )
                conn.execute(
                    "UPDATE worker_jobs SET status='queued', lease_id=NULL, lease_until=NULL, "
                    "available_at=?, failure_class='transient', error_detail='worker lease expired; recovered', updated_at=? "
                    "WHERE status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND attempts < max_attempts",
                    (ts, ts, ts),
                )
            lock_clause = " FOR UPDATE OF worker_jobs SKIP LOCKED" if is_pg else ""
            if owner_id is not None:
                row = conn.execute(
                    "SELECT * FROM worker_jobs "
                    "WHERE owner_id=? AND status='queued' AND available_at <= ? AND attempts < max_attempts "
                    + ("AND id=? " if job_id is not None else "")
                    + "ORDER BY available_at ASC, created_at ASC, id ASC"
                    + lock_clause
                    + " LIMIT 1",
                    (owner_id, ts) if job_id is None else (owner_id, ts, job_id),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM worker_jobs "
                    "WHERE status='queued' AND available_at <= ? AND attempts < max_attempts "
                    "ORDER BY available_at ASC, created_at ASC, id ASC"
                    + lock_clause
                    + " LIMIT 1",
                    (ts,),
                ).fetchone()
            if row is None:
                return None

            claimed_id = str(row["id"])
            job_owner = str(row["owner_id"])
            lease_id = secrets.token_hex(16)
            lease_until = ts + lease_dur
            new_attempts = int(row["attempts"]) + 1
            cur = conn.execute(
                "UPDATE worker_jobs SET status='leased', lease_id=?, lease_until=?, attempts=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND status='queued'",
                (lease_id, lease_until, new_attempts, ts, claimed_id, job_owner),
            )
            if cur.rowcount == 0:
                return None
            claimed = dict(row)
            claimed["status"] = "leased"
            claimed["lease_id"] = lease_id
            claimed["lease_until"] = lease_until
            claimed["attempts"] = new_attempts
            return claimed

    def heartbeat(
        self,
        job_id: str,
        owner_id: str,
        lease_id: str,
        *,
        lease_seconds: int | None = None,
        now: int | None = None,
    ) -> bool:
        ts = int(self._clock()) if now is None else int(now)
        lease_dur = self._lease_seconds if lease_seconds is None else int(lease_seconds)
        owner = _validate_owner_id(owner_id)
        jid = _validate_owner_id(job_id)
        lid = _validate_owner_id(lease_id)
        with self._worker_tx(owner) as conn:
            cur = conn.execute(
                "UPDATE worker_jobs SET lease_until=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND lease_id=? AND status='leased'",
                (ts + lease_dur, ts, jid, owner, lid),
            )
            return int(cur.rowcount) > 0

    def _lease_heartbeat_interval_seconds(self) -> float:
        return max(1.0, min(30.0, self._lease_seconds / 3.0))

    def _check_emergency_stop(
        self,
        worker_auth: _WorkerAuthContext,
    ) -> tuple[bool, str, str]:
        """Fail closed when the owner has activated the unified emergency stop."""
        queue = ApprovalQueue(worker_auth, self._state)  # type: ignore[arg-type]
        if queue.is_stopped(worker_auth.token):
            return False, "blocked_emergency", "Emergency stop is active."
        return True, "ok", ""

    def _run_job_action(
        self,
        worker_auth: _WorkerAuthContext,
        job_type: str,
        payload: dict[str, Any],
        *,
        worker_job: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tok = worker_auth.token
        if job_type == "opportunity_sync":
            intel = OpportunityIntelService(worker_auth, self._state)  # type: ignore[arg-type]
            synced: list[dict[str, Any]] = []
            for src in intel.list_sources(tok):
                if src.get("paused"):
                    continue
                res = intel.sync_source(tok, str(src["id"]))
                synced.append({"source_id": src["id"], "imported": res.get("imported", 0)})
            orch = AgentOrchestrator(worker_auth, self._state, intel_service=intel)  # type: ignore[arg-type]
            scout = orch.dispatch_agent(tok, agent_name="opportunity_scout", payload={"limit": int(payload.get("limit", 10))})
            return {"synced_sources": synced, "scout_run_id": scout["id"]}

        if job_type == "financial_reconciliation":
            recon = ReportingReconciliation(worker_auth, self._state)  # type: ignore[arg-type]
            summary = recon.reconcile(tok)
            orch = AgentOrchestrator(worker_auth, self._state)  # type: ignore[arg-type]
            run = orch.dispatch_agent(tok, agent_name="financial_reconciliation", payload={})
            return {"reconciliation_run_id": run["id"], "summary": summary}

        if job_type == "scheduled_cycle":
            sync_sources = payload.get("sync_sources", True)
            force_sync = payload.get("force_sync", False)
            if type(sync_sources) is not bool or type(force_sync) is not bool:
                raise CloudWorkerError("Invalid scheduled_cycle flags: sync_sources and force_sync must be JSON booleans.")
            orch = AgentOrchestrator(worker_auth, self._state)  # type: ignore[arg-type]
            return orch.run_scheduled_cycle(
                tok,
                sync_sources=sync_sources,
                force_sync=force_sync,
            )

        if job_type == "product_generation":
            if worker_job is None:
                raise CloudWorkerError("Product generation must run from a claimed durable worker job.")
            from ..generation.worker import run_generation_job

            job_id = str(worker_job.get("id") or "")
            lease_id = str(worker_job.get("lease_id") or "")
            if not job_id or not lease_id:
                raise CloudWorkerError("Product generation worker claim is missing its lease fence.")
            status = run_generation_job(
                state=self._state,
                jobs=self._worker_store,
                job_id=job_id,
                worker_auth=worker_auth,
                artifact_store=self._artifact_store,
                provider=self._generation_provider,
                claimed_lease_id=lease_id,
            )
            return {
                "generation_id": str(payload.get("generation_id") or ""),
                "status": status,
            }

        if job_type == "product_build":
            job_id = str(payload.get("factory_job_id") or "")
            if not job_id:
                raise CloudWorkerError("Invalid product_build payload: missing factory_job_id.")
            factory = ProductFactory(worker_auth, self._state, artifact_store=self._artifact_store)  # type: ignore[arg-type]
            built = factory.run_job(tok, job_id)
            verified = factory.verify_package(tok, job_id)
            return {
                "factory_job_id": job_id,
                "package_path": built.get("package_path"),
                "verified": verified.get("verified"),
            }

        raise CloudWorkerError("Unsupported worker job_type.")

    def _finish_job_fenced(
        self,
        *,
        job_id: str,
        owner_id: str,
        lease_id: str,
        schedule_id: str | None,
        status: str,
        failure_class: str,
        error_detail: str,
        result: dict[str, Any],
        available_at: int | None = None,
    ) -> bool:
        ts = int(self._clock())
        encoded_result = json.dumps(result, ensure_ascii=True, separators=(",", ":"))
        with self._worker_tx(owner_id) as conn:
            if available_at is not None and status == "queued":
                cur = conn.execute(
                    "UPDATE worker_jobs SET status='queued', lease_id=NULL, lease_until=NULL, "
                    "available_at=?, failure_class=?, error_detail=?, result_json=?, updated_at=? "
                    "WHERE id=? AND owner_id=? AND lease_id=? AND status='leased'",
                    (available_at, failure_class, error_detail[:300], encoded_result, ts, job_id, owner_id, lease_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE worker_jobs SET status=?, lease_id=NULL, lease_until=NULL, "
                    "failure_class=?, error_detail=?, result_json=?, updated_at=? "
                    "WHERE id=? AND owner_id=? AND lease_id=? AND status='leased'",
                    (status, failure_class, error_detail[:300], encoded_result, ts, job_id, owner_id, lease_id),
                )
            if cur.rowcount == 0:
                return False
            if schedule_id:
                conn.execute(
                    "UPDATE agent_schedules SET last_status=?, last_error=?, updated_at=? WHERE id=? AND owner_id=?",
                    (status, error_detail[:300], ts, schedule_id, owner_id),
                )
        self._audit_worker_event(owner_id, ts, f"worker_job_{status}", "worker_job", job_id)
        return True

    def execute_claimed_job(self, job: dict[str, Any]) -> dict[str, Any]:
        job_id = str(job["id"])
        owner_id = str(job["owner_id"])
        lease_id = str(job["lease_id"])
        job_type = str(job["job_type"])
        schedule_id = str(job["schedule_id"]) if job.get("schedule_id") else None
        attempts = int(job["attempts"])
        max_attempts = int(job["max_attempts"])
        payload = json.loads(str(job.get("payload_json") or "{}"))
        worker_auth = _WorkerAuthContext(owner_id, self._clock)

        allowed, gate_status, gate_reason = self._check_emergency_stop(worker_auth)
        if not allowed:
            finished = self._finish_job_fenced(
                job_id=job_id,
                owner_id=owner_id,
                lease_id=lease_id,
                schedule_id=schedule_id,
                status=gate_status,
                failure_class="transient" if gate_status == "blocked_emergency" else "none",
                error_detail=gate_reason,
                result={"gate": gate_status},
            )
            if not finished:
                return {"job_id": job_id, "status": "lease_lost"}
            return {"job_id": job_id, "status": gate_status, "reason": gate_reason}

        try:
            if job_type in {"product_generation", "product_build"}:
                heartbeat_stop = threading.Event()
                heartbeat_lost = threading.Event()
                heartbeat_interval = self._lease_heartbeat_interval_seconds()

                def keep_worker_lease() -> None:
                    while not heartbeat_stop.wait(heartbeat_interval):
                        try:
                            renewed = self.heartbeat(
                                job_id, owner_id, lease_id, lease_seconds=self._lease_seconds
                            )
                        except Exception:
                            heartbeat_lost.set()
                            return
                        if not renewed:
                            heartbeat_lost.set()
                            return

                heartbeat_thread = threading.Thread(
                    target=keep_worker_lease,
                    name=f"worker-lease-{job_id[:8]}",
                    daemon=True,
                )
                heartbeat_thread.start()
                try:
                    result = self._run_job_action(
                        worker_auth, job_type, payload, worker_job=job
                    )
                finally:
                    heartbeat_stop.set()
                    heartbeat_thread.join(timeout=max(1.0, heartbeat_interval + 1.0))
                if result.get("status") == "lease_lost":
                    return {"job_id": job_id, "status": "lease_lost"}
                if heartbeat_lost.is_set():
                    with self._worker_tx(owner_id) as conn:
                        current_job = conn.execute(
                            "SELECT status,lease_id FROM worker_jobs WHERE id=? AND owner_id=?",
                            (job_id, owner_id),
                        ).fetchone()
                    if current_job is None or str(current_job["status"]) != "completed":
                        return {"job_id": job_id, "status": "lease_lost"}
            else:
                result = self._run_job_action(worker_auth, job_type, payload)
            if job_type == "product_generation":
                # The generation adapter settles this same queue row under its
                # own lease-fenced transaction. Confirm that durable settlement
                # rather than attempting a second completion update.
                with self._worker_tx(owner_id) as conn:
                    current_job = conn.execute(
                        "SELECT status FROM worker_jobs WHERE id=? AND owner_id=?",
                        (job_id, owner_id),
                    ).fetchone()
                if current_job is None or str(current_job["status"]) != "completed":
                    return {"job_id": job_id, "status": "lease_lost"}
                get_logger().info(
                    "worker_job_completed",
                    message=f"Completed worker job {job_type}",
                    fields={"job_id": job_id, "job_type": job_type, "status": "completed"},
                )
                return {"job_id": job_id, "status": "completed", "result": result}
            finished = self._finish_job_fenced(
                job_id=job_id,
                owner_id=owner_id,
                lease_id=lease_id,
                schedule_id=schedule_id,
                status="completed",
                failure_class="none",
                error_detail="",
                result=result,
            )
            if not finished:
                return {"job_id": job_id, "status": "lease_lost"}
            get_logger().info(
                "worker_job_completed",
                message=f"Completed worker job {job_type}",
                fields={"job_id": job_id, "job_type": job_type, "status": "completed"},
            )
            return {"job_id": job_id, "status": "completed", "result": result}
        except Exception as exc:
            detail = str(exc)[:300]
            classified = classify_failure(detail, status="failed")
            retryable = bool(classified["retryable"]) and attempts < max_attempts
            ts = int(self._clock())
            if retryable:
                backoff = min(300, 15 * (2 ** max(0, attempts - 1)))
                finished = self._finish_job_fenced(
                    job_id=job_id,
                    owner_id=owner_id,
                    lease_id=lease_id,
                    schedule_id=schedule_id,
                    status="queued",
                    failure_class=str(classified["failure_class"]),
                    error_detail=detail,
                    result={},
                    available_at=ts + backoff,
                )
                if not finished:
                    return {"job_id": job_id, "status": "lease_lost", "error": detail}
                get_logger().warning(
                    "worker_job_failed",
                    message=f"Requeued worker job {job_type}",
                    fields={"job_id": job_id, "job_type": job_type, "status": "requeued"},
                )
                return {"job_id": job_id, "status": "requeued", "error": detail}
            finished = self._finish_job_fenced(
                job_id=job_id,
                owner_id=owner_id,
                lease_id=lease_id,
                schedule_id=schedule_id,
                status="failed",
                failure_class=str(classified["failure_class"]),
                error_detail=detail,
                result={},
            )
            if not finished:
                return {"job_id": job_id, "status": "lease_lost", "error": detail}
            get_logger().error(
                "worker_job_failed",
                message=f"Failed worker job {job_type}",
                fields={"job_id": job_id, "job_type": job_type, "status": "failed"},
            )
            return {"job_id": job_id, "status": "failed", "error": detail}

    def run_once(
        self,
        *,
        now: int | None = None,
        owner_id: str | None = None,
        max_jobs: int = 10,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        ts = int(self._clock()) if now is None else int(now)
        enqueued = self.enqueue_due_schedules(now=ts, owner_id=owner_id)
        outcomes: list[dict[str, Any]] = []
        for _ in range(max_jobs):
            claimed = self.claim_next_job(now=ts, owner_id=owner_id)
            if claimed is None:
                break
            outcomes.append(self.execute_claimed_job(claimed))
        completed_cnt = sum(1 for item in outcomes if item.get("status") == "completed")
        failed_cnt = sum(1 for item in outcomes if item.get("status") == "failed")
        self._obs.record_worker_cycle(
            enqueued=len(enqueued),
            completed=completed_cnt,
            failed=failed_cnt,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
        )
        return {"enqueued_from_schedules": enqueued, "processed": outcomes}

    def collect_metrics(self, *, now: int | None = None) -> dict[str, Any]:
        """Return worker queue, health, and cycle observability snapshot."""
        return self._obs.snapshot(
            self._state,
            queue_storage=self._worker_store,
            artifact_store=self._artifact_store,
            now=now,
        )

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name="ai-earn-cloud-worker", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception:
                pass
            if self._stop_event.wait(self._poll_interval):
                break

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        with self._lock:
            th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=timeout)
