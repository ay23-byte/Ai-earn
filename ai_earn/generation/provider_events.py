"""Owner-scoped, immutable provider-call evidence for AI generation."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from typing import Any

from .transactions import owner_transaction


class ProviderEventError(RuntimeError):
    """Provider evidence could not be persisted or its binding was invalid."""


_STAGES = frozenset({"plan", "source", "repair"})
_TERMINAL = frozenset({"response_received", "failed", "outcome_unknown"})
MAX_PROVIDER_CALLS_PER_GENERATION = 12
_ALLOWED_PROVIDER = {"ollama": "local", "openai": "external"}


def _hex_id() -> str:
    return secrets.token_hex(16)


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _safe_usage(usage: object, reported_model: object = None) -> str:
    """Bounded provider-reported metadata; never evidence that the report is true."""
    usage = usage if isinstance(usage, Mapping) else {}
    counters: dict[str, int | str] = {}
    for key in ("prompt_tokens", "completion_tokens"):
        value = usage.get(key)
        if type(value) is int and 0 <= value <= 100_000_000:
            counters[key] = value
    if isinstance(reported_model, str):
        # The configured model is what was requested. This is what the endpoint said
        # it served, kept separately so an alias or mismatch stays visible.
        model = "".join(c for c in reported_model if c.isascii() and (c.isalnum() or c in "_.:/-"))[:128]
        if model:
            counters["reported_model"] = model
    if not counters:
        return json.dumps({"provenance": "unavailable"}, separators=(",", ":"))
    counters["provenance"] = "provider_reported"
    return json.dumps(counters, sort_keys=True, separators=(",", ":"))


class ProviderCallRecorder:
    """Persist a start marker before network I/O and a terminal event after it.

    Raw prompts, model output, authorization data and exception strings are never
    persisted. An orphaned ``started`` record is conservatively read as an
    ambiguous outcome; recovery never claims the provider did no work.
    """

    def __init__(
        self,
        state: Any,
        *,
        owner_id: str,
        generation_id: str,
        revision_id: str,
        revision_hash: str,
        clock: Any = time.time,
    ) -> None:
        self.state = state
        self.owner_id = owner_id
        self.generation_id = generation_id
        self.revision_id = revision_id
        self.revision_hash = revision_hash
        self.clock = clock

    def _next_timestamp(self, conn: Any) -> int:
        row = conn.execute(
            "SELECT MAX(occurred_at) FROM product_generation_provider_events "
            "WHERE owner_id=? AND generation_id=?",
            (self.owner_id, self.generation_id),
        ).fetchone()
        previous = int(row[0]) if row and row[0] is not None else -1
        return max(int(self.clock()), previous + 1)

    def start(
        self,
        *,
        stage: str,
        prompt: str,
        provider: str,
        model: str,
        mode: str,
        provider_config_sha256: str,
    ) -> str:
        if stage not in _STAGES or provider not in _ALLOWED_PROVIDER or mode != _ALLOWED_PROVIDER[provider]:
            raise ProviderEventError("Provider call identity or stage is unsupported.")
        if not isinstance(prompt, str) or len(prompt.encode("utf-8")) > 256 * 1024:
            raise ProviderEventError("Provider request exceeds the evidence bound.")
        if not isinstance(model, str) or not 1 <= len(model) <= 128:
            raise ProviderEventError("Provider model identity is invalid.")
        call_id = _hex_id()
        request_data = json.dumps(
            {"stage": stage, "provider": provider, "model": model, "mode": mode, "prompt": prompt},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        with owner_transaction(self.state, self.owner_id) as conn:
            # Serialize call admission per generation on PostgreSQL. Under READ
            # COMMITTED, two transactions that only COUNT existing events can both
            # observe 11 and each admit a twelfth-plus call. Lock the durable parent
            # row first; every contender then performs its COUNT in a fresh statement
            # snapshot after the previous admission commits. SQLite's transaction
            # already starts with BEGIN IMMEDIATE and serializes writers.
            generation_query = (
                "SELECT revision_id,revision_hash,provider,model,generation_mode "
                "FROM product_generations WHERE id=? AND owner_id=?"
            )
            if callable(getattr(conn, "bind_owner", None)):
                generation_query += " FOR UPDATE"
            generation = conn.execute(
                generation_query,
                (self.generation_id, self.owner_id),
            ).fetchone()
            if (
                generation is None
                or str(generation["revision_id"]) != self.revision_id
                or not hmac.compare_digest(str(generation["revision_hash"]), self.revision_hash)
                or str(generation["provider"]) != provider
                or (str(generation["model"]) if generation["model"] else "") != model
                or str(generation["generation_mode"]) != mode
            ):
                raise ProviderEventError("Provider call does not match the persisted owner/revision/config binding.")
            call_count = conn.execute(
                "SELECT COUNT(DISTINCT provider_call_id) FROM product_generation_provider_events "
                "WHERE owner_id=? AND generation_id=?",
                (self.owner_id, self.generation_id),
            ).fetchone()
            if int(call_count[0] if call_count else 0) >= MAX_PROVIDER_CALLS_PER_GENERATION:
                raise ProviderEventError("Provider call budget for this generation is exhausted.")
            from .provider_consent import ProviderConsentError, assert_active_provider_consent

            try:
                assert_active_provider_consent(
                    conn,
                    owner_id=self.owner_id,
                    generation_id=self.generation_id,
                    revision_id=self.revision_id,
                    revision_hash=self.revision_hash,
                    provider=provider,
                    model=model,
                    mode=mode,
                    provider_config_sha256=provider_config_sha256,
                    lock_grant=True,
                )
            except ProviderConsentError as exc:
                raise ProviderEventError("Provider request was blocked because consent is missing or invalid.") from exc
            occurred_at = self._next_timestamp(conn)
            conn.execute(
                "INSERT INTO product_generation_provider_events(" 
                "id,owner_id,generation_id,revision_id,revision_hash,provider_call_id,stage,event_kind," 
                "provider,model,mode,request_sha256,response_sha256,usage_json,correlation_id,error_code,occurred_at) "
                "VALUES(?,?,?,?,?,?,?,'started',?,?,?, ?,NULL,'{\"provenance\":\"unavailable\"}',NULL,'',?)",
                (
                    _hex_id(), self.owner_id, self.generation_id, self.revision_id, self.revision_hash,
                    call_id, stage, provider, model, mode, _digest(request_data), occurred_at,
                ),
            )
        return call_id

    def finish(
        self,
        call_id: str,
        *,
        event_kind: str,
        response: str | None = None,
        usage: object = None,
        reported_model: object = None,
        error_code: str = "",
        correlation_id: str | None = None,
    ) -> None:
        if event_kind not in _TERMINAL or len(call_id) != 32:
            raise ProviderEventError("Provider terminal event is invalid.")
        if event_kind == "response_received":
            if not isinstance(response, str) or len(response.encode("utf-8")) > 2 * 1024 * 1024:
                raise ProviderEventError("Provider response exceeds the evidence bound.")
            response_hash = _digest(response.encode("utf-8"))
            safe_usage = _safe_usage(usage, reported_model)
            safe_error = ""
        else:
            response_hash = None
            safe_usage = json.dumps({"provenance": "unavailable"}, separators=(",", ":"))
            safe_error = "".join(c for c in str(error_code) if c.isalnum() or c in "_.-")[:64]
            if not safe_error:
                safe_error = "provider_failure"
        safe_correlation = None
        if isinstance(correlation_id, str):
            candidate = "".join(c for c in correlation_id if c.isalnum() or c in "_.-")[:128]
            safe_correlation = candidate or None
        with owner_transaction(self.state, self.owner_id) as conn:
            start = conn.execute(
                "SELECT id FROM product_generation_provider_events "
                "WHERE owner_id=? AND generation_id=? AND provider_call_id=? AND event_kind='started'",
                (self.owner_id, self.generation_id, call_id),
            ).fetchone()
            if start is None:
                raise ProviderEventError("Provider call start evidence is missing.")
            other_terminal = conn.execute(
                "SELECT event_kind FROM product_generation_provider_events "
                "WHERE owner_id=? AND generation_id=? AND provider_call_id=? "
                "AND event_kind IN ('response_received','failed','outcome_unknown') AND event_kind<>?",
                (self.owner_id, self.generation_id, call_id, event_kind),
            ).fetchone()
            if other_terminal is not None:
                raise ProviderEventError("A conflicting terminal provider event was refused.")
            existing = conn.execute(
                "SELECT event_kind,response_sha256,usage_json,error_code FROM product_generation_provider_events "
                "WHERE owner_id=? AND generation_id=? AND provider_call_id=? AND event_kind=?",
                (self.owner_id, self.generation_id, call_id, event_kind),
            ).fetchone()
            if existing is not None:
                expected = (response_hash, safe_usage, safe_error)
                actual = (existing["response_sha256"], str(existing["usage_json"]), str(existing["error_code"]))
                if actual != expected:
                    raise ProviderEventError("Conflicting provider terminal evidence was refused.")
                return
            started = conn.execute(
                "SELECT revision_id,revision_hash,stage,provider,model,mode,request_sha256 "
                "FROM product_generation_provider_events WHERE id=? AND owner_id=?",
                (start["id"], self.owner_id),
            ).fetchone()
            occurred_at = self._next_timestamp(conn)
            conn.execute(
                "INSERT INTO product_generation_provider_events(" 
                "id,owner_id,generation_id,revision_id,revision_hash,provider_call_id,stage,event_kind," 
                "provider,model,mode,request_sha256,response_sha256,usage_json,correlation_id,error_code,occurred_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    _hex_id(), self.owner_id, self.generation_id, str(started["revision_id"]),
                    str(started["revision_hash"]), call_id, str(started["stage"]), event_kind,
                    str(started["provider"]), str(started["model"]), str(started["mode"]),
                    str(started["request_sha256"]), response_hash, safe_usage, safe_correlation,
                    safe_error, occurred_at,
                ),
            )


def list_provider_events(state: Any, *, owner_id: str, generation_id: str) -> list[dict[str, Any]]:
    """Read provider events for one owner, deriving unknown outcomes from starts."""
    with owner_transaction(state, owner_id) as conn:
        generation = conn.execute(
            "SELECT status FROM product_generations WHERE id=? AND owner_id=?",
            (generation_id, owner_id),
        ).fetchone()
        if generation is None:
            return []
        generation_status = str(generation["status"])
        rows = conn.execute(
            "SELECT id,owner_id,generation_id,revision_id,revision_hash,provider_call_id,stage,event_kind," 
            "provider,model,mode,request_sha256,response_sha256,usage_json,correlation_id,error_code,occurred_at "
            "FROM product_generation_provider_events WHERE generation_id=? AND owner_id=? "
            "ORDER BY occurred_at,provider_call_id,CASE event_kind WHEN 'started' THEN 0 ELSE 1 END,id",
            (generation_id, owner_id),
        ).fetchall()
    active_status = generation_status in {"queued", "generating", "cancelling"}
    terminal_calls = {
        str(row["provider_call_id"])
        for row in rows
        if str(row["event_kind"]) in _TERMINAL
    }
    result: list[dict[str, Any]] = []
    for row in rows:
        kind = str(row["event_kind"])
        error_code = str(row["error_code"])
        if kind == "started" and str(row["provider_call_id"]) not in terminal_calls and not active_status:
            kind = "outcome_unknown"
            error_code = "worker_interrupted"
        result.append({
            "event_id": str(row["id"]),
            "generation_id": str(row["generation_id"]),
            "revision_id": str(row["revision_id"]),
            "revision_hash": str(row["revision_hash"]),
            "provider_call_id": str(row["provider_call_id"]),
            "stage": str(row["stage"]),
            "event_kind": kind,
            "provider": str(row["provider"]),
            "model": str(row["model"]),
            "mode": str(row["mode"]),
            "request_sha256": str(row["request_sha256"]),
            "response_sha256": row["response_sha256"],
            "usage": json.loads(str(row["usage_json"])),
            "correlation_id": row["correlation_id"],
            "error_code": error_code,
            "occurred_at": int(row["occurred_at"]),
        })
    return result


LINEAGE_EVENT = "product_generation_provider_lineage"


def provider_lineage_sha256(provider_call_id: str, response_sha256: str, candidate_sha256: str) -> str:
    """One value tying a recorded provider response to the files parsed from it."""
    return _digest(f"{provider_call_id}:{response_sha256}:{candidate_sha256}".encode("ascii"))


def record_provider_lineage(
    state: Any,
    *,
    owner_id: str,
    generation_id: str,
    provider_call_id: str,
    response_sha256: str,
    candidate_sha256: str,
) -> None:
    """Append which provider response authored an immutable candidate snapshot.

    Response text is never stored, so without this link a stored artifact could
    only be attributed to a provider by the generation's own ``provider`` label.
    """
    value = provider_lineage_sha256(provider_call_id, response_sha256, candidate_sha256)
    with owner_transaction(state, owner_id) as conn:
        conn.execute(
            "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) VALUES(?,?,?,?,?)",
            (int(time.time()), owner_id, LINEAGE_EVENT, "product_generation_lineage", f"{generation_id}:{value}"),
        )


def candidate_authoring_call(
    state: Any, *, owner_id: str, generation_id: str, candidate_sha256: str
) -> str | None:
    """The provider call whose recorded response authored this candidate, if any."""
    with owner_transaction(state, owner_id) as conn:
        recorded = {
            str(row[0])
            for row in conn.execute(
                "SELECT resource_id FROM state_audit WHERE actor_id=? AND event=? AND resource_id LIKE ?",
                (owner_id, LINEAGE_EVENT, generation_id + ":%"),
            ).fetchall()
        }
    for event in list_provider_events(state, owner_id=owner_id, generation_id=generation_id):
        if event["event_kind"] != "response_received" or event["stage"] not in {"source", "repair"}:
            continue
        value = provider_lineage_sha256(
            str(event["provider_call_id"]), str(event["response_sha256"]), candidate_sha256
        )
        if f"{generation_id}:{value}" in recorded:
            return str(event["provider_call_id"])
    return None
