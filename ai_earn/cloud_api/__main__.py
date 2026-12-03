"""CLI entrypoint for Cloud API container roles (`migrate`, `serve`)."""

from __future__ import annotations

import json
import os
import sys
from typing import Mapping, Sequence, TextIO

from .runtime import build_cloud_app_from_env, run_cloud_migrations, run_cloud_preflight


def main(
    args: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    argv = list(sys.argv[1:] if args is None else args)
    env = os.environ if environ is None else environ
    stdout = sys.stdout if out is None else out
    stderr = sys.stderr if err is None else err

    cmd = argv[0] if argv else "serve"
    if cmd == "preflight":
        check_infra = "--check-infra" in argv[1:]
        try:
            summary = run_cloud_preflight(env, check_live_infra=check_infra)
        except Exception as exc:
            stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            return 2
        stdout.write(json.dumps(summary, sort_keys=True) + "\n")
        return 0 if summary.get("ok") else 2

    if cmd == "migrate":
        try:
            summary = run_cloud_migrations(env)
        except Exception as exc:
            stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            return 2
        stdout.write(json.dumps(summary) + "\n")
        return 0

    if cmd == "serve":
        try:
            app = build_cloud_app_from_env(env)
            uvicorn = __import__("uvicorn")
        except Exception as exc:
            stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            return 2
        host = env.get("AI_EARN_CLOUD_HOST", "0.0.0.0").strip() or "0.0.0.0"
        port_raw = env.get("PORT", env.get("AI_EARN_CLOUD_PORT", "8000")).strip()
        if not port_raw.isdigit() or not 1 <= int(port_raw) <= 65535:
            stderr.write(json.dumps({"ok": False, "error": "Invalid PORT value."}) + "\n")
            return 2
        uvicorn.run(
            app,
            host=host,
            port=int(port_raw),
            log_level=env.get("AI_EARN_LOG_LEVEL", "info").lower(),
            timeout_graceful_shutdown=25,
        )
        return 0

    stderr.write('{"ok":false,"error":"Usage: python -m ai_earn.cloud_api {serve|migrate|preflight}"}\n')
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
