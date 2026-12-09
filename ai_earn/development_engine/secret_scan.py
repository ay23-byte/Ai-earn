"""High-confidence secret checks for AI-authored workspace text."""

from __future__ import annotations

import re


_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-(?:live|proj|svc)?-?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"),
    re.compile(r"\bya29\.[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|private[_-]?key)"
        r"\s*[:=]\s*['\"]?([A-Za-z0-9/+=_.-]{16,})"
    ),
)


def contains_secret_material(value: str) -> bool:
    """Detect common credential formats without logging or echoing the match."""
    if not isinstance(value, str):
        return False
    return any(pattern.search(value) is not None for pattern in _PATTERNS)
