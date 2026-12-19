"""Cloud & operational observability: structured telemetry, latency/error/queue metrics,
DB/storage health probes, cost visibility, and threshold alerting (PR #112).

Standard-library only; never logs raw secrets, DSNs, cookies, or database paths.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import ipaddress
import json
import math
import socket
import time
import threading
from typing import Any
from urllib.parse import urlsplit
import urllib.request

from .storage.backend import check_integrity, schema_version, table_exists
from .structured_logging import StructuredLogger, get_logger, sanitize_route_label
from .connectors.safe_http import open_request


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(sorted_values[lo], 3)
    frac = rank - lo
    return round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac, 3)


@dataclass(frozen=True)
class AlertThresholds:
    """Configurable SLO & operational alert thresholds."""

    max_5xx_rate: float = 0.01
    min_5xx_samples: int = 20
    max_p95_latency_ms: float = 1500.0
    max_queue_depth: int = 100
    max_queue_age_seconds: int = 300
    max_failed_jobs: int = 5
    max_expired_leases: int = 1
    require_db_ok: bool = True
    require_storage_ok: bool = True


_DEFAULT_COST_CATEGORIES: tuple[str, ...] = (
    "ai_tokens_prompt",
    "ai_tokens_completion",
    "s3_put_bytes",
    "worker_job_runs",
    "connector_calls",
)


class ObservabilityCollector:
    """Thread-safe in-memory telemetry collector paired with live DB/storage/queue probes."""

    def __init__(
        self,
        *,
        max_samples: int = 500,
        logger: StructuredLogger | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._max_samples = max(10, int(max_samples))
        self._logger = logger
        self._started_at = int(time.time())

        # HTTP telemetry
        self._total_requests = 0
        self._status_2xx = 0
        self._status_4xx = 0
        self._status_5xx = 0
        self._latencies_ms: deque[float] = deque(maxlen=self._max_samples)
        self._route_stats: dict[str, dict[str, Any]] = {}

        # Worker telemetry
        self._worker_cycles = 0
        self._worker_enqueued = 0
        self._worker_completed = 0
        self._worker_failed = 0
        self._worker_recovered_leases = 0
        self._worker_cycle_latencies_ms: deque[float] = deque(maxlen=self._max_samples)

        # Operational cost / usage counters (never fabricated invoices; estimated local telemetry)
        self._cost_units: dict[str, int] = {k: 0 for k in _DEFAULT_COST_CATEGORIES}
        self._cost_paise: dict[str, int] = {k: 0 for k in _DEFAULT_COST_CATEGORIES}

    def _log(self) -> StructuredLogger:
        return self._logger if self._logger is not None else get_logger()

    def record_http_request(
        self,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        *,
        request_id: str | None = None,
        log: bool = True,
    ) -> None:
        clean_method = str(method or "GET").upper()[:12]
        route = sanitize_route_label(path)
        code = int(status_code)
        dur = max(0.0, float(duration_ms))

        with self._lock:
            self._total_requests += 1
            if 200 <= code < 400:
                self._status_2xx += 1
            elif 400 <= code < 500:
                self._status_4xx += 1
            elif code >= 500:
                self._status_5xx += 1
            self._latencies_ms.append(dur)

            key = f"{clean_method} {route}"
            entry = self._route_stats.get(key)
            if entry is None:
                entry = {
                    "method": clean_method,
                    "route": route,
                    "count": 0,
                    "errors_4xx": 0,
                    "errors_5xx": 0,
                    "latencies": deque(maxlen=200),
                }
                self._route_stats[key] = entry
            entry["count"] += 1
            if 400 <= code < 500:
                entry["errors_4xx"] += 1
            elif code >= 500:
                entry["errors_5xx"] += 1
            entry["latencies"].append(dur)

        if log:
            event = "http_error" if code >= 500 else "http_request"
            level = "ERROR" if code >= 500 else ("WARNING" if code >= 400 else "INFO")
            self._log().log(
                level,
                event,
                message=f"{clean_method} {route} -> {code}",
                request_id=request_id,
                fields={
                    "method": clean_method,
                    "route": route,
                    "status_code": code,
                    "latency_ms": round(dur, 3),
                },
            )

    def record_worker_cycle(
        self,
        *,
        enqueued: int = 0,
        completed: int = 0,
        failed: int = 0,
        recovered_leases: int = 0,
        duration_ms: float = 0.0,
    ) -> None:
        with self._lock:
            self._worker_cycles += 1
            self._worker_enqueued += max(0, int(enqueued))
            self._worker_completed += max(0, int(completed))
            self._worker_failed += max(0, int(failed))
            self._worker_recovered_leases += max(0, int(recovered_leases))
            self._worker_cycle_latencies_ms.append(max(0.0, float(duration_ms)))
            if completed > 0:
                self._cost_units["worker_job_runs"] += int(completed)

    def record_cost_event(
        self,
        category: str,
        *,
        units: int = 1,
        estimated_paise: int = 0,
        log: bool = False,
    ) -> None:
        clean_cat = str(category).strip().lower()[:48]
        if not clean_cat:
            raise ValueError("Cost category must be non-empty.")
        u = max(0, int(units))
        paise = max(0, int(estimated_paise))
        with self._lock:
            self._cost_units[clean_cat] = self._cost_units.get(clean_cat, 0) + u
            self._cost_paise[clean_cat] = self._cost_paise.get(clean_cat, 0) + paise
        if log:
            self._log().info(
                "cost_recorded",
                message=f"Recorded usage for {clean_cat}",
                fields={"category": clean_cat, "units": u, "estimated_paise": paise},
            )

    def http_summary(self) -> dict[str, Any]:
        with self._lock:
            samples = sorted(self._latencies_ms)
            total = self._total_requests
            rate_5xx = round(self._status_5xx / total, 6) if total else 0.0
            avg_ms = round(sum(samples) / len(samples), 3) if samples else 0.0
            top_routes: list[dict[str, Any]] = []
            for entry in sorted(self._route_stats.values(), key=lambda item: int(item["count"]), reverse=True)[:15]:
                rlat = sorted(entry["latencies"])
                top_routes.append(
                    {
                        "method": entry["method"],
                        "route": entry["route"],
                        "count": int(entry["count"]),
                        "errors_4xx": int(entry["errors_4xx"]),
                        "errors_5xx": int(entry["errors_5xx"]),
                        "p95_ms": _percentile(rlat, 95.0),
                    }
                )
            return {
                "total_requests": total,
                "status_2xx": self._status_2xx,
                "status_4xx": self._status_4xx,
                "status_5xx": self._status_5xx,
                "error_5xx_rate": rate_5xx,
                "avg_ms": avg_ms,
                "p50_ms": _percentile(samples, 50.0),
                "p95_ms": _percentile(samples, 95.0),
                "p99_ms": _percentile(samples, 99.0),
                "max_ms": round(samples[-1], 3) if samples else 0.0,
                "routes": top_routes,
            }

    def worker_summary(self) -> dict[str, Any]:
        with self._lock:
            samples = sorted(self._worker_cycle_latencies_ms)
            return {
                "cycles": self._worker_cycles,
                "enqueued_total": self._worker_enqueued,
                "completed_total": self._worker_completed,
                "failed_total": self._worker_failed,
                "recovered_leases_total": self._worker_recovered_leases,
                "cycle_p95_ms": _percentile(samples, 95.0),
            }

    def collect_queue_metrics(
        self,
        state_storage: Any,
        *,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        base: dict[str, Any] = {
            "available": False,
            "queued": 0,
            "leased": 0,
            "expired_leases": 0,
            "approval_required": 0,
            "blocked_emergency": 0,
            "failed": 0,
            "completed": 0,
            "oldest_queued_age_seconds": 0,
        }
        if state_storage is None:
            return base
        try:
            with state_storage.transaction() as conn:
                if not table_exists(conn, "worker_jobs"):
                    return base
                rows = conn.execute(
                    "SELECT status, COUNT(*) FROM worker_jobs GROUP BY status"
                ).fetchall()
                counts = {str(r[0]): int(r[1]) for r in rows}
                exp_row = conn.execute(
                    "SELECT COUNT(*) FROM worker_jobs WHERE status = 'leased' AND lease_until IS NOT NULL AND lease_until <= ?",
                    (ts,),
                ).fetchone()
                old_row = conn.execute(
                    "SELECT MIN(created_at) FROM worker_jobs WHERE status = 'queued'"
                ).fetchone()
                oldest_age = max(0, ts - int(old_row[0])) if old_row and old_row[0] is not None else 0
                return {
                    "available": True,
                    "queued": counts.get("queued", 0),
                    "leased": counts.get("leased", 0),
                    "expired_leases": int(exp_row[0]) if exp_row else 0,
                    "approval_required": counts.get("approval_required", 0),
                    "blocked_emergency": counts.get("blocked_emergency", 0),
                    "failed": counts.get("failed", 0),
                    "completed": counts.get("completed", 0),
                    "oldest_queued_age_seconds": oldest_age,
                }
        except Exception:
            return base

    def collect_db_and_storage_health(
        self,
        state_storage: Any,
        *,
        artifact_store: Any = None,
    ) -> dict[str, Any]:
        db_ok = False
        db_ver = 0
        db_integrity = "unavailable"
        db_start = time.perf_counter()
        if state_storage is not None:
            try:
                with state_storage.transaction() as conn:
                    db_ver = int(schema_version(conn))
                    db_integrity = str(check_integrity(conn))
                db_ok = db_ver >= 2 and db_integrity == "ok"
            except Exception:
                db_ok = False
        db_latency_ms = round((time.perf_counter() - db_start) * 1000.0, 3)

        storage_configured = artifact_store is not None
        storage_ok = True
        storage_latency_ms = 0.0
        if artifact_store is not None and hasattr(artifact_store, "healthcheck"):
            s_start = time.perf_counter()
            try:
                storage_ok = bool(artifact_store.healthcheck())
            except Exception:
                storage_ok = False
            storage_latency_ms = round((time.perf_counter() - s_start) * 1000.0, 3)

        return {
            "ok": bool(db_ok and storage_ok),
            "db_ok": db_ok,
            "db_latency_ms": db_latency_ms,
            "schema_version": db_ver,
            "integrity": db_integrity,
            "storage_configured": storage_configured,
            "storage_ok": storage_ok,
            "storage_latency_ms": storage_latency_ms,
        }

    def collect_cost_summary(self, state_storage: Any = None) -> dict[str, Any]:
        with self._lock:
            units = dict(self._cost_units)
            paise = dict(self._cost_paise)

        db_ai_prompt_tokens = 0
        db_ai_completion_tokens = 0
        db_ai_events = 0
        if state_storage is not None:
            try:
                with state_storage.transaction() as conn:
                    if table_exists(conn, "ai_token_usage"):
                        row = conn.execute(
                            "SELECT COUNT(*), COALESCE(SUM(prompt_tokens), 0), COALESCE(SUM(completion_tokens), 0) FROM ai_token_usage"
                        ).fetchone()
                        if row is not None:
                            db_ai_events = int(row[0] or 0)
                            db_ai_prompt_tokens = int(row[1] or 0)
                            db_ai_completion_tokens = int(row[2] or 0)
            except Exception:
                pass

        total_estimated_paise = sum(paise.values())
        return {
            "cost_basis": "local_telemetry",
            "estimated_only": True,
            "currency": "INR",
            "total_estimated_paise": total_estimated_paise,
            "runtime_units": units,
            "runtime_estimated_paise": paise,
            "db_ai_usage": {
                "events": db_ai_events,
                "prompt_tokens": db_ai_prompt_tokens,
                "completion_tokens": db_ai_completion_tokens,
            },
        }

    def evaluate_alerts(
        self,
        snapshot: dict[str, Any],
        *,
        thresholds: AlertThresholds | None = None,
        log_alerts: bool = False,
    ) -> list[dict[str, Any]]:
        cfg = thresholds if thresholds is not None else AlertThresholds()
        alerts: list[dict[str, Any]] = []

        health = snapshot.get("health") or {}
        http = snapshot.get("http") or {}
        queue = snapshot.get("queue") or {}

        if cfg.require_db_ok and not health.get("db_ok", False):
            alerts.append(
                {
                    "id": "db_unavailable",
                    "severity": "critical",
                    "metric": "health.db_ok",
                    "current_value": False,
                    "threshold": True,
                    "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-12",
                    "summary": "Database health probe failed or schema integrity is degraded.",
                }
            )
        if cfg.require_storage_ok and health.get("storage_configured") and not health.get("storage_ok", False):
            alerts.append(
                {
                    "id": "storage_unavailable",
                    "severity": "critical",
                    "metric": "health.storage_ok",
                    "current_value": False,
                    "threshold": True,
                    "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-12",
                    "summary": "Artifact storage (S3) healthcheck failed.",
                }
            )

        total_req = int(http.get("total_requests") or 0)
        rate_5xx = float(http.get("error_5xx_rate") or 0.0)
        if total_req >= cfg.min_5xx_samples and rate_5xx > cfg.max_5xx_rate:
            alerts.append(
                {
                    "id": "http_5xx_rate_high",
                    "severity": "critical",
                    "metric": "http.error_5xx_rate",
                    "current_value": rate_5xx,
                    "threshold": cfg.max_5xx_rate,
                    "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-12",
                    "summary": f"HTTP 5xx rate {rate_5xx:.2%} exceeds threshold {cfg.max_5xx_rate:.2%}.",
                }
            )

        p95_ms = float(http.get("p95_ms") or 0.0)
        if total_req >= 5 and p95_ms >= cfg.max_p95_latency_ms:
            alerts.append(
                {
                    "id": "http_p95_latency_high",
                    "severity": "warning",
                    "metric": "http.p95_ms",
                    "current_value": p95_ms,
                    "threshold": cfg.max_p95_latency_ms,
                    "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-12",
                    "summary": f"HTTP p95 latency {p95_ms}ms meets or exceeds {cfg.max_p95_latency_ms}ms.",
                }
            )

        if queue.get("available"):
            q_depth = int(queue.get("queued") or 0)
            q_age = int(queue.get("oldest_queued_age_seconds") or 0)
            q_failed = int(queue.get("failed") or 0)
            q_expired = int(queue.get("expired_leases") or 0)

            if q_depth > cfg.max_queue_depth:
                alerts.append(
                    {
                        "id": "worker_queue_backlog",
                        "severity": "warning",
                        "metric": "queue.queued",
                        "current_value": q_depth,
                        "threshold": cfg.max_queue_depth,
                        "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-11",
                        "summary": f"Queued worker jobs ({q_depth}) exceed threshold ({cfg.max_queue_depth}).",
                    }
                )
            if q_age > cfg.max_queue_age_seconds:
                alerts.append(
                    {
                        "id": "worker_queue_stale",
                        "severity": "warning",
                        "metric": "queue.oldest_queued_age_seconds",
                        "current_value": q_age,
                        "threshold": cfg.max_queue_age_seconds,
                        "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-11",
                        "summary": f"Oldest queued job age ({q_age}s) exceeds {cfg.max_queue_age_seconds}s.",
                    }
                )
            if q_failed >= cfg.max_failed_jobs:
                alerts.append(
                    {
                        "id": "worker_failed_jobs_high",
                        "severity": "warning",
                        "metric": "queue.failed",
                        "current_value": q_failed,
                        "threshold": cfg.max_failed_jobs,
                        "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-11",
                        "summary": f"Failed worker jobs ({q_failed}) reached threshold ({cfg.max_failed_jobs}).",
                    }
                )
            if q_expired >= cfg.max_expired_leases:
                alerts.append(
                    {
                        "id": "worker_expired_leases_detected",
                        "severity": "warning",
                        "metric": "queue.expired_leases",
                        "current_value": q_expired,
                        "threshold": cfg.max_expired_leases,
                        "runbook_ref": "docs/OPERATIONAL_RUNBOOKS.md#runbook-11",
                        "summary": f"Detected {q_expired} expired leased worker job(s) awaiting recovery.",
                    }
                )

        if log_alerts and alerts:
            log = self._log()
            for alert in alerts:
                lvl = "ERROR" if alert["severity"] == "critical" else "WARNING"
                log.log(
                    lvl,
                    "alert_triggered",
                    message=str(alert["summary"]),
                    fields={
                        "alert_id": alert["id"],
                        "severity": alert["severity"],
                        "metric": alert["metric"],
                    },
                )
        return alerts

    def snapshot(
        self,
        state_storage: Any = None,
        *,
        queue_storage: Any = None,
        artifact_store: Any = None,
        thresholds: AlertThresholds | None = None,
        now: int | None = None,
        log_alerts: bool = False,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        health = self.collect_db_and_storage_health(state_storage, artifact_store=artifact_store)
        queue = self.collect_queue_metrics(queue_storage if queue_storage is not None else state_storage, now=ts)
        http = self.http_summary()
        worker = self.worker_summary()
        costs = self.collect_cost_summary(state_storage)
        snap: dict[str, Any] = {
            "timestamp": ts,
            "uptime_seconds": max(0, ts - self._started_at),
            "live_blocked": True,
            "health": health,
            "http": http,
            "worker": worker,
            "queue": queue,
            "costs": costs,
        }
        alerts = self.evaluate_alerts(snap, thresholds=thresholds, log_alerts=log_alerts)
        snap["alerts"] = alerts
        snap["alert_summary"] = {
            "total": len(alerts),
            "critical": sum(1 for a in alerts if a["severity"] == "critical"),
            "warning": sum(1 for a in alerts if a["severity"] == "warning"),
        }
        return snap

    def to_prometheus_text(self, snapshot: dict[str, Any]) -> str:
        health = snapshot.get("health") or {}
        http = snapshot.get("http") or {}
        worker = snapshot.get("worker") or {}
        queue = snapshot.get("queue") or {}
        costs = snapshot.get("costs") or {}
        alert_sum = snapshot.get("alert_summary") or {}

        lines = [
            "# HELP ai_earn_db_up Whether the state database is healthy (1=up, 0=down).",
            "# TYPE ai_earn_db_up gauge",
            f"ai_earn_db_up {1 if health.get('db_ok') else 0}",
            "# HELP ai_earn_db_probe_latency_ms Latency of the database health probe in milliseconds.",
            "# TYPE ai_earn_db_probe_latency_ms gauge",
            f"ai_earn_db_probe_latency_ms {float(health.get('db_latency_ms') or 0.0)}",
            "# HELP ai_earn_storage_up Whether artifact storage is healthy (1=up, 0=down).",
            "# TYPE ai_earn_storage_up gauge",
            f"ai_earn_storage_up {1 if health.get('storage_ok') else 0}",
            "# HELP ai_earn_http_requests_total Total HTTP requests handled by Cloud API.",
            "# TYPE ai_earn_http_requests_total counter",
            f"ai_earn_http_requests_total {int(http.get('total_requests') or 0)}",
            "# HELP ai_earn_http_errors_5xx_total Total HTTP 5xx responses.",
            "# TYPE ai_earn_http_errors_5xx_total counter",
            f"ai_earn_http_errors_5xx_total {int(http.get('status_5xx') or 0)}",
            "# HELP ai_earn_http_latency_ms_p95 HTTP request latency p95 in milliseconds.",
            "# TYPE ai_earn_http_latency_ms_p95 gauge",
            f"ai_earn_http_latency_ms_p95 {float(http.get('p95_ms') or 0.0)}",
            "# HELP ai_earn_worker_jobs_completed_total Total worker jobs completed in process.",
            "# TYPE ai_earn_worker_jobs_completed_total counter",
            f"ai_earn_worker_jobs_completed_total {int(worker.get('completed_total') or 0)}",
            "# HELP ai_earn_worker_jobs_failed_total Total worker jobs failed in process.",
            "# TYPE ai_earn_worker_jobs_failed_total counter",
            f"ai_earn_worker_jobs_failed_total {int(worker.get('failed_total') or 0)}",
            "# HELP ai_earn_worker_queue_depth Current queued worker jobs in database.",
            "# TYPE ai_earn_worker_queue_depth gauge",
            f"ai_earn_worker_queue_depth {int(queue.get('queued') or 0)}",
            "# HELP ai_earn_worker_expired_leases Current expired worker leases in database.",
            "# TYPE ai_earn_worker_expired_leases gauge",
            f"ai_earn_worker_expired_leases {int(queue.get('expired_leases') or 0)}",
            "# HELP ai_earn_estimated_cost_paise Estimated operational cost telemetry in INR paise.",
            "# TYPE ai_earn_estimated_cost_paise counter",
            f"ai_earn_estimated_cost_paise {int(costs.get('total_estimated_paise') or 0)}",
            "# HELP ai_earn_alerts_active Active operational alerts.",
            "# TYPE ai_earn_alerts_active gauge",
            f"ai_earn_alerts_active {int(alert_sum.get('total') or 0)}",
        ]
        return "\n".join(lines) + "\n"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        raise ValueError("Alert webhook HTTP redirects are disallowed.")


def validate_alert_webhook_url(
    raw_url: str,
    *,
    allow_insecure_http_for_test: bool = False,
) -> str:
    """Validate an alert webhook URL and reject SSRF / embedded-credential targets."""
    cleaned = raw_url.strip()
    if not cleaned or any(c.isspace() for c in cleaned):
        raise ValueError("Alert webhook URL must be a valid https:// URL.")
    parts = urlsplit(cleaned)
    scheme_ok = parts.scheme == "https" or (allow_insecure_http_for_test and parts.scheme == "http")
    if not scheme_ok or not parts.netloc or not parts.hostname:
        raise ValueError("Alert webhook URL must be a valid https:// URL.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("Alert webhook URL must not embed credentials.")
    if allow_insecure_http_for_test:
        return cleaned

    host = parts.hostname.lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Private or loopback hosts are not allowed for alert webhooks.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError("Private or reserved IP addresses are not allowed for alert webhooks.")
    except ValueError as exc:
        if "not allowed" in str(exc):
            raise
        try:
            infos = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
            for info in infos:
                addr = info[4][0]
                if not isinstance(addr, str):
                    continue
                ip_obj = ipaddress.ip_address(addr.split("%")[0])
                if (
                    ip_obj.is_private
                    or ip_obj.is_loopback
                    or ip_obj.is_link_local
                    or ip_obj.is_multicast
                    or ip_obj.is_reserved
                    or ip_obj.is_unspecified
                ):
                    raise ValueError("Alert webhook host resolved to a non-public IP address.")
        except OSError:
            pass
    return cleaned


def dispatch_alerts(
    alerts: list[dict[str, Any]],
    *,
    webhook_url: str | None = None,
    allow_insecure_http_for_test: bool = False,
    logger: StructuredLogger | None = None,
) -> dict[str, Any]:
    """Emit structured alert logs and optionally post to a validated HTTPS webhook."""
    log = logger if logger is not None else get_logger()
    for alert in alerts:
        lvl = "ERROR" if alert.get("severity") == "critical" else "WARNING"
        log.log(
            lvl,
            "alert_triggered",
            message=str(alert.get("summary") or alert.get("id")),
            fields={
                "alert_id": str(alert.get("id") or ""),
                "severity": str(alert.get("severity") or "warning"),
                "metric": str(alert.get("metric") or ""),
            },
        )

    webhook_dispatched = False
    webhook_error: str | None = None
    clean_url = webhook_url.strip() if isinstance(webhook_url, str) else ""
    if clean_url and alerts:
        try:
            validated_url = validate_alert_webhook_url(
                clean_url,
                allow_insecure_http_for_test=allow_insecure_http_for_test,
            )
        except ValueError as exc:
            webhook_error = str(exc)
        else:
            body = json.dumps({"alerts": alerts, "count": len(alerts)}).encode("utf-8")
            req = urllib.request.Request(
                validated_url,
                data=body,
                method="POST",
                headers={"Content-Type": "application/json"},
            )
            try:
                with open_request(
                    req,
                    timeout=5,
                    allow_loopback=allow_insecure_http_for_test,
                ) as resp:
                    status = int(resp.getcode())
                    webhook_dispatched = 200 <= status < 300
                    if not webhook_dispatched:
                        webhook_error = f"HTTP {status}"
            except Exception as exc:
                webhook_error = type(exc).__name__

    return {
        "alert_count": len(alerts),
        "logged": len(alerts),
        "webhook_dispatched": webhook_dispatched,
        "webhook_error": webhook_error,
    }
