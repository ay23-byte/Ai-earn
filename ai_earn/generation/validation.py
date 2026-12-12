"""Structural validation for AI-authored generated projects.

The engine treats provider output as untrusted input. Before a single byte is
written or a line is executed, a candidate project must satisfy:

* every path is a normalised POSIX relative path confined to the project root;
* every import resolves to the standard library (local mode is stdlib-only);
* the project stays inside configured file-count and size bounds;
* no secret-like material is present.

Where the existing QA layer already implements a check, it is reused rather than
re-implemented, so the template path and the AI path are graded by the same rules
(``plan.md`` section 1).

The import gate is deliberately a *static* check with a known limitation: a module
name assembled at runtime (``__import__("req" + "uests")``) is invisible to it.
That is not a gap in this module's contract -- it is why the build sandbox also has
no third-party site-packages and no network, so such an import still fails at
runtime. ``tests/test_generation_validation.py`` states this openly instead of
implying the static scan is airtight.
"""
from __future__ import annotations

import ast
import sys
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Iterable, Mapping

from ..product_qa import _secret_scan

__all__ = [
    "GenerationValidationError",
    "ImportViolation",
    "InvalidPath",
    "ProjectLimits",
    "ValidatedProject",
    "validate_path",
    "validate_project",
    "project_local_modules",
    "scan_imports",
]


class GenerationValidationError(ValueError):
    """A candidate project violates a structural rule and may not be built."""


class InvalidPath(GenerationValidationError):
    """A path is absolute, traversing, non-POSIX, or otherwise unsafe."""


class ImportViolation(GenerationValidationError):
    """Source imports a module outside the standard library."""


@dataclass(frozen=True)
class ProjectLimits:
    """Hard bounds. Exceeding any of these is a failure, never a truncation."""

    MAX_FILES: int = 200
    MAX_FILE_BYTES: int = 256 * 1024
    MAX_TOTAL_BYTES: int = 4 * 1024 * 1024
    MAX_PATH_CHARS: int = 240

    def as_dict(self) -> dict[str, int]:
        return {
            "max_files": self.MAX_FILES,
            "max_file_bytes": self.MAX_FILE_BYTES,
            "max_total_bytes": self.MAX_TOTAL_BYTES,
            "max_path_chars": self.MAX_PATH_CHARS,
        }


LIMITS = ProjectLimits()

# Local mode is standard-library only (constitution VI). ``sys.stdlib_module_names``
# is exactly the right authority: it is the interpreter's own list, so it does not
# go stale the way a hand-maintained allowlist would.
_STDLIB: frozenset[str] = frozenset(getattr(sys, "stdlib_module_names", frozenset()))

# ``__future__`` is a real package that is not in stdlib_module_names on every
# version, and is always safe.
_ALWAYS_ALLOWED = frozenset({"__future__"})


@dataclass(frozen=True)
class ValidatedProject:
    """A project that passed every structural gate, with its measured shape."""

    files: Mapping[str, bytes]
    paths: tuple[str, ...]
    total_bytes: int

    @property
    def file_count(self) -> int:
        return len(self.paths)


def validate_path(raw: object) -> str:
    """Return ``raw`` unchanged if it is a safe relative POSIX path, else raise.

    The offending path is included in the message: an owner who is told only that
    "a path is invalid" cannot correct the request.
    """
    if not isinstance(raw, str) or not raw:
        raise InvalidPath(f"Generated project path must be a non-empty string: {raw!r}")
    if not raw.strip():
        raise InvalidPath(f"Generated project path must not be blank: {raw!r}")
    if len(raw) > LIMITS.MAX_PATH_CHARS:
        raise InvalidPath(f"Generated project path is too long ({len(raw)} chars): {raw[:60]!r}...")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise InvalidPath(f"Generated project path contains control characters: {raw!r}")
    # A backslash is a separator on Windows. Accepting it would make the on-disk
    # location platform-dependent, so it is refused outright.
    if "\\" in raw:
        raise InvalidPath(f"Generated project path must use forward slashes, not backslashes: {raw}")
    if raw.startswith("/"):
        raise InvalidPath(f"Generated project path must be relative, not absolute: {raw}")
    # Drive-letter / scheme-like prefixes ("C:x", "file:x").
    head = raw.split("/", 1)[0]
    if len(head) >= 2 and head[1] == ":":
        raise InvalidPath(f"Generated project path must not contain a drive letter: {raw}")
    path = PurePosixPath(raw)
    if path.is_absolute():
        raise InvalidPath(f"Generated project path must be relative: {raw}")
    parts = path.parts
    if not parts:
        raise InvalidPath(f"Generated project path is empty: {raw!r}")
    for part in parts:
        if part in {"", ".", ".."}:
            raise InvalidPath(f"Generated project path contains an unsafe segment {part!r}: {raw}")
    if raw != str(path):
        # "app//api.py" or "app/api.py/" normalise to something different, which
        # means the caller wrote an ambiguous path.
        raise InvalidPath(f"Generated project path is not normalised: {raw}")
    return raw


