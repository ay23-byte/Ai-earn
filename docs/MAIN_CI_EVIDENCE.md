# Main and exact-SHA CI evidence

**Audit date supplied for this session:** 2026-12-11 UTC

**Purpose:** Record raw Git/GitHub observations, distinguish exact commit checks from dirty-worktree results, and preserve the unresolved chronology discrepancy without overstating CI or deployment evidence.

## Clock discrepancy

At reconciliation, the sandbox command `date -u` returned `2026-12-16T17:18:14Z`, while the session date supplied to this audit is 2026-12-11 UTC. A later focused test emitted structured log timestamps on 2026-12-17T09:22Z; Git commit metadata and GitHub PR/Actions metadata also report December 13–16, 2026. These raw tool timestamps postdate the supplied session date, and the sandbox itself produced more than one future date. The discrepancy cannot be resolved from this checkout. This document preserves the observations and does **not** backdate them or treat them as evidence that was available on 2026-12-11.

## Ref identity at the initial pre-P0.2 checkpoint

- Local branch: `arena/47701250-ai-earn`.
- Local `HEAD`: `7d1dd9893af782807f38ec9e86204f96a21e2419`, commit date `2026-12-11T00:19:32+05:30`.
- Fetched `origin/main`: `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`.
- `git ls-remote origin refs/heads/main`: `72802fe3faeb8b6bdc53132f1c9ad841a94ee070` (matches the fetched ref).
- `origin/main` is merge commit #144, with parents `17163c5a737122764967e16ffc7684bde0467fa7` and `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`. Git reports the merge commit date as `2026-12-16T16:35:38Z`.
- The remote ref `origin/arena/47701250-ai-earn` is at `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`, the PR #144 head; that PR is merged. The active local session branch has not been advanced from `HEAD=7d1dd989...` and has no upstream configured.
- The working tree is dirty and has no commit SHA representing the current changes. The local lifecycle/browser-QA edits are not represented by `HEAD=7d1dd989...` or by the remote PR head `81efe371...`; the active local branch tip differs from the remote branch tip. Do not force-push or overwrite the merged remote branch to create a new PR.

## Historical GitHub PR observations before PR #145

The GitHub API currently returns these states and merge timestamps:

