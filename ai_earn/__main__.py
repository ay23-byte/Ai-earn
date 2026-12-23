"""CLI entrypoint for offline tools and the loopback-only local web application."""

import json
import os
import sys
from typing import Mapping, Sequence, TextIO

from .config import ConfigurationError, load_settings
from .events import Event, write_event
from .responses import failure, success
from .status import current_status


def main(args: Sequence[str], environ: Mapping[str, str], out: TextIO, err: TextIO) -> int:
    if list(args) in (["serve"], ["serve", "--init"]):
        from .local_server import run as server_run
        try:
            serve_env = dict(environ)
            if list(args) == ["serve", "--init"]:
                from pathlib import Path
                from .auth_storage import AuthStorage, StorageError
                from .state_storage import StateStorageError
                from .tracker.helpers import _initialize_state

                data_dir = Path.home() / ".ai_earn"
                if not data_dir.exists():
                    if os.name == "nt":
                        from .windows_security import create_private_directory
                        create_private_directory(data_dir)
                    else:
                        data_dir.mkdir(mode=0o700, parents=True)
                auth_path = Path(serve_env.get("AI_EARN_AUTH_DB") or str(data_dir / "auth.sqlite3"))
                state_path = Path(serve_env.get("AI_EARN_STATE_DB") or str(data_dir / "state.sqlite3"))
                serve_env["AI_EARN_AUTH_DB"] = str(auth_path)
                serve_env["AI_EARN_STATE_DB"] = str(state_path)
                if not auth_path.exists():
                    AuthStorage(auth_path, create=True)
                if not state_path.exists():
                    _initialize_state(state_path)
            server_run(serve_env)
            return 0
        except (ConfigurationError, OSError, ValueError, StorageError, StateStorageError) as exc:
            err.write(str(exc) + "\n")
            return 2
        except KeyboardInterrupt:
            return 0

    if len(args) >= 1 and args[0] == "doctor":
        from .doctor_cli import run as doctor_run
        # `python -m ai_earn doctor` or `python -m ai_earn doctor --plan-init`
        # Accept any trailing args; pass them through without exposing secrets.
        return doctor_run(args[1:], environ, out, err)

    if len(args) >= 1 and args[0] == "health":
        from .health_cli import run as health_run
        return health_run(args[1:], environ, out, err)

    if len(args) == 2 and args[0] == "tracker":
        from .tracker_cli import run
        return run(args[1], environ, sys.stdin, out, err)

    if len(args) == 2 and args[0] == "auth":
        from .auth_cli import run
        return run(args[1], environ, sys.stdin, out, err)

    if list(args) == ["onboarding"]:
        from .onboarding_cli import run as onboarding_run
        return onboarding_run(environ, sys.stdin, out, err)

    if len(args) == 2 and args[0] == "dashboard":
        from .dashboard_cli import run
        return run(args[1], environ, sys.stdin, out, err)

    if len(args) == 2 and args[0] == "data":
        from .data_cli import run as data_run
        return data_run(args[1], environ, sys.stdin, out, err)

    if len(args) >= 1 and args[0] == "agent":
        from .agent.agent_cli import main as agent_main
        return agent_main(args[1:], environ, out, err)

    if len(args) >= 1 and args[0] == "generation":
        from .generation_cli import run as generation_run
        return generation_run(args[1:], environ, sys.stdin, out, err)

    if len(args) == 2 and args[0] == "production":
        from .production_config import production_summary
        import json as _j

        out.write(_j.dumps(production_summary(environ), indent=2, sort_keys=True) + "\n")
        return 0

    if list(args) != ["status"]:
        write_event(Event.INVALID_REQUEST, err)
        result = failure(
            "invalid_command",
            "Usage: python -m ai_earn status | auth {register|login|recover} | tracker {init|open} | dashboard snapshot | doctor [--plan-init|--json|--check-stale] | health [--json] [--with-backups] [--check-stale] | data {export|delete} | onboarding | production | generation {prepare-scenario|accept-live|live-verify|live-report|live-review} | serve",
        )
        out.write(json.dumps(result) + "\n")
        return 2

    try:
        settings = load_settings(environ)
        result = success(current_status(settings))
        write_event(Event.STATUS_REQUESTED, err, settings.log_level)
    except ConfigurationError as exc:
        write_event(Event.INVALID_CONFIGURATION, err)
        result = failure("invalid_configuration", str(exc))
        out.write(json.dumps(result) + "\n")
        return 2
    except Exception:
        # Never log or return exception text: it may contain secrets.
        write_event(Event.INTERNAL_ERROR, err)
        result = failure("internal_error", "An unexpected error occurred.")
        out.write(json.dumps(result) + "\n")
        return 1

    out.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], os.environ, sys.stdout, sys.stderr))
