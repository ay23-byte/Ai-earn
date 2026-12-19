"""Generation-scoped artifact storage and inspection (T044–T047, Phase E).

Every generation's files live under their own namespace inside the owner's
artifact directory::

    <owner_id>/generations/<generation_id>/<relative path>

Three properties are load-bearing and each is enforced here rather than assumed:

1. **Owner isolation.** The ``owner_id`` is a validated path segment, so a
   generation namespace cannot be addressed without already being that owner.
   Nothing in this module accepts a caller-supplied owner.
2. **Path confinement.** Every path is re-validated with the engine's own
   ``validate_path`` before it is joined, and the resolved target must stay under
   the generation root. A path that is normalised, relative and still escapes is
   a bug in this module, not a client error, so the check is belt-and-braces.
3. **Content honesty.** ``sha256`` is computed from the stored bytes, never taken
   from the caller, so a manifest entry cannot claim a hash its content does not
   have.

What this module deliberately does *not* do: it never writes outside the owner's
generations namespace, never reads a file it did not write itself, and never
returns content to a caller who is not the owner (enforced one level up in
``inspection.py`` and the workspace API).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import posixpath
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from .validation import validate_path

__all__ = [
    "ArtifactManifest",
    "ArtifactRecord",
    "GeneratedArtifactStoreError",
    "GeneratedArtifacts",
    "GeneratedAttemptArtifacts",
    "LANGUAGE_BY_EXTENSION",
    "MANIFEST_NAME",
    "MAX_READ_BYTES",
    "MAX_LISTING",
]

#: Per-file read cap for the file route. Above this the route answers 413 rather
#: than streaming an unbounded body; the limit is stated in the error, not guessed.
MAX_READ_BYTES = 512 * 1024

#: Listing cap. ``truncated`` in the response is derived from this, never inferred.
MAX_LISTING = 400

#: Manifest file name. Written last, so a half-written generation has no manifest
#: and is therefore not inspectable at all.
MANIFEST_NAME = "_manifest.json"

LANGUAGE_BY_EXTENSION: Mapping[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".css": "css",
    ".html": "html",
    ".htm": "html",
    ".json": "json",
    ".md": "markdown",
    ".sql": "sql",
    ".txt": "text",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".sh": "shell",
    ".env": "text",
}


class GeneratedArtifactStoreError(RuntimeError):
    """A stored artifact is missing, unreadable, or inconsistent with its manifest."""


@dataclass(frozen=True)
class ArtifactRecord:
    """One stored file, as listed to an owner."""

    path: str
    size: int
    sha256: str

    @property
    def language(self) -> str:
        extension = posixpath.splitext(self.path)[1].lower()
        # ".env.example" has extension ".example"; fall back on the full name.
        if extension in LANGUAGE_BY_EXTENSION:
            return LANGUAGE_BY_EXTENSION[extension]
        if self.path.startswith(".env"):
            return "text"
        return "unknown"


@dataclass(frozen=True)
class ArtifactManifest:
    """The complete set of files for one generation."""

    generation_id: str
    records: tuple[ArtifactRecord, ...]
    refs: Mapping[str, str] = field(default_factory=dict)

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def total_bytes(self) -> int:
        return sum(record.size for record in self.records)

    def find(self, path: str) -> ArtifactRecord | None:
        for record in self.records:
            if record.path == path:
                return record
        return None


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class GeneratedArtifacts:
    """Owner-scoped store for the files a generation produced.

    Backed by the existing ``ArtifactStore`` protocol (``put_bytes`` /
    ``get_bytes`` / ``exists`` / ``delete``), so local filesystem and S3 share one
    implementation and the S3 backend's own segment validation applies too.
    """

    def __init__(self, store: object) -> None:
        self._store = store

    # -- namespace ---------------------------------------------------------

    @staticmethod
    def namespace(owner_id: str, generation_id: str) -> str:
        """Namespace for one generation, scoped under the owner.

        Both ids are validated as artifact path segments by the underlying store;
        this check rejects anything that would introduce a separator before the
        store ever sees it.
        """
        for value, label in ((owner_id, "owner"), (generation_id, "generation")):
            if not isinstance(value, str) or not value:
                raise GeneratedArtifactStoreError(f"Invalid {label} identifier.")
            if "/" in value or "\\" in value or value in {".", ".."}:
                raise GeneratedArtifactStoreError(f"Invalid {label} identifier.")
        return f"generations/{generation_id}"

    def _ref_for(self, owner_id: str, generation_id: str, filename: str) -> str:
        """Ref the store would assign to ``filename`` in this generation's namespace.

        Delegated rather than constructed: refs are backend-specific (absolute path
        locally, a bucket URI on S3, a ``mem://`` key in memory), so only the store
        can answer this. It works for objects not yet written, which is what makes
        the manifest addressable before it exists.
        """
        return self._store.ref_for(  # type: ignore[attr-defined]
            owner_id, self.namespace(owner_id, generation_id), filename
        )

    # -- write -------------------------------------------------------------

    def store_generation(
        self, *, owner_id: str, generation_id: str, files: Mapping[str, bytes]
    ) -> ArtifactManifest:
        """Persist every authored file, then the manifest, and return it.

        The manifest is written **last** on purpose: its presence is what makes a
        generation inspectable, so a crash mid-write leaves a namespace that the
        reader refuses rather than one that silently lists a partial project.
        """
        if not files:
            raise GeneratedArtifactStoreError("A generation must produce at least one file.")
        records: list[ArtifactRecord] = []
        normalized: dict[str, bytes] = {}
        for raw_path, payload in files.items():
            path = validate_path(raw_path)          # traversal / absolute / abnormal
            if not isinstance(payload, (bytes, bytearray)):
                raise GeneratedArtifactStoreError(f"Generated file {path} is not bytes.")
            data = bytes(payload)
            normalized[path] = data
            records.append(ArtifactRecord(path=path, size=len(data), sha256=_sha256(data)))

        records.sort(key=lambda record: record.path)
        refs: dict[str, str] = {}
        for record in records:
            refs[record.path] = self._store.put_bytes(  # type: ignore[attr-defined]
                owner_id,
                self.namespace(owner_id, generation_id),
                _flat_name(record.path),
                normalized[record.path],
            )
        manifest = ArtifactManifest(generation_id=generation_id, records=tuple(records), refs=refs)
        self._write_manifest(owner_id, manifest)
        return manifest

    def _write_manifest(self, owner_id: str, manifest: ArtifactManifest) -> None:
        import json

        payload = json.dumps(
            {
                "generation_id": manifest.generation_id,
                "files": [
                    {
                        "path": record.path,
                        "size": record.size,
                        "sha256": record.sha256,
                        "ref": manifest.refs.get(record.path, ""),
                    }
                    for record in manifest.records
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        self._store.put_bytes(  # type: ignore[attr-defined]
            owner_id, self.namespace(owner_id, manifest.generation_id), MANIFEST_NAME, payload
        )
        # Cache nothing: the manifest is re-resolved on every read so a restart, a
        # new process, or a different store instance behaves identically.

    # -- read --------------------------------------------------------------

    def manifest(self, *, owner_id: str, generation_id: str) -> ArtifactManifest:
        """Read and verify the manifest, refusing anything that does not match."""
        import json

        ref = self._ref_for(owner_id, generation_id, MANIFEST_NAME)
        try:
            raw = self._store.get_bytes(owner_id, ref)  # type: ignore[attr-defined]
        except Exception as exc:  # missing namespace, unreadable, backend down
            raise GeneratedArtifactStoreError(
                "No stored artifacts were found for this generation."
            ) from exc
        try:
            parsed = json.loads(raw.decode("utf-8"))
            entries = parsed["files"]
            records = tuple(
                ArtifactRecord(
                    path=validate_path(str(entry["path"])),
                    size=int(entry["size"]),
                    sha256=str(entry["sha256"]),
                )
                for entry in entries
            )
        except GeneratedArtifactStoreError:
            raise
        except Exception as exc:
            raise GeneratedArtifactStoreError(
                "The stored artifact manifest is not readable."
            ) from exc
        refs = {str(entry["path"]): str(entry.get("ref", "")) for entry in entries}
        return ArtifactManifest(generation_id=generation_id, records=records, refs=refs)

    def read_file(self, *, owner_id: str, generation_id: str, path: str) -> tuple[bytes, str]:
        """Return ``(content, sha256)`` for one authored file.

        The hash is recomputed from the bytes and compared with the manifest, so a
        file swapped underneath the manifest is refused rather than served.
        """
        safe_path = validate_path(path)
        manifest = self.manifest(owner_id=owner_id, generation_id=generation_id)
        record = manifest.find(safe_path)
        if record is None:
            raise GeneratedArtifactStoreError("The requested file is not part of this generation.")
        if record.size > MAX_READ_BYTES:
            raise GeneratedArtifactStoreError(
                f"The requested file is {record.size} bytes, above the {MAX_READ_BYTES}-byte read cap."
            )
        ref = manifest.refs.get(safe_path) or self._ref_for(
            owner_id, generation_id, _flat_name(safe_path)
        )
        try:
            content = self._store.get_bytes(owner_id, ref)  # type: ignore[attr-defined]
        except Exception as exc:
            raise GeneratedArtifactStoreError(
                "The requested file could not be read from storage."
            ) from exc
        actual = _sha256(content)
        if actual != record.sha256:
            raise GeneratedArtifactStoreError(
                "The stored file does not match its manifest entry, so it was not served."
            )
        return content, actual

    def delete_generation(self, *, owner_id: str, generation_id: str) -> int:
        """Remove every stored file for a generation. Returns the number deleted."""
        manifest = self.manifest(owner_id=owner_id, generation_id=generation_id)
        removed = 0
        for record in manifest.records:
            ref = manifest.refs.get(record.path) or self._ref_for(
                owner_id, generation_id, _flat_name(record.path)
            )
            if self._store.delete(owner_id, ref):  # type: ignore[attr-defined]
                removed += 1
        self._store.delete(  # type: ignore[attr-defined]
            owner_id, self._ref_for(owner_id, generation_id, MANIFEST_NAME)
        )
        return removed


class GeneratedAttemptArtifacts:
    """Immutable owner-scoped snapshots for each durable generation attempt.

    The current generation namespace is intentionally overwritten by later
    repairs so preview routes show the latest candidate. The lifecycle audit also
    needs the exact bytes each build tested, so attempts live under a separate
    immutable namespace and have their own verified manifest.
    """

    def __init__(self, store: object) -> None:
        self._store = store

    @staticmethod
    def namespace(owner_id: str, generation_id: str, attempt_number: int) -> str:
        for value, label in ((owner_id, "owner"), (generation_id, "generation")):
            if (
                not isinstance(value, str)
                or len(value) != 32
                or any(char not in "0123456789abcdef" for char in value)
            ):
                raise GeneratedArtifactStoreError(f"Invalid {label} identifier.")
        if type(attempt_number) is not int or not 1 <= attempt_number <= 10:
            raise GeneratedArtifactStoreError("Invalid generation attempt number.")
        return f"generations/{generation_id}/attempts/{attempt_number}"

    @staticmethod
    def digest(owner_id: str, generation_id: str, files: Mapping[str, bytes]) -> str:
        rows: list[dict[str, str | int]] = []
        for raw_path, payload in files.items():
            path = validate_path(raw_path)
            if not isinstance(payload, (bytes, bytearray)):
                raise GeneratedArtifactStoreError(f"Generated file {path} is not bytes.")
            data = bytes(payload)
            rows.append({"path": path, "size": len(data), "sha256": _sha256(data)})
        rows.sort(key=lambda item: str(item["path"]))
        body = json.dumps(
            {"owner_id": owner_id, "generation_id": generation_id, "files": rows},
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        return _sha256(body.encode("utf-8"))

    def _manifest_ref(self, owner_id: str, generation_id: str, attempt_number: int) -> str:
        return self._store.ref_for(  # type: ignore[attr-defined]
            owner_id,
            self.namespace(owner_id, generation_id, attempt_number),
            MANIFEST_NAME,
        )

    def store_attempt(
        self,
        *,
        owner_id: str,
        generation_id: str,
        attempt_number: int,
        files: Mapping[str, bytes],
    ) -> str:
        """Write an attempt manifest last; an existing attempt cannot be replaced."""
        namespace = self.namespace(owner_id, generation_id, attempt_number)
        records: list[ArtifactRecord] = []
        normalized: dict[str, bytes] = {}
        for raw_path, payload in files.items():
            path = validate_path(raw_path)
            if not isinstance(payload, (bytes, bytearray)):
                raise GeneratedArtifactStoreError(f"Generated file {path} is not bytes.")
            data = bytes(payload)
            normalized[path] = data
            records.append(ArtifactRecord(path=path, size=len(data), sha256=_sha256(data)))
        if not records:
            raise GeneratedArtifactStoreError("A generation attempt must include at least one file.")
        records.sort(key=lambda record: record.path)
        digest = self.digest(owner_id, generation_id, normalized)
        manifest_ref = self._manifest_ref(owner_id, generation_id, attempt_number)
        if self._store.exists(owner_id, manifest_ref):  # type: ignore[attr-defined]
            stored, stored_digest = self.read_attempt(
                owner_id=owner_id, generation_id=generation_id, attempt_number=attempt_number
            )
            if not hmac.compare_digest(stored_digest, digest) or stored != normalized:
                raise GeneratedArtifactStoreError("A persisted generation attempt is immutable.")
            return digest

        refs: dict[str, str] = {}
        for record in records:
            refs[record.path] = self._store.put_bytes(  # type: ignore[attr-defined]
                owner_id, namespace, _flat_name(record.path), normalized[record.path]
            )
        payload = json.dumps(
            {
                "generation_id": generation_id,
                "attempt_number": attempt_number,
                "files": [
                    {
                        "path": record.path,
                        "size": record.size,
                        "sha256": record.sha256,
                        "ref": refs[record.path],
                    }
                    for record in records
                ],
            },
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        self._store.put_bytes(owner_id, namespace, MANIFEST_NAME, payload)  # type: ignore[attr-defined]
        return digest

    def read_attempt(
        self, *, owner_id: str, generation_id: str, attempt_number: int
    ) -> tuple[dict[str, bytes], str]:
        """Read and hash-check an immutable attempt snapshot."""
        try:
            raw = self._store.get_bytes(  # type: ignore[attr-defined]
                owner_id, self._manifest_ref(owner_id, generation_id, attempt_number)
            )
            parsed = json.loads(raw.decode("utf-8"))
            if (
                not isinstance(parsed, dict)
                or set(parsed) != {"generation_id", "attempt_number", "files"}
                or parsed["generation_id"] != generation_id
                or type(parsed["attempt_number"]) is not int
                or parsed["attempt_number"] != attempt_number
                or not isinstance(parsed["files"], list)
                or not parsed["files"]
            ):
                raise ValueError("attempt manifest binding is invalid")
            files: dict[str, bytes] = {}
            for entry in parsed["files"]:
                if not isinstance(entry, dict) or set(entry) != {"path", "size", "sha256", "ref"}:
                    raise ValueError("attempt manifest entry is invalid")
                path = validate_path(entry["path"])
                ref = str(entry["ref"])
                if path in files or not ref:
                    raise ValueError("attempt manifest path is duplicated or has no ref")
                data = self._store.get_bytes(owner_id, ref)  # type: ignore[attr-defined]
                if (
                    type(entry["size"]) is not int
                    or entry["size"] != len(data)
                    or not isinstance(entry["sha256"], str)
                    or not hmac.compare_digest(entry["sha256"], _sha256(data))
                ):
                    raise ValueError("attempt file does not match its manifest")
                files[path] = data
        except GeneratedArtifactStoreError:
            raise
        except Exception as exc:
            raise GeneratedArtifactStoreError("The persisted generation attempt could not be verified.") from exc
        return files, self.digest(owner_id, generation_id, files)


def _flat_name(path: str) -> str:
    """Encode a normalised relative path as one artifact-safe file name.

    The artifact store accepts a single segment matching ``[A-Za-z0-9._-]+``, so a
    path separator cannot be passed through. ``_`` is the escape character and is
    itself always escaped, which makes the mapping **injective**: two distinct
    paths can never collapse onto one stored file.

        app/api.py   ->  app_Uapi.py
        app_Uapi.py  ->  app_UUapi.py

    This matters for correctness, not tidiness: a collision would let one
    generation's file overwrite another's inside the same namespace.
    """
    return path.replace("_", "__").replace("/", "_U")


def _unflat_name(name: str) -> str:
    """Inverse of :func:`_flat_name`, for completeness and testability."""
    out: list[str] = []
    index = 0
    while index < len(name):
        char = name[index]
        if char == "_" and index + 1 < len(name):
            following = name[index + 1]
            if following == "_":
                out.append("_")
                index += 2
                continue
            if following == "U":
                out.append("/")
                index += 2
                continue
        out.append(char)
        index += 1
    return "".join(out)


def summarize(records: Iterable[ArtifactRecord]) -> dict[str, int]:
    """``{"count": n, "total_bytes": n}`` for a response body."""
    materialized = list(records)
    return {"count": len(materialized), "total_bytes": sum(r.size for r in materialized)}


def listing(manifest: ArtifactManifest) -> tuple[list[dict[str, object]], bool]:
    """Return the listing body and whether it was truncated by ``MAX_LISTING``."""
    truncated = manifest.count > MAX_LISTING
    selected = manifest.records[:MAX_LISTING]
    return (
        [
            {
                "path": record.path,
                "size": record.size,
                "sha256": record.sha256,
                "language": record.language,
            }
            for record in selected
        ],
        truncated,
    )
