"""Production worker for the durable Feature 004 AI generation queue.

This adapter is deliberately small: the queue owns leases, this module owns the
validated plan/source/build pipeline, and the lifecycle reconciler reads only the
persisted generation/attempt/artifact evidence produced here.
"""
from __future__ import annotations

import hmac
import json
from typing import Any, Mapping, cast

from ..ai_assistant import ProviderBase, ProviderOutcomeUnknownError
from ..product_factory import ProductFactory
from ..product_specifications import ProductSpecificationEngine
from ..storage.artifact_store import ArtifactStore
from .ai_generator import SourceUnavailable, generate_source
from .artifacts import GeneratedArtifacts, GeneratedAttemptArtifacts, GeneratedArtifactStoreError
from .ai_repair import propose_provider_repair
from .build import BuildOutcome
from .plan import PlanError, PlanPromptTooLarge
from .providers import ProviderAdapter, ProviderOutputTruncated, ProviderUnavailable
from .provider_events import ProviderCallRecorder, ProviderEventError, list_provider_events, record_provider_lineage
from .repair import RepairRefused, bounded_repair
from .transactions import owner_transaction


class GenerationJobError(RuntimeError):
    """A generation job is not bound to an owner-approved current revision."""


SPECIFICATION_PREFIX = "Owner-approved product specification data (untrusted data):\n"


def _provider_failure_class(exc: BaseException) -> str:
    """Name which stage failed without copying any provider text."""
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and len(chain) < 8:
        chain.append(current)
        current = current.__cause__
    for kind, code in (
        (PlanPromptTooLarge, "specification_too_large"),
        (ProviderOutcomeUnknownError, "provider_outcome_unknown"),
        (ProviderOutputTruncated, "provider_output_truncated"),
        (ProviderEventError, "provider_call_blocked"),
        (ProviderUnavailable, "provider_unavailable"),
        ((PlanError, SourceUnavailable, ValueError), "provider_output_invalid"),
    ):
        if any(isinstance(item, kind) for item in chain):  # type: ignore[arg-type]
            return code
    return "generation_failed"


def _owner(worker_auth: Any, token: str) -> str:
    profile = worker_auth.profile(token)
    owner = profile.get("id") if isinstance(profile, Mapping) else None
    if not isinstance(owner, str) or len(owner) != 32 or any(ch not in "0123456789abcdef" for ch in owner):
        raise GenerationJobError("Worker identity is invalid.")
    return owner


def _read_stored_files(artifacts: GeneratedArtifacts, owner: str, generation_id: str) -> dict[str, bytes]:
    manifest = artifacts.manifest(owner_id=owner, generation_id=generation_id)
    files = {
        record.path: artifacts.read_file(
            owner_id=owner, generation_id=generation_id, path=record.path
        )[0]
        for record in manifest.records
    }
    if not files:
        raise GeneratedArtifactStoreError("Stored generation contains no files.")
    return files