| PR | State | Merge commit | `mergedAt` |
|---:|---|---|---|
| [#142](https://github.com/ay23-byte/Ai-earn/pull/142) | merged | `403a4f847f124d4481254c009f4957e4806e5855` | 2026-12-13T15:01:06Z |
| [#143](https://github.com/ay23-byte/Ai-earn/pull/143) | merged | `17163c5a737122764967e16ffc7684bde0467fa7` | 2026-12-14T05:05:12Z |
| [#144](https://github.com/ay23-byte/Ai-earn/pull/144) | merged | `72802fe3faeb8b6bdc53132f1c9ad841a94ee070` | 2026-12-16T16:35:38Z |

These merge timestamps are future-dated relative to the supplied session date. Use them as current GitHub API observations only, not as claims about what had merged by 2026-12-11.

## Exact-SHA check results

| Commit SHA | Run(s) | Result returned by GitHub | Interpretation |
|---|---|---|---|
| `7d1dd9893af782807f38ec9e86204f96a21e2419` (local `HEAD`) | Python tests [48620796765](https://github.com/ay23-byte/Ai-earn/actions/runs/48620796765); Cloud Staging [48620796422](https://github.com/ay23-byte/Ai-earn/actions/runs/48620796422) | All 9 check-runs listed for the SHA were successful on 2026-12-10 UTC. | Evidence for this committed base only. It excludes the dirty worktree and browser-smoke edits. A successful staging workflow is not, by itself, proof of a remote deployment.
| `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (PR #144 head) | Final PR checks [49256456192](https://github.com/ay23-byte/Ai-earn/actions/runs/49256456192); related staging checks [49256456163](https://github.com/ay23-byte/Ai-earn/actions/runs/49256456163) | `gh pr checks 144` reports Python 3.11/3.13 on Ubuntu and Windows, PostgreSQL/RLS, Cloud API/S3/Worker, Docker build, and Docker Compose staging checks passed; the main-only staging deploy hook was skipped. | Exact PR-head evidence, not current local worktree evidence. The run timestamps are 2026-12-14, after the supplied session date. An earlier run on the same SHA ([49256445991](https://github.com/ay23-byte/Ai-earn/actions/runs/49256445991)) had a Windows Python 3.13 failure; the later run passed, but the earlier root cause was not established from the retrieved artifact/logs.
| `17163c5a737122764967e16ffc7684bde0467fa7` (pre-#144 main) | Python tests [49216789392](https://github.com/ay23-byte/Ai-earn/actions/runs/49216789392) | **Failure**: PostgreSQL 16 integration/RLS gate failed; the other five listed jobs succeeded. | This is a failure on the prior SHA, not the current `main` ref.
| `72802fe3faeb8b6bdc53132f1c9ad841a94ee070` (fetched and remote `main`) | Python tests [49848037353](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037353); Cloud Staging [49848037326](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037326) | Both workflows now report **completed / success** on the exact SHA. Python: PostgreSQL/RLS, Cloud API/S3/Worker, Linux and Windows Python jobs passed. Windows 3.13's general unit-test step was skipped while its strict Windows acceptance gate passed; Windows 3.11's strict gate was skipped while its unit tests passed; optional accessibility steps were skipped outside Linux/Python 3.13. Cloud Staging CI: Docker non-root/dependency audit and Compose smoke/failover/restore jobs passed. The deploy-hook job is not evidence of a remote staging deployment or soak. The run timestamps are 2026-12-16. | Latest raw GitHub state is successful on this SHA, but the returned run dates postdate the supplied session date 2026-12-11; do not backdate them. These runs predate and do not include the current uncommitted renderer/generated-app browser CI edits.

## Assessment at the initial pre-P0.2 checkpoint

1. The remote `main` ref is identified and agrees with the fetched `origin/main` SHA: `72802fe3...`.
2. The latest retrieved GitHub state for Python run `49848037353` on that exact SHA is **completed / success** across all six jobs, with the conditional-step skips described above. The workflow result is a remote observation; its 2026-12-16 timestamp is after the supplied session date and is not backdated.
3. The Cloud Staging CI run `49848037326` also reports success for Docker build/security and Compose smoke/failover/restore. This is CI-only evidence, not proof of a remote staging deployment, soak, or production readiness. Neither workflow validates the current dirty worktree.
4. At this initial pre-P0.2 checkpoint, the local `HEAD=7d1dd989...` had successful checks, but those checks predated the dirty changes; there was no exact commit or CI attestation for the current working tree. The later Feature 006 candidate and exact-SHA CI are recorded under P0.2 below. Other mixed-worktree changes remain outside that candidate.
5. The CI steps for both `tools/browser_qa/smoke.mjs` and `tools/generated_app_browser_qa` exist only in the dirty local workflow file; neither has run on the recorded `main` SHA. The original two detailed generated-app browser tests were verified separately against an exported copy of that exact baseline plus only the WSGI body-length fix, but that is not a commit or CI attestation. The later registry-driven all-template homepage smoke has only been run in the dirty local worktree; it has not been run on an exact baseline export or in CI.
6. The timestamp difference between the supplied session date and the sandbox/GitHub timestamps remains unresolved. Keep reporting raw refs and run states with their timestamps; do not backdate merges/runs or infer a remote deployment.

## Resumed P0.1 verification checkpoint (historical, pre-P0.2)

The following observations were refreshed during the resumed session. They are raw current Git/GitHub responses; GitHub's timestamps remain later than the supplied session date and are not backdated.

- `git ls-remote origin refs/heads/main refs/heads/arena/47701250-ai-earn`: `main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; same-name branch `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`.
- `gh pr list --repo ay23-byte/Ai-earn --state open`: `[]`.
- `gh pr view 144`: state `MERGED`, head `81efe371...`, merge commit `72802fe3...`, `mergedAt=2026-12-16T16:35:38Z`. The final PR Python run `49256456192` and Cloud Staging PR run `49256456163` completed successfully on the exact PR head. An earlier Python run on that same SHA, `49256445991`, failed in the Windows Python 3.13 job; the final retry passed. The deploy-hook check was skipped for the PR and does not evidence a remote deployment.
- Latest `main` runs returned by `gh run list`: Python tests `49848037353` and Cloud Staging `49848037326`, both `completed / success` on exact SHA `72802fe3...`, with raw GitHub timestamps on 2026-12-16. Python's six jobs succeeded; the Windows 3.13 unit-test step was skipped while the strict Windows gate passed, the Windows 3.11 strict gate was skipped while its unit tests passed, and accessibility steps were skipped outside Linux/Python 3.13. The successful Compose workflow is CI evidence only, not staging deployment or soak evidence.
- Full local history is now available after `git fetch --unshallow --no-tags origin main arena/47701250-ai-earn`; the fetch updated Git ref/history metadata but did not alter the index or worktree. `git merge-base HEAD origin/main` is `7d1dd989...`; `git rev-list --left-right --count HEAD...origin/main` is `0 62`. `git rev-list --left-right --count HEAD...origin/arena/47701250-ai-earn` is `0 61`, so local `HEAD` is 61 commits behind the same-name remote branch. The remote branch is one merge commit behind `origin/main`. The working tree and index were not changed by the fetch.
- A byte-for-byte filesystem comparison against an archive of `origin/main` found 105 modified contents, 70 worktree-only paths, and no missing main files. The status still has 297 entries relative to old local `HEAD` (110 modified, 187 untracked, none staged); 117 of those untracked files already match paths in main. The complete path grouping and limits are in [`WORKTREE_INVENTORY_2026-12-11.md`](WORKTREE_INVENTORY_2026-12-11.md).
- At the P0.1 checkpoint, a Feature 006 content-level path set was identifiable, including the generated-app browser workflow lines, but no safe candidate SHA had yet been formed. A commit based on old local `HEAD` could not safely advance the already-merged remote branch, and no safe way to integrate the mixed worktree with current `main` had been established. Those checkpoint findings are superseded for Feature 006 by the P0.2 exact-candidate and PR follow-up below. No staging, commit, merge, push, or PR creation occurred during that P0.1 inventory refresh; no existing local browser suite was rerun then.

## Historical P0.2 exact-candidate and PR follow-up — pre-merge checkpoint (superseded by P0.4 below; session date 2026-12-11)

The raw CI and PR timestamps below are on 2026-12-17 UTC, after the supplied session date. They are recorded as observed and are not backdated.

- **Candidate/remote identity:** `8774495c47c9d22ad53db94b6091958f4fa20797`, second parent `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; its tree differs from main by exactly 12 Feature 006 paths/hunks. The remote same-name branch and PR #145 point at this candidate. In the presently resumed sandbox, the active local branch still has `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; it was not advanced during this verification. `git fetch` updated remote-tracking metadata only.
- Exact-SHA Python workflow [50111305759](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305759) was triggered by push on that exact SHA and completed **success** at `2026-12-17T19:21:51Z`. All six jobs passed. Linux/Python 3.13's generated-app npm install, moderate audit, and three-test Chromium suite all passed. Windows/Python 3.13 skipped its general unit-test step and passed the strict Windows Phase 3 gate; the generated-app browser steps are intentionally limited to Linux/Python 3.13.
- Exact-SHA Cloud Staging workflow [50111305875](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305875) completed **success** at `2026-12-17T17:16:57Z`. Docker build/security and disposable Docker Compose smoke jobs passed; the main-only deploy hook was skipped. This is CI-only, not a remote staging deployment or soak.
- Focused PR [#145](https://github.com/ay23-byte/Ai-earn/pull/145) is open and mergeable against `main`, head `8774495c...`, with 12 changed paths; it is not merged. PR Python run [50117740639](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740639) completed **success** at `2026-12-17T20:20:12Z`, all six jobs passed, including Windows/Python 3.13's strict Phase 3 gate. PR Cloud Staging run [50117740556](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740556) also completed successfully; its Docker build/audit and Compose smoke passed, while the main-only deploy hook was skipped. No remote deployment is evidenced.
- Local exact-archive validation of this candidate: `npm test` — **3 passed, no skips**; `npm audit` — **0 vulnerabilities**; Node syntax, Python compilation, Ruff 0.17.5, and Feature 006 Markdown-link/whitespace checks passed.
- The earlier candidate-formation record reports that all 660 pre-existing working-tree files/symlinks were preserved. Current resumed checkout differs: local `HEAD=7d1dd989...`, remote same-name branch/PR head `8774495c...`, `origin/main=72802fe3...`; `git status` currently counts 110 modified tracked paths, 187 untracked paths, and 0 staged. The fetch used to inspect the remote candidate did not alter the index or worktree. Do not treat this mixed local checkout as the PR candidate.

## Historical P0.3 exact-candidate full-suite and skip reconciliation — pre-merge PR #145 checkpoint

A fresh clean archive was exported from exact candidate `8774495c47c9d22ad53db94b6091958f4fa20797` (the commit was verified in `FETCH_HEAD`) and run with `PYTHONPATH=. python3 -m unittest discover -v` using Python 3.11.2. Result: **Ran 1,703 tests; 1,650 passed; 53 skipped; 0 failures; exit 0**, elapsed **1,252.393 seconds**. This new exact-tree result is the current total for this candidate; it does not overwrite the 1,658/1,727/1,747 historical totals for other worktree snapshots.

The 53 local archive skips, grouped by exact unittest reason, were:

| Count | Skip reason |
|---:|---|
| 17 | Requires actual Windows Win32 APIs and a local ACL-capable drive. |
| 17 | `fastapi/httpx not installed`. |
| 9 | Requires optional FastAPI/httpx from `requirements-cloud.txt`. |
| 1 | Requires FastAPI, uvicorn, and httpx from `requirements-cloud.txt`. |
| 3 | PostgreSQL DSN not configured. |
| 2 | Requires disposable Postgres DSNs. |
| 2 | Requires disposable `AI_EARN_POSTGRES_DSN`. |
| 1 | Requires disposable `AI_EARN_POSTGRES_DSN` and `AI_EARN_POSTGRES_APP_DSN`. |
| 1 | Requires live PostgreSQL DSN in `AI_EARN_POSTGRES_DSN`. |
| **53** | **Total skipped.** |

These are limitations of this local Python 3.11.2 archive environment. The matching exact-candidate GitHub push run `50111305759` and PR run `50117740639` each passed all six jobs. The PR run's static-analysis, compile, security/release, regular unit-test, and Windows strict steps passed; generated-app install/audit/Chromium and accessibility audit passed on Linux/Python 3.13 only. The general unit-test step was skipped on Windows/Python 3.13 because the strict Windows Phase 3 gate ran and passed instead. Windows-only identity diagnostics ran only on Windows; the strict Windows gate ran only on Windows/Python 3.13; failure-only log upload/comment steps skipped because the jobs succeeded. Separate PostgreSQL 16/RLS and Cloud API/S3/Worker jobs passed. PR Cloud Staging run `50117740556` passed its Docker build/audit and Compose smoke; its main-only deploy hook was skipped on the PR event. No deployment is claimed.

**Checkpoint conclusion (superseded):** at this pre-merge checkpoint, P0.3 remained partially open because the exact Feature 006 candidate included migrations only through v38 and excluded the local v39 migration/tests and worker-backup implementation. It therefore could not attest schema-v39 PostgreSQL parity or backup-first behavior. PR #146 later merged the defined v39/SQLite worker-file-backup scope with exact-head evidence, as recorded in the P0.4 addendum below.

### Mixed-worktree v39 and SQLite worker-backup verification (local only; 2026-12-17 observation)

The resumed mixed worktree was checked separately with:

```sh
PYTHONPATH=. python3 -m unittest -v \
  tests.test_state_migration_v39 \
  tests.test_migration_modules \
  tests.test_sqlite_worker_backup \
  tests.test_pr121_e2e_journeys_and_schema_parity.Phase9SchemaParityAndBackupDRTests.test_latest_sqlite_postgres_schema_and_rls_parity \
  tests.test_pr104_storage_abstraction.StorageConfigAndDialectTests.test_no_direct_pragma_calls_remain_in_domain_services
```

Result: **11 tests, OK, no skips**, 4.645 seconds. Regression assertions now verify: migration v39 creates its owner-scoped tables/indexes while its backup remains at v38; injected failure after the first v39 table rolls back the live schema but retains a valid pre-migration backup; unconfirmed/wrong-version migrations fail before backup; an existing backup is not overwritten; generated PostgreSQL DDL includes the lifecycle tables and BYTEA/idempotency constraints, both tables belong to the owner-RLS set, and the generated SQLite/PostgreSQL table inventories match; migration modules remain versioned; worker-store backup/restore preserves queue/schedule rows and SHA-256, uses private files, rejects overwrite and invalid sources before creating a destination; SQLite PRAGMA/catalog access remains behind the storage adapter.

This confirms focused local behavior at that checkpoint only. It was not exact-SHA CI for v39/worker-backup, a real PostgreSQL service migration, coordinated auth/state/artifact/workspace backup, or a real-data restore drill. PR #146 later merged the defined v39/SQLite worker-file-backup scope with exact-head checks; the operational recovery limits remain open. The active local checkout remains a separate mixed worktree with no exact-SHA CI attribution; do not promote it wholesale.


## P0.4 post-merge status reconciliation — session date 2026-12-11; raw GitHub observations 2026-12-18

This dated addendum supersedes the pre-merge PR #145 / P0.3 status statements in the earlier checkpoint sections; those records are retained as historical observations. The raw GitHub dates below are later than the supplied session date and are preserved verbatim, not backdated or normalized.

- `gh pr view 145`: state `MERGED`, head `8774495c47c9d22ad53db94b6091958f4fa20797`, merge commit `4baf1881798d1424c71fe21fc61f4831f6067c63`, `mergedAt=2026-12-18T09:53:44Z`.
- `gh pr view 146`: state `MERGED`, head `53b538d364cd6bf2f027a5e077d602176691eda8`, merge commit `01d679e27ea3b7ca13f952780785f7d46ee32045`, `mergedAt=2026-12-18T14:23:50Z`. `git ls-remote origin refs/heads/main refs/heads/arena/47701250-ai-earn` returned `main=01d679e27ea3b7ca13f952780785f7d46ee32045` and same-name branch `53b538d364cd6bf2f027a5e077d602176691eda8`.
- `gh pr checks 146` listed the exact-head Python 3.11/3.13 Linux/Windows, PostgreSQL/RLS, Cloud API/S3/Worker, Docker, and Compose checks as passed; the main-only deploy-hook check was skipped for the PR. The final P0.3 archive-focused tests passed **15 tests, no skips**; the Phase 5 release gate passed at schema v39 (90 state tables, 88 RLS tables, 4 auth tables, 96 required artifacts, no security offenders). P0.3 is complete for the defined schema-v39 / SQLite worker-companion-file backup scope. This does not establish a coordinated auth/state/worker/artifact/workspace backup or a real-data restore drill.
- Post-merge Cloud Staging run [50314777576](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777576) completed **success** on `01d679e...`. Docker build/non-root/dependency audit and disposable Compose staging smoke/failover/PITR-readiness/pg_dump-restore checks passed. The “Trigger staging deploy hook when configured” step also reported success, but the retrieved workflow log failed with EOF and the available status does not establish that a remote deployment actually occurred. Do not claim a deployment, soak, coordinated backup, or real-data restore.
- Post-merge Python run [50314777519](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777519) completed with **success** on `01d679e27ea3b7ca13f952780785f7d46ee32045`; GitHub reported `updatedAt=2026-12-18T16:16:07Z`, all six job conclusions `success`. Cloud API/S3/Worker, PostgreSQL/RLS, and Ubuntu Python 3.11/3.13 passed. Windows Python 3.11 unit tests passed and its strict Phase 3 gate was skipped by workflow design; Windows Python 3.13 unit tests were skipped by design and its strict Phase 3 gate passed. **Timing discrepancy:** the run JSON returned `completedAt=2026-12-18T14:43:29Z` for every job, while `gh run watch` reported 1h32m17s for Windows Python 3.11 and 1h52m10s for Windows Python 3.13. Preserve both raw outputs; use the completed/success conclusion, not an inferred corrected timestamp. This exact-SHA result does not validate the dirty local worktree.
- The resumed local checkout remains on `arena/47701250-ai-earn` at `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; its latest `git status` count is 110 modified tracked paths, 61 untracked paths, and 0 staged. The active remote branch/main refs are newer, and no fetch/checkout was performed for this documentation update. These dirty local files have no exact-SHA CI attestation. Worker side-effect/idempotency work (P1.2) remains open; assume at-least-once unless stronger behavior is proven.
