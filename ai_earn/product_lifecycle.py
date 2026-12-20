"""Feature 004 M2: owner-scoped, durable product lifecycle orchestration.

The lifecycle is authoritative for progression; existing specification, fit,
generation, factory, and artifact records are consulted only as evidence. Every
state advance is allow-listed and committed together with its append-only event.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
from typing import Any, Callable, List, Mapping

from .auth import AccessDenied, AuthService
from .lifecycle_states import is_allowed
from .product_factory import ProductFactory
from .product_specifications import ProductSpecificationEngine
from .product_workspace import ProductIdeas
from .products import Products
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.artifact_store import ArtifactStore

_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
_HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
_REQUIREMENT_LIMIT = 50
_REQUIREMENT_CHARS = 500
_MAX_REPAIRS = 5
_REVISION_STATES = frozenset({
    "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED", "GENERATION_QUEUED",
    "GENERATING", "BUILT", "TESTED", "REPAIRING", "PREVIEW_READY",
    "OWNER_RELEASE_APPROVED",
})
_ACTIVE_GENERATION_STATES = frozenset({
    "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "REPAIRING", "PREVIEW_READY",
})
_TERMINAL_STATES = frozenset({"OWNER_RELEASE_APPROVED", "REJECTED", "FAILED", "CANCELLED"})


class ProductLifecycleError(Exception):
    """Base for client-safe lifecycle failures."""


class ProductLifecycleNotFound(ProductLifecycleError, LookupError):
    """The lifecycle or associated record does not exist for this owner."""


class ProductLifecycleValidationError(ProductLifecycleError, ValueError):
    """The caller supplied malformed lifecycle input."""


class ProductLifecycleConflict(ProductLifecycleError, ValueError):
    """The requested action conflicts with persisted lifecycle or evidence."""


class ProductLifecycleTransitionError(ProductLifecycleConflict):
    """An edge is not present in the closed lifecycle transition graph."""


class ProductLifecycleEvidenceError(ProductLifecycleConflict):
    """Required revision, test, preview, or release evidence is missing or stale."""


class ProductLifecycleService:
    """Persist and reconcile the Feature 004 M2 lifecycle for one authenticated owner.

    ``generation_routes`` is a lazy callback so constructing a workspace does not
    start the preview supervisor or worker-store machinery. No method accepts an
    owner ID from the request; ownership always comes from the authenticated token.
    """

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        ideas: ProductIdeas,
        products: Products,
        specifications: ProductSpecificationEngine,
        factory: ProductFactory,
        artifact_store: ArtifactStore | None,
        generation_routes: Callable[[], Any],
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._auth = auth
        self._state = state
        self._ideas = ideas
        self._products = products
        self._specifications = specifications
        self._factory = factory
        self._artifact_store = artifact_store
        self._generation_routes = generation_routes
        self._clock = clock or time.time

    # -- validated inputs and serialization ---------------------------------

    @staticmethod
    def _id(value: object, label: str) -> str:
        if not isinstance(value, str) or not _ID_RE.fullmatch(value):
            raise ProductLifecycleValidationError(f"Invalid {label}.")
        return value

    @staticmethod
    def _hash(value: object, label: str) -> str:
        if not isinstance(value, str) or not _HASH_RE.fullmatch(value):
            raise ProductLifecycleValidationError(f"Invalid {label}.")
        return value

    @staticmethod
    def _key(value: object) -> str:
        if (
            not isinstance(value, str)
            or not 8 <= len(value) <= 128
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
        ):
            raise ProductLifecycleValidationError("A valid idempotency key is required.")
        return value

    @staticmethod
    def _json(value: Any) -> str:
        try:
            return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError) as exc:
            raise ProductLifecycleValidationError("Lifecycle input must contain JSON-compatible values.") from exc

    @classmethod
    def _digest(cls, value: Any) -> bytes:
        return hashlib.sha256(cls._json(value).encode("utf-8")).digest()

    @staticmethod
    def _component_key(owner: str, lifecycle_id: str, action: str, key: str) -> str:
        """Derive bounded, stable keys for the existing idempotent domain services."""
        material = f"{owner}\0{lifecycle_id}\0{action}\0{key}".encode("utf-8")
        return f"m2-{action[:16]}-{hashlib.sha256(material).hexdigest()[:48]}"

    @staticmethod
    def _system_key(lifecycle_id: str, action: str, suffix: str = "") -> str:
        material = f"{lifecycle_id}\0{action}\0{suffix}".encode("utf-8")
        return f"sys-{hashlib.sha256(material).hexdigest()[:60]}"

    @staticmethod
    def _requirements(value: object) -> tuple[list[str], str]:
        if not isinstance(value, list) or not 1 <= len(value) <= _REQUIREMENT_LIMIT:
            raise ProductLifecycleValidationError(
                f"requirements must be a list containing 1..{_REQUIREMENT_LIMIT} items."
            )
        cleaned: list[str] = []
        for index, item in enumerate(value):
            if (
                not isinstance(item, str)
                or not item.strip()
                or len(item) > _REQUIREMENT_CHARS
                or any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in item)
            ):
                raise ProductLifecycleValidationError(
                    f"requirements[{index}] must be non-empty text of at most {_REQUIREMENT_CHARS} characters."
                )
            cleaned.append(item.strip())
        encoded = ProductLifecycleService._json(cleaned)
        if len(encoded) > 16_384:
            raise ProductLifecycleValidationError("The combined requirements exceed the lifecycle size limit.")
        return cleaned, encoded

    # -- owner-scoped row access --------------------------------------------

    def _owner(self, token: str) -> str:
        try:
            profile = self._auth.profile(token)
        except AccessDenied:
            raise
        owner = profile.get("id") if isinstance(profile, Mapping) else None
        return self._id(owner, "owner")

    @staticmethod
    def _lifecycle_row(conn: Any, owner: str, lifecycle_id: str) -> Any:
        row = conn.execute(
            "SELECT * FROM product_lifecycles WHERE id=? AND owner_id=?",
            (lifecycle_id, owner),
        ).fetchone()
        if row is None:
            raise ProductLifecycleNotFound("Product lifecycle not found.")
        return row

    def record_failure(self, token: str, lifecycle_id: str, error: Exception) -> None:
        """Record a bounded failed action without advancing lifecycle state/version.

        Failure diagnostics are not transitions and therefore do not consume an
        event sequence. They are stored atomically against the current owner row;
        retrying the same failure does not grow the append-only event log.
        """
        ident = self._id(lifecycle_id, "lifecycle_id")
        owner = self._owner(token)
        code = type(error).__name__[:64] or "ProductLifecycleError"
        detail = " ".join(
            "".join(char if ord(char) >= 32 and ord(char) != 127 else " " for char in str(error)).split()
        )[:1000]
        if not detail:
            detail = "Lifecycle action failed."
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            row = conn.execute(
                "SELECT state,failure_code,failure_detail FROM product_lifecycles "
                "WHERE id=? AND owner_id=?",
                (ident, owner),
            ).fetchone()
            if row is None:
                raise ProductLifecycleNotFound("Product lifecycle not found.")
            if str(row["state"]) in _TERMINAL_STATES:
                return
            if str(row["failure_code"] or "") == code and str(row["failure_detail"] or "") == detail:
                return
            conn.execute(
                "UPDATE product_lifecycles SET failure_code=?,failure_detail=?,updated_at=? "
                "WHERE id=? AND owner_id=? AND state=?",
                (code, detail, int(now), ident, owner, str(row["state"])),
            )

    @staticmethod
    def _event_for_key(conn: Any, owner: str, operation_key: str) -> Any | None:
        return conn.execute(
            "SELECT lifecycle_id,request_hash,sequence,to_state FROM product_lifecycle_events "
            "WHERE owner_id=? AND operation_key=?",
            (owner, operation_key),
        ).fetchone()

    def _replay_if_present(
        self,
        token: str,
        lifecycle_id: str,
        *,
        action: str,
        operation_key: str,
        request_values: Any,
    ) -> dict[str, Any] | None:
        """Return an exact prior lifecycle request or reject key reuse.

        The idempotency check runs before integrations with side effects (fit
        acknowledgment, generation enqueue, preview boot, or cancellation), so a
        retry cannot repeat work before discovering that its transition committed.
        Event hashes bind the caller's semantic input; generated IDs and snapshot
        updates remain persisted in the event/snapshot rather than making a replay
        depend on re-creating those internal outputs.
        """
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        owner = self._owner(token)
        event_key = self._component_key(owner, ident, action, key)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if owner != bound_owner:
                raise AccessDenied("Access denied.")
            event = conn.execute(
                "SELECT lifecycle_id,action,from_state,to_state,request_hash,repair_number "
                "FROM product_lifecycle_events WHERE owner_id=? AND operation_key=?",
                (owner, event_key),
            ).fetchone()
            if event is None:
                return None
            if str(event["lifecycle_id"]) != ident or str(event["action"]) != action:
                raise ProductLifecycleConflict("Idempotency key was already used for another lifecycle action.")
            expected_hash = self._digest({
                "lifecycle_id": ident,
                "source": event["from_state"],
                "target": str(event["to_state"]),
                "action": action,
                "values": request_values,
                "repair_number": int(event["repair_number"]) if event["repair_number"] is not None else None,
            })
            if not hmac.compare_digest(bytes(event["request_hash"]), expected_hash):
                raise ProductLifecycleConflict("Idempotency key was already used with different lifecycle input.")
            current = self._lifecycle_row(conn, owner, ident)
            return self._full_snapshot(conn, current)

    @staticmethod
    def _row_dict(row: Any) -> dict[str, Any]:
        try:
            requirements = json.loads(str(row["requirements_json"]))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise StateStorageError("Stored product lifecycle requirements are invalid.") from exc
        if not isinstance(requirements, list) or any(not isinstance(item, str) for item in requirements):
            raise StateStorageError("Stored product lifecycle requirements are invalid.")
        return {
            "id": str(row["id"]),
            "owner_id": str(row["owner_id"]),
            "idea_id": str(row["idea_id"]),
            "state": str(row["state"]),
            "requirements": requirements,
            "specification_id": str(row["specification_id"]) if row["specification_id"] else None,
            "revision_id": str(row["revision_id"]) if row["revision_id"] else None,
            "revision_hash": str(row["revision_hash"]) if row["revision_hash"] else None,
            "fit_evaluation_hash": str(row["fit_evaluation_hash"]) if row["fit_evaluation_hash"] else None,
            "factory_job_id": str(row["factory_job_id"]) if row["factory_job_id"] else None,
            "generation_id": str(row["generation_id"]) if row["generation_id"] else None,
            "artifact_sha256": str(row["artifact_sha256"]) if row["artifact_sha256"] else None,
            "repair_attempts": int(row["repair_attempts"]),
            "max_repair_attempts": int(row["max_repair_attempts"]),
            "failure_code": str(row["failure_code"]),
            "failure_detail": str(row["failure_detail"]),
            "version": int(row["version"]),
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
        }

    def _full_snapshot(self, conn: Any, row: Any) -> dict[str, Any]:
        result = self._row_dict(row)
        events = conn.execute(
            "SELECT id,sequence,from_state,to_state,action,operation_key,actor_type,actor_id,"
            "revision_id,revision_hash,artifact_sha256,repair_number,details_json,occurred_at "
            "FROM product_lifecycle_events WHERE lifecycle_id=? AND owner_id=? ORDER BY sequence",
            (result["id"], result["owner_id"]),
        ).fetchall()
        history: list[dict[str, Any]] = []
        for event in events:
            try:
                details = json.loads(str(event["details_json"]))
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise StateStorageError("Stored product lifecycle event details are invalid.") from exc
            history.append({
                "id": str(event["id"]),
                "sequence": int(event["sequence"]),
                "from_state": event["from_state"],
                "to_state": str(event["to_state"]),
                "action": str(event["action"]),
                "actor_type": str(event["actor_type"]),
                "actor_id": str(event["actor_id"]) if event["actor_id"] else None,
                "revision_id": str(event["revision_id"]) if event["revision_id"] else None,
                "revision_hash": str(event["revision_hash"]) if event["revision_hash"] else None,
                "artifact_sha256": str(event["artifact_sha256"]) if event["artifact_sha256"] else None,
                "repair_number": int(event["repair_number"]) if event["repair_number"] is not None else None,
                "details": details,
                "occurred_at": int(event["occurred_at"]),
            })
        result["events"] = history
        return result

    # -- append-only state transitions --------------------------------------

    def _advance(
        self,
        token: str,
        lifecycle_id: str,
        *,
        source: str,
        target: str,
        action: str,
        operation_key: str,
        details: Mapping[str, Any] | None = None,
        request_values: Any | None = None,
        updates: Mapping[str, Any] | None = None,
        repair_number: int | None = None,
        actor_type: str = "owner",
        revision_binding: tuple[str, str] | None = None,
        artifact_binding: str | None = None,
    ) -> dict[str, Any]:
        lifecycle_id = self._id(lifecycle_id, "lifecycle_id")
        action_key = self._key(operation_key)
        if not is_allowed(source, target):
            raise ProductLifecycleTransitionError(f"Transition {source} → {target} is not allowed.")
        if actor_type not in {"owner", "system"}:
            raise ProductLifecycleValidationError("Invalid lifecycle actor type.")
        if target == "REPAIRING":
            if type(repair_number) is not int or not 1 <= repair_number <= _MAX_REPAIRS:
                raise ProductLifecycleValidationError("A valid bounded repair number is required.")
        elif repair_number is not None:
            raise ProductLifecycleValidationError("repair_number is only valid for REPAIRING.")

        owner = self._owner(token)
        update_values = dict(updates or {})
        allowed_updates = {
            "requirements_json", "specification_id", "revision_id", "revision_hash",
            "fit_evaluation_hash", "factory_job_id", "generation_id", "artifact_sha256",
            "failure_code", "failure_detail",
        }
        if set(update_values) - allowed_updates:
            raise ProductLifecycleValidationError("Unsupported lifecycle snapshot update.")
        detail_value = dict(details or {})
        detail_json = self._json(detail_value)
        if not 2 <= len(detail_json) <= 8192:
            raise ProductLifecycleValidationError("Lifecycle event details exceed the safe size limit.")
        request_hash = self._digest({
            "lifecycle_id": lifecycle_id,
            "source": source,
            "target": target,
            "action": action,
            "values": request_values if request_values is not None else detail_value,
            "repair_number": repair_number,
        })
        event_key = self._component_key(owner, lifecycle_id, action, action_key)
        now = int(self._clock())

        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _auth_now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            existing = self._event_for_key(conn, owner, event_key)
            if existing is not None:
                if (
                    existing["lifecycle_id"] != lifecycle_id
                    or not hmac.compare_digest(bytes(existing["request_hash"]), request_hash)
                ):
                    raise ProductLifecycleConflict("Idempotency key was already used for another lifecycle action.")
                current = self._lifecycle_row(conn, owner, lifecycle_id)
                return self._full_snapshot(conn, current)

            row = self._lifecycle_row(conn, owner, lifecycle_id)
            current_state = str(row["state"])
            if current_state != source:
                raise ProductLifecycleTransitionError(
                    f"Lifecycle is {current_state}; action requires {source}."
                )
            if revision_binding is not None:
                expected_revision_id, expected_revision_hash = revision_binding
                if (
                    str(row["revision_id"] or "") != expected_revision_id
                    or not hmac.compare_digest(str(row["revision_hash"] or ""), expected_revision_hash)
                ):
                    raise ProductLifecycleEvidenceError("The lifecycle revision binding changed before transition commit.")
                current_revision = conn.execute(
                    "SELECT r.id,r.content_hash FROM product_specifications s "
                    "JOIN product_specification_revisions r ON r.specification_id=s.id "
                    "AND r.owner_id=s.owner_id AND r.revision_number=s.current_revision_number "
                    "WHERE s.id=? AND s.owner_id=?",
                    (row["specification_id"], owner),
                ).fetchone()
                if (
                    current_revision is None
                    or str(current_revision["id"]) != expected_revision_id
                    or not hmac.compare_digest(str(current_revision["content_hash"]), expected_revision_hash)
                ):
                    raise ProductLifecycleEvidenceError("The specification changed before lifecycle transition commit.")
            if artifact_binding is not None and not hmac.compare_digest(
                str(row["artifact_sha256"] or ""), artifact_binding
            ):
                raise ProductLifecycleEvidenceError("The lifecycle artifact binding changed before transition commit.")
            if not is_allowed(current_state, target):
                raise ProductLifecycleTransitionError(f"Transition {current_state} → {target} is not allowed.")
            new_repair_attempts = int(row["repair_attempts"])
            if target == "REPAIRING":
                if new_repair_attempts >= int(row["max_repair_attempts"]):
                    raise ProductLifecycleEvidenceError("The lifecycle repair budget is exhausted.")
                new_repair_attempts += 1
                if repair_number != new_repair_attempts:
                    raise ProductLifecycleConflict("Repair numbering does not match the durable lifecycle counter.")
            new_version = int(row["version"]) + 1
            current_updates: dict[str, Any] = {
                "state": target,
                "repair_attempts": new_repair_attempts,
                "version": new_version,
                "updated_at": now,
                "failure_code": "",
                "failure_detail": "",
            }
            current_updates.update(update_values)
            assignments = ",".join(f"{column}=?" for column in current_updates)
            values = list(current_updates.values()) + [lifecycle_id, owner, current_state, int(row["version"])]
            updated = conn.execute(
                f"UPDATE product_lifecycles SET {assignments} "
                "WHERE id=? AND owner_id=? AND state=? AND version=?",
                tuple(values),
            )
            if int(getattr(updated, "rowcount", 1)) != 1:
                raise ProductLifecycleConflict("Lifecycle changed concurrently; reload and retry the action.")

            new_row = self._lifecycle_row(conn, owner, lifecycle_id)
            revision_id = str(new_row["revision_id"]) if new_row["revision_id"] else None
            revision_hash = str(new_row["revision_hash"]) if new_row["revision_hash"] else None
            artifact_sha = str(new_row["artifact_sha256"]) if new_row["artifact_sha256"] else None
            sequence = new_version
            conn.execute(
                "INSERT INTO product_lifecycle_events("
                "id,owner_id,lifecycle_id,sequence,from_state,to_state,action,operation_key,request_hash,"
                "actor_type,actor_id,revision_id,revision_hash,artifact_sha256,repair_number,details_json,occurred_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    secrets.token_hex(16), owner, lifecycle_id, sequence, current_state, target,
                    action[:64], event_key, request_hash, actor_type,
                    owner if actor_type == "owner" else None, revision_id, revision_hash,
                    artifact_sha, repair_number, detail_json, now,
                ),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) "
                "VALUES(?,?,?,?,?)",
                (now, owner, f"product_lifecycle_{action[:48]}", "product_lifecycle", lifecycle_id),
            )
            current = self._lifecycle_row(conn, owner, lifecycle_id)
            return self._full_snapshot(conn, current)

    def _create_event(
        self,
        token: str,
        *,
        idea_id: str,
        operation_key: str,
        max_repair_attempts: int,
    ) -> dict[str, Any]:
        owner = self._owner(token)
        request_hash = self._digest({
            "action": "create",
            "idea_id": idea_id,
            "max_repair_attempts": max_repair_attempts,
        })
        event_key = self._component_key(owner, "new", "create", operation_key)
        now = int(self._clock())
        lifecycle_id = secrets.token_hex(16)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _auth_now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            existing = self._event_for_key(conn, owner, event_key)
            if existing is not None:
                if not hmac.compare_digest(bytes(existing["request_hash"]), request_hash):
                    raise ProductLifecycleConflict("Idempotency key was already used for another lifecycle creation.")
                row = self._lifecycle_row(conn, owner, str(existing["lifecycle_id"]))
                return self._full_snapshot(conn, row)
            idea = conn.execute(
                "SELECT id,status FROM product_ideas WHERE id=? AND owner_id=?",
                (idea_id, owner),
            ).fetchone()
            if idea is None or str(idea["status"]) in {"rejected", "archived"}:
                raise ProductLifecycleNotFound("Product idea not found.")
            conn.execute(
                "INSERT INTO product_lifecycles("
                "id,owner_id,idea_id,state,requirements_json,repair_attempts,max_repair_attempts,"
                "failure_code,failure_detail,version,created_at,updated_at) "
                "VALUES(?,?,?,'IDEA','[]',0,?,'','',1,?,?)",
                (lifecycle_id, owner, idea_id, max_repair_attempts, now, now),
            )
            conn.execute(
                "INSERT INTO product_lifecycle_events("
                "id,owner_id,lifecycle_id,sequence,from_state,to_state,action,operation_key,request_hash,"
                "actor_type,actor_id,revision_id,revision_hash,artifact_sha256,repair_number,details_json,occurred_at) "
                "VALUES(?,?,?,1,NULL,'IDEA','idea_attached',? ,?,'owner',?,NULL,NULL,NULL,NULL,?,?)",
                (
                    secrets.token_hex(16), owner, lifecycle_id, event_key, request_hash, owner,
                    self._json({"idea_id": idea_id}), now,
                ),
            )
            conn.execute(
                "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) "
                "VALUES(?,?,?,?,?)",
                (now, owner, "product_lifecycle_created", "product_lifecycle", lifecycle_id),
            )
            row = self._lifecycle_row(conn, owner, lifecycle_id)
            return self._full_snapshot(conn, row)

    def create(
        self,
        token: str,
        *,
        idea_id: str,
        operation_key: str,
        max_repair_attempts: int = 3,
    ) -> dict[str, Any]:
        idea_ident = self._id(idea_id, "idea_id")
        key = self._key(operation_key)
        if type(max_repair_attempts) is not int or not 0 <= max_repair_attempts <= _MAX_REPAIRS:
            raise ProductLifecycleValidationError(
                f"max_repair_attempts must be an integer between 0 and {_MAX_REPAIRS}."
            )
        return self._create_event(
            token,
            idea_id=idea_ident,
            operation_key=key,
            max_repair_attempts=max_repair_attempts,
        )

    def list(self, token: str, *, state: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        owner = self._owner(token)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ProductLifecycleValidationError("limit must be between 1 and 100.")
        if state is not None and state not in {
            "IDEA", "REQUIREMENTS", "SPECIFICATION", "FIT_EVALUATED", "FIT_ACKNOWLEDGED",
            "GENERATION_QUEUED", "GENERATING", "BUILT", "TESTED", "REPAIRING",
            "PREVIEW_READY", "OWNER_RELEASE_APPROVED", "REJECTED", "FAILED", "CANCELLED",
        }:
            raise ProductLifecycleValidationError("Invalid lifecycle state filter.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            if state is None:
                rows = conn.execute(
                    "SELECT * FROM product_lifecycles WHERE owner_id=? ORDER BY updated_at DESC,id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM product_lifecycles WHERE owner_id=? AND state=? "
                    "ORDER BY updated_at DESC,id DESC LIMIT ?",
                    (owner, state, limit),
                ).fetchall()
            return [self._row_dict(row) for row in rows]

    def get(self, token: str, lifecycle_id: str, *, recover: bool = True) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        if recover:
            self.reconcile(token, ident)
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            row = self._lifecycle_row(conn, owner, ident)
            return self._full_snapshot(conn, row)

    # -- requirements and specification -------------------------------------

    def set_requirements(
        self,
        token: str,
        lifecycle_id: str,
        *,
        requirements: object,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        cleaned, encoded = self._requirements(requirements)
        return self._advance(
            token, ident, source="IDEA", target="REQUIREMENTS", action="requirements_recorded",
            operation_key=key,
            details={"count": len(cleaned), "requirements_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest()},
            request_values={"requirements": cleaned},
            updates={"requirements_json": encoded},
        )

    def create_specification(
        self,
        token: str,
        lifecycle_id: str,
        *,
        product_type: str,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        if not isinstance(product_type, str) or not product_type:
            raise ProductLifecycleValidationError("product_type is required.")
        owner = self._owner(token)
        snapshot = self.get(token, ident, recover=False)
        request_values = {
            "product_type": product_type,
            "idea_id": snapshot["idea_id"],
            "requirements": list(snapshot["requirements"]),
        }
        replay = self._replay_if_present(
            token, ident, action="specification_created", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            return replay
        if snapshot["state"] != "REQUIREMENTS":
            raise ProductLifecycleTransitionError("Specification creation requires REQUIREMENTS state.")
        idea = self._ideas.get(token, snapshot["idea_id"])
        requirements = list(snapshot["requirements"])
        brief_parts = [str(idea.get("title") or ""), str(idea.get("description") or "")]
        if requirements:
            brief_parts.append("Requirements:\n" + "\n".join(f"- {item}" for item in requirements))
        brief = "\n".join(part for part in brief_parts if part.strip()).strip()
        if len(brief) > 2000:
            raise ProductLifecycleValidationError("Idea and requirements exceed the specification briefing limit.")
        component_key = self._component_key(owner, ident, "specification", key)
        product_key = self._component_key(owner, ident, "product", key)
        product_id = self._products.create(
            token,
            str(idea["title"]),
            str(idea.get("description") or ""),
            "1.0.0",
            0,
            operation_key=product_key,
        )
        spec = self._specifications.create(
            token,
            idea=brief,
            product_type=product_type,
            operation_key=component_key,
            product_id=product_id,
            idea_id=snapshot["idea_id"],
        )
        if spec.get("idea_id") != snapshot["idea_id"] or spec.get("product_id") != product_id:
            raise ProductLifecycleEvidenceError("The specification is not bound to this lifecycle's idea and product.")
        return self._advance(
            token, ident, source="REQUIREMENTS", target="SPECIFICATION", action="specification_created",
            operation_key=key,
            details={
                "specification_id": spec["id"], "revision_id": spec["revision_id"],
                "revision_hash": spec["content_hash"], "product_id": product_id,
                "product_type": product_type,
            },
            request_values=request_values,
            updates={
                "specification_id": spec["id"], "revision_id": spec["revision_id"],
                "revision_hash": spec["content_hash"],
            },
        )

    def approve_specification(
        self,
        token: str,
        lifecycle_id: str,
        *,
        revision_id: str,
        revision_hash: str,
        confirmed: bool,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        rev_id = self._id(revision_id, "revision_id")
        rev_hash = self._hash(revision_hash, "revision_hash")
        key = self._key(operation_key)
        if confirmed is not True:
            raise ProductLifecycleValidationError("Explicit owner confirmation is required to approve the specification.")
        snapshot = self.get(token, ident, recover=False)
        if snapshot["state"] != "SPECIFICATION" or (snapshot["revision_id"], snapshot["revision_hash"]) != (rev_id, rev_hash):
            raise ProductLifecycleEvidenceError("Only this lifecycle's exact current specification revision can be approved.")
        self._assert_current_revision(token, snapshot)
        result = self._specifications.approve(
            token,
            snapshot["specification_id"],
            revision_id=rev_id,
            content_hash=rev_hash,
            confirmed=True,
            operation_key=self._component_key(snapshot["owner_id"], ident, "spec-approve", key),
        )
        if not result.get("approved"):
            raise ProductLifecycleEvidenceError("The exact specification revision was not approved.")
        return {"lifecycle_id": ident, "state": "SPECIFICATION", "specification": result}

    def evaluate_fit(self, token: str, lifecycle_id: str, *, operation_key: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        snapshot = self.get(token, ident, recover=False)
        request_values = {
            "revision_id": snapshot["revision_id"],
            "revision_hash": snapshot["revision_hash"],
        }
        replay = self._replay_if_present(
            token, ident, action="fit_evaluated", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            evaluation = self._specifications.fit_evaluation(
                token, replay["specification_id"], revision_id=replay["revision_id"]
            )
            replay_hash = hashlib.sha256(self._json(evaluation).encode("utf-8")).hexdigest()
            if not hmac.compare_digest(replay_hash, str(replay.get("fit_evaluation_hash") or "")):
                raise ProductLifecycleEvidenceError("The persisted fit evaluation no longer matches its lifecycle event.")
            replay["fit_evaluation"] = evaluation
            return replay
        if snapshot["state"] != "SPECIFICATION":
            raise ProductLifecycleTransitionError("Fit evaluation requires SPECIFICATION state.")
        self._assert_current_revision(token, snapshot)
        spec = self._specifications.get(token, snapshot["specification_id"])
        if not spec.get("approved"):
            raise ProductLifecycleEvidenceError("The exact specification revision must be explicitly approved before fit evaluation.")
        evaluation = self._specifications.fit_evaluation(
            token, snapshot["specification_id"], revision_id=snapshot["revision_id"]
        )
        if evaluation.get("revision_id") != snapshot["revision_id"] or evaluation.get("revision_hash") != snapshot["revision_hash"]:
            raise ProductLifecycleEvidenceError("Fit evaluation is not bound to the lifecycle's exact revision.")
        evaluation_hash = hashlib.sha256(self._json(evaluation).encode("utf-8")).hexdigest()
        requirements = evaluation.get("requirements", [])
        blocking = [
            item for item in requirements
            if isinstance(item, Mapping) and item.get("status") in {"partially_supported", "unsupported"}
        ]
        advanced = self._advance(
            token, ident, source="SPECIFICATION", target="FIT_EVALUATED", action="fit_evaluated",
            operation_key=key,
            details={
                "fit_evaluation_hash": evaluation_hash,
                "requirement_count": len(requirements) if isinstance(requirements, list) else 0,
                "blocking_count": len(blocking),
            },
            request_values=request_values,
            updates={"fit_evaluation_hash": evaluation_hash},
        )
        advanced["fit_evaluation"] = evaluation
        return advanced

    def acknowledge_fit(
        self,
        token: str,
        lifecycle_id: str,
        *,
        revision_id: str,
        revision_hash: str,
        blocking_requirements: object,
        confirmed: bool,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        rev_id = self._id(revision_id, "revision_id")
        rev_hash = self._hash(revision_hash, "revision_hash")
        key = self._key(operation_key)
        if confirmed is not True:
            raise ProductLifecycleValidationError("Explicit owner confirmation is required to acknowledge fit.")
        if not isinstance(blocking_requirements, list):
            raise ProductLifecycleValidationError("blocking_requirements must be a list.")
        snapshot = self.get(token, ident, recover=False)
        request_values = {
            "revision_id": rev_id,
            "revision_hash": rev_hash,
            "blocking_requirements": blocking_requirements,
            "confirmed": True,
        }
        replay = self._replay_if_present(
            token, ident, action="fit_acknowledged", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            return replay
        if snapshot["state"] != "FIT_EVALUATED":
            raise ProductLifecycleTransitionError("Fit acknowledgment requires FIT_EVALUATED state.")
        if (snapshot["revision_id"], snapshot["revision_hash"]) != (rev_id, rev_hash):
            raise ProductLifecycleEvidenceError("Fit acknowledgment must name this lifecycle's exact revision ID and hash.")
        self._assert_current_revision(token, snapshot)
        current_evaluation = self._specifications.fit_evaluation(
            token, snapshot["specification_id"], revision_id=rev_id
        )
        current_hash = hashlib.sha256(self._json(current_evaluation).encode("utf-8")).hexdigest()
        if not hmac.compare_digest(current_hash, str(snapshot["fit_evaluation_hash"])):
            raise ProductLifecycleEvidenceError("Fit evaluation changed; start a new lifecycle for the revised specification.")
        self._specifications.acknowledge_fit(
            token,
            snapshot["specification_id"],
            revision_id=rev_id,
            content_hash=rev_hash,
            blocking_requirements=blocking_requirements,
            confirmed=True,
            operation_key=self._component_key(snapshot["owner_id"], ident, "fit-ack", key),
        )
        stored = self._specifications.fit_acknowledgment(
            token, snapshot["specification_id"], revision_id=rev_id
        )
        if (
            stored is None
            or stored.get("revision_id") != rev_id
            or not hmac.compare_digest(str(stored.get("content_hash") or ""), rev_hash)
        ):
            raise ProductLifecycleEvidenceError("No fit acknowledgment is stored for the exact lifecycle revision.")
        return self._advance(
            token, ident, source="FIT_EVALUATED", target="FIT_ACKNOWLEDGED", action="fit_acknowledged",
            operation_key=key,
            details={
                "specification_id": snapshot["specification_id"], "revision_id": rev_id,
                "revision_hash": rev_hash, "fit_evaluation_hash": current_hash,
                "acknowledgment_event_key": str(stored.get("operation_key") or ""),
            },
            request_values=request_values,
        )

    def _assert_current_revision(self, token: str, snapshot: Mapping[str, Any]) -> None:
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if owner != bound_owner:
                raise AccessDenied("Access denied.")
            row = conn.execute(
                "SELECT s.current_revision_number,r.id AS revision_id,r.content_hash "
                "FROM product_specifications s JOIN product_specification_revisions r "
                "ON r.specification_id=s.id AND r.owner_id=s.owner_id "
                "AND r.revision_number=s.current_revision_number "
                "WHERE s.id=? AND s.owner_id=?",
                (snapshot["specification_id"], owner),
            ).fetchone()
            if (
                row is None
                or str(row["revision_id"]) != str(snapshot["revision_id"])
                or not hmac.compare_digest(str(row["content_hash"]), str(snapshot["revision_hash"]))
            ):
                raise ProductLifecycleEvidenceError("The specification changed; the lifecycle's revision is stale.")

    # -- generation queue and durable evidence ------------------------------

    def queue_generation(
        self,
        token: str,
        lifecycle_id: str,
        *,
        engine: str = "ai",
        provider_consent: Mapping[str, Any] | None = None,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        if engine not in {"ai", "factory"}:
            raise ProductLifecycleValidationError("engine must be 'ai' or 'factory'.")
        if provider_consent is not None and not isinstance(provider_consent, Mapping):
            raise ProductLifecycleValidationError("provider_consent must be an object.")
        if engine == "factory" and provider_consent is not None:
            raise ProductLifecycleValidationError("provider_consent applies only to AI generation.")
        consent_values = dict(provider_consent) if provider_consent is not None else None
        snapshot = self.get(token, ident, recover=False)
        request_values = {
            "engine": engine,
            "revision_id": snapshot["revision_id"],
            "revision_hash": snapshot["revision_hash"],
        }
        if consent_values is not None:
            request_values["provider_consent"] = consent_values
        replay = self._replay_if_present(
            token, ident, action="generation_queued", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            if engine == "ai":
                generation_id = self._id(replay.get("generation_id"), "generation_id")
                generation, _attempts = self._generation_row_and_attempts(
                    str(replay["owner_id"]), generation_id
                )
                if (
                    generation is None
                    or str(generation["specification_id"]) != str(replay["specification_id"])
                    or str(generation["revision_id"]) != str(replay["revision_id"])
                    or not hmac.compare_digest(str(generation["revision_hash"]), str(replay["revision_hash"]))
                    or not generation["job_id"]
                ):
                    raise ProductLifecycleEvidenceError("The replayed AI generation is no longer bound to this lifecycle.")
                # Route every AI replay through the generation idempotency gate as
                # well: this rechecks active consent/config and refuses replay after
                # revocation rather than returning a stale lifecycle snapshot.
                routes = self._generation_routes()
                route_payload = {
                    "mode": "ai",
                    "max_repair_attempts": int(replay["max_repair_attempts"]) + 1,
                    "expected_revision_id": replay["revision_id"],
                    "expected_hash": replay["revision_hash"],
                }
                if consent_values is not None:
                    route_payload["provider_consent"] = consent_values
                accepted_status, _accepted = routes.create(
                    token,
                    str(replay["specification_id"]),
                    route_payload,
                    self._component_key(replay["owner_id"], ident, "ai-generation", key),
                )
                if accepted_status not in {200, 202}:
                    raise ProductLifecycleConflict("The replayed AI generation consent is no longer active.")
                replay["generation"] = {
                    "generation_id": generation_id,
                    "status": str(generation["status"]),
                    "accepted_status": 200,
                }
            elif not replay.get("factory_job_id"):
                raise ProductLifecycleEvidenceError("The replayed factory job binding is missing.")
            return replay
        if snapshot["state"] != "FIT_ACKNOWLEDGED":
            raise ProductLifecycleTransitionError("Generation queueing requires FIT_ACKNOWLEDGED state.")
        self._assert_current_revision(token, snapshot)
        spec = self._specifications.get(token, snapshot["specification_id"])
        if not spec.get("approved"):
            raise ProductLifecycleEvidenceError("The current specification revision must be explicitly approved.")
        stored_ack = self._specifications.fit_acknowledgment(
            token, snapshot["specification_id"], revision_id=snapshot["revision_id"]
        )
        if (
            stored_ack is None
            or stored_ack.get("revision_id") != snapshot["revision_id"]
            or not hmac.compare_digest(str(stored_ack.get("content_hash") or ""), str(snapshot["revision_hash"]))
        ):
            raise ProductLifecycleEvidenceError("A fit acknowledgment for the exact revision is required.")

        if engine == "ai":
            routes = self._generation_routes()
            route_key = self._component_key(snapshot["owner_id"], ident, "ai-generation", key)
            route_status, response = routes.create(
                token,
                snapshot["specification_id"],
                {
                    "mode": "ai",
                    # The M2 budget counts repairs; the generation engine cap
                    # counts every build attempt, including the initial build.
                    "max_repair_attempts": snapshot["max_repair_attempts"] + 1,
                    "expected_revision_id": snapshot["revision_id"],
                    "expected_hash": snapshot["revision_hash"],
                    **({"provider_consent": consent_values} if consent_values is not None else {}),
                },
                route_key,
            )
            if route_status not in {200, 202}:
                raise ProductLifecycleConflict("The AI generation was not durably accepted.")
            generation_id = str(response.get("data", {}).get("generation_id") or "")
            self._id(generation_id, "generation_id")
            with self._state.transaction() as conn:
                generation = conn.execute(
                    "SELECT owner_id,specification_id,revision_id,revision_hash,status,job_id "
                    "FROM product_generations WHERE id=? AND owner_id=?",
                    (generation_id, snapshot["owner_id"]),
                ).fetchone()
            if (
                generation is None
                or str(generation["specification_id"]) != snapshot["specification_id"]
                or str(generation["revision_id"]) != snapshot["revision_id"]
                or not hmac.compare_digest(str(generation["revision_hash"]), str(snapshot["revision_hash"]))
                or not generation["job_id"]
                or str(generation["status"]) not in {"queued", "generating", "ready", "failed", "not_executed", "cancelled", "cancelling"}
            ):
                raise ProductLifecycleEvidenceError("The queued AI generation is not bound to this lifecycle revision.")
            advanced = self._advance(
                token, ident, source="FIT_ACKNOWLEDGED", target="GENERATION_QUEUED", action="generation_queued",
                operation_key=key,
                details={"engine": "ai", "generation_id": generation_id, "worker_job_id": str(generation["job_id"])},
                request_values=request_values,
                updates={"generation_id": generation_id},
            )
            advanced["generation"] = {"generation_id": generation_id, "status": str(generation["status"]), "accepted_status": route_status}
            return advanced

        job = self._specifications.queue_factory_job(
            token,
            snapshot["specification_id"],
            revision_id=snapshot["revision_id"],
            content_hash=snapshot["revision_hash"],
            operation_key=self._component_key(snapshot["owner_id"], ident, "factory-queue", key),
        )
        factory_job_id = self._id(job.get("id"), "factory_job_id")
        return self._advance(
            token, ident, source="FIT_ACKNOWLEDGED", target="GENERATION_QUEUED", action="generation_queued",
            operation_key=key,
            details={"engine": "factory", "factory_job_id": factory_job_id},
            request_values=request_values,
            updates={"factory_job_id": factory_job_id},
        )

    def run_factory_generation(self, token: str, lifecycle_id: str, *, operation_key: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        snapshot = self.get(token, ident, recover=False)
        if not snapshot["factory_job_id"]:
            raise ProductLifecycleConflict("This lifecycle is not bound to a factory job.")
        if snapshot["state"] == "GENERATION_QUEUED":
            snapshot = self._advance(
                token, ident, source="GENERATION_QUEUED", target="GENERATING", action="generation_started",
                operation_key=key,
                details={"factory_job_id": snapshot["factory_job_id"]},
                request_values={"factory_job_id": snapshot["factory_job_id"]},
                actor_type="owner",
            )
        if snapshot["state"] not in {"GENERATING", "BUILT", "TESTED", "REPAIRING"}:
            raise ProductLifecycleTransitionError("The lifecycle cannot start this factory job in its current state.")
        if snapshot["state"] == "GENERATING":
            job = self._factory.get_job(token, snapshot["factory_job_id"])
            if job.get("stage") in {"generation_queued", "failed"}:
                try:
                    self._factory.run_job(token, snapshot["factory_job_id"])
                except Exception:
                    self.reconcile(token, ident)
                    refreshed = self.get(token, ident, recover=False)
                    if refreshed["state"] == "FAILED":
                        return refreshed
                    raise
        self.reconcile(token, ident)
        return self.get(token, ident, recover=False)

    def _generation_row_and_attempts(self, owner: str, generation_id: str) -> tuple[Any | None, List[Any]]:
        with self._state.transaction() as conn:
            row = conn.execute(
                "SELECT id,owner_id,specification_id,revision_id,revision_hash,status,verified,"
                "job_id,max_repair_attempts,cancellation_requested_at "
                "FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, owner),
            ).fetchone()
            attempts = conn.execute(
                "SELECT id,attempt_number,kind,outcome,error_class,duration_ms,detail,created_at "
                "FROM product_generation_attempts WHERE generation_id=? AND owner_id=? "
                "ORDER BY attempt_number",
                (generation_id, owner),
            ).fetchall()
        return row, attempts

    def _generation_artifact_digest(self, owner: str, generation_id: str) -> str:
        if self._artifact_store is None:
            raise ProductLifecycleEvidenceError("No private artifact store is configured for this lifecycle.")
        from .generation.artifacts import GeneratedArtifacts

        artifacts = GeneratedArtifacts(self._artifact_store)
        try:
            manifest = artifacts.manifest(owner_id=owner, generation_id=generation_id)
            files = []
            for record in manifest.records:
                artifacts.read_file(owner_id=owner, generation_id=generation_id, path=record.path)
                files.append({"path": record.path, "size": record.size, "sha256": record.sha256})
        except Exception as exc:
            raise ProductLifecycleEvidenceError("Stored generation artifacts are missing or failed hash verification.") from exc
        return hashlib.sha256(self._json({"owner_id": owner, "generation_id": generation_id, "files": files}).encode("utf-8")).hexdigest()

    def _generation_attempt_digest(self, owner: str, generation_id: str, attempt_number: int) -> str:
        if self._artifact_store is None:
            raise ProductLifecycleEvidenceError("No private artifact store is configured for this lifecycle.")
        from .generation.artifacts import GeneratedAttemptArtifacts

        try:
            _files, digest = GeneratedAttemptArtifacts(self._artifact_store).read_attempt(
                owner_id=owner,
                generation_id=generation_id,
                attempt_number=attempt_number,
            )
        except Exception as exc:
            raise ProductLifecycleEvidenceError(
                "The immutable artifact snapshot for a generation attempt is missing or invalid."
            ) from exc
        return digest

    def _generation_event_details(
        self, token: str, lifecycle_id: str, action: str, attempt_number: int
    ) -> dict[str, Any] | None:
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            events = conn.execute(
                "SELECT action,details_json FROM product_lifecycle_events "
                "WHERE owner_id=? AND lifecycle_id=? ORDER BY sequence",
                (owner, lifecycle_id),
            ).fetchall()
        for event in events:
            if str(event["action"]) != action:
                continue
            try:
                details = json.loads(str(event["details_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if isinstance(details, dict) and details.get("attempt_number") == attempt_number:
                return details
        return None

    def _generation_event_has(self, token: str, lifecycle_id: str, action: str, attempt_number: int) -> bool:
        return self._generation_event_details(token, lifecycle_id, action, attempt_number) is not None

    def _generation_worker_job(self, owner: str, job_id: str) -> Any | None:
        """Read the owner-bound worker row that backs a persisted generation."""
        try:
            routes = self._generation_routes()
            jobs = routes._jobs()
            if callable(getattr(jobs, "claim_next_queued_task", None)):
                transaction = jobs.transaction(owner_id=owner)
            else:
                transaction = jobs.transaction()
            with transaction as conn:
                return conn.execute(
                    "SELECT id,owner_id,job_type,status,lease_id,lease_until,attempts,max_attempts "
                    "FROM worker_jobs WHERE id=? AND owner_id=?",
                    (job_id, owner),
                ).fetchone()
        except Exception as exc:
            raise ProductLifecycleEvidenceError("The durable generation worker job could not be verified.") from exc

    def _reconcile_generation(self, token: str, lifecycle_id: str, snapshot: Mapping[str, Any]) -> None:
        owner = self._owner(token)
        generation_id = self._id(snapshot.get("generation_id"), "generation_id")
        generation, attempts = self._generation_row_and_attempts(owner, generation_id)
        if generation is None:
            self._fail(token, lifecycle_id, "generation_missing", "The persisted AI generation record is missing.")
            return
        if (
            str(generation["owner_id"]) != owner
            or str(generation["specification_id"]) != snapshot["specification_id"]
            or str(generation["revision_id"]) != snapshot["revision_id"]
            or not hmac.compare_digest(str(generation["revision_hash"]), str(snapshot["revision_hash"]))
        ):
            self._fail(token, lifecycle_id, "generation_binding_mismatch", "AI generation evidence does not match the lifecycle revision.")
            return
        generation_status = str(generation["status"])
        worker_job_id = str(generation["job_id"] or "")
        if not _ID_RE.fullmatch(worker_job_id):
            self._fail(token, lifecycle_id, "generation_job_missing", "The generation has no valid durable worker job binding.")
            return
        worker_job = self._generation_worker_job(owner, worker_job_id)
        if (
            worker_job is None
            or str(worker_job["owner_id"]) != owner
            or str(worker_job["job_type"]) != "product_generation"
        ):
            self._fail(token, lifecycle_id, "generation_job_missing", "The owner-scoped durable generation job is missing or mismatched.")
            return
        worker_job_status = str(worker_job["status"])
        if generation_status == "queued":
            if worker_job_status in {"queued", "leased"}:
                return
            self._fail(token, lifecycle_id, "generation_job_terminal", "The worker job settled before the generation record was completed.")
            return
        if generation_status == "generating" and worker_job_status not in {"queued", "leased"}:
            self._fail(token, lifecycle_id, "generation_job_unsettled", "The worker job is terminal while its generation remains generating.")
            return
        current = self.get(token, lifecycle_id, recover=False)
        if generation_status in {"cancelled", "cancelling"}:
            self._transition_terminal(token, lifecycle_id, "CANCELLED", "generation_cancelled", {
                "generation_id": generation_id, "generation_status": generation_status,
            })
            return
        if current["state"] == "GENERATION_QUEUED":
            current = self._advance(
                token, lifecycle_id, source="GENERATION_QUEUED", target="GENERATING", action="generation_started",
                operation_key=self._system_key(lifecycle_id, "generation-started", generation_id),
                details={"generation_id": generation_id, "worker_job_id": str(generation["job_id"] or "")},
                request_values={"generation_id": generation_id, "status": generation_status},
                actor_type="system",
            )
        if generation_status == "generating":
            return
        if generation_status not in {"ready", "failed", "not_executed"}:
            self._fail(token, lifecycle_id, "generation_status_invalid", "The AI generation has an unsupported persisted status.")
            return
        if not attempts:
            self._fail(token, lifecycle_id, "generation_attempts_missing", "The AI generation finished without a persisted attempt record.")
            return
        if len(attempts) > int(generation["max_repair_attempts"]):
            self._fail(token, lifecycle_id, "generation_attempt_cap_exceeded", "The generation attempt ledger exceeded its persisted cap.")
            return
        if len(attempts) - 1 > int(snapshot["max_repair_attempts"]):
            self._fail(token, lifecycle_id, "lifecycle_repair_cap_exceeded", "The generation exceeded the lifecycle repair budget.")
            return
        for expected_number, attempt in enumerate(attempts, start=1):
            if int(attempt["attempt_number"]) != expected_number:
                self._fail(token, lifecycle_id, "generation_attempt_sequence_invalid", "The persisted generation attempt sequence is not dense.")
                return
            expected_kind = "initial" if expected_number == 1 else "repair"
            if str(attempt["kind"]) != expected_kind:
                self._fail(token, lifecycle_id, "generation_attempt_kind_invalid", "The persisted generation attempt kind is inconsistent.")
                return
            outcome = str(attempt["outcome"])
            if outcome not in {"passed", "failed", "not_executed", "cancelled"}:
                outcome = "not_executed"
            number = expected_number
            common = {
                "generation_id": generation_id,
                "attempt_number": number,
                "attempt_kind": expected_kind,
                "outcome": outcome,
                "error_class": str(attempt["error_class"] or "")[:64],
                "duration_ms": int(attempt["duration_ms"]),
            }
            if outcome == "cancelled":
                self._transition_terminal(token, lifecycle_id, "CANCELLED", "generation_cancelled", common)
                return
            if outcome == "not_executed":
                if number != len(attempts):
                    self._fail(token, lifecycle_id, "generation_attempt_sequence_invalid", "A not-executed attempt was followed by more generation work.")
                else:
                    self._fail(token, lifecycle_id, "generation_not_executed", "The final generation build did not execute; it cannot advance to BUILT or TESTED.")
                return
            try:
                digest = self._generation_attempt_digest(owner, generation_id, number)
            except ProductLifecycleEvidenceError:
                self._fail(token, lifecycle_id, "generation_attempt_artifact_invalid", "A generation attempt has no hash-verified immutable artifact snapshot.")
                return
            digest_binding = re.match(
                r"^candidate_sha256=([0-9a-f]{64});", str(attempt["detail"] or "")
            )
            if digest_binding is None or not hmac.compare_digest(digest_binding.group(1), digest):
                self._fail(token, lifecycle_id, "generation_attempt_hash_mismatch", "The durable attempt record does not bind the artifact snapshot that was built.")
                return

            built_event = self._generation_event_details(
                token, lifecycle_id, "generation_attempt_built", number
            )
            if built_event is not None and not hmac.compare_digest(
                str(built_event.get("artifact_sha256") or ""), digest
            ):
                self._fail(token, lifecycle_id, "generation_attempt_artifact_changed", "A persisted lifecycle build event no longer matches its immutable attempt artifact.")
                return
            if number == 1:
                if built_event is None:
                    self._advance(
                        token, lifecycle_id, source="GENERATING", target="BUILT", action="generation_attempt_built",
                        operation_key=self._system_key(lifecycle_id, "attempt-built", str(number)),
                        details={**common, "artifact_sha256": digest},
                        request_values={**common, "artifact_sha256": digest},
                        updates={"artifact_sha256": digest}, actor_type="system",
                    )
            else:
                repair_number = number - 1
                if not self._generation_event_has(token, lifecycle_id, "generation_repair_started", number):
                    self._advance(
                        token, lifecycle_id, source="TESTED", target="REPAIRING", action="generation_repair_started",
                        operation_key=self._system_key(lifecycle_id, "repair-started", str(number)),
                        details={**common, "repair_number": repair_number},
                        request_values={**common, "repair_number": repair_number},
                        repair_number=repair_number, actor_type="system",
                    )
                if built_event is None:
                    self._advance(
                        token, lifecycle_id, source="REPAIRING", target="BUILT", action="generation_attempt_built",
                        operation_key=self._system_key(lifecycle_id, "attempt-built", str(number)),
                        details={**common, "artifact_sha256": digest},
                        request_values={**common, "artifact_sha256": digest},
                        updates={"artifact_sha256": digest}, actor_type="system",
                    )
            tested_event = self._generation_event_details(
                token, lifecycle_id, "generation_attempt_tested", number
            )
            if tested_event is not None and (
                bool(tested_event.get("tests_passed")) != (outcome == "passed")
                or not hmac.compare_digest(str(tested_event.get("artifact_sha256") or ""), digest)
            ):
                self._fail(token, lifecycle_id, "generation_test_evidence_changed", "A persisted lifecycle test event no longer matches the durable attempt result and artifact.")
                return
            if tested_event is None:
                self._advance(
                    token, lifecycle_id, source="BUILT", target="TESTED", action="generation_attempt_tested",
                    operation_key=self._system_key(lifecycle_id, "attempt-tested", str(number)),
                    details={**common, "tests_passed": outcome == "passed", "artifact_sha256": digest},
                    request_values={**common, "tests_passed": outcome == "passed", "artifact_sha256": digest},
                    actor_type="system",
                )
        final_outcome = str(attempts[-1]["outcome"])
        passed_evidence = bool(
            generation_status == "ready"
            and int(generation["verified"]) == 1
            and final_outcome == "passed"
        )
        if passed_evidence:
            try:
                final_package_digest = self._generation_artifact_digest(owner, generation_id)
                final_attempt_digest = self._generation_attempt_digest(
                    owner, generation_id, int(attempts[-1]["attempt_number"])
                )
            except ProductLifecycleEvidenceError:
                self._fail(token, lifecycle_id, "generation_artifact_invalid", "The final generation artifact package or attempt snapshot failed verification.")
                return
            current = self.get(token, lifecycle_id, recover=False)
            if (
                not hmac.compare_digest(final_package_digest, final_attempt_digest)
                or not hmac.compare_digest(str(current.get("artifact_sha256") or ""), final_attempt_digest)
            ):
                self._fail(token, lifecycle_id, "generation_artifact_binding_mismatch", "The final package does not match the artifact snapshot that passed its build.")
                return
        if not passed_evidence:
            self._fail(
                token, lifecycle_id,
                "generation_not_verified" if generation_status == "ready" else "generation_failed",
                "The final AI generation attempt did not produce verified passing evidence.",
            )

    def _reconcile_factory(self, token: str, lifecycle_id: str, snapshot: Mapping[str, Any]) -> None:
        job_id = self._id(snapshot.get("factory_job_id"), "factory_job_id")
        try:
            job = self._factory.get_job(token, job_id)
        except Exception as exc:
            if type(exc).__name__ == "AccessDenied":
                self._fail(token, lifecycle_id, "factory_job_missing", "The owner-scoped factory job is missing.")
                return
            raise
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            binding = conn.execute(
                "SELECT specification_id,revision_id,revision_hash FROM product_specification_job_bindings "
                "WHERE job_id=? AND owner_id=?",
                (job_id, owner),
            ).fetchone()
        if (
            binding is None
            or str(binding["specification_id"]) != snapshot["specification_id"]
            or str(binding["revision_id"]) != snapshot["revision_id"]
            or not hmac.compare_digest(str(binding["revision_hash"]), str(snapshot["revision_hash"]))
        ):
            self._fail(token, lifecycle_id, "factory_binding_mismatch", "The factory job no longer matches the lifecycle revision.")
            return
        stage = str(job.get("stage") or "")
        status = str(job.get("status") or "")
        current = self.get(token, lifecycle_id, recover=False)
        if current["state"] == "REPAIRING":
            source_hash = self._latest_repair_source_hash(token, lifecycle_id)
            qa_snapshot = job.get("qa_report")
            package_hash = str(qa_snapshot.get("package_sha256") or "") if isinstance(qa_snapshot, Mapping) else ""
            if source_hash and hmac.compare_digest(source_hash, package_hash):
                # The owner-confirmed diff was recorded, but the factory write
                # did not commit. Stay in REPAIRING; the same idempotent apply
                # request may safely retry it, but recovery must not call the old
                # package a completed repair.
                return
        if stage in {"generation_queued", "queued"} and current["state"] == "GENERATION_QUEUED":
            return
        if current["state"] == "GENERATION_QUEUED" and (stage == "generating" or status == "running" or stage in {"quality_review", "failed", "ready_to_sell"}):
            current = self._advance(
                token, lifecycle_id, source="GENERATION_QUEUED", target="GENERATING", action="generation_started",
                operation_key=self._system_key(lifecycle_id, "factory-started", job_id),
                details={"factory_job_id": job_id, "stage": stage},
                request_values={"factory_job_id": job_id, "stage": stage},
                actor_type="system",
            )
        if stage == "generating" or status == "running":
            return
        if stage not in {"quality_review", "failed", "ready_to_sell"}:
            return
        if not job.get("package_path"):
            if status == "failed" or stage == "failed":
                self._fail(token, lifecycle_id, "factory_build_failed", "The factory job failed before storing a package.")
            return
        try:
            verification = self._factory.verify_package(token, job_id)
        except Exception:
            self._fail(token, lifecycle_id, "factory_package_invalid", "The factory package is missing or failed integrity verification.")
            return
        digest = str(verification.get("package_sha256") or "")
        if not _HASH_RE.fullmatch(digest):
            self._fail(token, lifecycle_id, "factory_package_hash_invalid", "The factory package hash is invalid.")
            return
        qa = job.get("qa_report")
        if not isinstance(qa, Mapping):
            self._fail(token, lifecycle_id, "factory_qa_missing", "The factory job has no persisted QA report.")
            return
        if (
            str(qa.get("specification_revision_id") or "") != str(snapshot["revision_id"])
            or not hmac.compare_digest(str(qa.get("specification_revision_hash") or ""), str(snapshot["revision_hash"]))
            or not hmac.compare_digest(str(qa.get("package_sha256") or ""), digest)
        ):
            self._fail(token, lifecycle_id, "factory_qa_binding_mismatch", "Factory QA is not bound to the lifecycle revision and package.")
            return
        if current["state"] in {"GENERATING", "REPAIRING"}:
            source = str(current["state"])
            self._advance(
                token, lifecycle_id, source=source, target="BUILT", action="factory_package_built",
                operation_key=self._system_key(lifecycle_id, "factory-built", digest),
                details={"factory_job_id": job_id, "artifact_sha256": digest},
                request_values={"factory_job_id": job_id, "artifact_sha256": digest},
                updates={"artifact_sha256": digest}, actor_type="system",
            )
            current = self.get(token, lifecycle_id, recover=False)
        if current["state"] == "BUILT":
            self._advance(
                token, lifecycle_id, source="BUILT", target="TESTED", action="factory_qa_tested",
                operation_key=self._system_key(lifecycle_id, "factory-tested", digest),
                details={"factory_job_id": job_id, "artifact_sha256": digest, "tests_passed": bool(qa.get("server_passed"))},
                request_values={"factory_job_id": job_id, "artifact_sha256": digest, "tests_passed": bool(qa.get("server_passed"))},
                actor_type="system",
            )
            current = self.get(token, lifecycle_id, recover=False)
        if current["state"] == "PREVIEW_READY" and stage == "ready_to_sell":
            audit = self._factory_approval_audit(token, job_id, digest)
            if audit is not None:
                self._advance(
                    token, lifecycle_id, source="PREVIEW_READY", target="OWNER_RELEASE_APPROVED",
                    action="owner_release_approved", operation_key=self._system_key(lifecycle_id, "factory-release-recovery", str(audit["id"])),
                    details={"factory_job_id": job_id, "artifact_sha256": digest, "recovered_from_audit": int(audit["id"])},
                    request_values={"factory_job_id": job_id, "artifact_sha256": digest, "audit_id": int(audit["id"])},
                    actor_type="owner",
                    revision_binding=(str(snapshot["revision_id"]), str(snapshot["revision_hash"])),
                    artifact_binding=digest,
                )

    def _latest_repair_source_hash(self, token: str, lifecycle_id: str) -> str:
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if bound_owner != owner:
                raise AccessDenied("Access denied.")
            rows = conn.execute(
                "SELECT details_json FROM product_lifecycle_events WHERE owner_id=? AND lifecycle_id=? "
                "AND action='repair_started' ORDER BY sequence DESC LIMIT 1",
                (owner, lifecycle_id),
            ).fetchall()
        if not rows:
            return ""
        try:
            details = json.loads(str(rows[0]["details_json"]))
        except (TypeError, ValueError, json.JSONDecodeError):
            return ""
        value = details.get("source_artifact_sha256") if isinstance(details, Mapping) else None
        return str(value) if isinstance(value, str) else ""

    def _factory_approval_audit(self, token: str, job_id: str, digest: str) -> Any | None:
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if owner != bound_owner:
                raise AccessDenied("Access denied.")
            row = conn.execute(
                "SELECT id,actor_id,occurred_at FROM state_audit WHERE actor_id=? "
                "AND event='factory_job_approved' AND resource_type='product_factory_job' "
                "AND resource_id=? ORDER BY id DESC LIMIT 1",
                (owner, job_id),
            ).fetchone()
            return row

    def reconcile(self, token: str, lifecycle_id: str) -> None:
        """Recover lifecycle progress from owner-scoped durable generation/factory evidence.

        This is idempotent and is called on an authenticated lifecycle read, so a
        process restart needs no in-memory recovery queue and cannot fabricate a
        successful state from a worker status alone.
        """
        ident = self._id(lifecycle_id, "lifecycle_id")
        snapshot = self._get_no_recovery(token, ident)
        if snapshot["state"] in _TERMINAL_STATES:
            return
        if snapshot.get("generation_id"):
            self._reconcile_generation(token, ident, snapshot)
        elif snapshot.get("factory_job_id"):
            self._reconcile_factory(token, ident, snapshot)

    def _get_no_recovery(self, token: str, lifecycle_id: str) -> dict[str, Any]:
        owner = self._owner(token)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if owner != bound_owner:
                raise AccessDenied("Access denied.")
            return self._row_dict(self._lifecycle_row(conn, owner, lifecycle_id))

    # -- repair and preview/release gates -----------------------------------

    def repair_proposal(self, token: str, lifecycle_id: str, *, check_id: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        if not isinstance(check_id, str) or not 1 <= len(check_id) <= 80:
            raise ProductLifecycleValidationError("Invalid QA check_id.")
        snapshot = self.get(token, ident, recover=True)
        if snapshot["state"] != "TESTED" or not snapshot.get("factory_job_id"):
            raise ProductLifecycleConflict("A repair proposal requires a tested factory lifecycle.")
        if snapshot["repair_attempts"] >= snapshot["max_repair_attempts"]:
            raise ProductLifecycleEvidenceError("The lifecycle repair budget is exhausted.")
        proposal = self._factory.preview_safe_repair(token, snapshot["factory_job_id"], check_id)
        return {"lifecycle_id": ident, "repair_number": snapshot["repair_attempts"] + 1, **proposal}

    def _repair_start_event(
        self, token: str, lifecycle_id: str, operation_key: str
    ) -> tuple[int, dict[str, Any]] | None:
        owner = self._owner(token)
        event_key = self._component_key(owner, lifecycle_id, "repair_started", operation_key)
        with _authorized_transaction(self._auth, self._state, token) as (conn, bound_owner, _now):
            if owner != bound_owner:
                raise AccessDenied("Access denied.")
            row = conn.execute(
                "SELECT repair_number,details_json FROM product_lifecycle_events "
                "WHERE owner_id=? AND lifecycle_id=? AND operation_key=? AND action='repair_started'",
                (owner, lifecycle_id, event_key),
            ).fetchone()
        if row is None:
            return None
        try:
            details = json.loads(str(row["details_json"]))
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            raise StateStorageError("Stored lifecycle repair event details are invalid.") from exc
        if not isinstance(details, dict) or type(row["repair_number"]) is not int:
            raise StateStorageError("Stored lifecycle repair event is invalid.")
        return int(row["repair_number"]), details

    def apply_repair(
        self,
        token: str,
        lifecycle_id: str,
        *,
        check_id: str,
        confirmed: bool,
        confirmation_sha256: str,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        diff_hash = self._hash(confirmation_sha256, "confirmation_sha256")
        if confirmed is not True:
            raise ProductLifecycleValidationError("Explicit confirmation of the exact repair diff is required.")
        if not isinstance(check_id, str) or not 1 <= len(check_id) <= 80:
            raise ProductLifecycleValidationError("Invalid QA check_id.")
        snapshot = self.get(token, ident, recover=True)
        if not snapshot.get("factory_job_id"):
            raise ProductLifecycleConflict("A repair requires a tested factory lifecycle.")
        repair_event = self._repair_start_event(token, ident, key)
        if repair_event is not None:
            repair_number, persisted_details = repair_event
            source_artifact_sha256 = str(persisted_details.get("source_artifact_sha256") or "")
            if (
                persisted_details.get("factory_job_id") != snapshot["factory_job_id"]
                or not _HASH_RE.fullmatch(source_artifact_sha256)
            ):
                raise ProductLifecycleEvidenceError("The persisted repair event is not bound to this factory package.")
            request_values = {
                "factory_job_id": snapshot["factory_job_id"],
                "repair_number": repair_number,
                "check_id": check_id,
                "diff_sha256": diff_hash,
                "source_artifact_sha256": source_artifact_sha256,
            }
            started = self._advance(
                token, ident, source="TESTED", target="REPAIRING", action="repair_started",
                operation_key=key,
                details=persisted_details,
                request_values=request_values,
                repair_number=repair_number,
            )
            if started["state"] != "REPAIRING":
                # A durable event with this exact idempotency key already reached
                # a later state. Return the committed outcome rather than running
                # the repair twice or consuming another lifecycle number.
                return started
            if (
                persisted_details.get("check_id") != check_id
                or not hmac.compare_digest(str(persisted_details.get("diff_sha256") or ""), diff_hash)
                or repair_number != int(started["repair_attempts"])
            ):
                raise ProductLifecycleConflict("The repair idempotency key was reused with different repair evidence.")
        else:
            if snapshot["state"] != "TESTED":
                raise ProductLifecycleConflict("Only the same durable repair request can resume a REPAIRING lifecycle.")
            if snapshot["repair_attempts"] >= snapshot["max_repair_attempts"]:
                raise ProductLifecycleEvidenceError("The lifecycle repair budget is exhausted.")
            proposal = self._factory.preview_safe_repair(token, snapshot["factory_job_id"], check_id)
            if not hmac.compare_digest(str(proposal.get("confirmation_sha256") or ""), diff_hash):
                raise ProductLifecycleEvidenceError("The repair diff changed; review the current proposal.")
            repair_number = snapshot["repair_attempts"] + 1
            source_artifact_sha256 = str(snapshot.get("artifact_sha256") or "")
            if not _HASH_RE.fullmatch(source_artifact_sha256):
                raise ProductLifecycleEvidenceError("The tested factory package has no valid artifact digest.")
            persisted_details = {
                "factory_job_id": snapshot["factory_job_id"],
                "repair_number": repair_number,
                "check_id": check_id,
                "diff_sha256": diff_hash,
                "source_artifact_sha256": source_artifact_sha256,
            }
            request_values = dict(persisted_details)
            started = self._advance(
                token, ident, source="TESTED", target="REPAIRING", action="repair_started",
                operation_key=key,
                details=persisted_details,
                request_values=request_values,
                repair_number=repair_number,
            )

        current_job = self._factory.get_job(token, started["factory_job_id"])
        current_qa = current_job.get("qa_report") if isinstance(current_job, Mapping) else None
        if not isinstance(current_qa, Mapping):
            raise ProductLifecycleEvidenceError("The factory repair has no durable QA package binding.")
        current_package_sha256 = str(current_qa.get("package_sha256") or "")
        if not _HASH_RE.fullmatch(current_package_sha256):
            raise ProductLifecycleEvidenceError("The factory repair package digest is invalid.")
        if hmac.compare_digest(current_package_sha256, source_artifact_sha256):
            proposal = self._factory.preview_safe_repair(token, started["factory_job_id"], check_id)
            if not hmac.compare_digest(str(proposal.get("confirmation_sha256") or ""), diff_hash):
                raise ProductLifecycleEvidenceError("The durable repair diff no longer matches the package under review.")
            self._factory.apply_safe_repair(
                token,
                started["factory_job_id"],
                check_id=check_id,
                confirmed=True,
                confirmation_sha256=diff_hash,
                repair_number=repair_number,
            )
        else:
            # A process may have committed the factory package update and exited
            # before lifecycle reconciliation. Accept that boundary only when QA
            # history proves this exact numbered repair and verified package.
            history = current_qa.get("repair_history", [])
            matches = [
                item for item in history
                if isinstance(item, Mapping) and item.get("repair_number") == repair_number
            ] if isinstance(history, list) else []
            if len(matches) != 1 or not hmac.compare_digest(
                hashlib.sha256(str(matches[0].get("diff") or "").encode("utf-8")).hexdigest(), diff_hash
            ):
                raise ProductLifecycleEvidenceError("The changed factory package is not proven to be this durable repair.")
            verification = self._factory.verify_package(token, started["factory_job_id"])
            if (
                not verification.get("verified")
                or not hmac.compare_digest(str(verification.get("package_sha256") or ""), current_package_sha256)
            ):
                raise ProductLifecycleEvidenceError("The completed repair package failed integrity verification.")
        self._reconcile_factory(token, ident, self._get_no_recovery(token, ident))
        return self.get(token, ident, recover=False)

    def prepare_preview(self, token: str, lifecycle_id: str, *, operation_key: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        snapshot = self.get(token, ident, recover=True)
        request_values = {
            "artifact_sha256": snapshot.get("artifact_sha256"),
            "revision_id": snapshot.get("revision_id"),
            "revision_hash": snapshot.get("revision_hash"),
        }
        replay = self._replay_if_present(
            token, ident, action="preview_ready", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            return replay
        if snapshot["state"] != "TESTED":
            raise ProductLifecycleTransitionError("Preview readiness requires TESTED state.")
        self._assert_current_revision(token, snapshot)
        latest_test = self._latest_test_event(snapshot)
        if not latest_test or latest_test.get("tests_passed") is not True:
            raise ProductLifecycleEvidenceError("Passing test evidence is required before preview readiness.")
        artifact_hash = str(snapshot.get("artifact_sha256") or "")
        if not _HASH_RE.fullmatch(artifact_hash):
            raise ProductLifecycleEvidenceError("No verified artifact is bound to this lifecycle.")
        if not hmac.compare_digest(str(latest_test.get("artifact_sha256") or ""), artifact_hash):
            raise ProductLifecycleEvidenceError("Passing test evidence is not bound to the current lifecycle artifact.")

        preview_proof: dict[str, Any]
        if snapshot.get("generation_id"):
            current_hash = self._generation_artifact_digest(snapshot["owner_id"], snapshot["generation_id"])
            if not hmac.compare_digest(current_hash, artifact_hash):
                raise ProductLifecycleEvidenceError("Generated artifacts changed after lifecycle testing.")
            preview_result = self._generation_routes().preview(token, snapshot["generation_id"])
            if not isinstance(preview_result, tuple) or len(preview_result) != 3:
                raise ProductLifecycleEvidenceError("The isolated preview did not return a verifiable response.")
            preview_status, _preview_body, preview_headers = preview_result
            if type(preview_status) is not int or preview_status != 200 or not isinstance(preview_headers, Mapping):
                raise ProductLifecycleEvidenceError("The isolated preview did not start successfully.")
            session_id = preview_headers.get("X-Preview-Session")
            isolation = preview_headers.get("X-Preview-Isolation")
            content_security_policy = preview_headers.get("Content-Security-Policy")
            if (
                not isinstance(session_id, str)
                or not re.fullmatch(r"[0-9a-f]{32}", session_id)
                or isolation != "linux-user-net-mount-namespace"
                or not isinstance(content_security_policy, str)
                or "sandbox" not in content_security_policy.casefold()
                or "allow-scripts" in content_security_policy.casefold()
            ):
                raise ProductLifecycleEvidenceError("The preview response is not bound to the required isolated, script-disabled session.")
            preview_proof = {
                "kind": "isolated_generation",
                "session_id": session_id,
                "isolation": isolation,
            }
        elif snapshot.get("factory_job_id"):
            verification = self._factory.verify_package(token, snapshot["factory_job_id"])
            if not verification.get("verified") or not hmac.compare_digest(str(verification.get("package_sha256") or ""), artifact_hash):
                raise ProductLifecycleEvidenceError("The factory package no longer matches lifecycle QA evidence.")
            preview = self._factory.preview_job(token, snapshot["factory_job_id"])
            preview_mode = preview.get("preview_mode") if isinstance(preview, Mapping) else None
            if (
                not isinstance(preview, Mapping)
                or str(preview.get("job_id") or "") != str(snapshot["factory_job_id"])
                or str(preview.get("specification_revision_id") or "") != str(snapshot["revision_id"])
                or not hmac.compare_digest(str(preview.get("specification_revision_hash") or ""), str(snapshot["revision_hash"]))
                or preview_mode not in {
                    "sandboxed_script_free_file_preview",
                    "data_only_no_app_code_execution_no_persistence",
                }
            ):
                raise ProductLifecycleEvidenceError("The factory preview is not bound to the lifecycle revision and verified package.")
            preview_proof = {"kind": "factory_package_preview", "mode": str(preview_mode)}
        else:
            raise ProductLifecycleEvidenceError("No durable generation or factory job is bound to this lifecycle.")

        preview_binding = {
            "owner_id": snapshot["owner_id"],
            "idea_id": snapshot["idea_id"],
            "specification_id": snapshot["specification_id"],
            "revision_id": snapshot["revision_id"],
            "revision_hash": snapshot["revision_hash"],
            "artifact_sha256": artifact_hash,
            "generation_id": snapshot.get("generation_id"),
            "factory_job_id": snapshot.get("factory_job_id"),
            "preview": preview_proof,
        }
        preview_binding_sha256 = hashlib.sha256(self._json(preview_binding).encode("utf-8")).hexdigest()
        return self._advance(
            token, ident, source="TESTED", target="PREVIEW_READY", action="preview_ready",
            operation_key=key,
            details={
                "artifact_sha256": artifact_hash,
                "preview_verified": True,
                "preview_binding": preview_binding,
                "preview_binding_sha256": preview_binding_sha256,
            },
            request_values=request_values,
            revision_binding=(str(snapshot["revision_id"]), str(snapshot["revision_hash"])),
            artifact_binding=artifact_hash,
        )

    @staticmethod
    def _latest_test_event(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
        for event in reversed(snapshot.get("events", [])):
            if isinstance(event, Mapping) and event.get("to_state") == "TESTED":
                details = event.get("details")
                return dict(details) if isinstance(details, Mapping) else None
        return None

    @staticmethod
    def _latest_preview_event(snapshot: Mapping[str, Any]) -> dict[str, Any] | None:
        for event in reversed(snapshot.get("events", [])):
            if isinstance(event, Mapping) and event.get("to_state") == "PREVIEW_READY":
                return dict(event)
        return None

    def _assert_preview_binding(self, snapshot: Mapping[str, Any]) -> None:
        event = self._latest_preview_event(snapshot)
        if event is None:
            raise ProductLifecycleEvidenceError("A persisted preview-ready event is required for release approval.")
        if (
            event.get("revision_id") != snapshot.get("revision_id")
            or not hmac.compare_digest(str(event.get("revision_hash") or ""), str(snapshot.get("revision_hash") or ""))
            or not hmac.compare_digest(str(event.get("artifact_sha256") or ""), str(snapshot.get("artifact_sha256") or ""))
        ):
            raise ProductLifecycleEvidenceError("The preview event is not bound to the current revision and artifact.")
        details = event.get("details")
        binding = details.get("preview_binding") if isinstance(details, Mapping) else None
        binding_digest = details.get("preview_binding_sha256") if isinstance(details, Mapping) else None
        if (
            not isinstance(details, Mapping)
            or details.get("preview_verified") is not True
            or not isinstance(binding, Mapping)
            or not isinstance(binding_digest, str)
            or not _HASH_RE.fullmatch(binding_digest)
        ):
            raise ProductLifecycleEvidenceError("The stored preview binding is missing or invalid.")
        expected_fields = {
            "owner_id": snapshot.get("owner_id"),
            "idea_id": snapshot.get("idea_id"),
            "specification_id": snapshot.get("specification_id"),
            "revision_id": snapshot.get("revision_id"),
            "revision_hash": snapshot.get("revision_hash"),
            "artifact_sha256": snapshot.get("artifact_sha256"),
            "generation_id": snapshot.get("generation_id"),
            "factory_job_id": snapshot.get("factory_job_id"),
        }
        if any(binding.get(key) != value for key, value in expected_fields.items()):
            raise ProductLifecycleEvidenceError("The stored preview binding does not match this lifecycle snapshot.")
        expected_digest = hashlib.sha256(self._json(dict(binding)).encode("utf-8")).hexdigest()
        if not hmac.compare_digest(expected_digest, binding_digest):
            raise ProductLifecycleEvidenceError("The stored preview binding hash does not verify.")
        preview = binding.get("preview")
        if not isinstance(preview, Mapping):
            raise ProductLifecycleEvidenceError("The stored preview response proof is invalid.")
        if snapshot.get("generation_id"):
            if (
                preview.get("kind") != "isolated_generation"
                or not isinstance(preview.get("session_id"), str)
                or not re.fullmatch(r"[0-9a-f]{32}", str(preview.get("session_id")))
                or preview.get("isolation") != "linux-user-net-mount-namespace"
            ):
                raise ProductLifecycleEvidenceError("The stored isolated preview proof is invalid.")
        elif snapshot.get("factory_job_id"):
            if (
                preview.get("kind") != "factory_package_preview"
                or preview.get("mode") not in {
                    "sandboxed_script_free_file_preview",
                    "data_only_no_app_code_execution_no_persistence",
                }
            ):
                raise ProductLifecycleEvidenceError("The stored factory preview proof is invalid.")

    def approve_release(
        self,
        token: str,
        lifecycle_id: str,
        *,
        revision_id: str,
        revision_hash: str,
        artifact_sha256: str,
        confirmed: bool,
        operation_key: str,
    ) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        rev_id = self._id(revision_id, "revision_id")
        rev_hash = self._hash(revision_hash, "revision_hash")
        artifact_hash = self._hash(artifact_sha256, "artifact_sha256")
        key = self._key(operation_key)
        if confirmed is not True:
            raise ProductLifecycleValidationError("Explicit owner release approval is required.")
        snapshot = self.get(token, ident, recover=True)
        approval_details = {
            "revision_id": rev_id,
            "revision_hash": rev_hash,
            "artifact_sha256": artifact_hash,
            "confirmed": True,
        }
        approval_values = dict(approval_details)
        replay = self._replay_if_present(
            token, ident, action="owner_release_approved", operation_key=key,
            request_values=approval_values,
        )
        if replay is not None:
            return replay
        if snapshot["state"] == "OWNER_RELEASE_APPROVED":
            release_event = next(
                (
                    event for event in reversed(snapshot["events"])
                    if event.get("to_state") == "OWNER_RELEASE_APPROVED"
                ),
                None,
            )
            same_snapshot_evidence = (
                snapshot.get("revision_id") == rev_id
                and hmac.compare_digest(str(snapshot.get("revision_hash") or ""), rev_hash)
                and hmac.compare_digest(str(snapshot.get("artifact_sha256") or ""), artifact_hash)
            )
            event_evidence_matches = bool(
                release_event is not None
                and release_event.get("action") == "owner_release_approved"
                and release_event.get("actor_type") == "owner"
                and release_event.get("revision_id") == rev_id
                and hmac.compare_digest(str(release_event.get("revision_hash") or ""), rev_hash)
                and hmac.compare_digest(str(release_event.get("artifact_sha256") or ""), artifact_hash)
            )
            if same_snapshot_evidence and event_evidence_matches:
                # A factory approval can commit its owner audit immediately before
                # a process exits. Reconciliation records the same bound approval
                # under a system key; an exact retry then returns that result.
                return snapshot
            raise ProductLifecycleEvidenceError("The terminal release approval is bound to different evidence.")
        if snapshot["state"] != "PREVIEW_READY":
            raise ProductLifecycleTransitionError("Owner release approval requires PREVIEW_READY state.")
        if (snapshot["revision_id"], snapshot["revision_hash"]) != (rev_id, rev_hash):
            raise ProductLifecycleEvidenceError("Release approval must name the exact lifecycle revision ID and hash.")
        if not hmac.compare_digest(str(snapshot.get("artifact_sha256") or ""), artifact_hash):
            raise ProductLifecycleEvidenceError("Release approval must name the exact previewed artifact SHA-256.")
        self._assert_current_revision(token, snapshot)
        self._assert_preview_binding(snapshot)
        latest_test = self._latest_test_event(snapshot)
        if (
            not latest_test
            or latest_test.get("tests_passed") is not True
            or not hmac.compare_digest(str(latest_test.get("artifact_sha256") or ""), artifact_hash)
        ):
            raise ProductLifecycleEvidenceError("Passing tests bound to the exact artifact are required for release approval.")
        if snapshot.get("generation_id"):
            current_hash = self._generation_artifact_digest(snapshot["owner_id"], snapshot["generation_id"])
            if not hmac.compare_digest(current_hash, artifact_hash):
                raise ProductLifecycleEvidenceError("Generated artifacts changed after preview.")
            with self._state.transaction() as conn:
                row = conn.execute(
                    "SELECT status,verified,revision_id,revision_hash FROM product_generations "
                    "WHERE id=? AND owner_id=?",
                    (snapshot["generation_id"], snapshot["owner_id"]),
                ).fetchone()
            if (
                row is None or str(row["status"]) != "ready" or int(row["verified"]) != 1
                or str(row["revision_id"]) != rev_id
                or not hmac.compare_digest(str(row["revision_hash"]), rev_hash)
            ):
                raise ProductLifecycleEvidenceError("The AI generation is not ready with matching persisted evidence.")
        elif snapshot.get("factory_job_id"):
            verification = self._factory.verify_package(token, snapshot["factory_job_id"])
            if not verification.get("verified") or not hmac.compare_digest(str(verification.get("package_sha256") or ""), artifact_hash):
                raise ProductLifecycleEvidenceError("The factory package failed revision-bound integrity checks.")
            # ProductFactory performs its full QA, package, fit, and revision recheck
            # before its legacy ready_to_sell marker can be set.
            self._factory.approve_job(token, snapshot["factory_job_id"])
            current = self._factory.get_job(token, snapshot["factory_job_id"])
            if str(current.get("stage")) != "ready_to_sell":
                raise ProductLifecycleEvidenceError("The factory release approval was not persisted.")
        else:
            raise ProductLifecycleEvidenceError("No release artifact is bound to this lifecycle.")
        return self._advance(
            token, ident, source="PREVIEW_READY", target="OWNER_RELEASE_APPROVED",
            action="owner_release_approved", operation_key=key,
            details=approval_details,
            request_values=approval_values,
            actor_type="owner",
            revision_binding=(rev_id, rev_hash),
            artifact_binding=artifact_hash,
        )

    # -- terminal actions and recovery helpers -------------------------------

    def reject(self, token: str, lifecycle_id: str, *, reason: str, confirmed: bool, operation_key: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        if confirmed is not True or not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ProductLifecycleValidationError("Explicit rejection confirmation and a 1..500 character reason are required.")
        snapshot = self.get(token, ident, recover=False)
        request_values = {"reason": reason.strip(), "confirmed": True}
        replay = self._replay_if_present(
            token, ident, action="owner_rejected", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            return replay
        return self._advance(
            token, ident, source=snapshot["state"], target="REJECTED", action="owner_rejected",
            operation_key=key, details=request_values,
            request_values=request_values, actor_type="owner",
        )

    def cancel(self, token: str, lifecycle_id: str, *, operation_key: str) -> dict[str, Any]:
        ident = self._id(lifecycle_id, "lifecycle_id")
        key = self._key(operation_key)
        snapshot = self.get(token, ident, recover=False)
        request_values = {
            "generation_id": snapshot.get("generation_id"),
            "factory_job_id": snapshot.get("factory_job_id"),
        }
        replay = self._replay_if_present(
            token, ident, action="owner_cancelled", operation_key=key,
            request_values=request_values,
        )
        if replay is not None:
            return replay
        if snapshot.get("generation_id") and snapshot["state"] not in _TERMINAL_STATES:
            try:
                routes = self._generation_routes()
                routes.cancel(token, snapshot["generation_id"], {}, self._component_key(snapshot["owner_id"], ident, "cancel-generation", key))
            except Exception as exc:
                # Cancellation remains fail-closed; do not advance the lifecycle if
                # the generation queue refused the cancellation request.
                raise ProductLifecycleEvidenceError("The durable generation could not be cancelled safely.") from exc
        return self._advance(
            token, ident, source=snapshot["state"], target="CANCELLED", action="owner_cancelled",
            operation_key=key,
            details=request_values,
            request_values=request_values,
            actor_type="owner",
        )

    def _transition_terminal(
        self,
        token: str,
        lifecycle_id: str,
        target: str,
        action: str,
        details: Mapping[str, Any],
    ) -> dict[str, Any]:
        snapshot = self._get_no_recovery(token, lifecycle_id)
        if snapshot["state"] == target:
            return snapshot
        if snapshot["state"] in _TERMINAL_STATES:
            return snapshot
        return self._advance(
            token, lifecycle_id, source=snapshot["state"], target=target, action=action,
            operation_key=self._system_key(lifecycle_id, action, self._digest(details).hex()),
            details=details, request_values=details, actor_type="system",
            updates=(
                {"failure_code": str(details.get("failure_code") or "")[:64], "failure_detail": str(details.get("failure_detail") or "")[:1000]}
                if target == "FAILED" else None
            ),
        )

    def _fail(self, token: str, lifecycle_id: str, code: str, detail: str) -> dict[str, Any]:
        return self._transition_terminal(
            token, lifecycle_id, "FAILED", "lifecycle_failed",
            {"failure_code": code[:64], "failure_detail": detail[:1000]},
        )

    def run_repair_recovery(self, token: str, lifecycle_id: str) -> dict[str, Any]:
        """Explicitly retry reconciliation after an interrupted factory repair."""
        self.reconcile(token, lifecycle_id)
        return self.get(token, lifecycle_id, recover=False)
