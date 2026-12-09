"""Server-side Local Agent pairing, token auth, durable leases, and approval checks (PR #108)."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import sqlite3
import time
from typing import Any, Callable, Iterator

SUPPORTED_CAPABILITIES = frozenset(
    {
        "ollama_inference",
        "approved_folder_read",
        "approved_local_tool",
    }
)

_MAX_PAIRING_TTL_SECONDS = 300
_MIN_JOB_TTL_SECONDS = 60
_MAX_JOB_TTL_SECONDS = 86400
_MAX_PAYLOAD_BYTES = 16 * 1024
_MAX_RESULT_BYTES = 64 * 1024


class LocalAgentError(RuntimeError):
    """Raised on invalid local agent configuration, pairing, job, or state error."""


class LocalAgentAuthError(LocalAgentError):
    """Raised when an agent pairing code or Bearer agent token is invalid or revoked."""


class LocalAgentApprovalError(LocalAgentError):
    """Raised when an approved_local_tool job lacks valid human approval or emergency stop is active."""


class LocalAgentConflictError(LocalAgentError):
    """Raised on lease mismatch, cancellation, or expired job state conflict."""


_SQLITE_AGENT_DDL = (
    """CREATE TABLE IF NOT EXISTS local_agent_pairing_codes (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32),
        agent_name TEXT NOT NULL,
        allowed_capabilities_json TEXT NOT NULL,
        code_hash TEXT NOT NULL UNIQUE CHECK(length(code_hash)=64),
        expires_at INTEGER NOT NULL,
        used_at INTEGER,
        created_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS local_agent_pairing_owner_idx ON local_agent_pairing_codes(owner_id, created_at)",
    """CREATE TABLE IF NOT EXISTS local_agents (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32),
        agent_name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash)=64),
        allowed_capabilities_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active', 'revoked')),
        last_seen_at INTEGER,
        created_at INTEGER NOT NULL,
        revoked_at INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS local_agents_owner_idx ON local_agents(owner_id, status, created_at)",
    """CREATE TABLE IF NOT EXISTS local_agent_jobs (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32),
        agent_id TEXT,
        execution_target TEXT NOT NULL CHECK(execution_target = 'local'),
        capability TEXT NOT NULL CHECK(capability IN ('ollama_inference', 'approved_folder_read', 'approved_local_tool')),
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued', 'leased', 'cancelling', 'cancelled', 'completed', 'failed', 'expired')),
        lease_id TEXT,
        lease_until INTEGER,
        expires_at INTEGER NOT NULL,
        approval_id TEXT,
        result_json TEXT NOT NULL DEFAULT '{}',
        error_detail TEXT NOT NULL DEFAULT '',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS local_agent_jobs_claim_idx ON local_agent_jobs(owner_id, status, expires_at, created_at)",
)

_POSTGRES_AGENT_DDL = (
    """CREATE TABLE IF NOT EXISTS local_agent_pairing_codes (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id ~ '^[0-9a-f]*$'),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id ~ '^[0-9a-f]*$'),
        agent_name TEXT NOT NULL,
        allowed_capabilities_json TEXT NOT NULL,
        code_hash TEXT NOT NULL UNIQUE CHECK(length(code_hash)=64 AND code_hash ~ '^[0-9a-f]*$'),
        expires_at BIGINT NOT NULL,
        used_at BIGINT,
        created_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS local_agent_pairing_owner_idx ON local_agent_pairing_codes(owner_id, created_at)",
    """CREATE TABLE IF NOT EXISTS local_agents (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id ~ '^[0-9a-f]*$'),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id ~ '^[0-9a-f]*$'),
        agent_name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE CHECK(length(token_hash)=64 AND token_hash ~ '^[0-9a-f]*$'),
        allowed_capabilities_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('active', 'revoked')),
        last_seen_at BIGINT,
        created_at BIGINT NOT NULL,
        revoked_at BIGINT
    )""",
    "CREATE INDEX IF NOT EXISTS local_agents_owner_idx ON local_agents(owner_id, status, created_at)",
    """CREATE TABLE IF NOT EXISTS local_agent_jobs (
        id TEXT PRIMARY KEY NOT NULL CHECK(length(id)=32 AND id ~ '^[0-9a-f]*$'),
        owner_id TEXT NOT NULL CHECK(length(owner_id)=32 AND owner_id ~ '^[0-9a-f]*$'),
        agent_id TEXT,
        execution_target TEXT NOT NULL CHECK(execution_target = 'local'),
        capability TEXT NOT NULL CHECK(capability IN ('ollama_inference', 'approved_folder_read', 'approved_local_tool')),
        payload_json TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('queued', 'leased', 'cancelling', 'cancelled', 'completed', 'failed', 'expired')),
        lease_id TEXT,
        lease_until BIGINT,
        expires_at BIGINT NOT NULL,
        approval_id TEXT,
        result_json TEXT NOT NULL DEFAULT '{}',
        error_detail TEXT NOT NULL DEFAULT '',
        created_at BIGINT NOT NULL,
        updated_at BIGINT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS local_agent_jobs_claim_idx ON local_agent_jobs(owner_id, status, expires_at, created_at)",
)

