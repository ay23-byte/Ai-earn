"""Automated tests for the offline foundation."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile


def private_temp_directory(case) -> Path:
    """Create a temporary directory the state layer will accept on every OS.

    ``StateStorage`` refuses to open a database whose parent directory is not
    genuinely private (``auth_storage._check_parent`` -> ``windows_security``).
    A bare ``tempfile.TemporaryDirectory`` satisfies that on POSIX because the
    directory is created mode 0700 under a private parent, but on Windows an
    ACL inherited from the temp root carries more than the two entries the
    verifier expects, so every state-backed test fails there with
    "Unexpected number of Windows ACL entries".

    ``create_private_directory`` is the repository's established way to build a
    directory with exactly the expected owner-only DACL; it is what the existing
    suites use. This helper exists so the Windows branch is written once instead
    of five times, and so a future change to that policy has one place to land.

    Registers cleanup on ``case`` and returns the created path.
    """
    holder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    case.addCleanup(holder.cleanup)
    root = Path(holder.name)
    target = root / "private"
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(target)
    else:
        target.mkdir(mode=0o700)
    return target