def _confined(path: str, root: str) -> None:
    """Defence in depth: the resolved path must stay under the project root.

    ``PurePosixPath`` is deliberately non-touching (no filesystem access), so there
    is no ``resolve()`` -- and no ``..`` for a normalised input to begin with.
    ``validate_path`` has already rejected traversal; this is the belt to its braces.
    """
    root_path = PurePosixPath(root)
    candidate = root_path / path
    try:
        candidate.relative_to(root_path)
    except ValueError as exc:
        raise InvalidPath(f"Generated project path escapes the project root: {path}") from exc


def project_local_modules(files: Mapping[str, object]) -> frozenset[str]:
    """Top-level module names the project itself provides.

    A generated WSGI app legitimately does ``import app.server`` for its own
    package. "Standard-library only" forbids *third-party* dependencies, not the
    project's own modules, so those names are collected here and allowed.
    """
    names: set[str] = set()
    for raw in files:
        if not isinstance(raw, str) or not raw:
            continue
        parts = raw.split("/")
        head = parts[0]
        if len(parts) == 1:
            if head.endswith(".py"):
                names.add(head[:-3])
            continue
        names.add(head)  # a directory: treat the top-level name as importable
    return frozenset(names)


def scan_imports(path: str, source: bytes, *, local_modules: frozenset[str] = frozenset()) -> list[str]:
    """Return sorted third-party module names imported by ``source``.

    Non-Python files are skipped. Unparseable Python raises a validation error
    rather than being waved through: source the engine cannot read is source it
    cannot vouch for.
    """
    if not path.endswith(".py"):
        return []
    text = source.decode("utf-8", errors="replace")
    try:
        tree = ast.parse(text, filename=path)
    except SyntaxError as exc:
        raise GenerationValidationError(f"Generated source is not valid Python: {path}: {exc.msg}") from exc
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import inside the project
                continue
            if node.module:
                found.add(node.module.split(".", 1)[0])
    return sorted(
        name
        for name in found
        if name and name not in _STDLIB and name not in _ALWAYS_ALLOWED and name not in local_modules
    )


def _check_bounds(files: Mapping[str, bytes], limits: ProjectLimits) -> int:
    """Reject an empty, oversized, or over-long project before anything is written."""
    if not files:
        raise GenerationValidationError("Generated project is empty.")
    if len(files) > limits.MAX_FILES:
        raise GenerationValidationError(
            f"Generated project has {len(files)} files, exceeding the {limits.MAX_FILES}-file limit."
        )
    total = 0
    for path, payload in files.items():
        if len(payload) > limits.MAX_FILE_BYTES:
            raise GenerationValidationError(
                f"Generated file exceeds the {limits.MAX_FILE_BYTES}-byte limit: "
                f"{path} ({len(payload)} bytes)."
            )
        total += len(payload)
    if total > limits.MAX_TOTAL_BYTES:
        raise GenerationValidationError(
            f"Generated project totals {total} bytes, exceeding the {limits.MAX_TOTAL_BYTES}-byte limit."
        )
    return total


def validate_project(
    files: Mapping[str, object],
    *,
    root: str = "",
    limits: ProjectLimits | None = None,
) -> ValidatedProject:
    """Validate a candidate project and return its measured shape.

    ``root`` is the directory the project will be written under; paths are checked
    for confinement against it. It defaults to the project itself.
    """
    if not isinstance(files, Mapping):
        raise GenerationValidationError("Generated project must be a mapping of path to bytes.")
    clean: dict[str, bytes] = {}
    for raw_path, payload in files.items():
        path = validate_path(raw_path)
        if not isinstance(payload, (bytes, bytearray)):
            raise GenerationValidationError(f"Generated file content must be bytes: {path}")
        if path in clean:
            raise GenerationValidationError(f"Generated project contains duplicate path: {path}")
        clean[path] = bytes(payload)

    effective_limits = limits or LIMITS
    total = _check_bounds(clean, effective_limits)
    if root:
        for path in clean:
            _confined(path, root)

    local_modules = project_local_modules(clean)
    for path, payload in clean.items():
        offenders = scan_imports(path, payload, local_modules=local_modules)
        if offenders:
            raise ImportViolation(
                f"Generated source in {path} imports non-standard-library module(s): {', '.join(offenders)}. "
                "Local mode is standard-library only."
            )

    ok, hits = _secret_scan(clean)
    if not ok:
        raise GenerationValidationError(
            f"Generated project contains secret-like content in: {', '.join(hits)}"
        )

    return ValidatedProject(files=dict(clean), paths=tuple(sorted(clean)), total_bytes=total)


def stdlib_names() -> Iterable[str]:
    """Exposed for diagnostics and tests: the interpreter's own stdlib list."""
    return sorted(_STDLIB)
