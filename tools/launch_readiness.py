"""Unified Pre-Launch Readiness Gate & Concurrent Load Benchmark (PR #114).

Aggregates Phase 5/6 technical gates (`phase5_release_gate`, `production_deploy_gate`,
`security_verification`), runs an optional multi-tenant/worker concurrency benchmark with
`ObservabilityCollector` SLO checks, and truthfully reports remaining human/external gates.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Mapping

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.observability import AlertThresholds, ObservabilityCollector
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.worker.cloud_worker import CloudWorker
from tools.phase5_release_gate import evaluate_phase5_closure
from tools.production_deploy_gate import evaluate_production_foundation
from tools.security_verification import run_security_verification


def _make_private_dir(path: Path) -> None:
    if os.name == "nt":
        from ai_earn.windows_security import create_private_directory

        create_private_directory(path)
    else:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)


def run_load_benchmark(
    *,
    tenants: int = 3,
    jobs_per_tenant: int = 3,
    p95_slo_ms: float = 1500.0,
) -> dict[str, Any]:
    """Run a deterministic multi-tenant API-service & multi-worker load benchmark."""
    if tenants < 1 or jobs_per_tenant < 1:
        raise ValueError("tenants and jobs_per_tenant must be >= 1.")
    total_expected_jobs = tenants * jobs_per_tenant
    t_start = time.perf_counter()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        priv = Path(tmp) / "priv"
        _make_private_dir(priv)
        auth_store = AuthStorage(priv / "auth.sqlite3", create=True)
        state_store = StateStorage(priv / "state.sqlite3", create=True, confirmed=True)
        for ver in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(state_store, f"migrate_to_v{ver}")(priv / f"before-v{ver}.sqlite3", confirmed=True)

        auth = AuthService(auth_store)
        products = Products(auth, state_store)
        obs = ObservabilityCollector()
        worker = CloudWorker(state_store, observability=obs)
        worker.ensure_schema(apply_rls=False)

        tenant_tokens: list[tuple[str, str]] = []
        for idx in range(tenants):
            username = f"load_tenant_{idx}"
            pw = f"LoadBenchPass!{idx:03d}"
            auth.register(username, pw)
            token = auth.login(username, pw)
            profile = auth.profile(token)
            tenant_tokens.append((str(profile["id"]), str(token)))

        def _seed_tenant(item: tuple[int, tuple[str, str]]) -> list[str]:
            t_idx, (owner_id, token) = item
            created: list[str] = []
            for j_idx in range(jobs_per_tenant):
                t0 = time.perf_counter()
                products.create(
                    token,
                    f"Load Product {t_idx}-{j_idx}",
                    "Automated benchmark item",
                    "1.0.0",
                    19900,
                    operation_key=f"load-prod-{t_idx}-{j_idx}",
                )
                obs.record_http_request(
                    "POST",
                    "/api/v1/workspace/products",
                    201,
                    (time.perf_counter() - t0) * 1000.0,
                    log=False,
                )
                jid = worker.enqueue_job(owner_id, "opportunity_sync")
                created.append(jid)
            return created

        seeded_ids: list[str] = []
        with ThreadPoolExecutor(max_workers=min(4, tenants)) as pool:
            for res in pool.map(_seed_tenant, enumerate(tenant_tokens)):
                seeded_ids.extend(res)

        completed_ids: list[str] = []
        def _worker_drain() -> list[str]:
            local_done: list[str] = []
            for _ in range(total_expected_jobs + 2):
                out = worker.run_once(max_jobs=1)
                processed = out.get("processed") or []
                if not processed:
                    break
                for item in processed:
                    if item.get("status") == "completed":
                        local_done.append(str(item["job_id"]))
            return local_done

        with ThreadPoolExecutor(max_workers=2) as wpool:
            for wres in wpool.map(lambda _: _worker_drain(), range(2)):
                completed_ids.extend(wres)

        snap = obs.snapshot(
            state_store,
            queue_storage=worker._worker_store,
            thresholds=AlertThresholds(
                max_p95_latency_ms=p95_slo_ms,
                max_queue_depth=0,
                max_expired_leases=1,
            ),
            log_alerts=False,
        )

    elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 3)
    unique_completed = set(completed_ids)
    exactly_once_ok = (
        len(completed_ids) == total_expected_jobs
        and len(unique_completed) == total_expected_jobs
        and unique_completed == set(seeded_ids)
    )
    slo_ok = (
        snap["health"]["db_ok"]
        and snap["alert_summary"]["critical"] == 0
        and float(snap["http"]["p95_ms"]) < p95_slo_ms
    )
    return {
        "ok": exactly_once_ok and slo_ok,
        "tenants": tenants,
        "jobs_expected": total_expected_jobs,
        "jobs_completed": len(completed_ids),
        "unique_jobs_completed": len(unique_completed),
        "exactly_once_ok": exactly_once_ok,
        "elapsed_ms": elapsed_ms,
        "http_p50_ms": snap["http"]["p50_ms"],
        "http_p95_ms": snap["http"]["p95_ms"],
        "worker_cycle_p95_ms": snap["worker"]["cycle_p95_ms"],
        "critical_alerts": snap["alert_summary"]["critical"],
    }


def evaluate_launch_readiness(
    *,
    root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    check_env: bool = False,
    with_load_benchmark: bool = True,
    verify_ci_sha: str | None = None,
    repo: str = "ay23-byte/Ai-earn",
) -> dict[str, Any]:
    """Evaluate unified automated launch gates and truthful external/human blockers."""
    phase5 = evaluate_phase5_closure(root=root, verify_ci_sha=verify_ci_sha, repo=repo)
    prod = evaluate_production_foundation(
        root=root,
        environ=environ,
        check_env=check_env,
        verify_ci_sha=verify_ci_sha,
        repo=repo,
    )
    sec = run_security_verification()
    bench = run_load_benchmark() if with_load_benchmark else {"ok": True, "skipped": True}

    automated_ok = bool(phase5["ok"]) and bool(prod["ok"]) and bool(sec["ok"]) and bool(bench["ok"])
    infra_provisioned = bool(prod.get("infra_provisioned", False))
    external_pentest_completed = bool(sec.get("external_pentest_completed", False))
    human_accessibility_walkthrough_completed = False
    # These evidence-backed approvals are intentionally not inferred from an env flag,
    # CI success, repository documentation, or development-team assertions.
    launch_gates = {
        "infra_provisioned": infra_provisioned,
        "external_pentest_completed": external_pentest_completed,
        "human_accessibility_walkthrough_completed": human_accessibility_walkthrough_completed,
        "documented_acceptance_completed": False,
        "payment_configuration_approved": False,
        "operational_readiness_confirmed": False,
        "m11_live_payments_signed_off": False,
    }
    launch_blockers = [name for name, passed in launch_gates.items() if not passed]
    live_blocked = True

    return {
        "ok": automated_ok,
        "ready_for_controlled_staging_soak": automated_ok,
        "ready_for_public_launch": automated_ok and not launch_blockers,
        "live_blocked": live_blocked,
        "public_launch_gates": dict(launch_gates),
        "public_launch_blockers": launch_blockers,
        "human_and_external_gates": dict(launch_gates),
        "checks": {
            "phase5_release_gate": phase5,
            "production_deploy_gate": prod,
            "security_verification": sec,
            "load_benchmark": bench,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run unified Ai-earn pre-launch readiness gate.")
    parser.add_argument("--json", action="store_true", help="Emit full JSON launch readiness report.")
    parser.add_argument("--check-env", action="store_true", help="Require live production env configuration.")
    parser.add_argument(
        "--with-load-benchmark",
        action="store_true",
        default=True,
        help="Run concurrent multi-tenant and worker load benchmark (default: enabled).",
    )
    parser.add_argument("--skip-load-benchmark", action="store_true", help="Skip the load benchmark.")
    parser.add_argument("--verify-ci-sha", default=None, help="Verify green CI jobs for commit SHA.")
    parser.add_argument("--repo", default="ay23-byte/Ai-earn", help="GitHub owner/repo.")
    args = parser.parse_args(argv)

    report = evaluate_launch_readiness(
        check_env=args.check_env,
        with_load_benchmark=not args.skip_load_benchmark,
        verify_ci_sha=args.verify_ci_sha,
        repo=args.repo,
    )
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        bench = report["checks"]["load_benchmark"]
        blockers = ",".join(report["public_launch_blockers"]) or "none"
        print(
            f"Launch Readiness: automated_ok={report['ok']}, "
            f"controlled_staging_soak={report['ready_for_controlled_staging_soak']}, "
            f"public_launch={report['ready_for_public_launch']}, "
            f"live_blocked={report['live_blocked']}, "
            f"public_launch_blockers={blockers}, "
            f"load_p95_ms={bench.get('http_p95_ms', 'skipped')}"
        )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
