"""Narrow AI-callable tool adapter; human approvals remain out of the tool set."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any, Mapping

from .engine import DevelopmentEngine
from .models import CommandProfile, InputPolicyError
from .policy import (
    normalize_profiles,
    validate_actor_id,
    validate_identifier,
    validate_idempotency_key,
    validate_sha256,
)


_TOOL_SCHEMAS: tuple[dict[str, Any], ...] = (
    {
        "name": "development.create_project",
        "description": "Create an empty project inside the caller's isolated tenant workspace.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "development.inspect_project",
        "description": "List safe project paths and identify blocked symlinks or sensitive metadata.",
        "parameters": {
            "type": "object",
            "properties": {"project_id": {"type": "string", "maxLength": 64}},
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.list_directory",
        "description": "List immediate safe files and directories within an isolated project path.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "path": {"type": "string", "maxLength": 1024},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.read_file",
        "description": "Read one bounded UTF-8 project file and return its compare-and-swap digest.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "path": {"type": "string", "maxLength": 1024},
            },
            "required": ["project_id", "path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.create_file",
        "description": "Create a UTF-8 file. Existing paths cannot be overwritten by this tool.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "path": {"type": "string", "maxLength": 1024},
                "content": {"type": "string", "maxLength": 1048576},
            },
            "required": ["project_id", "path", "content"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.edit_file",
        "description": "Edit a file only if its current SHA-256 matches the digest from a recent read.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "path": {"type": "string", "maxLength": 1024},
                "content": {"type": "string", "maxLength": 1048576},
                "expected_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            },
            "required": ["project_id", "path", "content", "expected_sha256"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.request_file_deletion",
        "description": "Request deletion of a file. Deletion remains blocked until a separate human approves it.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "path": {"type": "string", "maxLength": 1024},
                "expected_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            },
            "required": ["project_id", "path", "expected_sha256"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.submit_build",
        "description": "Queue a no-network sandbox build. Only fixed compile, lint, and unit-test profiles are accepted.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
                "profiles": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["python_compile", "python_lint", "python_tests"]},
                    "minItems": 2,
                    "maxItems": 3,
                    "uniqueItems": True,
                },
            },
            "required": ["project_id", "idempotency_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.get_build",
        "description": "Inspect a tenant-owned build state, bounded redacted output, and compiler/test diagnostics.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.inspect_build_errors",
        "description": "Return compiler/test diagnostics and bounded, redacted output for a tenant-owned build.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.diagnose_build",
        "description": "Return safe worker-produced diagnosis for a failed build without executing suggested fixes.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.cancel_build",
        "description": "Request cancellation of a tenant-owned queued or running build job.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.retry_build",
        "description": "Retry a failed build only when its stored attempt budget permits it.",
        "parameters": {
            "type": "object",
            "properties": {"job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
            "required": ["job_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.rerun_tests",
        "description": "Queue a fresh compile and unit-test run for the current project revision.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
            },
            "required": ["project_id", "idempotency_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.propose_repair",
        "description": "Submit a proposed file repair after a failed build; a distinct human must approve it.",
        "parameters": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                "summary": {"type": "string", "minLength": 1, "maxLength": 1000},
                "changes": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {
                        "type": "object",
                        "properties": {
                            "operation": {"type": "string", "enum": ["create", "edit", "delete"]},
                            "path": {"type": "string", "maxLength": 1024},
                            "content": {"type": ["string", "null"], "maxLength": 1048576},
                            "expected_sha256": {"type": ["string", "null"], "pattern": "^[0-9a-f]{64}$"},
                        },
                        "required": ["operation", "path"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["job_id", "summary", "changes"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.version_history",
        "description": "List recent tenant-owned project versions and generated change summaries.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "development.summarize_changes",
        "description": "Summarize recent audited file changes without returning project source contents.",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": ["project_id"],
            "additionalProperties": False,
        },
    },
)


_SCHEMA_BY_NAME = {schema["name"]: schema for schema in _TOOL_SCHEMAS}
_JOB_ID_RE = re.compile(r"[0-9a-f]{32}\Z")


class DevelopmentToolAdapter:
    """Expose a JSON-schema allow-list while binding tenant identity out-of-band."""

    def __init__(self, engine: DevelopmentEngine) -> None:
        self.engine = engine

    @property
    def schemas(self) -> tuple[dict[str, Any], ...]:
        schemas = deepcopy(_TOOL_SCHEMAS)
        for schema in schemas:
            properties = schema["parameters"].get("properties", {})
            if "content" in properties:
                properties["content"]["maxLength"] = self.engine.limits.max_file_bytes
            if schema["name"] == "development.propose_repair":
                properties["changes"]["maxItems"] = self.engine.limits.max_repair_changes
                properties["changes"]["items"]["properties"]["content"]["maxLength"] = (
                    self.engine.limits.max_file_bytes
                )
        return tuple(schemas)

    @property
    def tool_names(self) -> frozenset[str]:
        return frozenset(_SCHEMA_BY_NAME)

    def validate_arguments(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(name, str) or name not in _SCHEMA_BY_NAME or not isinstance(arguments, Mapping):
            raise InputPolicyError("Development tool is not allow-listed.")
        try:
            args = dict(arguments)
        except (TypeError, ValueError) as exc:
            raise InputPolicyError("Invalid development-tool request.") from exc
        required_optional: dict[str, tuple[set[str], set[str]]] = {
            "development.create_project": (set(), set()),
            "development.inspect_project": ({"project_id"}, set()),
            "development.list_directory": ({"project_id"}, {"path"}),
            "development.read_file": ({"project_id", "path"}, set()),
            "development.create_file": ({"project_id", "path", "content"}, set()),
            "development.edit_file": ({"project_id", "path", "content", "expected_sha256"}, set()),
            "development.request_file_deletion": ({"project_id", "path", "expected_sha256"}, set()),
            "development.submit_build": ({"project_id", "idempotency_key"}, {"profiles"}),
            "development.rerun_tests": ({"project_id", "idempotency_key"}, set()),
            "development.get_build": ({"job_id"}, set()),
            "development.inspect_build_errors": ({"job_id"}, set()),
            "development.diagnose_build": ({"job_id"}, set()),
            "development.cancel_build": ({"job_id"}, set()),
            "development.retry_build": ({"job_id"}, set()),
            "development.propose_repair": ({"job_id", "summary", "changes"}, set()),
            "development.version_history": ({"project_id"}, {"limit"}),
            "development.summarize_changes": ({"project_id"}, {"limit"}),
        }
        required, optional = required_optional[name]
        self._exact(args, required, optional)
        if "project_id" in args:
            args["project_id"] = self._project_id(args)
        for field in ("path",):
            if field in args:
                args[field] = self._text(args, field, 1024)
        if "content" in args:
            args["content"] = self._text(args, "content", self.engine.limits.max_file_bytes)
        if "expected_sha256" in args:
            args["expected_sha256"] = validate_sha256(self._text(args, "expected_sha256", 64), required=True)
        if "idempotency_key" in args:
            args["idempotency_key"] = validate_idempotency_key(
                self._text(args, "idempotency_key", 128)
            )
        if "job_id" in args:
            job_id = self._text(args, "job_id", 32)
            if _JOB_ID_RE.fullmatch(job_id) is None:
                raise InputPolicyError("Invalid build job identifier.")
            args["job_id"] = job_id
        if "summary" in args:
            args["summary"] = self._text(args, "summary", 1000)
        if "profiles" in args:
            profiles = args["profiles"]
            if not isinstance(profiles, list) or any(not isinstance(profile, str) for profile in profiles):
                raise InputPolicyError("Build profiles must be a list of allow-listed names.")
            args["profiles"] = [profile.value for profile in normalize_profiles(profiles)]
        if "changes" in args:
            changes = args["changes"]
            if not isinstance(changes, list):
                raise InputPolicyError("Repair changes must be a list.")
            args["changes"] = [
                {
                    "operation": change.operation,
                    "path": change.path,
                    "content": change.content,
                    "expected_sha256": change.expected_sha256,
                }
                for change in self.engine._normalize_changes(changes)
            ]
        if "limit" in args:
            limit = args["limit"]
            if type(limit) is not int or not 1 <= limit <= 50:
                raise InputPolicyError("Version-history limit is outside the allowed range.")
        return args

    def call(
        self,
        name: str,
        arguments: Mapping[str, Any],
        *,
        tenant_id: str,
        actor_id: str,
    ) -> dict[str, Any]:
        args = self.validate_arguments(name, arguments)
        tenant = validate_identifier(tenant_id, "tenant id")
        actor = validate_actor_id(actor_id)
        if name == "development.create_project":
            self._exact(args, set())
            created = self.engine.create_project(tenant, actor)
            return {"project_id": created["project_id"], "revision": created["revision"]}
        if name == "development.inspect_project":
            self._exact(args, {"project_id"})
            project_id = self._project_id(args)
            return self.engine.inspect_project(tenant, project_id, actor)
        if name == "development.list_directory":
            project_id = self._project_id(args)
            return self.engine.list_directory(tenant, project_id, args.get("path", ""), actor)
        if name == "development.read_file":
            project_id = self._project_id(args)
            return self.engine.read_file(tenant, project_id, self._text(args, "path", 1024), actor)
        if name == "development.create_file":
            self._exact(args, {"project_id", "path", "content"})
            project_id = self._project_id(args)
            return self.engine.create_file(
                tenant,
                project_id,
                self._text(args, "path", 1024),
                self._text(args, "content", self.engine.limits.max_file_bytes),
                actor,
            )
        if name == "development.edit_file":
            self._exact(args, {"project_id", "path", "content", "expected_sha256"})
            project_id = self._project_id(args)
            return self.engine.edit_file(
                tenant,
                project_id,
                self._text(args, "path", 1024),
                self._text(args, "content", self.engine.limits.max_file_bytes),
                self._text(args, "expected_sha256", 64),
                actor,
            )
        if name == "development.request_file_deletion":
            self._exact(args, {"project_id", "path", "expected_sha256"})
            project_id = self._project_id(args)
            return self.engine.request_file_deletion(
                tenant,
                project_id,
                self._text(args, "path", 1024),
                self._text(args, "expected_sha256", 64),
                actor,
            )
        if name == "development.submit_build":
            self._exact(args, {"project_id", "idempotency_key"}, {"profiles"})
            project_id = self._project_id(args)
            profiles = args.get("profiles", [CommandProfile.PYTHON_COMPILE.value, CommandProfile.PYTHON_TESTS.value])
            if not isinstance(profiles, list) or any(not isinstance(profile, str) for profile in profiles):
                raise InputPolicyError("Build profiles must be a list of allow-listed names.")
            return self.engine.submit_build(
                tenant,
                project_id,
                actor,
                idempotency_key=self._text(args, "idempotency_key", 128),
                profiles=profiles,
            )
        if name == "development.get_build":
            self._exact(args, {"job_id"})
            return self.engine.get_build(tenant, self._text(args, "job_id", 32), actor)
        if name in {"development.inspect_build_errors", "development.diagnose_build"}:
            return self.engine.inspect_build_errors(tenant, args["job_id"], actor)
        if name == "development.cancel_build":
            return self.engine.cancel_build(tenant, args["job_id"], actor)
        if name == "development.retry_build":
            return self.engine.retry_build(tenant, args["job_id"], actor)
        if name == "development.rerun_tests":
            return self.engine.rerun_tests(
                tenant,
                args["project_id"],
                actor,
                idempotency_key=args["idempotency_key"],
            )
        if name == "development.propose_repair":
            self._exact(args, {"job_id", "summary", "changes"})
            changes = args.get("changes")
            if not isinstance(changes, list):
                raise InputPolicyError("Repair changes must be a list.")
            summary = self._text(args, "summary", 1000)
            return self.engine.propose_repair(
                tenant,
                self._text(args, "job_id", 32),
                actor,
                changes,
                summary,
            )
        if name == "development.version_history":
            project_id = self._project_id(args)
            limit = args.get("limit", 25)
            return {"versions": self.engine.version_history(tenant, project_id, limit=limit, actor_id=actor)}
        if name == "development.summarize_changes":
            return self.engine.summarize_changes(
                tenant,
                args["project_id"],
                limit=args.get("limit", 10),
                actor_id=actor,
            )
        raise InputPolicyError("Development tool is not allow-listed.")

    @staticmethod
    def _project_id(arguments: Mapping[str, Any]) -> str:
        return validate_identifier(DevelopmentToolAdapter._text(arguments, "project_id", 64), "project id")

    @staticmethod
    def _exact(arguments: Mapping[str, Any], required: set[str], optional: set[str] | None = None) -> None:
        allowed = required | (optional or set())
        if not required.issubset(arguments) or set(arguments) - allowed:
            raise InputPolicyError("Development tool arguments do not match the approved schema.")

    @staticmethod
    def _text(arguments: Mapping[str, Any], name: str, maximum: int) -> str:
        value = arguments.get(name)
        if not isinstance(value, str) or len(value) > maximum:
            raise InputPolicyError(f"Invalid {name} value.")
        return value
