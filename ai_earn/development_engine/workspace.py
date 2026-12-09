"""Tenant-scoped workspaces using POSIX dir-fd operations and no-follow opens.

The engine deliberately fails closed on platforms without the filesystem
primitives needed to defend against symlink races. Production build execution
is Linux/container-only; callers must never point this root at application data.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import errno
import hashlib
import hmac
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
from typing import Iterator, Mapping, Sequence

from .models import ExecutionLimits, InputPolicyError, ProjectNotFoundError, WorkspaceSecurityError, WorkspaceFileChange
from .policy import validate_identifier, validate_sha256
from .secret_scan import contains_secret_material

try:  # Windows imports the package, but the engine refuses to run without openat/flock.
    import fcntl
except ImportError:  # pragma: no cover - exercised on Windows CI
    fcntl = None  # type: ignore[assignment]


_ID_RE = re.compile(r"[0-9a-f]{32}\Z")
_SANDBOX_DIR_RE = re.compile(r"([0-9a-f]{32})-([1-9][0-9]{0,2})-[A-Za-z0-9_-]+\Z")
_SENSITIVE_NAMES = frozenset(
    {
        ".git",
        ".ssh",
        ".aws",
        ".azure",
        ".gnupg",
        ".docker",
        ".kube",
        ".terraform",
        ".config",
        "secrets",
        ".secrets",
        "credentials",
        "credentials.json",
        "service-account.json",
        "terraform.tfstate",
        ".pgpass",
        ".vault-token",
        "id_rsa",
        "id_ed25519",
        "known_hosts",
    }
)
_SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")


@dataclass(frozen=True)
class WorkspaceSnapshot:
    files: dict[str, bytes]
    manifest: dict[str, dict[str, object]]

    @property
    def total_bytes(self) -> int:
        return sum(len(value) for value in self.files.values())


@dataclass(frozen=True)
class FileRead:
    path: str
    content: str
    sha256: str
    size_bytes: int


class WorkspaceManager:
    """Manage projects under a private root; no caller-supplied absolute paths."""

    def __init__(self, root: str | Path, *, limits: ExecutionLimits | None = None) -> None:
        if os.name != "posix" or fcntl is None or not hasattr(os, "O_NOFOLLOW"):
            raise WorkspaceSecurityError("The isolated workspace requires POSIX no-follow filesystem support.")
        configured_root = Path(root).expanduser()
        if not configured_root.is_absolute():
            raise WorkspaceSecurityError("Workspace root must be an absolute operator-controlled path.")
        configured_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if configured_root.is_symlink() or not configured_root.is_dir():
            raise WorkspaceSecurityError("Workspace root must be a real directory, not a symlink.")
        self.root = configured_root.resolve(strict=True)
        os.chmod(self.root, 0o700)
        self.limits = limits or ExecutionLimits()
        directory_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        self._root_fd = os.open(self.root, directory_flags)
        try:
            self._tenants_fd = self._ensure_directory(self._root_fd, "tenants")
            self._locks_fd = self._ensure_directory(self._root_fd, "locks")
            self._sandboxes_fd = self._ensure_directory(self._root_fd, "sandboxes")
        except Exception:
            os.close(self._root_fd)
            raise
        self.sandbox_root = self.root / "sandboxes"

    def close(self) -> None:
        for descriptor in (self._tenants_fd, self._locks_fd, self._sandboxes_fd, self._root_fd):
            try:
                os.close(descriptor)
            except OSError:
                pass

    def _ensure_directory(self, parent_fd: int, name: str) -> int:
        try:
            os.mkdir(name, mode=0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        return self._open_directory(parent_fd, name)

    @staticmethod
    def _open_directory(parent_fd: int, name: str) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        try:
            descriptor = os.open(name, flags, dir_fd=parent_fd)
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                raise WorkspaceSecurityError("A symlink or non-directory blocked workspace access.") from exc
            raise
        if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            raise WorkspaceSecurityError("Workspace path component is not a directory.")
        return descriptor

    @contextmanager
    def project(self, tenant_id: str, project_id: str, *, create: bool = False) -> Iterator["ProjectWorkspace"]:
        tenant_id = validate_identifier(tenant_id, "tenant id")
        project_id = validate_identifier(project_id, "project id")
        lock_name = f"{tenant_id}.{project_id}.lock"
        lock_flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        lock_fd = os.open(lock_name, lock_flags, 0o600, dir_fd=self._locks_fd)
        tenant_fd: int | None = None
        project_fd: int | None = None
        try:
            assert fcntl is not None
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            try:
                tenant_fd = self._open_directory(self._tenants_fd, tenant_id)
            except FileNotFoundError:
                if not create:
                    raise
                tenant_fd = self._ensure_directory(self._tenants_fd, tenant_id)
            created = False
            if create:
                try:
                    os.mkdir(project_id, mode=0o700, dir_fd=tenant_fd)
                    created = True
                except FileExistsError:
                    pass
            project_fd = self._open_directory(tenant_fd, project_id)
            yield ProjectWorkspace(self, tenant_id, project_id, project_fd, created=created)
        except FileNotFoundError as exc:
            raise ProjectNotFoundError("Project not found.") from exc
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                raise WorkspaceSecurityError("A symlink or non-directory blocked workspace access.") from exc
            raise
        finally:
            if project_fd is not None:
                os.close(project_fd)
            if tenant_fd is not None:
                os.close(tenant_fd)
            if fcntl is not None:
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(lock_fd)

    def create_project(self, tenant_id: str, project_id: str) -> None:
        with self.project(tenant_id, project_id, create=True) as workspace:
            if not workspace.created:
                raise InputPolicyError("Project already exists.")

    def create_sandbox_copy(
        self,
        job_id: str,
        attempt: int,
        files: Mapping[str, bytes],
    ) -> Path:
        if not isinstance(job_id, str) or _ID_RE.fullmatch(job_id) is None:
            raise InputPolicyError("Invalid build job identifier.")
        if type(attempt) is not int or not 1 <= attempt <= 100:
            raise InputPolicyError("Invalid build attempt.")
        if len(files) > self.limits.max_files:
            raise WorkspaceSecurityError("Workspace file-count limit exceeded.")
        total = 0
        normalized: list[tuple[str, bytes]] = []
        for name, content in files.items():
            relative = normalize_project_path(name)
            _reject_sensitive_path(relative)
            if not isinstance(content, bytes) or len(content) > self.limits.max_file_bytes:
                raise WorkspaceSecurityError("Sandbox snapshot contains an invalid or oversized file.")
            if contains_secret_material(content.decode("utf-8", errors="ignore")):
                raise WorkspaceSecurityError("Credential-like material cannot enter a build container.")
            total += len(content)
            normalized.append((relative, content))
        if total > self.limits.max_workspace_bytes:
            raise WorkspaceSecurityError("Workspace size limit exceeded.")
        sandbox_dir = Path(
            tempfile.mkdtemp(prefix=f"{job_id}-{attempt}-", dir=self.sandbox_root)
        )
        # The private workspace root protects these disposable files from host
        # users; world-readable/writable modes inside the bind mount let Docker's
        # non-root UID (including rootless/user-namespace mappings) access them.
        # No production files are copied, and the build container only sees this
        # single disposable directory.
        os.chmod(sandbox_dir, 0o777)
        try:
            for relative, content in normalized:
                target = sandbox_dir.joinpath(*PurePosixPath(relative).parts)
                target.parent.mkdir(mode=0o777, parents=True, exist_ok=True)
                os.chmod(target.parent, 0o777)
                target.write_bytes(content)
                os.chmod(target, 0o666)
            return sandbox_dir
        except Exception:
            shutil.rmtree(sandbox_dir, ignore_errors=True)
            raise

    def sandbox_attempt_copies(self) -> list[tuple[str, int, Path]]:
        """Return direct, real sandbox directories named by this engine's job scheme."""
        copies: list[tuple[str, int, Path]] = []
        try:
            with os.scandir(self._sandboxes_fd) as iterator:
                for entry in iterator:
                    match = _SANDBOX_DIR_RE.fullmatch(entry.name)
                    if match is None or not entry.is_dir(follow_symlinks=False):
                        continue
                    copies.append((match.group(1), int(match.group(2)), self.sandbox_root / entry.name))
        except OSError as exc:
            raise WorkspaceSecurityError("Sandbox workspace cleanup could not inspect its root.") from exc
        return copies

    def remove_sandbox_copy(self, sandbox_dir: str | Path) -> None:
        path = Path(sandbox_dir)
        if path.parent.resolve(strict=True) != self.sandbox_root.resolve(strict=True):
            raise WorkspaceSecurityError("Refusing to remove a directory outside the sandbox root.")
        if path.is_symlink():
            raise WorkspaceSecurityError("Refusing to remove a sandbox symlink.")
        shutil.rmtree(path, ignore_errors=True)


