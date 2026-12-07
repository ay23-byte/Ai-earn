# Final Performance and Reliability Report

**Report date:** 2026-12-07 (UTC)
**Current code candidate:** `f6c48e5703607dec1a9c5374668bb738358b1553`
**Status:** **Production performance/reliability acceptance NOT VERIFIED.**

## Evidence and limits

A historical automated `tools.launch_readiness` run on baseline `59679c7226862ec38494af7b43b9bb165c1e2ac0` completed its deterministic benchmark with 9/9 jobs, 0 critical alerts, and HTTP p95 104.947 ms (reported as approximately 105 ms in [`FINAL_RELEASE_BASELINE_AUDIT.md`](FINAL_RELEASE_BASELINE_AUDIT.md)). The historical `tools.phase5_release_gate` reported 8 required jobs passing and 37/37 required artifacts. These were controlled automation/staging evidence, **not** a production workload test, and were not rerun as a fresh performance benchmark on `f6c48e5`.

The current PR checks include successful Ubuntu, PostgreSQL, Cloud API/S3/Worker and staging smoke jobs on [Python run 47835508144](https://github.com/ay23-byte/Ai-earn/actions/runs/47835508144) and [staging run 47835508271](https://github.com/ay23-byte/Ai-earn/actions/runs/47835508271). They do not establish live service load, SLO compliance under production traffic, or availability of real monitoring/alerting.

## Launch targets and current evidence

| Target / scenario | Status |
|---|---|
| HTTP 5xx rate <= 1% | NOT VERIFIED on a production target. |
| HTTP p95 <= 2000 ms | Historical controlled benchmark was below target; current production-SHA load test NOT VERIFIED. |
| Critical alerts = 0 | Historical automated run reported 0; live monitoring/alert delivery NOT VERIFIED. |
| Expired worker leases = 0 | CI tests exercise worker behavior; production queue/lease monitoring NOT VERIFIED. |
| Concurrent tenants, queue backlog, memory/CPU/storage growth | NOT VERIFIED under production workload. |
| DB/object-store outage, restart, recovery and rollback | Automated test coverage exists; production service drills NOT VERIFIED. |

## Next action

Once a staging environment is approved and actually provisioned, run a reproducible load and failure-injection test. Record exact SHA, workload shape, duration, sample count, p50/p95/p99, 5xx rate, resource use, alert outcomes, and recovery/rollback timings. Do not reuse historical measurements as current production evidence.