_POSTGRES_AGENT_RLS = (
    "ALTER TABLE local_agent_pairing_codes ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE local_agent_pairing_codes FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS owner_isolation ON local_agent_pairing_codes",
    (
        "CREATE POLICY owner_isolation ON local_agent_pairing_codes "
        "USING (owner_id = NULLIF(current_setting('app.owner_id', true), '')) "
        "WITH CHECK (owner_id = NULLIF(current_setting('app.owner_id', true), ''))"
    ),
    "ALTER TABLE local_agents ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE local_agents FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS owner_isolation ON local_agents",
    (
        "CREATE POLICY owner_isolation ON local_agents "
        "USING (owner_id = NULLIF(current_setting('app.owner_id', true), '')) "
        "WITH CHECK (owner_id = NULLIF(current_setting('app.owner_id', true), ''))"
    ),
    "ALTER TABLE local_agent_jobs ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE local_agent_jobs FORCE ROW LEVEL SECURITY",
    "DROP POLICY IF EXISTS owner_isolation ON local_agent_jobs",
    (
        "CREATE POLICY owner_isolation ON local_agent_jobs "
        "USING (owner_id = NULLIF(current_setting('app.owner_id', true), '')) "
        "WITH CHECK (owner_id = NULLIF(current_setting('app.owner_id', true), ''))"
    ),
    (
        "CREATE OR REPLACE FUNCTION ai_earn_exchange_agent_pairing("
        "p_code_hash TEXT, p_agent_id TEXT, p_token_hash TEXT, p_now BIGINT) "
        "RETURNS TABLE(id TEXT, owner_id TEXT, agent_name TEXT, allowed_capabilities_json TEXT) "
        "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$ "
        "DECLARE v_pair RECORD; "
        "BEGIN "
        "SELECT c.id, c.owner_id, c.agent_name, c.allowed_capabilities_json "
        "INTO v_pair FROM local_agent_pairing_codes c "
        "WHERE c.code_hash = p_code_hash AND c.used_at IS NULL AND c.expires_at > p_now "
        "FOR UPDATE; "
        "IF NOT FOUND THEN RETURN; END IF; "
        "UPDATE local_agent_pairing_codes SET used_at = p_now WHERE local_agent_pairing_codes.id = v_pair.id; "
        "INSERT INTO local_agents(id, owner_id, agent_name, token_hash, allowed_capabilities_json, "
        "status, last_seen_at, created_at, revoked_at) "
        "VALUES (p_agent_id, v_pair.owner_id, v_pair.agent_name, p_token_hash, "
        "v_pair.allowed_capabilities_json, 'active', p_now, p_now, NULL); "
        "id := p_agent_id; owner_id := v_pair.owner_id; agent_name := v_pair.agent_name; "
        "allowed_capabilities_json := v_pair.allowed_capabilities_json; RETURN NEXT; "
        "END; $$"
    ),
    (
        "CREATE OR REPLACE FUNCTION ai_earn_authenticate_local_agent("
        "p_token_hash TEXT, p_now BIGINT) "
        "RETURNS TABLE(id TEXT, owner_id TEXT, agent_name TEXT, allowed_capabilities_json TEXT) "
        "LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$ "
        "BEGIN "
        "RETURN QUERY UPDATE local_agents a SET last_seen_at = p_now "
        "WHERE a.token_hash = p_token_hash AND a.status = 'active' "
        "RETURNING a.id, a.owner_id, a.agent_name, a.allowed_capabilities_json; "
        "END; $$"
    ),
    "REVOKE ALL ON FUNCTION ai_earn_exchange_agent_pairing(TEXT, TEXT, TEXT, BIGINT) FROM PUBLIC",
    "REVOKE ALL ON FUNCTION ai_earn_authenticate_local_agent(TEXT, BIGINT) FROM PUBLIC",
)


