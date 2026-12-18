# Final Release Baseline Audit — Ai-earn

**Audit date:** 2026-12-07 (UTC)
**Repository:** `ay23-byte/Ai-earn` (public; default branch `main`)
**Current Arena branch:** `arena/b4db1f98-ai-earn` (active session branch; local-only remote ref not found)
**Audited candidate:** `59679c7226862ec38494af7b43b9bb165c1e2ac0` (`59679c7`)
**Release state at that snapshot:** automated staging/release foundations passed; no published release/tag; hosted public launch, physical acceptance, independent pentest, pilot and live payments remained blocked/pending.

> **Historical baseline warning:** This audit is tied to its 2026-12-07 SHA/PR #122 state. It does not describe the current local branch or prove a present deployment. See `TESTING.md` and `COMPLETION_LEDGER.md` for bounded current-worktree evidence.

## Executive summary

The current checkout is at the exact `main` tip, the merge commit for PR #121. The Phases A–E work described as a branch-only increment in the 2026-12-04 checkpoint is in fact merged into `main`. There is no code divergence between the current session branch and `main`; the session branch itself has not been published to `origin`.

GitHub reports the candidate's Python test workflow and Cloud Staging Build/Security/Smoke workflow as successful. The Phase 5 release gate and automated security/load/release-bundle checks also pass on this SHA. Strict production environment validation fails as expected because production infrastructure/runtime configuration is not provisioned. None of these results are an independent pentest, real production infrastructure verification, physical Windows/NVDA acceptance, a real-user pilot, or M11 approval.

**No source-code change is made by this baseline audit.** The only change in this phase is this report. Phase 1 code audit remains to be performed; no defect is declared fixed or production-certified by this document.

## 1. Repository and branch state

| Item | Observed value | Evidence |
|---|---|---|
| Default branch | `main` | `gh repo view` |
| Current branch | `arena/b4db1f98-ai-earn` | `git branch --show-current` |
| Current HEAD | `59679c7226862ec38494af7b43b9bb165c1e2ac0` | `git rev-parse HEAD` |
| `origin/main` | `59679c7226862ec38494af7b43b9bb165c1e2ac0` | `git ls-remote --heads origin` |
| Divergence | `main...HEAD = 0 0` | `git rev-list --left-right --count main...HEAD` |
| Working tree at audit start | clean | `git status --short` |
| Session branch on remote | no matching `refs/heads/arena/b4db1f98-ai-earn` | `git ls-remote --heads origin` |
| Clone history | shallow/grafted at candidate; local commit parents are not available in the shallow checkout | local `git show`; parent data independently checked with GitHub API |

GitHub's commit record resolves ancestry despite the shallow local history: `59679c7` is the merge commit for PR #121, with base parent `082d34381aece63ca85497070c4eebfb25a37759` (PR #120) and PR #121 head `3607ba5a4d1e78c53443b84f20db0288a6d199e8`. PR #121 was merged into `main` on 2026-12-05 10:23:22Z. Thus the current default branch contains the Phase A–E changes; no Phase A–E merge commit is missing from this candidate.

### Remote branches and pull requests

GitHub currently exposes 118 remote branch refs. No ref tip is newer than `main` (`59679c7`, 2026-12-05 10:23:21Z). The newest non-main relevant ref is the PR #121 source branch `arena/ae75ae92-ai-earn` at `3607ba5` (2026-12-05 07:26:35Z), which is already merged. There are **0 open PRs**. Across the 121 PRs returned by GitHub: 117 are merged and 4 were closed without merge.

| PR | Closed head | Outcome / relevance |
|---|---|---|
| #121 | `arena/ae75ae92-ai-earn` @ `3607ba5` | Merged; current candidate `59679c7`. |
| #120 | `arena/9f34c88e-ai-earn` @ `a53ac58` | Merged at `082d343`; predecessor to #121. |
| #119 | `arena/5f778bfe-ai-earn` @ `07d3260` | Merged; pilot guardrails. |
| #79 | `fix/live-dashboard-default-experience` @ `9d62863` | Closed without merge; optional AI-workspace visual redesign. Its patch adds duplicate DOM IDs for existing AI status elements; do not revive as-is. It is not a release blocker. |
| #72 | `test/workspace-http-end-to-end` @ `529883e` | Closed as superseded by merged PR #71. |
| #70 | `test/workspace-http-end-to-end-stacked` @ `af87fdc` | Closed stacked draft; PR #71 supplies the non-stacked E2E coverage. |
| #65 | `feat/live-linked-record-selectors` @ `56f2ba0` | Closed as superseded by merged PR #66. |

