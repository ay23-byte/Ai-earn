# Final Performance and Reliability Report

**Report date:** 2026-12-07 (UTC)
**Candidate benchmarked locally:** `13108439613c1d027fac65d9ed59c878758bab36`
**Code-fix commit:** `f6c48e5703607dec1a9c5374668bb738358b1553`
**Status at that snapshot:** **Controlled local benchmark PASS; production performance/reliability acceptance NOT VERIFIED.**

> **Historical evidence warning:** The measurements and schema-v33 release-gate output below belong to the dated candidate SHA named above; they are not the current dirty worktree, a live staging/production benchmark, or an SLO. Current local validation and limits are in [`TESTING.md`](TESTING.md) and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md). No production performance or reliability acceptance is claimed.

## Evidence and limits

A fresh `python3 -m tools.launch_readiness --json --with-load-benchmark` run on candidate `13108439613c1d027fac65d9ed59c878758bab36` completed successfully in the Linux sandbox. The synthetic benchmark reported:

| Metric | Result |
|---|---:|
| Synthetic tenants | 3 |
| Jobs completed / expected | 9 / 9 |
| Unique jobs completed | 9 |
| Exactly-once check | PASS |
| Critical alerts | 0 |
| Benchmark elapsed | 2,827.075 ms |
| HTTP p50 / p95 | 13.911 ms / 63.567 ms |
| Worker-cycle p95 | 213.754 ms |

These figures are controlled local synthetic-test measurements, not production load, availability, or an SLO commitment. The test did not exercise a live cloud deployment, real monitoring/alert delivery, production network, production database/storage, or a real incident/restore.

On that same candidate, `python3 -m tools.phase5_release_gate --json` passed: schema v33, 4 auth tables, 78 state tables, 76 FORCE-RLS tenant tables, and 37/37 required Phase 5 artifacts. The unified launch-readiness result reported `ready_for_controlled_staging_soak=true`, `ready_for_public_launch=false`, `infra_provisioned=false`, `live_blocked=true`, and external/human gates false. The generated release bundle verified its digest and exact SHA; it does not establish a production deployment.

The preceding exact code/test candidate `64a97f81593a77ba8c783dca6e24f36946702c15` passed all configured PR CI checks, including Windows, PostgreSQL, Cloud, Docker, and staging smoke. At the time this report was refreshed, CI for documentation candidate `13108439613c1d027fac65d9ed59c878758bab36` had passed Cloud, PostgreSQL, Python 3.13 Ubuntu, Docker, and Compose smoke; Python 3.11 Ubuntu and both Windows jobs were still running. Check the PR for the latest exact-head result before relying on that snapshot.

## Launch targets and current evidence

| Target / scenario | Status |
|---|---|
| Pilot HTTP 5xx rate <= 1% (after >= 20 requests) | NOT VERIFIED on a production target; no production 5xx measurement. |
| Pilot HTTP p95 < 1500 ms | Local synthetic p95 was 63.567 ms; production-target load test and pilot SLO compliance NOT VERIFIED. |
| Critical alerts = 0 | Local synthetic benchmark reported 0; live monitoring and alert delivery NOT VERIFIED. |
| Expired worker leases = 0 | Exactly-once check passed for 9 synthetic jobs; production queue/lease monitoring NOT VERIFIED. |
| Concurrent tenants, queue backlog, memory/CPU/storage growth | 3 synthetic tenants exercised; production workload and resource growth NOT VERIFIED. |
| DB/object-store outage, restart, recovery and rollback | CI and code tests exercise failure behavior; production service drills NOT VERIFIED. |

## Next action

Once a staging environment is explicitly approved and provisioned, run a reproducible load and failure-injection test there. Record exact SHA, workload shape, duration, sample count, p50/p95/p99, 5xx rate, resource use, alert outcomes, and recovery/rollback timings. Do not reuse local or historical measurements as current production evidence.
