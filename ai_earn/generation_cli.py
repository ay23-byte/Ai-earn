"""Interactive owner commands for Feature 012 live-provider acceptance.

Every command signs the owner in on a real terminal. Passwords and provider keys
are never accepted as arguments or from a pipe, and a flag alone authorizes nothing.
"""
from __future__ import annotations

import argparse
import getpass
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Mapping, Sequence, TextIO

from .auth import SESSION_SECONDS, AuthError, AuthService
from .auth_cli import _secret
from .auth_storage import AuthStorage, StorageError
from .config import ConfigurationError, load_settings
from .generation.live_acceptance import (
    LiveAcceptance,
    LiveAcceptanceError,
    clean_code_sha,
    load_scenario,
    prepare_scenario,
    require_execution_host,
    require_live_provider,
)
from .generation.provider_factory import ProviderConfigError
from .state_storage import StateStorage, StateStorageError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ai_earn generation", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare-scenario", help="create the draft acceptance specification (no provider call)")
    live = commands.add_parser("accept-live", help="show the disclosure; with --approve-live, ask to run it")
    live.add_argument("--specification", required=True)
    live.add_argument("--approve-live", action="store_true")
    for name, text in (
        ("live-verify", "re-check recorded evidence in Chromium (no provider call)"),
        ("live-report", "show or export the latest report"),
        ("live-review", "record the owner's decision on the latest report"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--generation", required=True)
        if name == "live-report":
            command.add_argument("--export", type=Path, metavar="NEW_DIRECTORY")
    return parser


def _ask(prompt: str, stdin: TextIO, out: TextIO) -> str:
    out.write(prompt)
    out.flush()
    return stdin.readline().rstrip("\r\n")


def _login(service: AuthService, stdin: TextIO, out: TextIO, err: TextIO) -> str:
    username = _ask("Owner username: ", stdin, out)
    return service.login(username, _secret("Password: ", err))


def _summary(result: Mapping[str, Any], out: TextIO) -> int:
    report = result["report"]
    out.write(
        f"\nResult: {report['result']}\n"
        + (f"Failed stage: {report['failed_stage']} ({report['failure_code']})\n" if report["failed_stage"] else "")
        + "".join(f"  - {item}\n" for item in report["problems"])
        + f"Provider calls: {report['provider_calls']['calls_started']} of {report['provider_calls']['call_ceiling']}\n"
        f"Generation: {report['generation_id']}\n"
        f"Artifact SHA-256: {report['artifact_sha256'] or 'none'}\n"
        f"Report SHA-256: {result['report_sha256']}\n"
        "Nothing was published or deployed.\n"
    )
    if report["mode"] == "external" and report["provider_calls"]["destination_is_loopback"]:
        out.write(
            "Note: the 'external' provider is a loopback address. This proves the pipeline, "
            "but only you can confirm that a real model answered there.\n"
        )
    return 0 if report["result"] == "passed" else 1


def _accept(runner: LiveAcceptance, args: argparse.Namespace, relogin: Any, stdin: TextIO, out: TextIO) -> int:
    disclosed = runner.disclose(args.specification)
    grant = disclosed["disclosure"]
    out.write(
        "\nLive acceptance disclosure\n"
        f"  Provider: {disclosed['provider']} ({disclosed['mode']})\n"
        f"  Model: {disclosed['model']}\n"
        f"  Specification: {disclosed['specification_id']}\n"
        f"  Revision: {disclosed['revision_id']}\n"
        f"  Revision SHA-256: {disclosed['revision_hash']}\n"
        f"  Call ceiling: {disclosed['provider_call_ceiling']}\n"
        f"  Output tokens per call: {disclosed['output_token_ceiling']}\n"
        f"  Time limit per call: {runner.call_timeout_seconds} seconds\n"
        f"  Configuration SHA-256: {grant['provider_config_sha256']}\n"
        f"  Disclosure SHA-256: {grant['sha256']}\n\n{grant['text']}\n\n"
    )
    if not args.approve_live:
        out.write("No provider was contacted. Run again with --approve-live to be asked for authorization.\n")
        return 0
    phrase = f"AUTHORIZE {grant['sha256'][:12]}"
    if _ask(f"Type '{phrase}' to authorize this one run, or anything else to stop: ", stdin, out) != phrase:
        out.write("Not authorized. No provider was contacted.\n")
        return 2
    generation_id = runner.authorize(args.specification, disclosed)
    out.write(f"Authorized generation {generation_id}. Running; this can take several minutes.\n")
    out.flush()
    began = time.monotonic()
    runner.execute(generation_id)
    if time.monotonic() - began > SESSION_SECONDS / 2:
        # Slow models can outlast a session, and Chromium needs one that stays valid.
        out.write("The run took a while. Sign in again to verify the stored result.\n")
        runner.use_token(relogin())
    return _summary(runner.verify(generation_id), out)


def run(args: Sequence[str], environ: Mapping[str, str], stdin: TextIO, out: TextIO, err: TextIO) -> int:
    try:
        parsed = _parser().parse_args(list(args))
    except SystemExit as exc:
        return int(exc.code or 0)
    if not stdin.isatty() or not out.isatty():
        err.write("Live acceptance requires an interactive terminal.\n")
        return 2
    tokens: list[str] = []
    server = service = None
    try:
        if load_settings(environ).environment == "production":
            raise LiveAcceptanceError("Live acceptance is not available in the production environment.")
        auth_path, state_path = environ.get("AI_EARN_AUTH_DB", ""), environ.get("AI_EARN_STATE_DB", "")
        if not auth_path or not state_path:
            raise LiveAcceptanceError("Set AI_EARN_AUTH_DB and AI_EARN_STATE_DB to the existing databases.")
        scenario, provider, code_sha = load_scenario(), None, ""
        if parsed.command in {"accept-live", "live-verify"}:
            code_sha = clean_code_sha()
            require_execution_host()
        if parsed.command == "accept-live":
            provider = require_live_provider(environ)
        service = AuthService(AuthStorage(Path(auth_path), create=False))
        state = StateStorage(Path(state_path))

        def login() -> str:
            assert service is not None
            tokens.append(_login(service, stdin, out, err))
            return tokens[-1]

        token = login()
        from .dashboard_metrics import DashboardMetrics
        from .local_server import DASHBOARD_ROOT, EarnOSHandler, EarnOSHTTPServer

        server = EarnOSHTTPServer(
            ("127.0.0.1", 0), EarnOSHandler, service, state, DashboardMetrics(service, state), DASHBOARD_ROOT,
            generation_provider=provider,
        )
        if parsed.command == "prepare-scenario":
            draft = prepare_scenario(server.workspace_api, token, scenario)
            out.write(
                f"Draft specification {draft['id']} created. It is not approved.\n"
                "Next: open the app, review the specification, approve it and acknowledge its fit.\n"
            )
            return 0
        runner = LiveAcceptance(server=server, token=token, code_sha=code_sha, scenario=scenario)
        if parsed.command == "accept-live":
            return _accept(runner, parsed, login, stdin, out)
        if parsed.command == "live-verify":
            return _summary(runner.verify(parsed.generation), out)
        digest, report = runner.latest_report(parsed.generation)
        out.write(json.dumps(report, indent=2, sort_keys=True) + f"\nReport SHA-256: {digest}\nHistory:\n")
        for item in runner.history(parsed.generation):
            out.write(f"  {item['occurred_at']} {item['event']} {item['binding']}\n")
        if parsed.command == "live-report":
            if parsed.export is not None:
                runner.export(parsed.generation, parsed.export)
                out.write(f"Exported the report, screenshots and source to {parsed.export}\n")
            return 0
        answer = _ask(
            f"Type 'ACCEPT {digest[:12]}' or 'REJECT {digest[:12]}'. This approves no release or publication: ",
            stdin, out,
        )
        decision, _, bound = answer.partition(" ")
        if bound != digest[:12] or decision not in {"ACCEPT", "REJECT"}:
            out.write("No review was recorded.\n")
            return 2
        runner.review(parsed.generation, digest, decision)
        out.write(f"Review recorded: {decision}.\n")
        return 0
    except (LiveAcceptanceError, ProviderConfigError, AuthError, StorageError, StateStorageError, ConfigurationError) as exc:
        err.write(str(exc) + "\n")
        return 2
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        err.write("Stopped. If a run was authorized, check it with: generation live-verify\n")
        return 2
    except (OSError, sqlite3.Error):
        err.write("The operation could not finish. If a run was authorized, check it with: generation live-verify\n")
        return 1
    except Exception as exc:
        # Exception text may contain request data, so only its type is shown.
        err.write(
            f"The operation failed unexpectedly ({type(exc).__name__}). "
            "If a run was authorized, check it with: generation live-verify\n"
        )
        return 1
    finally:
        if server is not None:
            server.server_close()
        if service is not None:
            for token in tokens:
                try:
                    service.logout(token)
                except (AuthError, StorageError, OSError, sqlite3.Error):
                    pass