The four closed PRs are not open work requests. #70/#72 and #65 were explicitly superseded by merged PRs; #79 is a non-required visual change and its diff should not be applied without correcting its duplicate IDs. There are no open GitHub issues (0 across all issue states returned by `gh issue list`).

### Releases

`gh release list` and `git tag --list` returned no releases/tags. `59679c7` is the current candidate baseline for this audit, **not a published release**.

## 2. CI and test status on the candidate

GitHub Actions for exact SHA `59679c7226862ec38494af7b43b9bb165c1e2ac0`:

- [Python tests — run 47509125907](https://github.com/ay23-byte/Ai-earn/actions/runs/47509125907): overall `success`; Python 3.11/3.13 on Ubuntu and Windows, PostgreSQL 16/RLS, and Cloud API/S3/Worker jobs succeeded.
- [Cloud Staging Build, Security & Smoke — run 47509125841](https://github.com/ay23-byte/Ai-earn/actions/runs/47509125841): overall `success`; Docker non-root/dependency audit, Compose staging smoke/failover, and staging deploy-hook job succeeded.
- PR #121 checks are green. Its two main workflows include duplicated reruns; all reported required jobs concluded successfully.
- The latest earlier failed Python workflow found in the queried main history is on `07a44ee` (PR #116, 2026-12-03). Later commits, including the current SHA, have successful workflow runs; it is not a current candidate failure.

The test-log download was attempted to obtain exact per-job unittest totals, but `gh run view --log` returned an EOF while fetching the GitHub Actions log archive. Therefore **exact test/pass/skip counts for this SHA are not asserted here**. Historical counts in older documents are not substituted for current run totals. The workflow conclusion and job statuses above are verifiable; log-level counts remain unverified in this audit.

## 3. Automated release-gate evidence

The following exact-SHA checks were run in this workspace before this report was added:

| Check | Result |
|---|---|
| `python -m tools.phase5_release_gate --verify-ci-sha 59679c7226862ec38494af7b43b9bb165c1e2ac0 --json` | PASS; all 8 required CI/staging jobs success, 37/37 required Phase 5 artifacts present, v33 parity, no secret-scan offenders, offline checklist 11/11; `live_blocked=true`. |
| `python -m tools.security_verification --json` | PASS, 12/12 automated security checks; `external_pentest_completed=false`. |
| `python -m tools.launch_readiness --json` | PASS for automated/staging readiness; deterministic benchmark completed 9/9 jobs exactly once, 0 critical alerts, HTTP p95 about 105 ms on that run. `ready_for_controlled_staging_soak=true`; `ready_for_public_launch=false`. |
| `python -m tools.release_bundle --verify-ci-sha <candidate> --output /tmp/ai-earn-release-evidence-59679c7.json --json`, followed by `--verify ... --expected-sha <candidate> --json` | PASS; artifact digests, bundle digest and SHA matched. The generated manifest was temporary under `/tmp` and is not committed. |
| `python -m tools.production_deploy_gate --check-env --verify-ci-sha <candidate> --json` | BLOCKED/expected nonzero: CI and static deployment artifacts passed, but `env_ready=false`, `infra_provisioned=false`. No production services were contacted or changed. |

These checks validate code/configuration and disposable simulations. They do **not** prove that a production cloud account, TLS endpoint, managed PostgreSQL/S3, external auditor, human operator, or pilot cohort exists.

## 4. Document baseline and stale claims

The specifically requested documents were inspected. The main material drift is their baseline date/branch, not proof that their described features are absent:

- `docs/COMPREHENSIVE_PROJECT_AUDIT.md` is dated 2026-11-30 and audits `arena/9f34c88e-ai-earn` / `d2d4e89`. It labels PostgreSQL `Decimal` serialization, Origin normalization, and dashboard pilot/CSRF UX as `BROKEN`. PR #120 and the later E2E/roadmap documents say these were fixed. Treat those entries as **stale candidate findings**, not confirmed current defects; Phase 1 must re-check code/tests before changing anything.
- `docs/CURRENT_RELEASE_CHECKPOINT.md` is dated 2026-12-04 and describes Phases A–E as a current branch increment; PR #121 has since merged them into `main` at this candidate.
- `docs/END_TO_END_ACCEPTANCE_REPORT.md`, `docs/KNOWN_LIMITATIONS.md`, and `docs/IMPLEMENTATION_ROADMAP.md` identify the earlier `arena/9f34...`/`d2d4e89` baseline. Their feature/test claims require exact-SHA revalidation before reuse.
- `docs/PENTEST_HANDOFF.md`, `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`, and `docs/PRODUCTION_READINESS.md` cite a pre-PR #121 target baseline. They correctly state that the independent pentest, physical acceptance and M11 approval have not occurred; update the candidate SHA before an engagement or sign-off.
- `docs/COMMERCIAL_READINESS_AND_SIGNOFF.md` is dated 2026-12-04 and identifies PR #121 work as branch-level; it should be refreshed to the merged SHA before final sign-off.
- `docs/PRODUCTION_DEPLOYMENT.md`, `docs/PHASE_7_PILOT_PLAYBOOK.md`, and `docs/OPERATIONAL_RUNBOOKS.md` describe required deployment/pilot procedures. Their external status is not satisfied by CI staging.

## 5. Known findings and exact release blockers

### Confirmed repository/process findings

1. **Release documentation baselines are stale/inconsistent.** Several audit, readiness, handoff and acceptance documents still identify PR #120 or an earlier branch as the candidate. This can cause auditors/operators to test the wrong SHA. Refresh these only with the exact verified candidate and keep historical findings labeled historical.
2. **No published release exists.** No GitHub release or tag is present.
3. **PR #79 is a closed, unmerged optional design patch.** It is not needed for the release scope and contains duplicate IDs in its proposed dashboard markup; do not cherry-pick it as-is.
4. **Workflow-level test totals were not captured.** CI is green, but this audit cannot cite exact current per-job test/skip totals because log download failed. Re-run or retrieve summaries on an allowed GitHub Actions log endpoint before final evidence packaging.

### External / human blockers (not code defects)

- `infra_provisioned=false`, `env_ready=false`: production managed PostgreSQL/S3/TLS/runtime secrets are not verified or provisioned. The sandbox has no approved production target credentials; no infrastructure was purchased or mutated.
- `external_pentest_completed=false`: independent audit is explicitly not performed.
- Physical Windows/ASUS operator acceptance and browser/NVDA accessibility walkthrough are pending; GitHub Windows CI is not a substitute.
- No real-user pilot cohort or actual activation/reliability evidence is recorded.
- M11 reviewer signatures are absent. Live payments remain intentionally blocked; do not remove the guard or configure real payment credentials.

## 6. Phase 0 decision

**Baseline understood:** the current candidate contains the merged PR #121 Phases A–E integration and passes the automated CI/release checks reported above. There are no open PRs or issues and no source changes on the current session branch at the start of the audit. The worktree is now expected to contain this baseline report only.

**Proceeding rule:** Phase 1 may now verify the stale code-audit claims against current source and tests. Do not make implementation changes until that audit is complete and a current defect is reproducible. External and physical gates must remain `PENDING`/`BLOCKED` until their real evidence exists.

### Subsequent Phase 1 update — 2026-12-07

The focused code review has since reproduced and locally fixed one average-project-value rounding defect; its regression test and detailed scope are recorded in [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md). This is a follow-up to the baseline, not part of the audited `59679c7` candidate. At the time of this update, the patch was being prepared for a reviewable PR and had not yet had patch-SHA GitHub CI. No production services were contacted or changed; all external release blockers above remain.

### Subsequent Phase 1 follow-up — 2026-12-07

Further dashboard review found a second reproducible issue in the offline CSV-download path: snapshot-controlled text could appear as an unquoted spreadsheet formula, and CSV quotes/newlines were not escaped. The browser exporter now serializes fields safely, with a Node regression test and a post-fix JSDOM probe. Both verified code fixes and evidence are summarized in [`FINAL_CODE_AUDIT.md`](FINAL_CODE_AUDIT.md); the follow-up is included in PR #122 at code candidate `f6c48e5703607dec1a9c5374668bb738358b1553`. The audited baseline SHA and Phase 0 evidence remain unchanged. No spreadsheet execution, production change, real PostgreSQL run, or external/manual gate is claimed.

### Last fully CI-verified code/test candidate snapshot — 2026-12-07

PR #122 head `64a97f81593a77ba8c783dca6e24f36946702c15` is open; the latest direct refresh reports merge state `CLEAN`, no review decision, and no submitted reviews. All configured PR checks passed on that exact head: Ubuntu and Windows Python 3.11/3.13, PostgreSQL 16, Cloud API/S3/Worker, Docker build/audit, and Compose staging smoke/failover. See [Python run #47853950119](https://github.com/ay23-byte/Ai-earn/actions/runs/47853950119), [staging run #47853950157](https://github.com/ay23-byte/Ai-earn/actions/runs/47853950157), and [`FINAL_RELEASE_GATE_REPORT.md`](FINAL_RELEASE_GATE_REPORT.md). The main-only staging deploy hook was skipped; no deployment is claimed. The Phase 0 branch comparison is historical and must not be confused with the current unmerged follow-up branch.
