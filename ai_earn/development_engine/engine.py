"""Application-facing controlled tools and job lifecycle for project development."""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import stat
from typing import Any, Mapping, Sequence
import zipfile

from .models import (
    ApprovalRequiredError,
    BuildJobState,
    CommandProfile,
    ExecutionLimits,
    InputPolicyError,
    InvalidTransitionError,
    WorkspaceFileChange,
    WorkspaceSecurityError,
)
from .policy import (
    normalize_profiles,
    validate_actor_id,
    validate_identifier,
    validate_idempotency_key,
    validate_sha256,
)
from .secret_scan import contains_secret_material
from .store import DevelopmentStore
from .workspace import (
    WorkspaceManager,
    WorkspaceSnapshot,
    _is_sensitive_path,
    normalize_project_path,
)


class DevelopmentEngine:
    """Tenant-scoped project files, build jobs, repair approvals, and audit history.

    The API layer must supply tenant and actor identities from authenticated
    server-side context; never accept those identities from model-generated args.
    Build execution is intentionally delegated to ``DevelopmentWorker``.
    """

    def __init__(
        self,
        workspace_root: str | Path,
        database_path: str | Path,
        *,
        limits: ExecutionLimits | None = None,
        max_versions_per_project: int = 50,
    ) -> None:
        self.limits = limits or ExecutionLimits()
        self.workspace = WorkspaceManager(workspace_root, limits=self.limits)
        metadata_path = Path(database_path).expanduser()
        if not metadata_path.is_absolute():
            self.workspace.close()
            raise InputPolicyError("Development-engine database path must be absolute.")
        resolved_metadata = metadata_path.resolve(strict=False)
        try:
            if resolved_metadata.is_relative_to(self.workspace.root):
                self.workspace.close()
                raise InputPolicyError("Job metadata must be stored outside project workspaces.")
        except AttributeError:  # pragma: no cover - Python 3.11+ has is_relative_to
            if str(resolved_metadata).startswith(str(self.workspace.root) + "/"):
                self.workspace.close()
                raise InputPolicyError("Job metadata must be stored outside project workspaces.")
        self.store = DevelopmentStore(metadata_path, max_versions_per_project=max_versions_per_project)

    def create_project(
        self,
        tenant_id: str,
        actor_id: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        project_id = secrets.token_hex(16) if project_id is None else validate_identifier(project_id, "project id")
        with self.workspace.project(tenant_id, project_id, create=True) as project:
            if not project.created:
                raise InputPolicyError("Project already exists.")
            snapshot = project.snapshot()
            try:
                revision = self.store.register_project(
                    tenant_id,
                    project_id,
                    actor_id,
                    snapshot.manifest,
                    _encode_snapshot(snapshot.files),
                )
            except Exception:
                project.remove_if_new_and_empty()
                raise
        return {"tenant_id": tenant_id, "project_id": project_id, "revision": revision}

    def inspect_project(self, tenant_id: str, project_id: str, actor_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        with self.workspace.project(tenant_id, project_id) as project:
            safe_snapshot = project.snapshot(fail_on_symlink=False, reject_secrets=False)
            revision = self._verify_snapshot(tenant_id, project_id, safe_snapshot)
            entries = project.inspect_tree()
        self.store.audit(
            tenant_id,
            project_id,
            actor_id,
            "project_inspected",
            details={"entry_count": len(entries), "revision": revision},
        )
        return {"project_id": project_id, "revision": revision, "entries": entries}

    def list_directory(
        self,
        tenant_id: str,
        project_id: str,
        path: str,
        actor_id: str,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        normalized = "" if path == "" else normalize_project_path(path)
        if normalized and _is_sensitive_path(normalized):
            raise WorkspaceSecurityError("Sensitive paths cannot be listed through AI tools.")
        with self.workspace.project(tenant_id, project_id) as project:
            safe_snapshot = project.snapshot(fail_on_symlink=False, reject_secrets=False)
            revision = self._verify_snapshot(tenant_id, project_id, safe_snapshot)
            tree = project.inspect_tree()
        if normalized:
            directory = next((entry for entry in tree if entry.get("path") == normalized), None)
            if directory is None or directory.get("kind") != "directory":
                raise InputPolicyError("The requested project path is not a readable directory.")
        prefix = f"{normalized}/" if normalized else ""
        children = [
            entry
            for entry in tree
            if str(entry.get("path", "")).startswith(prefix)
            and "/" not in str(entry.get("path", ""))[len(prefix) :]
        ]
        self.store.audit(
            tenant_id,
            project_id,
            actor_id,
            "directory_listed",
            details={"path": normalized, "entry_count": len(children), "revision": revision},
        )
        return {"project_id": project_id, "path": normalized, "revision": revision, "entries": children}

    def read_file(self, tenant_id: str, project_id: str, path: str, actor_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        with self.workspace.project(tenant_id, project_id) as project:
            snapshot = project.snapshot()
            revision = self._verify_snapshot(tenant_id, project_id, snapshot)
            result = project.read_file(path)
        self.store.audit(
            tenant_id,
            project_id,
            actor_id,
            "file_read",
            details={"path": result.path, "sha256": result.sha256, "revision": revision},
        )
        return asdict(result) | {"revision": revision}

    def create_file(
        self,
        tenant_id: str,
        project_id: str,
        path: str,
        content: str,
        actor_id: str,
    ) -> dict[str, Any]:
        change = WorkspaceFileChange("create", path, content=content)
        return self._apply_workspace_changes(tenant_id, project_id, actor_id, [change], "AI created file.")

    def edit_file(
        self,
        tenant_id: str,
        project_id: str,
        path: str,
        content: str,
        expected_sha256: str,
        actor_id: str,
    ) -> dict[str, Any]:
        change = WorkspaceFileChange(
            "edit",
            path,
            content=content,
            expected_sha256=expected_sha256,
        )
        return self._apply_workspace_changes(tenant_id, project_id, actor_id, [change], "AI edited file.")

    def _apply_workspace_changes(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        changes: Sequence[WorkspaceFileChange],
        description: str,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        with self.workspace.project(tenant_id, project_id) as project:
            before = project.snapshot()
            revision = self._verify_snapshot(tenant_id, project_id, before)
            after = project.apply_changes(changes)
            summary = _change_summary(before, after, revision + 1, description)
            try:
                new_revision = self.store.save_version(
                    tenant_id,
                    project_id,
                    actor_id,
                    expected_revision=revision,
                    manifest=after.manifest,
                    snapshot=_encode_snapshot(after.files),
                    summary=summary,
                )
            except Exception:
                project.restore_snapshot(before.files)
                raise
        return summary | {"revision": new_revision}

    def request_file_deletion(
        self,
        tenant_id: str,
        project_id: str,
        path: str,
        expected_sha256: str,
        actor_id: str,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        normalized = normalize_project_path(path)
        if _is_sensitive_path(normalized):
            raise WorkspaceSecurityError("Sensitive and metadata paths cannot be deleted through AI tools.")
        expected = validate_sha256(expected_sha256, required=True)
        change = WorkspaceFileChange("delete", normalized, expected_sha256=expected)
        with self.workspace.project(tenant_id, project_id) as project:
            current = project.snapshot()
            revision = self._verify_snapshot(tenant_id, project_id, current)
            _validate_change_set(current, [change], self.limits)
            proposal = self.store.request_delete(
                tenant_id,
                project_id,
                actor_id,
                _change_dict(change),
                expected_revision=revision,
            )
        return proposal

    def submit_build(
        self,
        tenant_id: str,
        project_id: str,
        actor_id: str,
        *,
        idempotency_key: str,
        profiles: Sequence[str | CommandProfile] = (
            CommandProfile.PYTHON_COMPILE,
            CommandProfile.PYTHON_TESTS,
        ),
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        actor_id = validate_actor_id(actor_id)
        key = validate_idempotency_key(idempotency_key)
        selected_profiles = normalize_profiles(profiles)
        payload = {
            "project_id": project_id,
            "profiles": [profile.value for profile in selected_profiles],
            "workspace_revision": self.store.project_revision(tenant_id, project_id),
        }
        request_hash = hashlib.sha256(
            json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
        ).hexdigest()
        with self.workspace.project(tenant_id, project_id) as project:
            snapshot = project.snapshot()
            revision = self._verify_snapshot(tenant_id, project_id, snapshot)
            payload["workspace_revision"] = revision
            request_hash = hashlib.sha256(
                json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode("utf-8")
            ).hexdigest()
            return self.store.create_job(
                tenant_id,
                project_id,
                actor_id,
                key,
                request_hash,
                [profile.value for profile in selected_profiles],
                max_attempts=max_attempts,
            )

    def get_build(self, tenant_id: str, job_id: str, actor_id: str | None = None) -> dict[str, Any]:
        job = self.store.get_job(tenant_id, job_id)
        if actor_id is not None:
            self.store.audit(
                tenant_id,
                job["project_id"],
                actor_id,
                "build_inspected",
                resource_id=job_id,
                details={"state": job["state"]},
            )
        return job

    def build_events(self, tenant_id: str, job_id: str) -> list[dict[str, Any]]:
        return self.store.job_events(tenant_id, job_id)

    def inspect_build_errors(
        self,
        tenant_id: str,
        job_id: str,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        job = self.get_build(tenant_id, job_id, actor_id)
        result = job["result"] if isinstance(job["result"], dict) else {}
        steps = result.get("steps", []) if isinstance(result, dict) else []
        if not isinstance(steps, list):
            steps = []
        safe_steps = [
            {
                "profile": step.get("profile"),
                "exit_code": step.get("exit_code"),
                "output": step.get("output", ""),
                "timed_out": bool(step.get("timed_out", False)),
                "resource_exhausted": bool(step.get("resource_exhausted", False)),
                "infrastructure_error": bool(step.get("infrastructure_error", False)),
            }
            for step in steps
            if isinstance(step, dict)
        ]
        return {
            "job_id": job["id"],
            "project_id": job["project_id"],
            "state": job["state"],
            "error_code": job["error_code"],
            "diagnostics": job["diagnostics"],
            "steps": safe_steps,
        }

    def summarize_changes(
        self,
        tenant_id: str,
        project_id: str,
        *,
        limit: int = 10,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        versions = self.version_history(tenant_id, project_id, limit=limit, actor_id=actor_id)
        return {
            "project_id": validate_identifier(project_id, "project id"),
            "latest_revision": versions[0]["revision"] if versions else None,
            "changes": [
                {"revision": item["revision"], "created_at": item["created_at"], "summary": item["summary"]}
                for item in versions
            ],
        }

    def rerun_tests(self, tenant_id: str, project_id: str, actor_id: str, *, idempotency_key: str) -> dict[str, Any]:
        """Queue a fresh fixed compile-and-unit-test run for the current revision."""
        return self.submit_build(
            tenant_id,
            project_id,
            actor_id,
            idempotency_key=idempotency_key,
            profiles=(CommandProfile.PYTHON_COMPILE, CommandProfile.PYTHON_TESTS),
        )

    def cancel_build(self, tenant_id: str, job_id: str, actor_id: str) -> dict[str, Any]:
        """Request cancellation; the isolated worker terminates its matching container."""
        return self.store.request_cancel(tenant_id, job_id, actor_id)

    def retry_build(self, tenant_id: str, job_id: str, actor_id: str) -> dict[str, Any]:
        return self.store.retry_failed(tenant_id, job_id, actor_id)

    def propose_repair(
        self,
        tenant_id: str,
        job_id: str,
        actor_id: str,
        changes: Sequence[WorkspaceFileChange | Mapping[str, Any]],
        summary: str,
    ) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        job = self.store.get_job(tenant_id, job_id)
        if job["state"] != BuildJobState.REPAIR_REQUIRED.value:
            raise InvalidTransitionError("Repair proposals require a repair_required job.")
        if (
            not isinstance(summary, str)
            or not 1 <= len(summary) <= 1000
            or any(ord(c) < 32 for c in summary)
        ):
            raise InputPolicyError("Repair summary is invalid.")
        if contains_secret_material(summary):
            raise WorkspaceSecurityError("Credential-like content cannot be stored in a repair summary.")
        normalized = self._normalize_changes(changes)
        if not 1 <= len(normalized) <= self.limits.max_repair_changes:
            raise InputPolicyError("Repair change set exceeds the configured bound.")
        with self.workspace.project(tenant_id, job["project_id"]) as project:
            snapshot = project.snapshot()
            revision = self._verify_snapshot(tenant_id, job["project_id"], snapshot)
            if revision != job["workspace_revision"]:
                raise InvalidTransitionError("Workspace changed since the failed build; queue a fresh build.")
            _validate_change_set(snapshot, normalized, self.limits)
            return self.store.propose_repair(
                tenant_id,
                job["project_id"],
                job_id,
                actor_id,
                [_change_dict(change) for change in normalized],
                summary,
                expected_revision=revision,
            )

    def list_proposals(self, tenant_id: str, actor_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        proposals = self.store.list_proposals(tenant_id, limit=limit)
        for proposal in proposals:
            self.store.audit(
                tenant_id,
                proposal["project_id"],
                actor_id,
                "proposal_history_read",
                resource_id=proposal["id"],
                details={"proposal_type": proposal["proposal_type"], "status": proposal["effective_status"]},
            )
        return proposals

    def get_proposal(self, tenant_id: str, proposal_id: str, actor_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        proposal = self.store.get_proposal(tenant_id, proposal_id)
        self.store.audit(
            tenant_id,
            proposal["project_id"],
            actor_id,
            "proposal_inspected",
            resource_id=proposal_id,
            details={"proposal_type": proposal["proposal_type"], "status": proposal["effective_status"]},
        )
        return proposal

    def approve_proposal(
        self,
        tenant_id: str,
        proposal_id: str,
        approver_id: str,
    ) -> dict[str, Any]:
        """Apply a proposal only from a separately authenticated human-approval route.

        This method is intentionally absent from the AI tool adapter. The caller
        must bind ``approver_id`` to a verified human session and enforce its role.
        """
        tenant_id = validate_identifier(tenant_id, "tenant id")
        approver_id = validate_actor_id(approver_id)
        proposal = self.store.get_proposal(tenant_id, proposal_id)
        if proposal["effective_status"] != "pending":
            raise InvalidTransitionError("Proposal is no longer pending approval or has expired.")
        if proposal["created_by"] == approver_id:
            raise ApprovalRequiredError("A second, distinct approver is required.")
        changes = self._normalize_changes(proposal["changes"])
        with self.workspace.project(tenant_id, proposal["project_id"]) as project:
            before = project.snapshot()
            revision = self._verify_snapshot(tenant_id, proposal["project_id"], before)
            if revision != proposal["workspace_revision"]:
                raise InvalidTransitionError("Workspace changed after the proposal; create a new proposal.")
            _validate_change_set(before, changes, self.limits)
            after = project.apply_changes(changes)
            change_summary = _change_summary(before, after, revision + 1, proposal["summary"])
            try:
                approved, new_revision, job = self.store.approve_proposal(
                    tenant_id,
                    proposal_id,
                    approver_id,
                    expected_revision=revision,
                    manifest=after.manifest,
                    snapshot=_encode_snapshot(after.files),
                    change_summary=change_summary,
                )
            except Exception:
                project.restore_snapshot(before.files)
                raise
        return {
            "proposal": approved,
            "revision": new_revision,
            "job": job,
            "change_summary": change_summary,
        }

    def reject_proposal(self, tenant_id: str, proposal_id: str, approver_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        approver_id = validate_actor_id(approver_id)
        self.store.get_proposal(tenant_id, proposal_id)
        return self.store.reject_proposal(tenant_id, proposal_id, approver_id)

    def revoke_proposal(self, tenant_id: str, proposal_id: str, actor_id: str) -> dict[str, Any]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        actor_id = validate_actor_id(actor_id)
        return self.store.revoke_proposal(tenant_id, proposal_id, actor_id)

    def version_history(
        self,
        tenant_id: str,
        project_id: str,
        *,
        limit: int = 50,
        actor_id: str | None = None,
    ) -> list[dict[str, Any]]:
        versions = self.store.version_history(tenant_id, project_id, limit=limit)
        if actor_id is not None:
            self.store.audit(
                tenant_id,
                project_id,
                actor_id,
                "version_history_read",
                details={"limit": limit, "count": len(versions)},
            )
        return versions

    def audit_history(self, tenant_id: str, project_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        return self.store.audit_history(tenant_id, project_id, limit=limit)

    def emergency_stop(self, actor_id: str) -> None:
        self.store.set_emergency_stop(actor_id, True)

    def resume_workers(self, actor_id: str) -> None:
        self.store.set_emergency_stop(actor_id, False)

    def _verify_snapshot(self, tenant_id: str, project_id: str, snapshot: WorkspaceSnapshot) -> int:
        revision = self.store.project_revision(tenant_id, project_id)
        expected_manifest = self.store.latest_manifest(tenant_id, project_id)
        if snapshot.manifest != expected_manifest:
            raise WorkspaceSecurityError("Project files changed outside the audited development tools.")
        return revision

    def _normalize_changes(
        self, changes: Sequence[WorkspaceFileChange | Mapping[str, Any]]
    ) -> list[WorkspaceFileChange]:
        if isinstance(changes, (str, bytes)) or not isinstance(changes, Sequence):
            raise InputPolicyError("Changes must be a list of bounded file operations.")
        if not changes or len(changes) > self.limits.max_repair_changes:
            raise InputPolicyError("Change set is empty or exceeds the configured bound.")
        output: list[WorkspaceFileChange] = []
        total_content_bytes = 0
        for change in changes:
            operation: Any
            path: Any
            content: Any
            expected: Any
            if isinstance(change, WorkspaceFileChange):
                operation, path, content, expected = (
                    change.operation,
                    change.path,
                    change.content,
                    change.expected_sha256,
                )
            elif isinstance(change, Mapping):
                if set(change) - {"operation", "path", "content", "expected_sha256"}:
                    raise InputPolicyError("Unsupported repair fields were supplied.")
                operation = change.get("operation")
                path = change.get("path")
                content = change.get("content")
                expected = change.get("expected_sha256")
            else:
                raise InputPolicyError("Each file operation must be an object.")
            if not isinstance(operation, str) or operation not in {"create", "edit", "delete"}:
                raise InputPolicyError("Unsupported repair operation.")
            if not isinstance(path, str):
                raise InputPolicyError("Repair path must be text.")
            normalized_path = normalize_project_path(path)
            if _is_sensitive_path(normalized_path):
                raise WorkspaceSecurityError("Sensitive and metadata paths cannot be changed by AI tools.")
            expected_digest = validate_sha256(expected, required=operation in {"edit", "delete"})
            if operation == "create" and expected_digest is not None:
                raise InputPolicyError("Create operations must not include an expected digest.")
            if operation == "delete":
                if content is not None:
                    raise InputPolicyError("Delete operations cannot include replacement content.")
            elif not isinstance(content, str):
                raise InputPolicyError("Create and edit operations require text content.")
            else:
                try:
                    encoded_content = content.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise InputPolicyError("Repair content must be valid UTF-8 text.") from exc
                if len(encoded_content) > self.limits.max_file_bytes:
                    raise InputPolicyError("Repair file exceeds the per-file size limit.")
                total_content_bytes += len(encoded_content)
                if total_content_bytes > self.limits.max_repair_bytes:
                    raise InputPolicyError("Repair content exceeds the aggregate proposal size limit.")
            if operation != "delete" and isinstance(content, str) and contains_secret_material(content):
                raise WorkspaceSecurityError("Credential-like content cannot be submitted as an AI repair.")
            output.append(
                WorkspaceFileChange(
                    operation,
                    normalized_path,
                    content=content,
                    expected_sha256=expected_digest,
                )
            )
        if len({change.path for change in output}) != len(output):
            raise InputPolicyError("A change set cannot mention the same path twice.")
        return output

    def close(self) -> None:
        self.workspace.close()


def _change_dict(change: WorkspaceFileChange) -> dict[str, Any]:
    return {
        "operation": change.operation,
        "path": normalize_project_path(change.path),
        "content": change.content,
        "expected_sha256": change.expected_sha256,
    }


def _validate_change_set(
    before: WorkspaceSnapshot,
    changes: Sequence[WorkspaceFileChange],
    limits: ExecutionLimits,
) -> None:
    current = before.files
    future = dict(current)
    seen: set[str] = set()
    for change in changes:
        path = normalize_project_path(change.path)
        if _is_sensitive_path(path) or path in seen:
            raise WorkspaceSecurityError("Sensitive paths and duplicate change targets are rejected.")
        seen.add(path)
        previous = current.get(path)
        if change.operation == "create":
            if previous is not None or change.expected_sha256 is not None or not isinstance(change.content, str):
                raise InputPolicyError("Create proposal does not match the current workspace.")
            content = _text_bytes(change.content)
            future[path] = content
        elif change.operation == "edit":
            expected = validate_sha256(change.expected_sha256, required=True)
            if previous is None or not hmac.compare_digest(hashlib.sha256(previous).hexdigest(), expected or ""):
                raise InvalidTransitionError("Repair proposal is based on stale file contents.")
            if not isinstance(change.content, str):
                raise InputPolicyError("Edit proposal must contain UTF-8 text.")
            content = _text_bytes(change.content)
            future[path] = content
        elif change.operation == "delete":
            expected = validate_sha256(change.expected_sha256, required=True)
            if previous is None or change.content is not None:
                raise InputPolicyError("Delete proposal does not match an existing file.")
            if not hmac.compare_digest(hashlib.sha256(previous).hexdigest(), expected or ""):
                raise InvalidTransitionError("Delete proposal is based on stale file contents.")
            del future[path]
        else:
            raise InputPolicyError("Unsupported workspace operation.")
        if change.content is not None and contains_secret_material(change.content):
            raise WorkspaceSecurityError("Credential-like content cannot be stored in AI-authored files.")
    if len(future) > limits.max_files or sum(map(len, future.values())) > limits.max_workspace_bytes:
        raise WorkspaceSecurityError("Repair would exceed the workspace resource limits.")
    if any(len(content) > limits.max_file_bytes for content in future.values()):
        raise WorkspaceSecurityError("Repair would exceed the per-file resource limit.")


def _text_bytes(value: str) -> bytes:
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InputPolicyError("Workspace text must be valid UTF-8.") from exc


def _encode_snapshot(files: Mapping[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path, content in sorted(files.items()):
            relative = normalize_project_path(path)
            if _is_sensitive_path(relative):
                raise WorkspaceSecurityError("Sensitive files cannot be saved to version history.")
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(info, content)
    return output.getvalue()


def _change_summary(
    before: WorkspaceSnapshot,
    after: WorkspaceSnapshot,
    revision: int,
    description: str,
) -> dict[str, Any]:
    before_paths = set(before.manifest)
    after_paths = set(after.manifest)
    added = sorted(after_paths - before_paths)
    deleted = sorted(before_paths - after_paths)
    modified = sorted(
        path
        for path in before_paths & after_paths
        if before.manifest[path]["sha256"] != after.manifest[path]["sha256"]
    )
    return {
        "revision": revision,
        "summary": description[:1000],
        "added": added,
        "modified": modified,
        "deleted": deleted,
        "file_count": len(after.files),
        "total_bytes": after.total_bytes,
    }
