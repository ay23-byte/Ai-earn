"""Operator observability CLI: DB/storage health, queue depth, costs, and alerts (PR #112)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Mapping

from ai_earn.observability import (
    AlertThresholds,
    ObservabilityCollector,
    dispatch_alerts,
)
from ai_earn.storage.artifact_store import resolve_artifact_store
from ai_earn.storage.backend import create_storage_stores, resolve_storage_backend
from ai_earn.worker.cloud_worker import _resolve_worker_store


def evaluate_ops_status(
    environ: Mapping[str, str] | None = None,
    *,
    collector: ObservabilityCollector | None = None,
    thresholds: AlertThresholds | None = None,
    dispatch_webhook: bool = False,
) -> dict[str, Any]:
    """Collect a sanitized operational snapshot across DB, storage, queue, and cost telemetry."""
    env = os.environ if environ is None else environ
    obs = collector if collector is not None else ObservabilityCollector()
    state_storage = None
    queue_storage = None
    artifact_store = None
    init_error: str | None = None
    try:
        backend = resolve_storage_backend(env)
        if backend == "postgres":
            _, state_storage = create_storage_stores(env)
        else:
            auth_db = env.get("AI_EARN_AUTH_DB")
            state_db = env.get("AI_EARN_STATE_DB")
            _, state_storage = create_storage_stores(env, auth_db=auth_db, state_db=state_db)
        queue_storage, _ = _resolve_worker_store(state_storage)
    except Exception as exc:
        init_error = type(exc).__name__

    try:
        if any(
            str(env.get(k, "")).strip()
            for k in ("AI_EARN_S3_BUCKET", "AI_EARN_ARTIFACT_BACKEND", "AI_EARN_ARTIFACT_DIR")
        ):
            artifact_store = resolve_artifact_store(env)
    except Exception as exc:
        if init_error is None:
            init_error = type(exc).__name__

    snap = obs.snapshot(
        state_storage,
        queue_storage=queue_storage,
        artifact_store=artifact_store,
        thresholds=thresholds,
        log_alerts=False,
    )
    if init_error is not None:
        snap["init_error"] = init_error
    if dispatch_webhook and snap["alerts"]:
        snap["dispatch"] = dispatch_alerts(
            snap["alerts"],
            webhook_url=str(env.get("AI_EARN_ALERT_WEBHOOK_URL", "") or ""),
        )
    return snap


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect Ai-earn operational health, queue, costs, and alerts.")
    parser.add_argument("--json", action="store_true", help="Emit full JSON operational snapshot.")
    parser.add_argument("--prometheus", action="store_true", help="Emit Prometheus text exposition format.")
    parser.add_argument("--check-alerts", action="store_true", help="Exit 1 if any critical alerts are active.")
    parser.add_argument("--dispatch-alerts", action="store_true", help="Log and optionally dispatch active alerts.")
    args = parser.parse_args(argv)

    obs = ObservabilityCollector()
    snap = evaluate_ops_status(collector=obs, dispatch_webhook=args.dispatch_alerts)
    if args.prometheus:
        sys.stdout.write(obs.to_prometheus_text(snap))
    elif args.json:
        print(json.dumps(snap, indent=2, sort_keys=True))
    else:
        health = snap["health"]
        queue = snap["queue"]
        alerts = snap["alert_summary"]
        print(
            f"Ai-earn Ops Status: db_ok={health['db_ok']} ({health['db_latency_ms']}ms) "
            f"storage_ok={health['storage_ok']} queued={queue['queued']} "
            f"expired_leases={queue['expired_leases']} alerts={alerts['total']} "
            f"(critical={alerts['critical']}, warning={alerts['warning']})"
        )
    if args.check_alerts and snap["alert_summary"]["critical"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
