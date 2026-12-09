"""Deterministic, bounded ZIP packaging for generated application projects."""
from __future__ import annotations

import io
import stat
import zipfile
from typing import Mapping


MAX_ARCHIVE_BYTES = 10 * 1024 * 1024
MAX_PROJECT_FILE_BYTES = 2 * 1024 * 1024


def package_project(files: Mapping[str, bytes], *, max_archive_bytes: int = MAX_ARCHIVE_BYTES) -> bytes:
    """Build and reopen-test a deterministic ZIP without accepting unsafe paths."""
    if not files or len(files) > 64:
        raise ValueError("A generated project must contain between 1 and 64 files.")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path, content in sorted(files.items()):
            parts = path.split("/")
            if (
                not isinstance(path, str)
                or not parts
                or path.startswith("/")
                or "\\" in path
                or any(part in {"", ".", ".."} for part in parts)
                or any(ord(char) < 32 for char in path)
            ):
                raise ValueError("Generated project contains an unsafe archive path.")
            if not isinstance(content, bytes) or len(content) > MAX_PROJECT_FILE_BYTES:
                raise ValueError("Generated project contains an invalid or oversized file.")
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, content)
            if buffer.tell() > max_archive_bytes:
                raise ValueError("Generated application archive exceeds the package size limit.")
    payload = buffer.getvalue()
    if len(payload) > max_archive_bytes:
        raise ValueError("Generated application archive exceeds the package size limit.")
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as check:
            if check.testzip() is not None:
                raise ValueError("Generated application archive failed ZIP integrity validation.")
            if set(check.namelist()) != set(files):
                raise ValueError("Generated application archive does not match its source file set.")
    except zipfile.BadZipFile as exc:
        raise ValueError("Generated application archive is not a valid ZIP file.") from exc
    return payload
