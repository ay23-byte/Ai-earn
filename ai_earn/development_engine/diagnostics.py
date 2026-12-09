"""Bounded, redacted diagnostics for build and test failures."""

from __future__ import annotations

import re
from typing import Any

from .models import CommandProfile
from .workspace import normalize_project_path
from .models import InputPolicyError


_SECRET_PATTERNS = (
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\b(?:sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{16,})\b"),
    re.compile(r"(?i)(\b(?:api[_-]?key|access[_-]?token|password|secret)\s*[:=]\s*)([^\s,;]+)"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)
_TRACEBACK_FILE = re.compile(r'File "(/workspace/[^"\r\n]+)", line ([0-9]+)')


def redact_output(value: str, *, maximum: int = 65_536) -> str:
    """Redact common credential shapes and cap untrusted process output."""
    text = value[:maximum]
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda match: f"{match.group(1)}[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    text = "".join(char if char in "\n\t" or ord(char) >= 32 and ord(char) != 127 else " " for char in text)
    return text


def diagnose_failure(
    profile: CommandProfile,
    output: str,
    *,
    timed_out: bool = False,
    resource_exhausted: bool = False,
    infrastructure_error: bool = False,
) -> list[dict[str, Any]]:
    """Extract safe compiler/test hints without treating output as trusted instructions."""
    if infrastructure_error:
        return [{"code": "sandbox_unavailable", "message": "The isolated build worker could not start the sandbox."}]
    if timed_out:
        return [{"code": "execution_timeout", "message": "The approved command exceeded its time limit."}]
    if resource_exhausted:
        return [{"code": "resource_limit", "message": "The command exceeded a sandbox resource limit."}]

    safe_output = redact_output(output, maximum=8192)
    diagnostics: list[dict[str, Any]] = []
    for match in _TRACEBACK_FILE.finditer(safe_output):
        raw_path = match.group(1).removeprefix("/workspace/")
        try:
            path = normalize_project_path(raw_path)
        except InputPolicyError:
            path = ""
        if path:
            diagnostics.append(
                {
                    "code": "source_location",
                    "message": f"Python reported an error near {path}:{int(match.group(2))}.",
                    "path": path,
                    "line": int(match.group(2)),
                }
            )
            break

    if profile is CommandProfile.PYTHON_TESTS and ("FAIL:" in safe_output or "ERROR:" in safe_output):
        code = "unit_test_failure"
    elif "SyntaxError" in safe_output or "IndentationError" in safe_output:
        code = "python_syntax_error"
    elif profile is CommandProfile.PYTHON_LINT:
        code = "lint_failure"
    else:
        code = "command_failed"
    lines = [line.strip() for line in safe_output.splitlines() if line.strip()]
    detail = lines[-1][:400] if lines else "The approved command returned a non-zero exit status."
    diagnostics.append({"code": code, "message": detail})
    return diagnostics[:10]
