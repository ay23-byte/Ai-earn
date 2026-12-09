"""Compile project Python source without executing or writing back to the workspace."""

from __future__ import annotations

import os
from pathlib import Path
import sys


ROOT = Path("/workspace")
MAX_FILES = 5000
MAX_SOURCE_BYTES = 64 * 1024 * 1024


def main() -> int:
    count = 0
    total_bytes = 0
    for directory, subdirectories, filenames in os.walk(ROOT, followlinks=False):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if not (Path(directory) / name).is_symlink()
        )
        for filename in sorted(filenames):
            if not filename.endswith(".py"):
                continue
            source_path = Path(directory) / filename
            if source_path.is_symlink():
                print(f"Refusing symlink source: {source_path}", file=sys.stderr)
                return 2
            count += 1
            if count > MAX_FILES:
                print("Python source file count exceeds the build limit.", file=sys.stderr)
                return 2
            try:
                source = source_path.read_bytes()
            except OSError:
                print(f"Could not read Python source: {source_path}", file=sys.stderr)
                return 2
            total_bytes += len(source)
            if total_bytes > MAX_SOURCE_BYTES:
                print("Python source bytes exceed the build limit.", file=sys.stderr)
                return 2
            try:
                compile(source, str(source_path), "exec", dont_inherit=True)
            except (SyntaxError, UnicodeError, ValueError) as exc:
                location = f"{source_path}:{getattr(exc, 'lineno', 1)}"
                print(f"{location}: {type(exc).__name__}: {exc}", file=sys.stderr)
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
