"""Owner-scoped ArtifactStore abstraction (LocalArtifactStore + InMemoryArtifactStore)."""

from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import re
import threading
from typing import Mapping, Protocol, runtime_checkable


SUPPORTED_ARTIFACT_BACKENDS = frozenset({"local", "s3"})
_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._-]+$")


class ArtifactStoreError(RuntimeError):
    """Raised on invalid artifact paths, missing objects, or unavailable backend."""


def _validate_segment(value: str, *, label: str) -> str:
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise ArtifactStoreError(f"Invalid artifact {label}.")
    if "/" in value or "\\" in value or not _SAFE_SEGMENT.fullmatch(value):
        raise ArtifactStoreError(f"Invalid artifact {label}.")
    return value


def _validate_namespace(namespace: str) -> tuple[str, ...]:
    if not isinstance(namespace, str):
        raise ArtifactStoreError("Invalid artifact namespace.")
    stripped = namespace.strip("/")
    if not stripped:
        return ()
    parts = stripped.split("/")
    return tuple(_validate_segment(part, label="namespace segment") for part in parts)


@runtime_checkable
class ArtifactStore(Protocol):
    """Backend-neutral binary artifact storage scoped to an owner_id."""

    def put_bytes(self, owner_id: str, namespace: str, filename: str, data: bytes) -> str: ...

    def put_bytes_if_absent(self, owner_id: str, namespace: str, filename: str, data: bytes) -> bool:
        """Atomically create an object without replacing an existing reference."""
        ...

    def ref_for(self, owner_id: str, namespace: str, filename: str) -> str:
        """Return the ref ``put_bytes`` would assign, without writing.

        Refs are backend-specific (an absolute path locally, a bucket URI on S3),
        so callers that need to address an object they have not written yet must
        ask the store rather than construct one. The result equals the return
        value of a ``put_bytes`` call with the same arguments.
        """
        ...

    def get_bytes(self, owner_id: str, ref: str) -> bytes: ...

    def exists(self, owner_id: str, ref: str) -> bool: ...

    def delete(self, owner_id: str, ref: str) -> bool: ...

    def display_name(self, ref: str) -> str: ...