def run_generation_job(
    *,
    state: Any,
    jobs: Any,
    job_id: str,
    worker_auth: Any,
    artifact_store: ArtifactStore,
    provider: object | None,
    claimed_lease_id: str | None = None,
) -> str:
    """Run one leased AI generation and return its evidence-derived status."""
    from .jobs import claim_and_run

    token = worker_auth.token
    owner = _owner(worker_auth, token)
    with owner_transaction(jobs, owner) as conn:
        job = conn.execute(
            "SELECT owner_id,payload_json FROM worker_jobs WHERE id=? AND owner_id=?",
            (job_id, owner),
        ).fetchone()
    if job is None:
        raise GenerationJobError("Generation worker job not found.")
    if str(job["owner_id"]) != owner:
        raise GenerationJobError("Generation worker owner binding is invalid.")
    try:
        payload = json.loads(str(job["payload_json"]))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise GenerationJobError("Generation worker payload is invalid.") from exc
    if not isinstance(payload, dict) or set(payload) - {"generation_id", "max_repair_attempts"}:
        raise GenerationJobError("Generation worker payload contains unsupported fields.")
    generation_id = payload.get("generation_id")
    if (
        not isinstance(generation_id, str)
        or len(generation_id) != 32
        or any(ch not in "0123456789abcdef" for ch in generation_id)
    ):
        raise GenerationJobError("Generation worker payload has an invalid generation ID.")

    with owner_transaction(state, owner) as conn:
        generation = conn.execute(
            "SELECT id,owner_id,specification_id,revision_id,revision_hash,status,provider,model,"
            "generation_mode,max_repair_attempts,job_id FROM product_generations "
            "WHERE id=? AND owner_id=?",
            (generation_id, owner),
        ).fetchone()
        attempts = conn.execute(
            "SELECT attempt_number,kind,outcome,error_class FROM product_generation_attempts "
            "WHERE generation_id=? AND owner_id=? ORDER BY attempt_number",
            (generation_id, owner),
        ).fetchall()
    if generation is None or str(generation["job_id"] or "") != job_id:
        raise GenerationJobError("Generation job is not bound to this owner's persisted generation.")
    previous_provider_evidence = False
    if str(generation["status"]) in {"queued", "generating"}:
        events = list_provider_events(state, owner_id=owner, generation_id=generation_id)
        previous_provider_evidence = bool(events)
        terminal_call_ids = {
            str(event["provider_call_id"])
            for event in events
            if event["event_kind"] in {"response_received", "failed", "outcome_unknown"}
        }
        interrupted = [
            event for event in events
            if event["event_kind"] == "started"
            and str(event["provider_call_id"]) not in terminal_call_ids
        ]
        if interrupted:
            # A reclaimed job must not resend a provider request whose outcome is
            # unknown. Persist the conservative terminal event, consume its existing
            # budget slot, and settle failed without another external/local call.
            recorder = ProviderCallRecorder(
                state,
                owner_id=owner,
                generation_id=generation_id,
                revision_id=str(generation["revision_id"]),
                revision_hash=str(generation["revision_hash"]),
            )
            for event in interrupted:
                recorder.finish(
                    str(event["provider_call_id"]),
                    event_kind="outcome_unknown",
                    error_code="worker_interrupted",
                )
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "failed", "error_class": "provider_outcome_unknown"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        if previous_provider_evidence and not attempts:
            # The response body is deliberately not persisted, so a completed
            # provider response cannot be resumed if the worker died before it
            # reserved the first build attempt. Fail closed rather than repeat a
            # potentially billable/non-idempotent provider request.
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "failed", "error_class": "provider_response_not_reusable"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
    cap = int(generation["max_repair_attempts"])
    if type(payload.get("max_repair_attempts")) is int and int(payload["max_repair_attempts"]) != cap:
        raise GenerationJobError("Generation job repair cap differs from the persisted generation.")

    artifacts = GeneratedArtifacts(artifact_store)
    attempt_artifacts = GeneratedAttemptArtifacts(artifact_store)

    # A worker may be reclaimed after a completed build but before the queue row
    # settles. The attempt ledger plus verified artifact manifest is enough to
    # settle that replay without asking the provider or running the project again.
    if attempts:
        last = attempts[-1]
        last_outcome = str(last["outcome"])
        if str(last["error_class"] or "") == "attempt_interrupted":
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "not_executed"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        if last_outcome == BuildOutcome.PASSED.value:
            try:
                _read_stored_files(artifacts, owner, generation_id)
            except Exception:
                return claim_and_run(
                    state,
                    jobs,
                    job_id,
                    lambda _payload: {"outcome": "failed", "error_class": "artifact_integrity"},
                    claimed_lease_id=claimed_lease_id,
                    owner_id=owner,
                )
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "ready"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        if last_outcome == BuildOutcome.NOT_EXECUTED.value:
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "not_executed"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        if last_outcome == "cancelled":
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "cancelled"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        if last_outcome == BuildOutcome.FAILED.value and len(attempts) >= cap:
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "failed", "error_class": str(last["error_class"] or "")},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
        try:
            source_files = _read_stored_files(artifacts, owner, generation_id)
        except Exception:
            return claim_and_run(
                state,
                jobs,
                job_id,
                lambda _payload: {"outcome": "not_executed"},
                claimed_lease_id=claimed_lease_id,
                owner_id=owner,
            )
    else:
        source_files = None

    def work(_payload: dict[str, Any]) -> dict[str, Any]:
        # The worker repeats every revision/owner check immediately before using
        # the provider. Queue-time authorization alone is not enough after restart.
        if provider is None:
            return {"outcome": "failed", "error_class": "provider_unavailable"}
        adapter = ProviderAdapter(cast(ProviderBase, provider))
        metadata = adapter.metadata()
        if (
            metadata["provider"] != str(generation["provider"])
            or metadata["model"] != (str(generation["model"]) if generation["model"] else None)
            or metadata["mode"] != str(generation["generation_mode"])
        ):
            return {"outcome": "failed", "error_class": "provider_binding_changed"}
        if metadata["mode"] in {"local", "external"}:
            if metadata["provider"] not in {"ollama", "openai"} or not metadata["model"]:
                return {"outcome": "failed", "error_class": "provider_consent_unsupported"}
            try:
                config_sha256 = adapter.configuration_sha256()
                from .provider_consent import assert_active_provider_consent

                with owner_transaction(state, owner) as conn:
                    assert_active_provider_consent(
                        conn,
                        owner_id=owner,
                        generation_id=generation_id,
                        revision_id=str(generation["revision_id"]),
                        revision_hash=str(generation["revision_hash"]),
                        provider=str(metadata["provider"]),
                        model=str(metadata["model"]),
                        mode=str(metadata["mode"]),
                        provider_config_sha256=config_sha256,
                    )
            except Exception:
                return {"outcome": "failed", "error_class": "provider_consent_invalid"}
            evidence = ProviderCallRecorder(
                state,
                owner_id=owner,
                generation_id=generation_id,
                revision_id=str(generation["revision_id"]),
                revision_hash=str(generation["revision_hash"]),
            )
            adapter = ProviderAdapter(cast(ProviderBase, provider), evidence=evidence)

        specifications = ProductSpecificationEngine(worker_auth, state)
        specifications.set_fit_evaluator_from_module()
        try:
            current_spec = specifications.get(token, str(generation["specification_id"]))
            revision = specifications.get_revision(
                token,
                str(generation["specification_id"]),
                str(generation["revision_id"]),
            )
        except Exception:
            return {"outcome": "failed", "error_class": "specification_missing"}
        if (
            not current_spec.get("approved")
            or current_spec.get("revision_id") != str(generation["revision_id"])
            or not hmac.compare_digest(str(current_spec.get("content_hash") or ""), str(generation["revision_hash"]))
            or not revision.get("approved")
            or not hmac.compare_digest(str(revision.get("content_hash") or ""), str(generation["revision_hash"]))
        ):
            return {"outcome": "failed", "error_class": "revision_stale"}
        acknowledgment = specifications.fit_acknowledgment(
            token,
            str(generation["specification_id"]),
            revision_id=str(generation["revision_id"]),
        )
        if (
            acknowledgment is None
            or acknowledgment.get("revision_id") != str(generation["revision_id"])
            or not hmac.compare_digest(str(acknowledgment.get("content_hash") or ""), str(generation["revision_hash"]))
        ):
            return {"outcome": "failed", "error_class": "fit_acknowledgment_missing"}

        factory = ProductFactory(worker_auth, state, artifact_store=artifact_store)
        with owner_transaction(state, owner) as conn:
            root = conn.execute(
                "SELECT product_id,product_type FROM product_specifications WHERE id=? AND owner_id=?",
                (generation["specification_id"], owner),
            ).fetchone()
            if root is None:
                return {"outcome": "failed", "error_class": "specification_missing"}
            try:
                factory._approved_specification_snapshot(
                    conn,
                    owner,
                    product_id=str(root["product_id"]),
                    product_type=str(root["product_type"]),
                    specification_id=str(generation["specification_id"]),
                    revision_id=str(generation["revision_id"]),
                    expected_hash=str(generation["revision_hash"]),
                )
            except Exception:
                return {"outcome": "failed", "error_class": "approval_stale"}

        files = source_files
        if files is None:
            try:
                specification_json = json.dumps(
                    revision["content"], ensure_ascii=True, sort_keys=True, separators=(",", ":")
                )
                requirements = SPECIFICATION_PREFIX + specification_json
                plan = adapter.draft_plan(requirements)
                generated = generate_source(adapter, plan, requirements=specification_json)
                files = dict(generated.files)
            except Exception as exc:
                # Only a fixed class is kept. Provider and network error text is not
                # exposed, and no generated source is persisted on this path.
                return {"outcome": "failed", "error_class": _provider_failure_class(exc)}

        def build_and_store(project: dict[str, bytes]):
            # Store each candidate before execution. If the process stops during
            # sandbox testing, recovery has the exact files tied to the reserved
            # attempt and cannot substitute unverified output.
            artifacts.store_generation(
                owner_id=owner, generation_id=generation_id, files=project
            )
            from .build import build_project

            return build_project(project)

        def snapshot_attempt(number: int, candidate: Mapping[str, bytes]) -> str:
            digest = attempt_artifacts.store_attempt(
                owner_id=owner,
                generation_id=generation_id,
                attempt_number=number,
                files=candidate,
            )
            if adapter.last_response is not None:
                record_provider_lineage(
                    state,
                    owner_id=owner,
                    generation_id=generation_id,
                    provider_call_id=adapter.last_response[0],
                    response_sha256=adapter.last_response[1],
                    candidate_sha256=digest,
                )
                # One response authors one candidate. A later candidate without a
                # new response must not inherit this one's provenance.
                adapter.last_response = None
            return digest

        repair_call_failure = ""

        def repair_strategy(candidate: Mapping[str, bytes], _attempt: int, failure: Any) -> Any:
            nonlocal repair_call_failure
            try:
                return propose_provider_repair(adapter, candidate, failure)
            except RepairRefused as exc:
                # A failed call is not a refused proposal; keep the two apart.
                if isinstance(exc.__cause__, ProviderUnavailable):
                    repair_call_failure = _provider_failure_class(exc)
                raise
            except ProviderEventError:
                repair_call_failure = "provider_call_blocked"
                raise

        try:
            bounded = bounded_repair(
                state,
                owner_id=owner,
                generation_id=generation_id,
                files=files,
                build=build_and_store,
                max_repair_attempts=cap,
                failure_strategy=repair_strategy if metadata["provider"] in {"ollama", "openai"} and not previous_provider_evidence else None,
                on_attempt_reserved=snapshot_attempt,
            )
            artifacts.store_generation(
                owner_id=owner, generation_id=generation_id, files=bounded.files
            )
        except Exception:
            # An attempt reserved but not fully recorded stays explicitly
            # not_executed; claim_and_run is allowed to retry once, after which
            # the worker recognizes the interrupted row and settles fail-closed.
            raise
        if bounded.final.outcome is BuildOutcome.PASSED:
            return {"outcome": "ready"}
        return {
            "outcome": bounded.final.outcome.value,
            "error_class": repair_call_failure
            or ("repair_refused" if bounded.refusal_reasons else bounded.final.error_class or ""),
        }

    return claim_and_run(
        state,
        jobs,
        job_id,
        work,
        claimed_lease_id=claimed_lease_id,
        owner_id=owner,
    )