def _is_postgres_store(state_storage: Any) -> bool:
    return callable(getattr(state_storage, "claim_next_queued_task", None))


def _validate_hex_id(value: str, *, label: str = "id") -> str:
    if not isinstance(value, str) or len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
        raise LocalAgentError(f"Invalid {label}.")
    return value


def _validate_agent_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
        raise LocalAgentError("agent_name must be 1..64 characters.")
    cleaned = name.strip()
    if any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        raise LocalAgentError("Invalid characters in agent_name.")
    return cleaned


def _validate_capabilities(capabilities: list[str] | tuple[str, ...] | None) -> list[str]:
    if capabilities is None:
        return sorted(SUPPORTED_CAPABILITIES)
    if not isinstance(capabilities, (list, tuple)) or not capabilities:
        raise LocalAgentError("allowed_capabilities must be a non-empty list.")
    deduped = sorted({str(c) for c in capabilities})
    if any(c not in SUPPORTED_CAPABILITIES for c in deduped):
        raise LocalAgentError("Unsupported local agent capability.")
    return deduped


def _digest_secret(raw_secret: str) -> str:
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


class _SqliteAgentStore:
    """Dedicated companion SQLite store for local agent state (keeps state.sqlite3 schema isolated)."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path, timeout=30.0, isolation_level="IMMEDIATE")
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _resolve_agent_store(state_storage: Any) -> tuple[Any, bool]:
    if _is_postgres_store(state_storage):
        return state_storage, True
    state_path = getattr(state_storage, "path", None)
    if state_path is not None:
        return _SqliteAgentStore(Path(state_path).with_suffix(".agent.sqlite3")), False
    return state_storage, False


def ensure_agent_schema(state_storage: Any, *, apply_rls: bool = True) -> None:
    """Idempotently provision local_agent_* tables on companion SQLite or PostgreSQL."""
    agent_store, is_pg = _resolve_agent_store(state_storage)
    statements = _POSTGRES_AGENT_DDL if is_pg else _SQLITE_AGENT_DDL
    with agent_store.transaction() as conn:
        for stmt in statements:
            conn.execute(stmt)
        if is_pg and apply_rls:
            for stmt in _POSTGRES_AGENT_RLS:
                conn.execute(stmt)


class LocalAgentHub:
    """Control-plane coordinator for paired local agents and TTL-bounded local jobs."""

    def __init__(
        self,
        state_storage: Any,
        *,
        clock: Callable[[], float] | None = None,
        lease_seconds: int = 90,
        max_result_bytes: int = _MAX_RESULT_BYTES,
    ) -> None:
        if type(lease_seconds) is not int or not 10 <= lease_seconds <= 900:
            raise LocalAgentError("lease_seconds must be between 10 and 900.")
        if type(max_result_bytes) is not int or not 1024 <= max_result_bytes <= 262_144:
            raise LocalAgentError("max_result_bytes must be between 1024 and 262144.")
        self._state = state_storage
        self._agent_store, self._is_pg = _resolve_agent_store(state_storage)
        self._clock: Callable[[], float] = clock if clock is not None else time.time
        self._lease_seconds = lease_seconds
        self._max_result_bytes = max_result_bytes

    def ensure_schema(self, *, apply_rls: bool = True) -> None:
        ensure_agent_schema(self._state, apply_rls=apply_rls)

    def _agent_tx(self, owner_id: str | None = None) -> Any:
        if self._is_pg:
            return self._agent_store.transaction(owner_id=owner_id)
        return self._agent_store.transaction()

    def _audit(self, owner_id: str, ts: int, event: str, resource_type: str, resource_id: str) -> None:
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

    def _verify_approval_and_emergency(self, owner_id: str, approval_id: str | None, ts: int) -> None:
        if not approval_id:
            raise LocalAgentApprovalError("approved_local_tool requires an explicit approval_id.")
        aid = _validate_hex_id(approval_id, label="approval_id")
        if self._is_pg:
            ctx = self._state.transaction(owner_id=owner_id)
        else:
            ctx = self._state.transaction()
        with ctx as conn:
            stop_row = conn.execute(
                "SELECT stopped FROM ai_emergency WHERE owner_id=?",
                (owner_id,),
            ).fetchone()
            if stop_row is not None and int(stop_row["stopped"]) == 1:
                raise LocalAgentApprovalError("Emergency stop is active; local tool actions are blocked.")
            appr = conn.execute(
                "SELECT status, expires_at FROM ai_approvals WHERE id=? AND owner_id=?",
                (aid, owner_id),
            ).fetchone()
            if appr is None:
                raise LocalAgentApprovalError("Approval record not found for owner.")
            if str(appr["status"]) != "approved" or int(appr["expires_at"]) <= ts:
                raise LocalAgentApprovalError("Approval is missing, expired, or not in approved state.")

    def create_pairing_code(
        self,
        owner_id: str,
        *,
        agent_name: str = "local-workstation",
        capabilities: list[str] | tuple[str, ...] | None = None,
        ttl_seconds: int = _MAX_PAIRING_TTL_SECONDS,
    ) -> dict[str, Any]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        clean_name = _validate_agent_name(agent_name)
        caps = _validate_capabilities(capabilities)
        if type(ttl_seconds) is not int or not 30 <= ttl_seconds <= _MAX_PAIRING_TTL_SECONDS:
            raise LocalAgentError("Pairing code ttl_seconds must be between 30 and 300.")
        ts = int(self._clock())
        expires_at = ts + ttl_seconds
        pairing_id = secrets.token_hex(16)
        raw_code = f"aep_{secrets.token_urlsafe(24)}"
        code_hash = _digest_secret(raw_code)
        caps_json = json.dumps(caps, ensure_ascii=True, separators=(",", ":"))
        with self._agent_tx(owner) as conn:
            conn.execute(
                "INSERT INTO local_agent_pairing_codes("
                "id, owner_id, agent_name, allowed_capabilities_json, code_hash, expires_at, used_at, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (pairing_id, owner, clean_name, caps_json, code_hash, expires_at, ts),
            )
        self._audit(owner, ts, "local_agent_pairing_created", "local_agent_pairing", pairing_id)
        return {
            "pairing_id": pairing_id,
            "pairing_code": raw_code,
            "agent_name": clean_name,
            "allowed_capabilities": caps,
            "expires_at": expires_at,
        }

    def exchange_pairing_code(self, pairing_code: str) -> dict[str, Any]:
        if not isinstance(pairing_code, str) or not 16 <= len(pairing_code) <= 256:
            raise LocalAgentAuthError("Invalid pairing code.")
        code_hash = _digest_secret(pairing_code.strip())
        ts = int(self._clock())
        agent_id = secrets.token_hex(16)
        raw_token = f"aea_{secrets.token_urlsafe(32)}"
        token_hash = _digest_secret(raw_token)
        if self._is_pg:
            with self._agent_tx(None) as conn:
                row = conn.execute(
                    "SELECT id, owner_id, agent_name, allowed_capabilities_json "
                    "FROM ai_earn_exchange_agent_pairing(?, ?, ?, ?)",
                    (code_hash, agent_id, token_hash, ts),
                ).fetchone()
                if row is None:
                    raise LocalAgentAuthError("Pairing code is invalid, expired, or already used.")
                owner_id = str(row["owner_id"])
                agent_name = str(row["agent_name"])
                caps = json.loads(str(row["allowed_capabilities_json"]))
        else:
            with self._agent_tx(None) as conn:
                row = conn.execute(
                    "SELECT id, owner_id, agent_name, allowed_capabilities_json, expires_at, used_at "
                    "FROM local_agent_pairing_codes WHERE code_hash=?",
                    (code_hash,),
                ).fetchone()
                if row is None or row["used_at"] is not None or int(row["expires_at"]) <= ts:
                    raise LocalAgentAuthError("Pairing code is invalid, expired, or already used.")
                owner_id = str(row["owner_id"])
                agent_name = str(row["agent_name"])
                caps = json.loads(str(row["allowed_capabilities_json"]))
                cur = conn.execute(
                    "UPDATE local_agent_pairing_codes SET used_at=? WHERE id=? AND used_at IS NULL",
                    (ts, str(row["id"])),
                )
                if cur.rowcount == 0:
                    raise LocalAgentAuthError("Pairing code has already been used.")
                conn.execute(
                    "INSERT INTO local_agents("
                    "id, owner_id, agent_name, token_hash, allowed_capabilities_json, "
                    "status, last_seen_at, created_at, revoked_at"
                    ") VALUES (?, ?, ?, ?, ?, 'active', ?, ?, NULL)",
                    (
                        agent_id,
                        owner_id,
                        agent_name,
                        token_hash,
                        str(row["allowed_capabilities_json"]),
                        ts,
                        ts,
                    ),
                )
        self._audit(owner_id, ts, "local_agent_paired", "local_agent", agent_id)
        return {
            "agent_id": agent_id,
            "owner_id": owner_id,
            "agent_name": agent_name,
            "agent_token": raw_token,
            "allowed_capabilities": caps,
        }

    def authenticate_agent(self, raw_agent_token: str) -> dict[str, Any]:
        if not isinstance(raw_agent_token, str) or not 16 <= len(raw_agent_token) <= 256:
            raise LocalAgentAuthError("Invalid or missing agent token.")
        token_hash = _digest_secret(raw_agent_token.strip())
        ts = int(self._clock())
        if self._is_pg:
            with self._agent_tx(None) as conn:
                row = conn.execute(
                    "SELECT id, owner_id, agent_name, allowed_capabilities_json "
                    "FROM ai_earn_authenticate_local_agent(?, ?)",
                    (token_hash, ts),
                ).fetchone()
        else:
            with self._agent_tx(None) as conn:
                row = conn.execute(
                    "SELECT id, owner_id, agent_name, allowed_capabilities_json "
                    "FROM local_agents WHERE token_hash=? AND status='active'",
                    (token_hash,),
                ).fetchone()
                if row is not None:
                    conn.execute(
                        "UPDATE local_agents SET last_seen_at=? WHERE id=? AND status='active'",
                        (ts, str(row["id"])),
                    )
        if row is None:
            raise LocalAgentAuthError("Agent token is invalid or has been revoked.")
        return {
            "agent_id": str(row["id"]),
            "owner_id": str(row["owner_id"]),
            "agent_name": str(row["agent_name"]),
            "allowed_capabilities": json.loads(str(row["allowed_capabilities_json"])),
        }

    def list_agents(self, owner_id: str) -> list[dict[str, Any]]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        with self._agent_tx(owner) as conn:
            rows = conn.execute(
                "SELECT id, owner_id, agent_name, allowed_capabilities_json, status, last_seen_at, created_at, revoked_at "
                "FROM local_agents WHERE owner_id=? ORDER BY created_at DESC, id ASC",
                (owner,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            items.append(
                {
                    "id": str(row["id"]),
                    "owner_id": str(row["owner_id"]),
                    "agent_name": str(row["agent_name"]),
                    "allowed_capabilities": json.loads(str(row["allowed_capabilities_json"])),
                    "status": str(row["status"]),
                    "last_seen_at": row["last_seen_at"],
                    "created_at": int(row["created_at"]),
                    "revoked_at": row["revoked_at"],
                }
            )
        return items

    def revoke_agent(self, owner_id: str, agent_id: str) -> dict[str, Any]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        aid = _validate_hex_id(agent_id, label="agent_id")
        ts = int(self._clock())
        with self._agent_tx(owner) as conn:
            cur = conn.execute(
                "UPDATE local_agents SET status='revoked', revoked_at=? WHERE id=? AND owner_id=? AND status='active'",
                (ts, aid, owner),
            )
            row = conn.execute(
                "SELECT id, owner_id, agent_name, allowed_capabilities_json, status, last_seen_at, created_at, revoked_at "
                "FROM local_agents WHERE id=? AND owner_id=?",
                (aid, owner),
            ).fetchone()
        if row is None:
            raise LocalAgentError("Local agent not found.")
        if cur.rowcount > 0:
            self._audit(owner, ts, "local_agent_revoked", "local_agent", aid)
        return {
            "id": str(row["id"]),
            "owner_id": str(row["owner_id"]),
            "agent_name": str(row["agent_name"]),
            "allowed_capabilities": json.loads(str(row["allowed_capabilities_json"])),
            "status": str(row["status"]),
            "last_seen_at": row["last_seen_at"],
            "created_at": int(row["created_at"]),
            "revoked_at": row["revoked_at"],
        }

    def enqueue_job(
        self,
        owner_id: str,
        capability: str,
        *,
        payload: dict[str, Any] | None = None,
        agent_id: str | None = None,
        approval_id: str | None = None,
        ttl_seconds: int = 900,
    ) -> str:
        owner = _validate_hex_id(owner_id, label="owner_id")
        if not isinstance(capability, str) or capability not in SUPPORTED_CAPABILITIES:
            raise LocalAgentError("Unsupported local agent capability.")
        if type(ttl_seconds) is not int or not _MIN_JOB_TTL_SECONDS <= ttl_seconds <= _MAX_JOB_TTL_SECONDS:
            raise LocalAgentError("Job ttl_seconds must be between 60 and 86400.")
        body = {} if payload is None else payload
        if not isinstance(body, dict):
            raise LocalAgentError("payload must be a JSON object.")
        encoded = json.dumps(body, ensure_ascii=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > _MAX_PAYLOAD_BYTES:
            raise LocalAgentError("Local agent job payload exceeds maximum allowed size.")
        target_agent: str | None = None
        if agent_id is not None:
            target_agent = _validate_hex_id(agent_id, label="agent_id")

        ts = int(self._clock())
        if capability == "approved_local_tool":
            self._verify_approval_and_emergency(owner, approval_id, ts)
        elif approval_id is not None:
            _validate_hex_id(approval_id, label="approval_id")

        if target_agent is not None:
            with self._agent_tx(owner) as conn:
                arow = conn.execute(
                    "SELECT status, allowed_capabilities_json FROM local_agents WHERE id=? AND owner_id=?",
                    (target_agent, owner),
                ).fetchone()
            if arow is None or str(arow["status"]) != "active":
                raise LocalAgentError("Target local agent is not active.")
            caps = set(json.loads(str(arow["allowed_capabilities_json"])))
            if capability not in caps:
                raise LocalAgentError("Target local agent is not permitted for this capability.")

        job_id = secrets.token_hex(16)
        expires_at = ts + ttl_seconds
        with self._agent_tx(owner) as conn:
            conn.execute(
                "INSERT INTO local_agent_jobs("
                "id, owner_id, agent_id, execution_target, capability, payload_json, status, "
                "lease_id, lease_until, expires_at, approval_id, result_json, error_detail, created_at, updated_at"
                ") VALUES (?, ?, ?, 'local', ?, ?, 'queued', NULL, NULL, ?, ?, '{}', '', ?, ?)",
                (job_id, owner, target_agent, capability, encoded, expires_at, approval_id, ts, ts),
            )
        self._audit(owner, ts, "local_agent_job_enqueued", "local_agent_job", job_id)
        return job_id

    @staticmethod
    def _expire_and_requeue(conn: Any, owner_id: str, ts: int) -> tuple[int, int]:
        exp_cur = conn.execute(
            "UPDATE local_agent_jobs SET status='expired', lease_id=NULL, lease_until=NULL, updated_at=? "
            "WHERE owner_id=? AND status IN ('queued', 'leased', 'cancelling') AND expires_at <= ?",
            (ts, owner_id, ts),
        )
        req_cur = conn.execute(
            "UPDATE local_agent_jobs SET status='queued', lease_id=NULL, lease_until=NULL, updated_at=? "
            "WHERE owner_id=? AND status='leased' AND lease_until IS NOT NULL AND lease_until <= ? AND expires_at > ?",
            (ts, owner_id, ts, ts),
        )
        return int(exp_cur.rowcount), int(req_cur.rowcount)

    def expire_stale_jobs(self, owner_id: str, *, now: int | None = None) -> dict[str, int]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        ts = int(self._clock()) if now is None else int(now)
        with self._agent_tx(owner) as conn:
            expired, requeued = self._expire_and_requeue(conn, owner, ts)
        return {"expired": expired, "requeued": requeued}

    def list_jobs(self, owner_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise LocalAgentError("limit must be between 1 and 200.")
        ts = int(self._clock())
        with self._agent_tx(owner) as conn:
            self._expire_and_requeue(conn, owner, ts)
            rows = conn.execute(
                "SELECT * FROM local_agent_jobs WHERE owner_id=? ORDER BY created_at DESC, id ASC LIMIT ?",
                (owner, limit),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(str(item.pop("payload_json", "{}")))
            item["result"] = json.loads(str(item.pop("result_json", "{}")))
            items.append(item)
        return items

    def cancel_job(self, owner_id: str, job_id: str) -> dict[str, Any]:
        owner = _validate_hex_id(owner_id, label="owner_id")
        jid = _validate_hex_id(job_id, label="job_id")
        ts = int(self._clock())
        with self._agent_tx(owner) as conn:
            row = conn.execute(
                "SELECT status FROM local_agent_jobs WHERE id=? AND owner_id=?",
                (jid, owner),
            ).fetchone()
            if row is None:
                raise LocalAgentError("Local agent job not found.")
            status = str(row["status"])
            if status == "queued":
                conn.execute(
                    "UPDATE local_agent_jobs SET status='cancelled', updated_at=? WHERE id=? AND owner_id=? AND status='queued'",
                    (ts, jid, owner),
                )
            elif status == "leased":
                conn.execute(
                    "UPDATE local_agent_jobs SET status='cancelling', updated_at=? WHERE id=? AND owner_id=? AND status='leased'",
                    (ts, jid, owner),
                )
            updated = conn.execute(
                "SELECT * FROM local_agent_jobs WHERE id=? AND owner_id=?",
                (jid, owner),
            ).fetchone()
        self._audit(owner, ts, "local_agent_job_cancel_requested", "local_agent_job", jid)
        item = dict(updated)
        item["payload"] = json.loads(str(item.pop("payload_json", "{}")))
        item["result"] = json.loads(str(item.pop("result_json", "{}")))
        return item

    def poll_and_claim_job(
        self,
        raw_agent_token: str,
        *,
        lease_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        agent = self.authenticate_agent(raw_agent_token)
        owner = str(agent["owner_id"])
        agent_id = str(agent["agent_id"])
        allowed_caps = [c for c in agent["allowed_capabilities"] if c in SUPPORTED_CAPABILITIES]
        if not allowed_caps:
            return None
        lease_dur = self._lease_seconds if lease_seconds is None else int(lease_seconds)
        if not 10 <= lease_dur <= 900:
            raise LocalAgentError("lease_seconds must be between 10 and 900.")
        ts = int(self._clock())
        lock_clause = " FOR UPDATE OF local_agent_jobs SKIP LOCKED" if self._is_pg else ""
        placeholders = ",".join("?" for _ in allowed_caps)
        with self._agent_tx(owner) as conn:
            self._expire_and_requeue(conn, owner, ts)
            row = conn.execute(
                f"SELECT * FROM local_agent_jobs "
                f"WHERE owner_id=? AND status='queued' AND expires_at > ? "
                f"AND (agent_id IS NULL OR agent_id=?) AND capability IN ({placeholders}) "
                f"ORDER BY created_at ASC, id ASC{lock_clause} LIMIT 1",
                (owner, ts, agent_id, *allowed_caps),
            ).fetchone()
            if row is None:
                return None
            job_id = str(row["id"])
            lease_id = secrets.token_hex(16)
            lease_until = min(ts + lease_dur, int(row["expires_at"]))
            cur = conn.execute(
                "UPDATE local_agent_jobs SET status='leased', agent_id=?, lease_id=?, lease_until=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND status='queued'",
                (agent_id, lease_id, lease_until, ts, job_id, owner),
            )
            if cur.rowcount == 0:
                return None
        self._audit(owner, ts, "local_agent_job_leased", "local_agent_job", job_id)
        return {
            "job_id": job_id,
            "owner_id": owner,
            "agent_id": agent_id,
            "capability": str(row["capability"]),
            "payload": json.loads(str(row["payload_json"])),
            "approval_id": row["approval_id"],
            "lease_id": lease_id,
            "lease_until": lease_until,
            "expires_at": int(row["expires_at"]),
        }

    def heartbeat_job(
        self,
        raw_agent_token: str,
        job_id: str,
        lease_id: str,
        *,
        lease_seconds: int | None = None,
    ) -> dict[str, Any]:
        agent = self.authenticate_agent(raw_agent_token)
        owner = str(agent["owner_id"])
        agent_id = str(agent["agent_id"])
        jid = _validate_hex_id(job_id, label="job_id")
        lid = _validate_hex_id(lease_id, label="lease_id")
        lease_dur = self._lease_seconds if lease_seconds is None else int(lease_seconds)
        if not 10 <= lease_dur <= 900:
            raise LocalAgentError("lease_seconds must be between 10 and 900.")
        ts = int(self._clock())
        with self._agent_tx(owner) as conn:
            row = conn.execute(
                "SELECT status, lease_id, expires_at, agent_id FROM local_agent_jobs WHERE id=? AND owner_id=?",
                (jid, owner),
            ).fetchone()
            if row is None or str(row["lease_id"] or "") != lid or str(row["agent_id"] or "") != agent_id:
                raise LocalAgentConflictError("Lease mismatch for local agent job.")
            status = str(row["status"])
            if int(row["expires_at"]) <= ts:
                conn.execute(
                    "UPDATE local_agent_jobs SET status='expired', lease_id=NULL, lease_until=NULL, updated_at=? "
                    "WHERE id=? AND owner_id=?",
                    (ts, jid, owner),
                )
                raise LocalAgentConflictError("Local agent job TTL expired.")
            if status == "cancelling":
                return {"job_id": jid, "cancelled": True, "status": "cancelling"}
            if status != "leased":
                raise LocalAgentConflictError(f"Cannot heartbeat job in status '{status}'.")
            lease_until = min(ts + lease_dur, int(row["expires_at"]))
            conn.execute(
                "UPDATE local_agent_jobs SET lease_until=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND lease_id=? AND status='leased'",
                (lease_until, ts, jid, owner, lid),
            )
            return {"job_id": jid, "cancelled": False, "status": "leased", "lease_until": lease_until}

    def complete_job(
        self,
        raw_agent_token: str,
        job_id: str,
        lease_id: str,
        *,
        status: str = "completed",
        result: dict[str, Any] | None = None,
        error_detail: str = "",
    ) -> dict[str, Any]:
        agent = self.authenticate_agent(raw_agent_token)
        owner = str(agent["owner_id"])
        agent_id = str(agent["agent_id"])
        jid = _validate_hex_id(job_id, label="job_id")
        lid = _validate_hex_id(lease_id, label="lease_id")
        if status not in {"completed", "failed", "cancelled"}:
            raise LocalAgentError("Invalid completion status.")
        res_body = {} if result is None else result
        if not isinstance(res_body, dict):
            raise LocalAgentError("result must be a JSON object.")
        encoded_result = json.dumps(res_body, ensure_ascii=True, separators=(",", ":"))
        if len(encoded_result.encode("utf-8")) > self._max_result_bytes:
            raise LocalAgentError("Result payload exceeds maximum allowed upload size.")
        if not isinstance(error_detail, str):
            raise LocalAgentError("error_detail must be a string.")
        safe_err = error_detail[:300]

        ts = int(self._clock())
        with self._agent_tx(owner) as conn:
            row = conn.execute(
                "SELECT capability, status, lease_id, expires_at, approval_id, agent_id "
                "FROM local_agent_jobs WHERE id=? AND owner_id=?",
                (jid, owner),
            ).fetchone()
            if row is None or str(row["lease_id"] or "") != lid or str(row["agent_id"] or "") != agent_id:
                raise LocalAgentConflictError("Lease mismatch for local agent job.")
            if int(row["expires_at"]) <= ts:
                conn.execute(
                    "UPDATE local_agent_jobs SET status='expired', lease_id=NULL, lease_until=NULL, updated_at=? "
                    "WHERE id=? AND owner_id=?",
                    (ts, jid, owner),
                )
                raise LocalAgentConflictError("Local agent job TTL expired before completion.")
            cur_status = str(row["status"])
            if cur_status not in {"leased", "cancelling"}:
                raise LocalAgentConflictError(f"Cannot complete job in status '{cur_status}'.")
            final_status = "cancelled" if cur_status == "cancelling" else status
            if final_status == "completed" and str(row["capability"]) == "approved_local_tool":
                self._verify_approval_and_emergency(owner, row["approval_id"], ts)
            cur = conn.execute(
                "UPDATE local_agent_jobs SET status=?, lease_id=NULL, lease_until=NULL, "
                "result_json=?, error_detail=?, updated_at=? "
                "WHERE id=? AND owner_id=? AND lease_id=? AND status IN ('leased', 'cancelling')",
                (
                    final_status,
                    encoded_result if final_status == "completed" else "{}",
                    safe_err,
                    ts,
                    jid,
                    owner,
                    lid,
                ),
            )
            if cur.rowcount == 0:
                raise LocalAgentConflictError("Lease fencing rejected concurrent update.")
        self._audit(owner, ts, f"local_agent_job_{final_status}", "local_agent_job", jid)
        return {
            "job_id": jid,
            "status": final_status,
            "result": res_body if final_status == "completed" else {},
        }

    def purge_owner_data(self, owner_id: str) -> int:
        owner = _validate_hex_id(owner_id, label="owner_id")
        deleted = 0
        with self._agent_tx(owner) as conn:
            for table in ("local_agent_jobs", "local_agents", "local_agent_pairing_codes"):
                cur = conn.execute(f"DELETE FROM {table} WHERE owner_id=?", (owner,))
                deleted += int(cur.rowcount)
        return deleted
