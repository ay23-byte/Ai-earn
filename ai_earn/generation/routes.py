"""Feature 004 generation routes plus Feature 012 consent/evidence extensions.

Kept out of ``workspace_api`` because that module is already ~1500 lines and its
``dispatch`` method is the wrong place to add route bodies: every addition there
risks an existing route's behaviour, which is exactly what T059 exists to prove
did not happen. This module owns the generation surface; ``dispatch`` delegates to
it for the two path shapes that belong to it.

Two things are load-bearing:

* **Owner authorization happens in every method**, through ``self._auth.profile``
  and then through an owner-scoped query or an owner-scoped store call. A second
  owner gets the same ``404`` as a nonexistent generation -- not ``403``, which
  would confirm the id exists.
* **Readiness gates inspection, not acceptance.** Files, file reads and preview
  require ``ready``; the status route deliberately does not, because a caller must
  be able to poll a ``queued`` generation (FR-033).
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any, Mapping

from .artifacts import (
    MAX_READ_BYTES,
    GeneratedArtifactStoreError,
    GeneratedArtifacts,
    GeneratedAttemptArtifacts,
    listing,
    summarize,
)
from .errors import (
    DiffGenerationMismatch,
    GenerationEnqueueFailed,
    GenerationFileTooLarge,
    GenerationModeUnsupported,
    GenerationNotCancellable,
    GenerationNotReady,
    GenerationPathInvalid,
    GenerationProviderUnavailable,
    GenerationProviderConsentRequired,
    GenerationRevisionNotAcknowledged,
    OperationKeyConflict,
)
from .inspection import (
    GenerationNotFound,
    build_summary,
    attempts as attempt_rows,
    diff_generations,
    generation_row,
    history,
    reader_for,
)
from .jobs import (
    FAILURE_MESSAGES,
    GenerationRequest,
    accept_generation,
    cancel_generation,
    recorded_failure_code,
)
from .provider_events import list_provider_events
from .provider_consent import (
    ProviderConsentError,
    output_token_ceiling,
    provider_disclosure,
    validate_consent_payload,
)
from .transactions import owner_transaction

__all__ = [
    "GenerationRoutes",
    "SUPPORTED_MODES",
    "READY_STATES",
]

#: ``ai`` is M1. ``template`` stays on the existing factory path: accepting it here
#: would create a second way to request the same artifact (contracts §1).
SUPPORTED_MODES = frozenset({"ai"})

#: States in which stored artifacts may be inspected. ``not_executed`` is included
#: because its body is a successful generation that was not executed: the files
#: exist and refusing to list them would hide the only evidence the owner has.
READY_STATES = frozenset({"ready", "not_executed"})


class GenerationRoutes:
    """Owner-scoped generation API surface, backed by the PR A engine."""

    def __init__(self, *, api: Any) -> None:
        self._api = api

    # -- helpers -----------------------------------------------------------

    @property
    def _auth(self) -> Any:
        return self._api._auth

    @property
    def _state(self) -> Any:
        return self._api._state

    def _owner(self, token: str) -> str:
        return str(self._auth.profile(token)["id"])

    def _artifacts(self) -> GeneratedArtifacts:
        store = getattr(self._api, "artifact_store", None)
        if store is None:
            store = getattr(getattr(self._api, "product_factory", None), "_artifact_store", None)
        if store is None:
            raise RuntimeError("No artifact store is configured for this workspace.")
        return GeneratedArtifacts(store)

    def _jobs(self) -> Any:
        """The durable worker store that owns ``worker_jobs``.

        Resolved from the state store the same way the worker does, so a job written
        here is the job the worker will claim. Grabbing a separate SQLite file would
        silently create a queue nobody reads.
        """
        from ..worker.cloud_worker import _resolve_worker_store, ensure_worker_schema

        cached = getattr(self._api, "_generation_worker_store", None)
        if cached is None:
            ensure_worker_schema(self._state)
            store, _is_pg = _resolve_worker_store(self._state)
            self._api._generation_worker_store = store
            cached = store
        return cached

    # -- 1. POST /product-specifications/{id}/generation --------------------

    def create(self, token: str, specification_id: str, payload: Mapping[str, Any], key: str) -> tuple[int, dict]:
        owner = self._owner(token)
        values = self._api._only(
            dict(payload),
            {"mode", "max_repair_attempts", "expected_revision_id", "expected_hash", "provider_consent"},
        )
        mode = values.get("mode", "ai")
        if not isinstance(mode, str) or mode not in SUPPORTED_MODES:
            raise GenerationModeUnsupported("Only mode 'ai' is supported here.")

        max_attempts = values.get("max_repair_attempts", 3)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
            raise GenerationRevisionNotAcknowledged(
                "max_repair_attempts must be an integer between 1 and 10."
            )

        revision_id, revision_hash = self._resolve_acknowledged_revision(
            owner,
            specification_id,
            expected_revision_id=values.get("expected_revision_id"),
            expected_hash=values.get("expected_hash"),
        )
        provider = self._provider()
        try:
            provider_meta = self._provider_metadata()
        except GenerationProviderUnavailable:
            raise
        generation_mode = str(provider_meta["mode"])
        consent_payload = values.get("provider_consent")
        disclosure: dict[str, str] | None = None
        if generation_mode in {"local", "external"}:
            try:
                disclosure = provider_disclosure(
                    provider,
                    revision_id=revision_id,
                    revision_hash=revision_hash,
                )
                validate_consent_payload(consent_payload, disclosure)
            except ProviderConsentError as exc:
                raise GenerationProviderConsentRequired(str(exc)) from exc
        elif consent_payload is not None:
            raise GenerationProviderConsentRequired("Consent payload is not valid for a simulated provider.")

        request = GenerationRequest(
            owner_id=owner,
            specification_id=specification_id,
            revision_id=revision_id,
            revision_hash=revision_hash,
            operation_key=key,
            mode=mode,
            provider=str(provider_meta["provider"]),
            model=provider_meta["model"],
            generation_mode=generation_mode,
            max_repair_attempts=max_attempts,
            provider_config_sha256=disclosure["provider_config_sha256"] if disclosure else "",
            consent_disclosure_version=disclosure["version"] if disclosure else "",
            consent_disclosure_text=disclosure["text"] if disclosure else "",
            consent_disclosure_sha256=disclosure["sha256"] if disclosure else "",
        )
        try:
            accepted = accept_generation(self._state, self._jobs(), request)
        except OperationKeyConflict as exc:
            raise exc
        except ProviderConsentError as exc:
            raise GenerationProviderConsentRequired(str(exc)) from exc
        except Exception as exc:
            if type(exc).__name__ == "KeyConflict":
                raise OperationKeyConflict(str(exc)) from exc
            raise GenerationEnqueueFailed(
                "The generation request could not be durably queued; no generation was created."
            ) from exc

        # Status is read back from the persisted row inside accept_generation; it is
        # never a literal echoed by this handler (contracts §1).
        body = {
            "generation_id": accepted.generation_id,
            "status": accepted.status,
            "job": {
                "job_type": "product_generation",
                "enqueued": accepted.created,
            },
            "specification_id": specification_id,
            "revision_id": revision_id,
            "revision_hash": revision_hash,
            "mode": generation_mode,
            "provider": provider_meta["provider"],
            "model": provider_meta["model"],
            "verified": False,
            "replayed": accepted.replayed,
        }
        return (200 if accepted.replayed else 202), self._api._ok(body)

    def _provider(self) -> Any:
        provider = getattr(self._api, "_generation_provider", None) or getattr(
            self._api, "generation_provider", None
        )
        if provider is None:
            raise GenerationProviderUnavailable("No AI generation provider is configured.")
        return provider

    def _provider_metadata(self) -> dict[str, Any]:
        from .providers import ProviderAdapter, ProviderUnavailable

        try:
            return ProviderAdapter(self._provider()).metadata()
        except ProviderUnavailable as exc:
            raise GenerationProviderUnavailable(str(exc)) from exc

    def readiness(self, token: str, specification_id: str) -> tuple[int, dict]:
        """Return a no-network provider/revision disclosure before the owner confirms."""
        owner = self._owner(token)
        revision_id, revision_hash = self._resolve_acknowledged_revision(
            owner,
            specification_id,
            expected_revision_id=None,
            expected_hash=None,
        )
        provider = self._provider()
        metadata = self._provider_metadata()
        mode = str(metadata["mode"])
        body: dict[str, Any] = {
            "specification_id": specification_id,
            "revision_id": revision_id,
            "revision_hash": revision_hash,
            "provider": metadata["provider"],
            "model": metadata["model"],
            "mode": mode,
            "configured_mode": str(getattr(getattr(provider, "config", None), "mode", "unspecified") or "unspecified"),
            "verified": False,
            "provider_call_ceiling": 12,
            "output_token_ceiling": output_token_ceiling(getattr(provider, "config", None)),
            "requires_explicit_consent": mode in {"local", "external"},
            "network_probe_performed": False,
        }
        if mode in {"local", "external"}:
            try:
                disclosure = provider_disclosure(
                    provider,
                    revision_id=revision_id,
                    revision_hash=revision_hash,
                )
            except ProviderConsentError as exc:
                raise GenerationProviderConsentRequired(str(exc)) from exc
            body["disclosure"] = {
                "version": disclosure["version"],
                "text": disclosure["text"],
                "sha256": disclosure["sha256"],
                "provider_config_sha256": disclosure["provider_config_sha256"],
            }
        return 200, self._api._ok(body)

    def _resolve_acknowledged_revision(
        self,
        owner: str,
        specification_id: str,
        *,
        expected_revision_id: object,
        expected_hash: object,
    ) -> tuple[str, str]:
        """Return the acknowledged (current, approved) revision or refuse.

        Reuses the factory's own gate rather than re-deriving it: the fit
        acknowledgment, the approval event and the hash comparison all live in
        ``ProductFactory._approved_specification_snapshot``, and a second copy of
        that logic is a second thing to keep in step.
        """
        factory = getattr(self._api, "product_factory", None)
        if factory is None:
            raise GenerationRevisionNotAcknowledged(
                "The product factory is unavailable, so no revision can be confirmed as acknowledged."
            )
        with owner_transaction(self._state, owner) as conn:
            root = conn.execute(
                "SELECT id, product_id, product_type, current_revision_number, status "
                "FROM product_specifications WHERE id=? AND owner_id=?",
                (specification_id, owner),
            ).fetchone()
            if root is None:
                raise GenerationNotFound("Generation not found.")
            if str(root["status"]) != "active":
                raise GenerationRevisionNotAcknowledged(
                    "The specification is not active, so it has no acknowledged revision."
                )
            revision = conn.execute(
                "SELECT id, content_hash, revision_number "
                "FROM product_specification_revisions "
                "WHERE owner_id=? AND specification_id=? AND revision_number=?",
                (owner, specification_id, int(root["current_revision_number"])),
            ).fetchone()
            if revision is None:
                raise GenerationRevisionNotAcknowledged(
                    "The specification has no current revision to acknowledge."
                )
            revision_id = str(revision["id"])
            revision_hash = str(revision["content_hash"])
            if isinstance(expected_revision_id, str) and expected_revision_id != revision_id:
                raise GenerationRevisionNotAcknowledged(
                    "The acknowledged revision is not the current revision."
                )
            if isinstance(expected_hash, str) and expected_hash != revision_hash:
                raise GenerationRevisionNotAcknowledged(
                    "The acknowledged revision hash does not match the current revision."
                )
            # The existing gate raises FitGateRefusal (409) when the disclosed fit is
            # not validly acknowledged, which is the behaviour contracts §1 and §4
            # already specify for this route.
            try:
                factory._approved_specification_snapshot(
                    conn,
                    owner,
                    product_id=str(root["product_id"]),
                    product_type=str(root["product_type"]),
                    specification_id=specification_id,
                    revision_id=revision_id,
                    expected_hash=revision_hash,
                )
            except Exception as exc:
                name = type(exc).__name__
                if name == "AccessDenied":
                    # An owner-scoped miss is a 404, identical to "not found".
                    raise GenerationNotFound("Generation not found.") from exc
                if name == "FitGateRefusal":
                    raise
                raise GenerationRevisionNotAcknowledged(str(exc)) from exc
        return revision_id, revision_hash

    # -- 2. GET /generation/{id} -------------------------------------------

    def status(self, token: str, generation_id: str) -> tuple[int, dict]:
        owner = self._owner(token)
        with owner_transaction(self._state, owner) as conn:
            try:
                row = generation_row(conn, owner, generation_id)
            except GenerationNotFound as exc:
                raise GenerationNotFound("Generation not found.") from exc
            ledger = attempt_rows(conn, generation_id)
            failure_code = recorded_failure_code(conn, owner, generation_id)
        body = {
            "generation_id": row["generation_id"],
            "status": row["status"],
            "mode": row["generation_mode"],
            "provider": row["provider"],
            "model": row["model"],
            "verified": False,  # never true on this surface (contracts §10)
            "revision_hash": row["revision_hash"],
            "build": build_summary(ledger),
        }
        if row["status"] in READY_STATES:
            try:
                manifest = self._artifacts().manifest(owner_id=owner, generation_id=generation_id)
            except GeneratedArtifactStoreError:
                body["files"] = {"count": 0, "total_bytes": 0}
            else:
                body["files"] = summarize(manifest.records)
        else:
            body["files"] = {"count": 0, "total_bytes": 0}
        body["failure"] = self._failure_for(row, ledger, failure_code)
        return 200, self._api._ok(body)

    @staticmethod
    def _failure_for(
        row: Mapping[str, Any], ledger: list[dict[str, Any]], failure_code: str = ""
    ) -> dict[str, Any] | None:
        """Describe why a generation is not ready, or ``None`` when it is.

        ``not_executed`` returns ``200`` with this body instead of an error: the
        project was produced and validated, and calling that an outage would
        misdescribe it (contracts §2).
        """
        status = str(row["status"])
        if status == "not_executed":
            return {
                "code": "sandbox_unavailable",
                "message": (
                    "Execution isolation is not available on this host; the project was "
                    "validated but not executed."
                ),
            }
        if status == "failed":
            last = next((entry for entry in reversed(ledger) if entry["outcome"] == "failed"), None)
            return {
                # A recorded build failure keeps the documented code. Everything
                # else names the stage that failed instead of blaming a build.
                "code": "build_failed" if last or not failure_code else failure_code,
                "message": (
                    last["detail"] if last else FAILURE_MESSAGES.get(failure_code, "Generation failed.")
                )[:400],
            }
        if status == "cancelled":
            return {"code": "cancelled", "message": "The owner cancelled this generation."}
        return None

    # -- 3. GET /generation/{id}/files -------------------------------------

    def files(self, token: str, generation_id: str) -> tuple[int, dict]:
        owner = self._owner(token)
        self._require_ready(owner, generation_id)
        manifest = self._manifest(owner, generation_id)
        entries, truncated = listing(manifest)
        return 200, self._api._ok(
            {
                "generation_id": generation_id,
                "files": entries,
                "truncated": truncated,
                "listing_cap": len(entries) if truncated else None,
            }
        )

    def file(self, token: str, generation_id: str, path: str) -> tuple[int, bytes | dict, dict[str, str]]:
        """Return one authored file as text, never as HTML (contracts §4)."""
        owner = self._owner(token)
        self._require_ready(owner, generation_id)
        cleaned = self._clean_path(path)
        manifest = self._manifest(owner, generation_id)
        record = manifest.find(cleaned)
        if record is None:
            raise GenerationNotFound("File not found.")
        if record.size > MAX_READ_BYTES:
            raise GenerationFileTooLarge(
                f"The requested file is {record.size} bytes, above the {MAX_READ_BYTES}-byte read cap."
            )
        try:
            content, digest = self._artifacts().read_file(
                owner_id=owner, generation_id=generation_id, path=cleaned
            )
        except GeneratedArtifactStoreError as exc:
            message = str(exc)
            if "above the" in message and "read cap" in message:
                raise GenerationFileTooLarge(message) from exc
            raise GenerationNotFound("File not found.") from exc
        headers = {
            "Content-Type": "text/plain; charset=utf-8",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "X-Content-Type-Options": "nosniff",
            "ETag": f'"{digest}"',
        }
        return 200, content, headers

    @staticmethod
    def _clean_path(path: str) -> str:
        """Normalise and confine a URL path segment before it is used.

        The client percent-encodes the path so a nested ``app/api.py`` stays one
        URL segment; it is decoded exactly once, here. A decoded separator would
        let ``..%2F..`` become a traversal, so anything that re-introduces ``/``
        after decoding is rejected rather than trusted to a later check.

        A traversal attempt is a client error (422 ``invalid_path``), not a 404:
        answering 404 would make "you may not reach this" indistinguishable from
        "this does not exist", and the contract asks for the former.
        """
        import urllib.parse

        raw = urllib.parse.unquote((path or "").strip())
        if not raw:
            raise GenerationPathInvalid("A file path is required.")
        # Exactly one decode: a second one is what would turn a literal "%2F" in a
        # filename back into a separator after validation had passed.
        pure = PurePosixPath(raw)
        if (
            pure.is_absolute()
            or "\\" in raw
            or any(part in {"", ".", ".."} for part in pure.parts)
            or any(ord(char) < 32 for char in raw)
        ):
            raise GenerationPathInvalid("The requested path is not a normalised relative path.")
        return pure.as_posix()

    def _manifest(self, owner: str, generation_id: str) -> Any:
        try:
            return self._artifacts().manifest(owner_id=owner, generation_id=generation_id)
        except GeneratedArtifactStoreError as exc:
            raise GenerationNotReady(
                "This generation has no stored artifacts to inspect."
            ) from exc

    def _require_ready(self, owner: str, generation_id: str) -> dict[str, Any]:
        with owner_transaction(self._state, owner) as conn:
            try:
                row = generation_row(conn, owner, generation_id)
            except GenerationNotFound as exc:
                raise GenerationNotFound("Generation not found.") from exc
        if row["status"] not in READY_STATES:
            raise GenerationNotReady(
                f"This generation is '{row['status']}', so its artifacts cannot be inspected yet."
            )
        return row

    # -- 5. GET /generation/{id}/preview -----------------------------------

    def preview(self, token: str, generation_id: str) -> tuple[int, bytes | dict, dict[str, str]]:
        """Boot an isolated preview and relay its first response (contracts §5).

        Lazy-imported so the sandbox supervisor is only constructed when a preview
        is actually requested: importing it must not start a reaper thread on every
        API construction.
        """
        from .preview import PREVIEW_CSP, PreviewLimit, PreviewUnavailable
        from .preview import PreviewSupervisor

        owner = self._owner(token)
        self._require_ready(owner, generation_id)
        manifest = self._manifest(owner, generation_id)

        supervisor = getattr(self._api, "preview_supervisor", None)
        if supervisor is None:
            raise PreviewUnavailable(
                "Preview requires execution isolation, which is not available on this host. "
                "The project was not served."
            )
        assert isinstance(supervisor, PreviewSupervisor)

        workdir, served_sha256 = self._materialize(owner, generation_id, manifest)
        try:
            response = supervisor.start(
                owner_id=owner, generation_id=generation_id, workdir=workdir
            )
        except PreviewLimit:
            raise
        except PreviewUnavailable:
            raise
        headers = {
            "Content-Type": response.content_type,
            "Content-Security-Policy": PREVIEW_CSP,
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
            "X-Preview-Session": response.session_id,
            "X-Preview-Isolation": response.isolation,
            # Digest of the exact files handed to the sandbox, computed from the
            # bytes just read back, so a browser run can be bound to one artifact.
            "X-Preview-Artifact-SHA256": served_sha256,
        }
        return 200, response.body, headers

    def _materialize(self, owner: str, generation_id: str, manifest: Any) -> tuple[Any, str]:
        """Write the stored files to a throwaway project directory for the sandbox.

        The sandbox mounts a directory read-only; handing it the artifact store's own
        layout would hand it a path containing every owner's artifacts.
        """
        import tempfile
        from pathlib import Path

        artifacts = self._artifacts()
        workdir = Path(tempfile.mkdtemp(prefix="ai-earn-preview-"))
        served: dict[str, bytes] = {}
        for record in manifest.records:
            content, _digest = artifacts.read_file(
                owner_id=owner, generation_id=generation_id, path=record.path
            )
            served[record.path] = content
            target = workdir.joinpath(*PurePosixPath(record.path).parts)
            if workdir.resolve() not in target.resolve().parents:
                raise GenerationPathInvalid("A stored path escaped the preview directory.")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            try:
                target.chmod(0o600)
            except OSError:
                pass
        return workdir, GeneratedAttemptArtifacts.digest(owner, generation_id, served)

    # -- 6. GET /product-specifications/{id}/generations -------------------

    def history(self, token: str, specification_id: str) -> tuple[int, dict]:
        owner = self._owner(token)
        rows = history_scoped(self._state, owner, specification_id)
        return 200, self._api._ok({"generations": rows})

    # -- 7. GET .../generations/{a}/diff/{b} ------------------------------

    def diff(self, token: str, specification_id: str, left: str, right: str) -> tuple[int, dict]:
        owner = self._owner(token)
        with owner_transaction(self._state, owner) as conn:
            try:
                left_row = generation_row(conn, owner, left)
            except GenerationNotFound as exc:
                raise GenerationNotFound("Generation not found.") from exc
            try:
                right_row = generation_row(conn, owner, right)
            except GenerationNotFound as exc:
                raise GenerationNotFound("Generation not found.") from exc
        for row in (left_row, right_row):
            if row["specification_id"] != specification_id:
                raise GenerationNotFound("Generation not found.")
        if left_row["specification_id"] != right_row["specification_id"]:
            raise DiffGenerationMismatch(
                "The two generations belong to different specifications."
            )
        artifacts = self._artifacts()
        try:
            left_manifest = artifacts.manifest(owner_id=owner, generation_id=left)
            right_manifest = artifacts.manifest(owner_id=owner, generation_id=right)
        except GeneratedArtifactStoreError as exc:
            raise GenerationNotReady(
                "One of these generations has no stored artifacts to compare."
            ) from exc
        result = diff_generations(
            left=left_manifest,
            right=right_manifest,
            read_left=reader_for(artifacts, owner, left),
            read_right=reader_for(artifacts, owner, right),
        )
        return 200, self._api._ok({"from": left, "to": right, **result})

    # -- 9. GET /generation/{id}/provider-events -------------------------

    def provider_events(self, token: str, generation_id: str) -> tuple[int, dict]:
        """Read sanitized provider-call evidence for this owner's generation."""
        owner = self._owner(token)
        try:
            with owner_transaction(self._state, owner) as conn:
                generation_row(conn, owner, generation_id)
        except GenerationNotFound:
            raise
        events = list_provider_events(self._state, owner_id=owner, generation_id=generation_id)
        return 200, self._api._ok({"generation_id": generation_id, "events": events})

    # -- 8. POST /generation/{id}/cancel ----------------------------------

    def revoke_consent(self, token: str, generation_id: str, payload: Mapping[str, Any]) -> tuple[int, dict]:
        """Revoke this owner's durable grant without deleting generated artifacts."""
        owner = self._owner(token)
        self._api._only(dict(payload), set())
        from .provider_consent import revoke_provider_consent

        with owner_transaction(self._state, owner) as conn:
            generation_row(conn, owner, generation_id)
            changed = revoke_provider_consent(
                conn, owner_id=owner, generation_id=generation_id
            )
        return 200, self._api._ok({
            "generation_id": generation_id,
            "revoked": True,
            "changed": changed,
        })

    def cancel(self, token: str, generation_id: str, payload: Mapping[str, Any], key: str) -> tuple[int, dict]:
        owner = self._owner(token)
        self._api._only(dict(payload), set())
        try:
            result = cancel_generation(self._state, owner, generation_id)
        except LookupError as exc:
            raise GenerationNotFound("Generation not found.") from exc
        status = str(result["status"])
        if status in {"ready"}:
            # Ready artifacts may still be cancelled -- they are retained and simply
            # marked non-approvable -- but a state the approval rules call final is
            # not withdrawable (contracts §7).
            raise GenerationNotCancellable(
                "This generation has already been approved and cannot be withdrawn."
            )
        # Cancelling a generation also stops its preview: a sandbox serving code for
        # a generation nobody may approve is exactly the orphan this prevents.
        supervisor = getattr(self._api, "preview_supervisor", None)
        if supervisor is not None:
            supervisor.stop(owner, reason="cancelled")
        return 200, self._api._ok(
            {
                "generation_id": generation_id,
                "status": status,
                "previous_status": result["previous_status"],
                "cancelled": True,
                "consent_revoked": bool(result.get("consent_revoked", False)),
                # Cancelling destroys nothing that was produced (contracts §7).
                "artifacts_retained": True,
            }
        )



def history_scoped(state: Any, owner: str, specification_id: str) -> list[dict[str, Any]]:
    """Owner-scoped generation history for one specification."""
    with owner_transaction(state, owner) as conn:
        return history(conn, owner, specification_id)
