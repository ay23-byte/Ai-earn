"""Operator CLI for anonymized Phase 7 pilot cohort & validation telemetry."""

from __future__ import annotations

import argparse
import json
import os
from typing import Any, Mapping

from ai_earn.cloud_api.security import PilotAccessConfig, load_pilot_access_config
from ai_earn.observability import ObservabilityCollector
from ai_earn.pilot_telemetry import collect_pilot_telemetry
from ai_earn.storage.backend import create_storage_stores, resolve_storage_backend
from ai_earn.worker.cloud_worker import _resolve_worker_store


def evaluate_pilot_status(
    environ: Mapping[str, str] | None = None,
    *,
    collector: ObservabilityCollector | None = None,
    window_days: int = 7,
) -> dict[str, Any]:
    """Collect anonymized cohort activation and workflow validation telemetry."""
    env = os.environ if environ is None else environ
    obs = collector if collector is not None else ObservabilityCollector()
    auth_storage = None
    state_storage = None
    queue_storage = None
    init_error: str | None = None
    try:
        backend = resolve_storage_backend(env)
        if backend == "postgres":
            auth_storage, state_storage = create_storage_stores(env)
        else:
            auth_db = env.get("AI_EARN_AUTH_DB")
            state_db = env.get("AI_EARN_STATE_DB")
            auth_storage, state_storage = create_storage_stores(
                env, auth_db=auth_db, state_db=state_db
            )
        queue_storage, _ = _resolve_worker_store(state_storage)
    except Exception as exc:
        init_error = type(exc).__name__

    try:
        pilot_cfg = load_pilot_access_config(env)
    except Exception as exc:
        if init_error is None:
            init_error = type(exc).__name__
        pilot_cfg = PilotAccessConfig()

    report = collect_pilot_telemetry(
        auth_storage,
        state_storage,
        queue_storage=queue_storage,
        pilot_config=pilot_cfg,
        observability=obs,
        window_days=window_days,
    )
    if init_error is not None:
        report["init_error"] = init_error
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect anonymized Ai-earn Phase 7 pilot cohort and activation telemetry."
    )
    parser.add_argument("--json", action="store_true", help="Emit full JSON pilot telemetry report.")
    parser.add_argument(
        "--window-days",
        type=int,
        default=7,
        help="Rolling lookback window in days (1..90, default 7).",
    )
    args = parser.parse_args(argv)

    report = evaluate_pilot_status(window_days=args.window_days)
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        cohort = report["cohort"]
        funnel = report["activation_funnel"]
        counts = funnel["counts"]
        rates = funnel["rates_pct"]
        print(
            f"Ai-earn Pilot Status (window={report['window_days']}d): "
            f"mode={cohort['pilot_mode']} accounts={cohort['total_accounts']} "
            f"active_sessions={cohort['active_sessions_now']} "
            f"activated_core={counts['activated_core_workflow']} "
            f"({rates['activated_core_workflow_pct']}%) "
            f"live_blocked={report['gates']['live_blocked']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
