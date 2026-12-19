"""CLI entrypoint for the durable Cloud Worker container role."""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from typing import Any, Mapping, Sequence, TextIO

from ..cloud_api.runtime import require_postgres_backend
from ..observability import ObservabilityCollector, dispatch_alerts
from ..production_config import validate_cloud_production
from ..storage.artifact_store import resolve_artifact_store
from ..storage.backend import create_storage_stores
from .cloud_worker import CloudWorker


def _require_worker_production_env(environ: Mapping[str, str]) -> None:
    if environ.get("AI_EARN_ENV", "").strip() != "production":
        return
    checks = validate_cloud_production(environ, include_api_controls=False)
    failed = [
        c.id
        for c in checks
        if not c.passed and c.id not in {"cloud_http_tls_security", "infra_provisioned"}
    ]
    if failed:
        raise ValueError(
            f"Worker production environment validation failed closed ({', '.join(failed)})."
        )


def _evaluate_worker_alerts(
    obs: ObservabilityCollector,
    state_store: Any,
    worker: CloudWorker,
    *,
    artifact_store: Any = None,
    webhook_url: str | None = None,
) -> dict[str, Any]:
    snap = obs.snapshot(
        state_store,
        queue_storage=worker._worker_store,
        artifact_store=artifact_store,
        log_alerts=False,
    )
    alerts = list(snap.get("alerts") or [])
    if alerts:
        dispatch_alerts(alerts, webhook_url=webhook_url)
    return snap


def main(
    args: Sequence[str] | None = None,
    environ: Mapping[str, str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
    stop_event_override: threading.Event | None = None,
) -> int:
    argv = list(sys.argv[1:] if args is None else args)
    env = os.environ if environ is None else environ
    stdout = sys.stdout if out is None else out
    stderr = sys.stderr if err is None else err

    run_once_only = "--once" in argv
    try:
        _require_worker_production_env(env)
        require_postgres_backend(env)
        from ..generation.provider_factory import generation_provider_from_env

        generation_provider = generation_provider_from_env()
        auth_store, state_store = create_storage_stores(env, use_pool=True)
        artifact_store = resolve_artifact_store(env)
    except Exception as exc:
        stderr.write(json.dumps({"ok": False, "error": str(exc)}) + "\n")
        return 2

    poll_raw = env.get("AI_EARN_WORKER_POLL_SECONDS", "5").strip()
    try:
        poll_interval = float(poll_raw)
        if not 0.5 <= poll_interval <= 300.0:
            raise ValueError("out of range")
    except ValueError:
        stderr.write(json.dumps({"ok": False, "error": "Invalid AI_EARN_WORKER_POLL_SECONDS."}) + "\n")
        auth_store.close()
        state_store.close()
        return 2

    alert_webhook = env.get("AI_EARN_ALERT_WEBHOOK_URL", "").strip() or None
    obs = ObservabilityCollector()
    worker = CloudWorker(
        state_store,
        artifact_store=artifact_store,
        generation_provider=generation_provider,
        poll_interval_seconds=poll_interval,
        observability=obs,
    )
    if run_once_only:
        try:
            summary = worker.run_once()
            metrics = worker.collect_metrics()
            stdout.write(json.dumps({"ok": True, "summary": summary, "metrics": metrics}) + "\n")
            return 0
        finally:
            auth_store.close()
            state_store.close()

    stop_event = stop_event_override if stop_event_override is not None else threading.Event()

    def _handle_sig(_signum: int, _frame: object) -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _handle_sig)
        except Exception:
            pass

    stdout.write(json.dumps({"ok": True, "status": "worker_started", "poll_seconds": poll_interval}) + "\n")
    stdout.flush()
    cycle_count = 0
    try:
        while not stop_event.is_set():
            try:
                summary = worker.run_once()
                cycle_count += 1
                if (
                    int(summary.get("failed", 0) or 0) > 0
                    or int(summary.get("recovered_leases", 0) or 0) > 0
                    or cycle_count % 12 == 0
                ):
                    _evaluate_worker_alerts(
                        obs,
                        state_store,
                        worker,
                        artifact_store=artifact_store,
                        webhook_url=alert_webhook,
                    )
            except Exception as exc:
                stderr.write(json.dumps({"ok": False, "error": str(exc)[:200]}) + "\n")
                stderr.flush()
            stop_event.wait(poll_interval)
    finally:
        auth_store.close()
        state_store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
