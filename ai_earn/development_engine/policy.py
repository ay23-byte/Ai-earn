"""Strict command and identifier allow-lists for development jobs."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .models import CommandProfile, InputPolicyError


_COMMANDS: dict[CommandProfile, tuple[str, ...]] = {
    CommandProfile.PYTHON_COMPILE: ("python", "-B", "/usr/local/libexec/ai-earn-dev-compile.py"),
    CommandProfile.PYTHON_LINT: ("ruff", "check", "--no-cache", "."),
    CommandProfile.PYTHON_TESTS: ("python", "-B", "-m", "unittest", "discover", "-s", "tests", "-v"),
}
_PROFILE_ORDER = {
    CommandProfile.PYTHON_COMPILE: 0,
    CommandProfile.PYTHON_LINT: 1,
    CommandProfile.PYTHON_TESTS: 2,
}
_IDENTIFIER_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_IDEMPOTENCY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{7,127}\Z")
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")


def validate_identifier(value: str, field_name: str) -> str:
    if not isinstance(value, str) or _IDENTIFIER_RE.fullmatch(value) is None:
        raise InputPolicyError(f"Invalid {field_name}.")
    return value


def validate_actor_id(value: str) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or any(ord(char) < 33 or ord(char) == 127 for char in value)
    ):
        raise InputPolicyError("Invalid actor identity.")
    return value


def validate_idempotency_key(value: str) -> str:
    if not isinstance(value, str) or _IDEMPOTENCY_RE.fullmatch(value) is None:
        raise InputPolicyError("A valid idempotency key is required.")
    return value


def validate_sha256(value: str | None, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise InputPolicyError("A valid expected SHA-256 digest is required.")
    return value


def normalize_profiles(profiles: Sequence[str | CommandProfile]) -> tuple[CommandProfile, ...]:
    """Accept profile names only and require both compilation and unit tests."""
    if isinstance(profiles, (str, bytes)) or not isinstance(profiles, Sequence):
        raise InputPolicyError("Build profiles must be a list of approved profile names.")
    if not 2 <= len(profiles) <= len(CommandProfile):
        raise InputPolicyError("Choose two or three approved build profiles.")
    normalized: list[CommandProfile] = []
    for profile in profiles:
        try:
            normalized.append(profile if isinstance(profile, CommandProfile) else CommandProfile(profile))
        except (TypeError, ValueError) as exc:
            raise InputPolicyError("Build profile is not allow-listed.") from exc
    if len(set(normalized)) != len(normalized):
        raise InputPolicyError("Duplicate build profiles are not allowed.")
    if CommandProfile.PYTHON_COMPILE not in normalized or CommandProfile.PYTHON_TESTS not in normalized:
        raise InputPolicyError("Every build must compile Python and run unit tests.")
    return tuple(sorted(normalized, key=_PROFILE_ORDER.__getitem__))


def command_argv(profile: str | CommandProfile) -> tuple[str, ...]:
    """Return immutable argv for a profile; raw commands are never interpreted."""
    try:
        selected = profile if isinstance(profile, CommandProfile) else CommandProfile(profile)
        return _COMMANDS[selected]
    except (TypeError, ValueError, KeyError) as exc:
        raise InputPolicyError("Command is not allow-listed.") from exc