class ProjectWorkspace:
    """One locked project view. Keep this object inside its context manager."""

    def __init__(
        self,
        manager: WorkspaceManager,
        tenant_id: str,
        project_id: str,
        project_fd: int,
        *,
        created: bool,
    ) -> None:
        self.manager = manager
        self.tenant_id = tenant_id
        self.project_id = project_id
        self._project_fd = project_fd
        self.created = created

    def remove_if_new_and_empty(self) -> None:
        """Roll back a just-created empty directory after metadata registration fails."""
        if not self.created or os.listdir(self._project_fd):
            return
        tenant_fd = WorkspaceManager._open_directory(self.manager._tenants_fd, self.tenant_id)
        try:
            current = os.stat(self.project_id, dir_fd=tenant_fd, follow_symlinks=False)
            opened = os.fstat(self._project_fd)
            if (current.st_dev, current.st_ino) != (opened.st_dev, opened.st_ino):
                raise WorkspaceSecurityError("Project directory changed during rollback.")
            os.rmdir(self.project_id, dir_fd=tenant_fd)
        except FileNotFoundError:
            return
        finally:
            os.close(tenant_fd)

    def read_file(self, path: str) -> FileRead:
        relative = normalize_project_path(path)
        _reject_sensitive_path(relative)
        raw = self._read_bytes(relative)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise InputPolicyError("Only UTF-8 text files can be read through AI tools.") from exc
        return FileRead(relative, text, hashlib.sha256(raw).hexdigest(), len(raw))

    def inspect_tree(self) -> list[dict[str, object]]:
        entries: list[dict[str, object]] = []
        self._walk(self._project_fd, "", 0, entries, None, fail_on_symlink=False)
        entries.sort(key=lambda item: str(item["path"]))
        return entries

    def snapshot(
        self,
        *,
        fail_on_symlink: bool = True,
        reject_secrets: bool = True,
    ) -> WorkspaceSnapshot:
        files: dict[str, bytes] = {}
        entries: list[dict[str, object]] = []
        file_bytes = [0]
        self._walk(
            self._project_fd,
            "",
            0,
            entries,
            files,
            fail_on_symlink=fail_on_symlink,
            reject_secrets=reject_secrets,
            file_bytes=file_bytes,
        )
        manifest = {
            path: {"sha256": hashlib.sha256(content).hexdigest(), "size_bytes": len(content)}
            for path, content in sorted(files.items())
        }
        return WorkspaceSnapshot(files, manifest)

    def apply_changes(self, changes: Sequence[WorkspaceFileChange]) -> WorkspaceSnapshot:
        if not changes or len(changes) > self.manager.limits.max_repair_changes:
            raise InputPolicyError("Change set is empty or exceeds the repair limit.")
        before = self.snapshot()
        planned: list[tuple[WorkspaceFileChange, str, bytes | None, bytes | None]] = []
        seen: set[str] = set()
        future_files = dict(before.files)
        for change in changes:
            relative = normalize_project_path(change.path)
            _reject_sensitive_path(relative)
            if relative in seen:
                raise InputPolicyError("A change set cannot mention the same path twice.")
            seen.add(relative)
            old = before.files.get(relative)
            operation = change.operation
            if operation not in {"create", "edit", "delete"}:
                raise InputPolicyError("Unsupported workspace operation.")
            if operation == "create":
                if old is not None:
                    raise InputPolicyError("Create requires a path that does not already exist.")
                if change.expected_sha256 is not None:
                    raise InputPolicyError("Create operations must not include an expected file digest.")
                if not isinstance(change.content, str):
                    raise InputPolicyError("Create content must be UTF-8 text.")
                if contains_secret_material(change.content):
                    raise WorkspaceSecurityError("Credential-like content cannot be stored in AI-authored files.")
                new = self._encode_text(change.content)
                future_files[relative] = new
            elif operation == "edit":
                if old is None:
                    raise InputPolicyError("Edit requires an existing regular file.")
                expected = validate_sha256(change.expected_sha256, required=True)
                if not hmac.compare_digest(hashlib.sha256(old).hexdigest(), expected or ""):
                    raise InputPolicyError("The file changed since it was read; refresh before editing.")
                if not isinstance(change.content, str):
                    raise InputPolicyError("Edit content must be UTF-8 text.")
                if contains_secret_material(change.content):
                    raise WorkspaceSecurityError("Credential-like content cannot be stored in AI-authored files.")
                new = self._encode_text(change.content)
                future_files[relative] = new
            else:
                if old is None or change.content is not None:
                    raise InputPolicyError("Delete requires an existing file and no replacement content.")
                expected = validate_sha256(change.expected_sha256, required=True)
                if not hmac.compare_digest(hashlib.sha256(old).hexdigest(), expected or ""):
                    raise InputPolicyError("The file changed since it was read; refresh before deleting.")
                new = None
                del future_files[relative]
            if new is not None and len(new) > self.manager.limits.max_file_bytes:
                raise WorkspaceSecurityError("Per-file size limit exceeded.")
            planned.append((change, relative, old, new))
        if len(future_files) > self.manager.limits.max_files:
            raise WorkspaceSecurityError("Workspace file-count limit exceeded.")
        if sum(map(len, future_files.values())) > self.manager.limits.max_workspace_bytes:
            raise WorkspaceSecurityError("Workspace size limit exceeded.")

        applied: list[tuple[str, bytes | None, bytes | None]] = []
        try:
            for _change, relative, old, new in planned:
                self._write_or_delete(relative, new, expected_old=old)
                applied.append((relative, old, new))
        except Exception:
            for relative, old, new in reversed(applied):
                try:
                    self._write_or_delete(relative, old, expected_old=new)
                except Exception:
                    # Fail closed; the workspace can be revalidated and restored by an operator.
                    pass
            raise
        return self.snapshot()

    def restore_snapshot(self, files: Mapping[str, bytes]) -> None:
        """Restore a previously captured trusted snapshot after a metadata-store failure."""
        current = self.snapshot()
        changes: list[WorkspaceFileChange] = []
        for relative in sorted(set(current.files) | set(files)):
            old = current.files.get(relative)
            target = files.get(relative)
            if old == target:
                continue
            if target is None and old is not None:
                changes.append(
                    WorkspaceFileChange(
                        "delete", relative, expected_sha256=hashlib.sha256(old).hexdigest()
                    )
                )
            elif old is None and target is not None:
                try:
                    text = target.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise WorkspaceSecurityError("Cannot restore non-text project content safely.") from exc
                changes.append(WorkspaceFileChange("create", relative, content=text))
            elif old is not None and target is not None:
                try:
                    text = target.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise WorkspaceSecurityError("Cannot restore non-text project content safely.") from exc
                changes.append(
                    WorkspaceFileChange(
                        "edit",
                        relative,
                        content=text,
                        expected_sha256=hashlib.sha256(old).hexdigest(),
                    )
                )
        if changes:
            self.apply_changes(changes)

    def _encode_text(self, content: str) -> bytes:
        try:
            return content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InputPolicyError("Workspace text must be valid UTF-8.") from exc

    def _open_parent(self, relative: str, *, create: bool) -> tuple[int, str]:
        parts = PurePosixPath(relative).parts
        if not parts:
            raise InputPolicyError("A project-relative file path is required.")
        current_fd = os.dup(self._project_fd)
        try:
            for component in parts[:-1]:
                try:
                    next_fd = WorkspaceManager._open_directory(current_fd, component)
                except FileNotFoundError:
                    if not create:
                        raise
                    next_fd = self.manager._ensure_directory(current_fd, component)
                os.close(current_fd)
                current_fd = next_fd
            return current_fd, parts[-1]
        except Exception:
            os.close(current_fd)
            raise

    def _read_bytes(self, relative: str) -> bytes:
        parent_fd, name = self._open_parent(relative, create=False)
        descriptor: int | None = None
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            try:
                descriptor = os.open(name, flags, dir_fd=parent_fd)
            except OSError as exc:
                if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                    raise WorkspaceSecurityError("Symlinks and non-files are not readable.") from exc
                raise
            metadata = os.fstat(descriptor)
            if not stat.S_ISREG(metadata.st_mode):
                raise WorkspaceSecurityError("Only regular files can be read.")
            if metadata.st_size > self.manager.limits.max_file_bytes:
                raise WorkspaceSecurityError("Per-file size limit exceeded.")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(descriptor, min(65_536, self.manager.limits.max_file_bytes + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                if total > self.manager.limits.max_file_bytes:
                    raise WorkspaceSecurityError("Per-file size limit exceeded.")
                chunks.append(chunk)
            return b"".join(chunks)
        finally:
            if descriptor is not None:
                os.close(descriptor)
            os.close(parent_fd)

    def _walk(
        self,
        directory_fd: int,
        prefix: str,
        depth: int,
        entries: list[dict[str, object]],
        files: dict[str, bytes] | None,
        *,
        fail_on_symlink: bool,
        reject_secrets: bool = True,
        file_bytes: list[int] | None = None,
    ) -> None:
        if depth > self.manager.limits.max_tree_depth:
            raise WorkspaceSecurityError("Workspace directory-depth limit exceeded.")
        names: list[str] = []
        entry_limit = self.manager.limits.max_files * 4 + self.manager.limits.max_tree_depth
        try:
            with os.scandir(directory_fd) as iterator:
                for entry in iterator:
                    if len(names) >= entry_limit:
                        raise WorkspaceSecurityError("Workspace tree-entry limit exceeded.")
                    names.append(entry.name)
        except OSError as exc:
            raise WorkspaceSecurityError("Workspace directory could not be inspected safely.") from exc
        names.sort()
        for name in names:
            if len(entries) >= entry_limit:
                raise WorkspaceSecurityError("Workspace tree-entry limit exceeded.")
            relative = f"{prefix}/{name}" if prefix else name
            try:
                relative = normalize_project_path(relative)
                metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            except (OSError, InputPolicyError) as exc:
                if isinstance(exc, InputPolicyError):
                    raise WorkspaceSecurityError("Workspace contains an unsafe file name.") from exc
                raise WorkspaceSecurityError("Workspace changed during inspection.") from exc
            mode = metadata.st_mode
            if _is_sensitive_path(relative):
                entries.append({"path": relative, "kind": "blocked_sensitive"})
                continue
            if stat.S_ISLNK(mode):
                if fail_on_symlink:
                    raise WorkspaceSecurityError("Workspace contains a symlink; remove it before building.")
                entries.append({"path": relative, "kind": "blocked_symlink"})
                continue
            if stat.S_ISDIR(mode):
                entries.append({"path": relative, "kind": "directory"})
                child_fd = WorkspaceManager._open_directory(directory_fd, name)
                try:
                    self._walk(
                        child_fd,
                        relative,
                        depth + 1,
                        entries,
                        files,
                        fail_on_symlink=fail_on_symlink,
                        reject_secrets=reject_secrets,
                        file_bytes=file_bytes,
                    )
                finally:
                    os.close(child_fd)
                continue
            if stat.S_ISREG(mode):
                if metadata.st_size > self.manager.limits.max_file_bytes:
                    raise WorkspaceSecurityError("Per-file size limit exceeded.")
                if files is not None:
                    if len(files) >= self.manager.limits.max_files:
                        raise WorkspaceSecurityError("Workspace file-count limit exceeded.")
                    content = self._read_bytes(relative)
                    if file_bytes is not None and file_bytes[0] + len(content) > self.manager.limits.max_workspace_bytes:
                        raise WorkspaceSecurityError("Workspace size limit exceeded.")
                    if reject_secrets:
                        scanned = content.decode("utf-8", errors="ignore")
                        if contains_secret_material(scanned):
                            raise WorkspaceSecurityError("Credential-like material blocks workspace snapshotting.")
                    files[relative] = content
                    if file_bytes is not None:
                        file_bytes[0] += len(content)
                entries.append({"path": relative, "kind": "file", "size_bytes": metadata.st_size})
                continue
            if fail_on_symlink:
                raise WorkspaceSecurityError("Workspace contains a special file that cannot be built.")
            entries.append({"path": relative, "kind": "blocked_special"})

    def _write_or_delete(self, relative: str, content: bytes | None, *, expected_old: bytes | None) -> None:
        parent_fd, name = self._open_parent(relative, create=content is not None)
        temp_name = f".engine-tmp-{os.urandom(12).hex()}"
        temp_created = False
        try:
            if content is None:
                current = self._read_bytes(relative)
                if expected_old is not None and not hmac.compare_digest(current, expected_old):
                    raise InputPolicyError("The file changed during a delete operation.")
                os.unlink(name, dir_fd=parent_fd)
                os.fsync(parent_fd)
                return
            if expected_old is None:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
                target_name = name
            else:
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
                target_name = temp_name
            descriptor = os.open(target_name, flags, 0o600, dir_fd=parent_fd)
            temp_created = target_name == temp_name
            try:
                view = memoryview(content)
                while view:
                    written = os.write(descriptor, view)
                    view = view[written:]
                os.fsync(descriptor)
            except Exception:
                os.close(descriptor)
                descriptor = -1
                try:
                    os.unlink(target_name, dir_fd=parent_fd)
                except OSError:
                    pass
                raise
            finally:
                if descriptor >= 0:
                    os.close(descriptor)
            if expected_old is not None:
                current = self._read_bytes(relative)
                if not hmac.compare_digest(current, expected_old):
                    os.unlink(temp_name, dir_fd=parent_fd)
                    raise InputPolicyError("The file changed during an edit operation.")
                os.replace(temp_name, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                temp_created = False
            os.fsync(parent_fd)
        finally:
            if temp_created:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except OSError:
                    pass
            os.close(parent_fd)


def normalize_project_path(value: str) -> str:
    """Accept only unambiguous relative POSIX paths under the project root."""
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 1024
        or value.startswith("/")
        or "\\" in value
        or ":" in value
        or "\x00" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise InputPolicyError("Invalid project-relative file path.")
    parts = value.split("/")
    for part in parts:
        if part in {"", ".", ".."}:
            raise InputPolicyError("Invalid project-relative file path.")
        try:
            encoded = part.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise InputPolicyError("Invalid project-relative file path.") from exc
        if len(encoded) > 255:
            raise InputPolicyError("Invalid project-relative file path.")
    return "/".join(parts)


def _is_sensitive_path(value: str) -> bool:
    for component in PurePosixPath(value).parts:
        lower = component.lower()
        if (
            lower in _SENSITIVE_NAMES
            or lower == ".env"
            or lower.startswith(".env.")
            or lower.startswith(".engine-tmp-")
            or lower.startswith("secrets.")
            or lower.startswith("credentials.")
            or lower.endswith(".tfstate")
        ):
            return True
        if lower.endswith(_SENSITIVE_SUFFIXES):
            return True
        if lower in {"npmrc", ".npmrc", "pypirc", ".pypirc", "netrc", ".netrc"}:
            return True
    return False


def _reject_sensitive_path(value: str) -> None:
    if _is_sensitive_path(value):
        raise WorkspaceSecurityError("Secret, VCS, and credential paths are not available to AI tools.")
