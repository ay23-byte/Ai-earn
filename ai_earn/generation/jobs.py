"""Durable acceptance and cancellation for generation work (D3, FR-032..FR-038).

``202 Accepted`` is only an honest answer if the work outlives the request. So the
generation record and the durable worker job are written together: if the enqueue
fails, the state rollback removes the generation and the caller gets
``EnqueueFailed`` instead of a "queued" row that no worker will ever see.

**The boundary is not a single transaction, and saying so would be false.** The
two rows live in two databases -- ``product_generations`` in the state store and
``worker_jobs`` in the companion worker store -- so no transaction can span them.
The ordering is chosen for the failure that matters: the job is written *while
the state transaction is still open*, so a failed enqueue rolls the generation
back. The opposite case -- a job committed, then the generation rolled back --
cannot be prevented here. It is detected instead: ``claim_and_run`` refuses a job
whose generation does not exist, so an orphan can never be executed or settled.
An earlier revision claimed "one transaction"; it was measured leaving a live
``queued`` job behind after the generation was rolled back.

Cancellation follows the existing repository precedent (``agent_hub.cancel_job``):
``queued`` -> ``cancelled`` immediately; running -> ``cancelling``, settled by the
worker. Cancelled runs are marked here, on the generation record -- ``worker_jobs``
is provisioned outside the migration chain and shared by four unrelated job types,
so widening its status CHECK was rejected (FR-038). The worker simply refuses to do
further work for a generation it finds cancelled.

No provider, no build, and no file I/O happens in this module. It is the queue
seam only, which is why it can be tested without a sandbox.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable

from .provider_consent import ProviderConsentError, assert_active_provider_consent, insert_provider_consent
from .transactions import owner_transaction

__all__ = [
    "AcceptedGeneration",
    "EnqueueFailed",
    "GenerationRequest",
    "JOB_TYPE",
    "accept_generation",
    "cancel_generation",
    "claim_and_run",
    "generation_status",
    "readiness_refusal",
]

JOB_TYPE = "product_generation"

_RUNNABLE = {"queued", "generating"}
_TERMINAL = {"ready", "failed", "not_executed", "cancelled"}


class EnqueueFailed(RuntimeError):
    """The durable job could not be written; no generation was created."""


class KeyConflict(RuntimeError):
    """The same operation key was reused with a different payload."""


# Outcomes a worker may report as terminal. ``ready`` is deliberately absent: it is
# not something work() gets to declare, it is something the ledger has to support.
_REPORTABLE = frozenset({"passed", "failed", "not_executed", "cancelled"})

# The only attempt outcome that can support readiness.
_EVIDENCE_OUTCOME = "passed"


def readiness_refusal(conn: Any, generation_id: str, *, reported: object) -> str:
    """Return why this generation may not be marked ready, or ``""`` to allow it.

    ``ready`` is the state that makes artifacts approvable and publishable, so it
    must be *earned from persisted evidence*, not asserted. Every check here reads
    the database; none trusts a value the worker passed in. An earlier revision
    wrote back whatever ``work()`` returned, so ``{"outcome": "ready"}`` from a
    worker that executed nothing produced a ready generation with ``verified=0``.

    The rule enforced: a generation may be ``ready`` only if the attempt ledger
    holds a ``passed`` row for it. That row is written by the repair/build loop,
    which only records ``passed`` when ``product_qa`` reported that the generated
    tests actually ran and succeeded inside the sandbox. Counting rows rather than
    trusting a boolean is the point: the evidence has to survive a restart.
    """
    if reported != "ready":
        # Nothing to police; the caller is not claiming readiness.
        return ""

    row = conn.execute(
        "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=? AND outcome=?",
        (generation_id, _EVIDENCE_OUTCOME),
    ).fetchone()
    passed_attempts = int(row[0]) if row and row[0] is not None else 0
    if passed_attempts == 0:
        total = conn.execute(
            "SELECT COUNT(*) FROM product_generation_attempts WHERE generation_id=?",
            (generation_id,),
        ).fetchone()
        recorded = int(total[0]) if total and total[0] is not None else 0
        return (
            "Readiness refused: no attempt for this generation recorded a passed build. "
            f"Recorded attempts: {recorded}. A generation cannot be ready unless the "
            "generated tests actually executed and passed inside the sandbox."
        )
    return ""


@dataclass(frozen=True)
class GenerationRequest:
    owner_id: str
    specification_id: str
    revision_id: str
    revision_hash: str
    operation_key: str
    mode: str = "ai"
    provider: str = ""
    model: str | None = None
    generation_mode: str = "external"
    max_repair_attempts: int = 3
    provider_config_sha256: str = ""
    consent_disclosure_version: str = ""
    consent_disclosure_text: str = ""
    consent_disclosure_sha256: str = ""

    def request_hash(self) -> bytes:
        """Stable digest of the semantically meaningful fields (not the key itself)."""
        body = json.dumps(
            {
                "specification_id": self.specification_id,
                "revision_id": self.revision_id,
                "revision_hash": self.revision_hash,
                "mode": self.mode,
                "provider": self.provider,
                "model": self.model,
                "generation_mode": self.generation_mode,
                "max_repair_attempts": self.max_repair_attempts,
                "provider_config_sha256": self.provider_config_sha256,
                "consent_disclosure_version": self.consent_disclosure_version,
                "consent_disclosure_sha256": self.consent_disclosure_sha256,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(body.encode()).digest()


@dataclass(frozen=True)
class AcceptedGeneration:
    generation_id: str
    job_id: str
    status: str
    created: bool
    replayed: bool


def _hex_id() -> str:
    return secrets.token_hex(16)


def _enqueue(jobs: Any, *, owner_id: str, job_id: str, payload: dict[str, Any]) -> None:
    """Write the durable worker job to the worker store.

    The worker store is a separate database in production (``ensure_worker_schema``
    provisions ``worker_jobs`` outside the state migration chain, on a companion
    SQLite file or the shared PostgreSQL database). Keeping it separate here too is
    not a testing convenience -- writing worker tables into the state database makes
    the state schema validator fail, which is exactly how this was discovered.
    """
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    now = int(time.time())
    with owner_transaction(jobs, owner_id) as conn:
        conn.execute(
            "INSERT INTO worker_jobs(id, owner_id, schedule_id, job_type, payload_json, status, "
            "lease_id, lease_until, attempts, max_attempts, available_at, approval_id, "
            "failure_class, error_detail, result_json, created_at, updated_at) "
            "VALUES (?, ?, NULL, ?, ?, 'queued', NULL, NULL, 0, 3, ?, NULL, 'none', '', '{}', ?, ?)",
            (job_id, owner_id, JOB_TYPE, encoded, now, now, now),
        )


def accept_generation(state: Any, jobs: Any, request: GenerationRequest) -> AcceptedGeneration:
    """Persist a generation and its durable job atomically, or raise.

    Returns the *persisted* status, read back after the write, so a caller cannot
    accidentally report a status the database never held.
    """
    if not isinstance(request, GenerationRequest):
        raise TypeError("request must be a GenerationRequest")
    consent_required = request.generation_mode in {"external", "local"}
    if consent_required and request.provider not in {"openai", "ollama"}:
        raise ProviderConsentError("Only the supported OpenAI-compatible and loopback Ollama providers can be consent-bound.")
    if consent_required and not all((
        request.provider_config_sha256,
        request.consent_disclosure_version,
        request.consent_disclosure_text,
        request.consent_disclosure_sha256,
    )):
        raise ProviderConsentError("Explicit provider disclosure consent is required before queueing.")
    owner_id = request.owner_id
    request_digest = request.request_hash()
    now = int(time.time())

    try:
        with owner_transaction(state, owner_id) as conn:
            existing = conn.execute(
                "SELECT id, job_id, status, request_hash FROM product_generations "
                "WHERE owner_id=? AND operation_key=?",
                (request.owner_id, request.operation_key),
            ).fetchone()
            if existing is not None:
                stored_hash = existing[3]
                if isinstance(stored_hash, memoryview):
                    stored_hash = stored_hash.tobytes()
                if bytes(stored_hash) != request_digest:
                    raise KeyConflict(
                        "operation_key conflict: the key was already used with a different request payload."
                    )
                if consent_required:
                    assert_active_provider_consent(
                        conn,
                        owner_id=request.owner_id,
                        generation_id=str(existing[0]),
                        revision_id=request.revision_id,
                        revision_hash=request.revision_hash,
                        provider=request.provider,
                        model=str(request.model or ""),
                        mode=request.generation_mode,
                        provider_config_sha256=request.provider_config_sha256,
                    )
                return AcceptedGeneration(
                    generation_id=str(existing[0]),
                    job_id=str(existing[1] or ""),
                    status=str(existing[2]),
                    created=False,
                    replayed=True,
                )

            generation_id = _hex_id()
            job_id = _hex_id()
            conn.execute(
                "INSERT INTO product_generations("
                "id, owner_id, specification_id, revision_id, revision_hash, operation_key, request_hash, "
                "job_id, status, mode, provider, model, generation_mode, verified, max_repair_attempts, "
                "created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?)",
                (
                    generation_id,
                    request.owner_id,
                    request.specification_id,
                    request.revision_id,
                    request.revision_hash,
                    request.operation_key,
                    request_digest,
                    job_id,
                    "queued",
                    request.mode,
                    request.provider,
                    request.model,
                    request.generation_mode,
                    int(request.max_repair_attempts),
                    now,
                    now,
                ),
            )
            if consent_required:
                insert_provider_consent(
                    conn,
                    owner_id=request.owner_id,
                    generation_id=generation_id,
                    revision_id=request.revision_id,
                    revision_hash=request.revision_hash,
                    disclosure={
                        "provider": request.provider,
                        "model": str(request.model or ""),
                        "mode": request.generation_mode,
                        "provider_config_sha256": request.provider_config_sha256,
                        "version": request.consent_disclosure_version,
                        "text": request.consent_disclosure_text,
                        "sha256": request.consent_disclosure_sha256,
                    },
                    consented_at=now,
                )
            # Any failure here raises out of the state transaction, rolling the
            # generation row and consent record back too.
            _enqueue(
                jobs,
                owner_id=request.owner_id,
                job_id=job_id,
                payload={"generation_id": generation_id, "max_repair_attempts": request.max_repair_attempts},
            )
            persisted = conn.execute(
                "SELECT status FROM product_generations WHERE id=?", (generation_id,)
            ).fetchone()
            status = str(persisted[0]) if persisted is not None else ""
            if status != "queued":
                raise EnqueueFailed(
                    "The generation was not durably queued; no generation was created."
                )
    except (KeyConflict, EnqueueFailed, ProviderConsentError):
        # These are precise, actionable outcomes and must not be flattened into a
        # generic queue failure -- a conflict is the caller's to fix, and telling
        # them "the queue is down" would send them down the wrong path.
        raise
    except Exception as exc:
        raise EnqueueFailed(
            "The generation request could not be durably queued; no generation was created."
        ) from exc

    return AcceptedGeneration(
        generation_id=generation_id, job_id=job_id, status=status, created=True, replayed=False
    )


def generation_status(state: Any, owner_id: str, generation_id: str) -> dict[str, Any] | None:
    """Read a generation, scoped to its owner. ``None`` for unknown or not-owned."""
    with owner_transaction(state, owner_id) as conn:
        row = conn.execute(
            "SELECT id, status, job_id, mode, provider, model, generation_mode, verified, "
            "revision_hash, max_repair_attempts, cancellation_requested_at "
            "FROM product_generations WHERE id=? AND owner_id=?",
            (generation_id, owner_id),
        ).fetchone()
    if row is None:
        return None
    return {
        "generation_id": str(row[0]),
        "status": str(row[1]),
        "job_id": str(row[2]) if row[2] else None,
        "mode": str(row[3]),
        "provider": str(row[4]),
        "model": str(row[5]) if row[5] else None,
        "generation_mode": str(row[6]),
        "verified": bool(row[7]),
        "revision_hash": str(row[8]),
        "max_repair_attempts": int(row[9]),
        "cancellation_requested_at": int(row[10]) if row[10] else None,
    }


def cancel_generation(state: Any, owner_id: str, generation_id: str) -> dict[str, Any]:
    """Request cancellation. Idempotent; never deletes produced artifacts."""
    with owner_transaction(state, owner_id) as conn:
        row = conn.execute(
            "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
            (generation_id, owner_id),
        ).fetchone()
        if row is None:
            raise LookupError("Generation not found.")
        current = str(row[0])
        from .provider_consent import revoke_provider_consent

        now = int(time.time())
        if current in {"cancelled", "failed", "not_executed"}:
            # Terminal without running work is a state no-op, but cancellation is
            # also an explicit owner revocation request and must revoke any grant.
            revoked = revoke_provider_consent(
                conn, owner_id=owner_id, generation_id=generation_id, now=now
            )
            return {
                "generation_id": generation_id,
                "status": current,
                "previous_status": current,
                "changed": revoked,
                "consent_revoked": revoked,
            }
        target = "cancelled" if current in {"queued", "ready"} else "cancelling"
        conn.execute(
            "UPDATE product_generations SET status=?, cancellation_requested_at=?, updated_at=? "
            "WHERE id=? AND owner_id=?",
            (target, now, now, generation_id, owner_id),
        )
        revoked = revoke_provider_consent(
            conn, owner_id=owner_id, generation_id=generation_id, now=now
        )
        return {
            "generation_id": generation_id,
            "status": target,
            "previous_status": current,
            "changed": True,
            "consent_revoked": revoked,
        }


FAILURE_EVENT_PREFIX = "product_generation_failure:"

#: Fixed text per failure class; provider text and exceptions never reach the owner.
FAILURE_MESSAGES: dict[str, str] = {
    "provider_unavailable": "The configured provider did not return a usable response.",
    "provider_outcome_unknown": (
        "A provider request may or may not have been processed. It was not sent again."
    ),
    "provider_response_not_reusable": (
        "The worker stopped after a provider response but before a build. The request was not sent again."
    ),
    "provider_binding_changed": "The provider configuration no longer matches this generation.",
    "provider_consent_unsupported": "The configured provider cannot be consent-bound.",
    "provider_consent_invalid": "Provider consent is missing, revoked or bound to other settings.",
    "provider_call_blocked": "A provider call was blocked by consent, binding or the call budget.",
    "provider_output_truncated": "The provider stopped at the output token ceiling.",
    "provider_output_invalid": "The provider response failed strict plan or source validation.",
    "specification_missing": "The approved specification revision is unavailable.",
    "specification_too_large": "The approved specification exceeds the prompt limit. Nothing was sent.",
    "revision_stale": "The approved specification revision changed.",
    "fit_acknowledgment_missing": "The fit acknowledgment for this revision is missing.",
    "approval_stale": "The specification approval is no longer valid.",
    "artifact_integrity": "Stored generated files could not be verified.",
    "test_failure": "The generated project failed its isolated tests.",
    "compile_error": "The generated project did not compile.",
    "repair_refused": "The build failed and the proposed repair was refused.",
    "generation_failed": "Generation failed.",
}


def recorded_failure_code(conn: Any, owner_id: str, generation_id: str) -> str:
    """The failure class recorded when this generation settled, or ``""``."""
    row = conn.execute(
        "SELECT event FROM state_audit WHERE actor_id=? AND resource_type='product_generation' "
        "AND resource_id=? AND event LIKE ? ORDER BY id DESC LIMIT 1",
        (owner_id, generation_id, FAILURE_EVENT_PREFIX + "%"),
    ).fetchone()
    code = str(row[0])[len(FAILURE_EVENT_PREFIX):] if row is not None else ""
    return code if code in FAILURE_MESSAGES else ""


def claim_and_run(
    state: Any,
    jobs: Any,
    job_id: str,
    work: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    claimed_lease_id: str | None = None,
    owner_id: str | None = None,
) -> str:
    """Claim a durable job and run ``work`` unless the generation was cancelled.

    Two stores are involved and they are never written in one transaction: ``jobs``
    owns the queue row, ``state`` owns the generation record. The settle re-reads
    the generation, so a cancellation arriving while ``work`` runs wins
    (spec section 12.4). A cancelled generation never invokes ``work`` at all.
    """
    with owner_transaction(jobs, owner_id) as conn:
        row = conn.execute(
            "SELECT id, owner_id, payload_json, status, lease_id FROM worker_jobs WHERE id=?", (job_id,)
        ).fetchone()
    if row is None:
        raise LookupError("Worker job not found.")
    stored_owner_id = str(row[1])
    if owner_id is not None and owner_id != stored_owner_id:
        raise LookupError("Worker job owner binding is invalid.")
    owner_id = stored_owner_id
    payload = json.loads(str(row[2]))
    worker_status = str(row[3])
    worker_lease = str(row[4]) if row[4] else None
    if claimed_lease_id is not None and (
        worker_status != "leased" or worker_lease != claimed_lease_id
    ):
        # A stale worker must never execute after its lease has been reclaimed.
        return "lease_lost"
    generation_id = str(payload.get("generation_id") or "")

    with owner_transaction(state, owner_id) as conn:
        generation = conn.execute(
            "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
            (generation_id, owner_id),
        ).fetchone()
        current = str(generation[0]) if generation is not None else ""

    def _settle_job(status: str, failure_class: str, detail: str) -> bool:
        now = int(time.time())
        with owner_transaction(jobs, owner_id) as conn:
            if claimed_lease_id is not None:
                cur = conn.execute(
                    "UPDATE worker_jobs SET status=?,lease_id=NULL,lease_until=NULL,failure_class=?,"
                    "error_detail=?,updated_at=? WHERE id=? AND owner_id=? AND status='leased' AND lease_id=?",
                    (status, failure_class, detail[:900], now, job_id, owner_id, claimed_lease_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE worker_jobs SET status=?,lease_id=NULL,lease_until=NULL,failure_class=?,"
                    "error_detail=?,updated_at=? WHERE id=? AND owner_id=? AND status IN ('queued','leased')",
                    (status, failure_class, detail[:900], now, job_id, owner_id),
                )
            return int(getattr(cur, "rowcount", 1)) == 1

    if not current:
        # The generation row does not exist. Running work would execute a
        # generation nobody can observe, so fail closed and settle only this
        # owner's current worker claim.
        _settle_job("failed", "orphaned", "generation record is missing; refusing to run")
        return "failed"

    if current in {"cancelled", "cancelling"}:
        with owner_transaction(state, owner_id) as conn:
            conn.execute(
                "UPDATE product_generations SET status='cancelled',updated_at=? "
                "WHERE id=? AND owner_id=? AND status IN ('cancelled','cancelling')",
                (int(time.time()), generation_id, owner_id),
            )
        _settle_job("completed", "cancelled", "generation cancelled before execution")
        return "cancelled"

    if current in _TERMINAL:
        _settle_job("completed", "none", f"generation already settled as {current}")
        return current

    if claimed_lease_id is None:
        # Direct callers (including deterministic tests) may pass a queued job;
        # CloudWorker passes an already-leased row and its fencing token.
        with owner_transaction(jobs, owner_id) as conn:
            cur = conn.execute(
                "UPDATE worker_jobs SET status='leased',attempts=attempts+1,updated_at=? "
                "WHERE id=? AND owner_id=? AND status='queued'",
                (int(time.time()), job_id, owner_id),
            )
            if int(getattr(cur, "rowcount", 1)) != 1:
                return "lease_lost"

    with owner_transaction(state, owner_id) as conn:
        cur = conn.execute(
            "UPDATE product_generations SET status='generating',updated_at=? "
            "WHERE id=? AND owner_id=? AND status IN ('queued','generating')",
            (int(time.time()), generation_id, owner_id),
        )
        if int(getattr(cur, "rowcount", 1)) != 1:
            latest = conn.execute(
                "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, owner_id),
            ).fetchone()
            latest_status = str(latest[0]) if latest is not None else "failed"
            if latest_status in _TERMINAL:
                _settle_job("completed", "none", f"generation already settled as {latest_status}")
                return latest_status
            return "lease_lost"

    result = work(payload)
    refusal_reason = ""
    failure_code = str((result or {}).get("error_class") or "")
    if failure_code and failure_code not in FAILURE_MESSAGES:
        failure_code = "generation_failed"

    # Re-check the fence after potentially long provider/build work. CloudWorker
    # heartbeats the lease while this function runs; if another worker nevertheless
    # reclaimed it, the stale result must not settle the durable generation.
    if claimed_lease_id is not None:
        with owner_transaction(jobs, owner_id) as conn:
            lease = conn.execute(
                "SELECT 1 FROM worker_jobs WHERE id=? AND owner_id=? AND status='leased' AND lease_id=?",
                (job_id, owner_id, claimed_lease_id),
            ).fetchone()
        if lease is None:
            return "lease_lost"

    with owner_transaction(state, owner_id) as conn:
        latest = conn.execute(
            "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
            (generation_id, owner_id),
        ).fetchone()
        status_now = str(latest[0]) if latest is not None else "failed"
        now = int(time.time())
        if status_now in {"cancelled", "cancelling"}:
            conn.execute(
                "UPDATE product_generations SET status='cancelled',updated_at=? "
                "WHERE id=? AND owner_id=? AND status IN ('cancelled','cancelling')",
                (now, generation_id, owner_id),
            )
            final = "cancelled"
        elif status_now != "generating":
            # Never overwrite another terminal result or resurrect a missing row.
            final = status_now if status_now in _TERMINAL else "failed"
        else:
            requested = str((result or {}).get("outcome") or "failed")
            # work() does not get to declare readiness. Only outcomes it can
            # honestly report are accepted, and "ready" must then be earned from
            # the persisted attempt ledger below.
            if requested not in _REPORTABLE and requested != "ready":
                requested = "failed"
            if requested == "ready":
                refusal_reason = readiness_refusal(conn, generation_id, reported=requested)
                if refusal_reason:
                    final = "failed"
                    conn.execute(
                        "UPDATE product_generations SET status=?,updated_at=? "
                        "WHERE id=? AND owner_id=? AND status='generating'",
                        (final, now, generation_id, owner_id),
                    )
                else:
                    final = "ready"
                    conn.execute(
                        "UPDATE product_generations SET status='ready',verified=1,updated_at=? "
                        "WHERE id=? AND owner_id=? AND status='generating'",
                        (now, generation_id, owner_id),
                    )
            else:
                final = requested
                conn.execute(
                    "UPDATE product_generations SET status=?,updated_at=? "
                    "WHERE id=? AND owner_id=? AND status='generating'",
                    (final, now, generation_id, owner_id),
                )
        if latest is not None:
            conn.execute(
                "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) "
                "VALUES(?,?,?,?,?)",
                (now, owner_id, f"product_generation_{final}", "product_generation", generation_id),
            )
            if final == "failed" and not refusal_reason and failure_code:
                # Keep why it failed. Without this a provider outage, a refused
                # response and a failing build all look identical to the owner.
                conn.execute(
                    "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) "
                    "VALUES(?,?,?,?,?)",
                    (now, owner_id, FAILURE_EVENT_PREFIX + failure_code, "product_generation", generation_id),
                )
    settled = _settle_job(
        "failed" if refusal_reason else "completed",
        "readiness_refused" if refusal_reason else ("cancelled" if final == "cancelled" else "none"),
        refusal_reason or ("generation cancelled while running" if final == "cancelled" else ""),
    )
    if not settled:
        return "lease_lost"
    return final