class LocalArtifactStore:
    """Private local-filesystem ArtifactStore preserving AI_EARN_ARTIFACTS_DIR."""

    def __init__(self, base_dir: Path | str | None = None) -> None:
        self._fixed_base = Path(base_dir).expanduser().resolve() if base_dir is not None else None

    def root_dir(self) -> Path:
        if self._fixed_base is not None:
            root = self._fixed_base
        else:
            custom = os.environ.get("AI_EARN_ARTIFACTS_DIR", "").strip()
            root = (
                Path(custom).expanduser().resolve()
                if custom
                else (Path.home() / ".ai_earn" / "artifacts").resolve()
            )
        if not root.exists():
            if os.name == "nt":
                from ..windows_security import create_private_directory

                root.parent.mkdir(parents=True, exist_ok=True)
                create_private_directory(root)
            else:
                root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return root

    def _resolve_owner_ref(self, owner_id: str, ref: str) -> Path:
        safe_owner = _validate_segment(owner_id, label="owner_id")
        if not isinstance(ref, str) or not ref:
            raise ArtifactStoreError("Artifact reference is empty.")
        root = self.root_dir()
        owner_root = (root / safe_owner).resolve()
        try:
            owner_root.relative_to(root)
        except ValueError as exc:
            raise ArtifactStoreError("Artifact owner root escapes artifacts directory.") from exc
        candidate = Path(ref).resolve()
        try:
            candidate.relative_to(owner_root)
        except ValueError as exc:
            raise ArtifactStoreError("Artifact path escapes owner artifacts directory.") from exc
        return candidate

    def _target_path(self, owner_id: str, namespace: str, filename: str) -> Path:
        safe_owner = _validate_segment(owner_id, label="owner_id")
        ns_parts = _validate_namespace(namespace)
        safe_file = _validate_segment(filename, label="filename")
        root = self.root_dir()
        target_dir = root / safe_owner
        for part in ns_parts:
            target_dir = target_dir / part
        target = (target_dir / safe_file).resolve()
        owner_root = (root / safe_owner).resolve()
        try:
            target.relative_to(owner_root)
        except ValueError as exc:
            raise ArtifactStoreError("Artifact path escapes owner artifacts directory.") from exc
        return target

    def put_bytes(self, owner_id: str, namespace: str, filename: str, data: bytes) -> str:
        target = self._target_path(owner_id, namespace, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(target)

    def put_bytes_if_absent(self, owner_id: str, namespace: str, filename: str, data: bytes) -> bool:
        """Create an artifact using O_EXCL so concurrent retries cannot overwrite it."""
        target = self._target_path(owner_id, namespace, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(bytes(data))
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            # Leave any partial object in place: the retry path will detect its
            # digest mismatch rather than silently overwrite ambiguous bytes.
            raise ArtifactStoreError("Failed to persist a write-once artifact.") from exc
        return True

    def ref_for(self, owner_id: str, namespace: str, filename: str) -> str:
        return str(self._target_path(owner_id, namespace, filename))

    def get_bytes(self, owner_id: str, ref: str) -> bytes:
        path = self._resolve_owner_ref(owner_id, ref)
        if not path.is_file():
            raise ArtifactStoreError("Artifact file is missing on disk.")
        return path.read_bytes()

    def exists(self, owner_id: str, ref: str) -> bool:
        try:
            path = self._resolve_owner_ref(owner_id, ref)
        except ArtifactStoreError:
            return False
        return path.is_file()

    def delete(self, owner_id: str, ref: str) -> bool:
        path = self._resolve_owner_ref(owner_id, ref)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def display_name(self, ref: str) -> str:
        return Path(ref).name


class InMemoryArtifactStore:
    """In-memory owner-scoped ArtifactStore for cloud-style unit tests."""

    def __init__(self) -> None:
        self._objects: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def _prefix(self, owner_id: str) -> str:
        safe_owner = _validate_segment(owner_id, label="owner_id")
        return f"mem://tenants/{safe_owner}/"

    def ref_for(self, owner_id: str, namespace: str, filename: str) -> str:
        prefix = self._prefix(owner_id)
        ns_parts = _validate_namespace(namespace)
        safe_file = _validate_segment(filename, label="filename")
        key_path = "/".join((*ns_parts, safe_file)) if ns_parts else safe_file
        return f"{prefix}{key_path}"

    def put_bytes(self, owner_id: str, namespace: str, filename: str, data: bytes) -> str:
        ref = self.ref_for(owner_id, namespace, filename)
        with self._lock:
            self._objects[ref] = bytes(data)
        return ref

    def put_bytes_if_absent(self, owner_id: str, namespace: str, filename: str, data: bytes) -> bool:
        ref = self.ref_for(owner_id, namespace, filename)
        with self._lock:
            if ref in self._objects:
                return False
            self._objects[ref] = bytes(data)
            return True

    def get_bytes(self, owner_id: str, ref: str) -> bytes:
        prefix = self._prefix(owner_id)
        if not isinstance(ref, str) or not ref.startswith(prefix):
            raise ArtifactStoreError("Artifact reference escapes owner scope.")
        with self._lock:
            if ref not in self._objects:
                raise ArtifactStoreError("Artifact object does not exist.")
            return self._objects[ref]

    def exists(self, owner_id: str, ref: str) -> bool:
        try:
            prefix = self._prefix(owner_id)
        except ArtifactStoreError:
            return False
        with self._lock:
            return isinstance(ref, str) and ref.startswith(prefix) and ref in self._objects

    def delete(self, owner_id: str, ref: str) -> bool:
        prefix = self._prefix(owner_id)
        if not isinstance(ref, str) or not ref.startswith(prefix):
            raise ArtifactStoreError("Artifact reference escapes owner scope.")
        with self._lock:
            return self._objects.pop(ref, None) is not None

    def display_name(self, ref: str) -> str:
        return PurePosixPath(ref).name


def resolve_artifact_store(environ: Mapping[str, str], *, client: object | None = None) -> ArtifactStore:
    """Resolve ArtifactStore from AI_EARN_ARTIFACT_BACKEND (fail-closed for s3)."""
    backend = environ.get("AI_EARN_ARTIFACT_BACKEND", "local")
    if backend not in SUPPORTED_ARTIFACT_BACKENDS:
        raise ArtifactStoreError("Invalid AI_EARN_ARTIFACT_BACKEND; allowed: local, s3.")
    if backend == "s3":
        from .s3_store import S3ArtifactStore

        is_prod = environ.get("AI_EARN_ENV", "development").strip() == "production"
        bucket = environ.get("AI_EARN_S3_BUCKET", "").strip()
        if not bucket:
            raise ArtifactStoreError(
                "AI_EARN_ARTIFACT_BACKEND=s3 requires AI_EARN_S3_BUCKET; refusing to fall back to local disk."
            )
        endpoint_url = environ.get("AI_EARN_S3_ENDPOINT_URL", "").strip() or None
        if is_prod and endpoint_url and not endpoint_url.lower().startswith("https://"):
            raise ArtifactStoreError(
                "AI_EARN_S3_ENDPOINT_URL must use https:// in production."
            )
        sse_raw = environ.get("AI_EARN_S3_SSE", "AES256").strip()
        sse: str | None = None if sse_raw.lower() in {"", "none", "off", "false"} else sse_raw
        if is_prod and sse not in {"AES256", "aws:kms"}:
            raise ArtifactStoreError(
                "Production S3 requires AI_EARN_S3_SSE=AES256 or aws:kms."
            )
        kms_key_id = environ.get("AI_EARN_S3_KMS_KEY_ID", "").strip() or None
        return S3ArtifactStore(
            bucket=bucket,
            prefix=environ.get("AI_EARN_S3_PREFIX", "").strip(),
            region=environ.get("AI_EARN_S3_REGION", "").strip() or None,
            endpoint_url=endpoint_url,
            server_side_encryption=sse,
            kms_key_id=kms_key_id,
            addressing_style=environ.get("AI_EARN_S3_ADDRESSING_STYLE", "").strip() or None,
            client=client,
        )
    return LocalArtifactStore()
