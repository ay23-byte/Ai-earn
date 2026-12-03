"""CLI entrypoint for `python -m ai_earn agent {pair|run|status}` (PR #108)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any, Mapping, Sequence, TextIO

from .local_agent import LocalAgentClient, LocalAgentExecutor


def _default_config_path() -> Path:
    return Path.home() / ".ai_earn" / "agent-credentials.json"


def _write_private_json(path: Path, payload: Mapping[str, Any]) -> None:
    parent = path.parent
    if not parent.exists():
        if os.name == "nt":
            from ..windows_security import create_private_directory

            create_private_directory(parent)
        else:
            parent.mkdir(mode=0o700, parents=True)
    raw = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if os.name == "nt":
        from ..windows_security import create_private_file

        if path.exists():
            path.unlink()
        create_private_file(path)
        path.write_text(raw, encoding="utf-8")
    else:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, raw.encode("utf-8"))
        finally:
            os.close(fd)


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

    parser = argparse.ArgumentParser(prog="ai_earn agent", description="Optional outbound-only Local Agent.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pair = sub.add_parser("pair", help="Exchange a browser pairing code for a revocable Agent Token.")
    p_pair.add_argument("--server", required=True, help="Cloud API base URL (https://...)")
    p_pair.add_argument("--code", required=True, help="Single-use pairing code from Cloud Dashboard")
    p_pair.add_argument("--config", default=str(_default_config_path()), help="Private credentials JSON path")
    p_pair.add_argument("--allow-insecure-http", action="store_true", help="Allow loopback http:// for local tests")

    p_run = sub.add_parser("run", help="Run outbound-only polling loop (zero listening ports).")
    p_run.add_argument("--config", default=str(_default_config_path()), help="Private credentials JSON path")
    p_run.add_argument("--allow-dir", action="append", default=[], help="Allowlisted local directory (repeatable)")
    p_run.add_argument(
        "--ollama-url",
        default=env.get("AI_EARN_OLLAMA_URL", "http://127.0.0.1:11434"),
        help="Loopback Ollama HTTP endpoint",
    )
    p_run.add_argument("--poll-seconds", type=float, default=5.0, help="Polling interval in seconds")
    p_run.add_argument("--once", action="store_true", help="Poll and execute at most one job then exit")
    p_run.add_argument("--allow-insecure-http", action="store_true", help="Allow loopback http:// for local tests")

    p_status = sub.add_parser("status", help="Show paired local agent metadata (token redacted).")
    p_status.add_argument("--config", default=str(_default_config_path()), help="Private credentials JSON path")

    try:
        ns = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    cfg_path = Path(ns.config)
    if ns.command == "pair":
        try:
            client = LocalAgentClient(ns.server, allow_insecure_http=bool(ns.allow_insecure_http))
            paired = client.pair(ns.code)
            _write_private_json(
                cfg_path,
                {
                    "server_url": client.server_url,
                    "agent_id": paired["agent_id"],
                    "owner_id": paired["owner_id"],
                    "agent_name": paired["agent_name"],
                    "agent_token": paired["agent_token"],
                    "allowed_capabilities": paired["allowed_capabilities"],
                    "allow_insecure_http": bool(ns.allow_insecure_http),
                },
            )
            stdout.write(
                json.dumps(
                    {
                        "ok": True,
                        "agent_id": paired["agent_id"],
                        "agent_name": paired["agent_name"],
                        "allowed_capabilities": paired["allowed_capabilities"],
                        "config_path": str(cfg_path),
                    }
                )
                + "\n"
            )
            return 0
        except Exception as exc:
            stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
            return 2

    if not cfg_path.is_file():
        stderr.write(json.dumps({"ok": False, "error": "Agent credentials file not found; run 'pair' first."}) + "\n")
        return 2

    try:
        creds = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception as exc:
        stderr.write(json.dumps({"ok": False, "error": f"Invalid agent credentials file: {exc}"}) + "\n")
        return 2

    if ns.command == "status":
        stdout.write(
            json.dumps(
                {
                    "ok": True,
                    "server_url": creds.get("server_url"),
                    "agent_id": creds.get("agent_id"),
                    "agent_name": creds.get("agent_name"),
                    "allowed_capabilities": creds.get("allowed_capabilities"),
                    "token_present": bool(creds.get("agent_token")),
                }
            )
            + "\n"
        )
        return 0

    try:
        executor = LocalAgentExecutor(
            allowed_roots=[Path(d) for d in ns.allow_dir],
            ollama_url=ns.ollama_url,
        )
        client = LocalAgentClient(
            str(creds["server_url"]),
            agent_token=str(creds["agent_token"]),
            executor=executor,
            allow_insecure_http=bool(ns.allow_insecure_http or creds.get("allow_insecure_http")),
            poll_interval_seconds=float(ns.poll_seconds),
        )
        if ns.once:
            res = client.run_once()
            stdout.write(json.dumps({"ok": True, **res}) + "\n")
            return 0

        stop_event = threading.Event()

        def _handle_sig(_sig: int, _frame: object) -> None:
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, _handle_sig)
            except Exception:
                pass

        stdout.write(json.dumps({"ok": True, "status": "agent_started", "agent_id": creds.get("agent_id")}) + "\n")
        stdout.flush()
        while not stop_event.is_set():
            try:
                client.run_once()
            except Exception as exc:
                stderr.write(json.dumps({"ok": False, "error": str(exc)[:200]}) + "\n")
                stderr.flush()
            stop_event.wait(float(ns.poll_seconds))
        return 0
    except Exception as exc:
        stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
        return 2
