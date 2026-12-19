# Worktree Inventory — Baseline snapshot as of 2026-12-11

> **Later status correction — session date 2026-12-11; raw GitHub metadata 2026-12-18:** This path inventory and its pre-merge PR #145 status remain historical. GitHub reports PR #145 merged at `4baf1881798d1424c71fe21fc61f4831f6067c63` and PR #146 merged at `01d679e27ea3b7ca13f952780785f7d46ee32045`; remote refs are `main=01d679e...` and `arena/47701250-ai-earn=53b538d...`. The timestamps postdate the supplied session date and are not backdated. The resumed local checkout remains at `HEAD=7d1dd989...`; a fresh status count in this environment is 110 tracked modifications, 61 untracked paths, and 0 staged (not a refreshed ownership map). Post-merge Python CI `50314777519` later completed success on the merge SHA; the GitHub API/watch duration discrepancy is recorded in [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md). See that file for the source of truth and limits.

**Snapshot:** active branch `arena/47701250-ai-earn`; local `HEAD` `7d1dd9893af782807f38ec9e86204f96a21e2419`; fetched `origin/main` `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; same-name remote branch `origin/arena/47701250-ai-earn` `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (merged PR #144).
**Inventory size before this document was created:** 259 entries; status counts: `??` 154, `M` 105.
**Coverage limit:** the path-by-path grouping below is the pre-document baseline only. The later P1.1 Feature 007 fit-disclosure files and implementation edits are not included in that 259-path enumeration.
**Post-slice status count (2026-12-11):** a later complete `git status --porcelain=v1 --untracked-files=all` count returned 269 entries: 107 tracked modifications and 162 untracked paths. This is a count only, not a refreshed ownership/group map or safe-candidate assessment; no staging/commit/push was performed.

This is a path-based inventory, not a claim that every hunk belongs to one feature. Git does not encode contributor/owner attribution for these local changes; accordingly all are preserved as owner work. No reset, clean, stash, branch switch, rebase, staging, or commit was performed to produce this inventory.

## Candidate/CI assessment at the initial pre-P0.2 checkpoint

- At this initial pre-P0.2 checkpoint, Feature 006 T010/T011 had not been completed. The configured Linux/Python 3.13 + Node 22 job was specified but had not yet run on a commit containing the change. See the later exact-candidate follow-up below.
- At that checkpoint, the local tip was an ancestor of the remote same-name branch, which contained the merged PR #144 history. The local dirty tree spanned 259 paths across features and included edits to shared CI, README, generator/runtime, dashboard, API, tests, and historical evidence files. A push from the local tip was not a safe update of the remote ref, and isolating a candidate appeared to require changing branch/worktree history or disentangling overlapping hunks.
- At that checkpoint, passing `main` CI and prior local runs did not validate the then-current dirty worktree, and no candidate SHA had yet been formed. The later Feature 006 candidate and CI record are in the P0.2 follow-up below.

## P0.2 candidate follow-up — session 2026-12-11 (raw GitHub timestamps 2026-12-17)

The initial candidate assessment above is historical and is superseded for Feature 006 by this follow-up. A safe candidate was formed on the active branch as commit `8774495c47c9d22ad53db94b6091958f4fa20797`, with `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070` as its second parent. Its tree differs from `origin/main` by only the 12 Feature 006 paths/hunks. The exact commit passed local archive tests (3 browser tests, no skips), moderate npm audit (0 vulnerabilities), and full Python push CI (run `50111305759`, all six jobs success); Cloud Staging CI run `50111305875` also succeeded with its main-only deploy hook skipped. At that 2026-12-17 observation, focused PR #145 was open and unmerged; it later merged as recorded in the correction at the top of this file. At the candidate-formation status check, the mixed worktree had 104 modified paths, 60 untracked paths, and 0 staged; a pre/post content digest confirmed all 660 files/symlinks present before branch advancement were byte-for-byte preserved. At the subsequent documentation-verification check, status was 106 modified tracked paths, 60 untracked paths, and 0 staged; these full-worktree counts include unrelated mixed work and the local follow-up notes, not just Feature 006. The PR-event Python run `50117740639` completed successfully across all six jobs, including the Windows/Python 3.13 strict gate; Cloud Staging PR run `50117740556` also passed with the main-only deploy hook skipped. At that pre-merge documentation checkpoint, local `HEAD` was again observed at `7d1dd9893af782807f38ec9e86204f96a21e2419`, while the remote branch and PR #145 were at candidate `8774495c47c9d22ad53db94b6091958f4fa20797`; its status count was 110 modified tracked paths, 187 untracked paths, and 0 staged. Those are historical counts; the latest status count is in the correction at the top of this file. The fetch changed ref metadata only. The original path-by-path inventory below remains a pre-candidate snapshot, not a refreshed ownership map.

## Change-to-requirement map

| Working group | Entries | Mapping / dependency note |
|---|---:|---|
| Cross-feature CI (Features 004–006) | 1 | Workflow edits overlap several test/tooling changes; no exact candidate SHA. |
| Cross-feature application code | 26 | Mixed product-factory, API, storage, security, agent, and worker changes; shared files need hunk-level review. |
| Cross-feature documentation | 1 | Runbook/mission updates overlap multiple local increments. |
| Cross-feature documentation/evidence drift | 40 | Modified historical reports/runbooks; preserve snapshots and avoid blanket rewrite. |
| Cross-feature operational/test tooling | 6 | Audit, release, rehearsal, backup, and generated-app utilities; review each tool boundary individually. |
| Cross-feature regression coverage | 23 | Test changes span storage, lifecycle, factory, dashboard, CI, and prior PR suites; map by filename/content before staging. |
| Feature 001 — AI Product Factory specification/checklist | 2 | Spec/plan/task/supporting feature artifacts. |
| Feature 002 — Product Factory milestone/specification | 11 | Spec/plan/task/supporting feature artifacts. |
| Feature 003 — fit evaluation and generation gate | 8 | Spec/plan/task/supporting feature artifacts. |
| Feature 004 audit addendum | 1 | Artifact is dated 2026-12-14, later than this inventory's 2026-12-11 snapshot date; preserve its original date and verify provenance rather than backdating. |
| Feature 004 — AI product creation engine/lifecycle | 8 | Spec/plan/task/supporting feature artifacts. |
| Feature 005 / P1.4 / P1.5 overlap | 1 | Dirty dashboard includes preview, status-truthfulness, and related browser-facing edits; do not overwrite. |
| Feature 005 evidence | 1 | Data-only preview renderer browser smoke, not owner-job evidence. |
| Feature 005 plus P1.4 dashboard regression | 5 | Renderer-only smoke and an opt-in authenticated dashboard regression share tooling. |
| Feature 005 — isolated preview browser smoke | 3 | Spec/plan/task/supporting feature artifacts. |
| Feature 006 evidence | 1 | Generated-app browser scope, baseline experiment, local-only evidence. |
| Feature 006 generated-app browser suite | 6 | Pinned test-only Node package and Chromium runner. |
| Feature 006 — generated-app browser validation | 3 | Spec/plan/task/supporting feature artifacts. |
| Features 003–004 generation/fit/lifecycle | 24 | New generation, fit, lifecycle, and schema-v37–v39 code; dependencies span workspace API and migration tests. |
| Features 003–004 generation/fit/lifecycle tests | 24 | Local regression coverage for generation, provider, fit, lifecycle, and migrations. |
| Features 004 and 006 generated-app/template work | 7 | Generator/template edits overlap generated-app journeys; inspect individual hunks before staging. |
| P0 mission evidence/reconciliation | 3 | Current status, CI identity, and blocker evidence; currently untracked. |
| P1.3 recovery / SQLite worker companion backup | 3 | Standalone worker-store backup implementation and focused tests; not coordinated multi-store recovery. |
| P1.4 dashboard terminal-state regression | 1 | Existing dirty API/rendered-browser consent tests; do not stage wholesale. |
| P1.5 outbound HTTP safety | 2 | DNS-pinned/no-proxy/no-redirect transport and pre-socket regressions. |
| P1.5 staging transport separation | 2 | Operator-run staging HTTP client, deliberately distinct from runtime DNS-pinned safe_http. |
| Spec Kit repository setup | 46 | Repository workflow/setup files; no feature-task ID is declared. |

## Exact path inventory

### Cross-feature CI (Features 004–006)

- `M` `.github/workflows/tests.yml`

### Cross-feature application code

- `M` `ai_earn/agent/local_agent.py`
- `M` `ai_earn/agent_orchestrator.py`
- `M` `ai_earn/ai_api.py`
- `M` `ai_earn/ai_assistant.py`
- `M` `ai_earn/cloud_api/app.py`
- `M` `ai_earn/cloud_api/runtime.py`
- `M` `ai_earn/cloud_api/security.py`
- `M` `ai_earn/connectors/auth.py`
- `M` `ai_earn/connectors/sources.py`
- `M` `ai_earn/doctor_cli.py`
- `M` `ai_earn/local_server.py`
- `M` `ai_earn/marketplace_engine.py`
- `M` `ai_earn/observability.py`
- `M` `ai_earn/product_factory.py`
- `M` `ai_earn/product_qa.py`
- `M` `ai_earn/product_research.py`
- `M` `ai_earn/product_specifications.py`
- `M` `ai_earn/state_storage.py`
- `M` `ai_earn/storage/artifact_store.py`
- `M` `ai_earn/storage/postgres_schema.py`
- `M` `ai_earn/storage/s3_store.py`
- `M` `ai_earn/storage/sqlite_backend.py`
- `M` `ai_earn/worker/__init__.py`
- `M` `ai_earn/worker/__main__.py`
- `M` `ai_earn/worker/cloud_worker.py`
- `M` `ai_earn/workspace_api.py`

### Cross-feature documentation

- `M` `README.md`

### Cross-feature documentation/evidence drift

- `M` `docs/AI_ASSISTANT.md`
- `M` `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`
- `M` `docs/AI_PRODUCT_FACTORY_MASTER_AUDIT.md`
- `M` `docs/ARCHITECTURE.md`
- `M` `docs/BACKUP_AND_RECOVERY.md`
- `M` `docs/BUILD_READINESS_AUDIT.md`
- `M` `docs/COMMERCIAL_READINESS_AND_SIGNOFF.md`
- `M` `docs/CURRENT_RELEASE_CHECKPOINT.md`
- `M` `docs/DATABASE.md`
- `M` `docs/DEPLOYMENT.md`
- `M` `docs/END_TO_END_ACCEPTANCE_REPORT.md`
- `M` `docs/FEATURE_MATRIX.md`
- `M` `docs/FINAL_BUSINESS_E2E_REPORT.md`
- `M` `docs/FINAL_CODE_AUDIT.md`
- `M` `docs/FINAL_INFRASTRUCTURE_ACCEPTANCE_REPORT.md`
- `M` `docs/FINAL_PERFORMANCE_RELIABILITY_REPORT.md`
- `M` `docs/FINAL_RELEASE_BASELINE_AUDIT.md`
- `M` `docs/HYBRID_ARCHITECTURE.md`
- `M` `docs/IMPLEMENTATION_ROADMAP.md`
- `M` `docs/INTEGRATIONS.md`
- `M` `docs/KNOWN_LIMITATIONS.md`
- `M` `docs/LAUNCH_READINESS.md`
- `M` `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`
- `M` `docs/MASTER_IMPLEMENTATION_PLAN.md`
- `M` `docs/OPERATIONAL_RUNBOOKS.md`
- `M` `docs/PAYMENTS.md`
- `M` `docs/PENTEST_HANDOFF.md`
- `M` `docs/PHASE_4_ACCEPTANCE_REPORT.md`
- `M` `docs/PHASE_4_ENGINEERING_AUDIT.md`
- `M` `docs/PHASE_5_ACCEPTANCE_REPORT.md`
- `M` `docs/PHASE_STATUS.md`
- `M` `docs/POST_PHASE3_PRODUCTION_READINESS_AUDIT.md`
- `M` `docs/PRODUCTION_DEPLOYMENT.md`
- `M` `docs/PRODUCTION_READINESS.md`
- `M` `docs/REQUIREMENTS.md`
- `M` `docs/SECURITY_REVIEW.md`
- `M` `docs/STATE_MIGRATIONS.md`
- `M` `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`
- `M` `docs/TESTING.md`
- `M` `docs/USER_GUIDE.md`

### Cross-feature operational/test tooling

- `untracked` `tools/audit_e2e_demo.py`
- `M` `tools/marketplace_live_harness.py`
- `M` `tools/phase5_rehearsal.py`
- `M` `tools/phase5_release_gate.py`
- `M` `tools/release_bundle.py`
- `M` `tools/staging_smoke.py`

### Cross-feature regression coverage

- `M` `tests/__init__.py`
- `M` `tests/product_spec_test_utils.py`
- `M` `tests/test_ai_assistant.py`
- `M` `tests/test_ai_tool_execution.py`
- `M` `tests/test_app_generator.py`
- `M` `tests/test_crm.py`
- `untracked` `tests/test_doctor_cli.py`
- `M` `tests/test_earn_os_engines.py`
- `M` `tests/test_phase5_completion.py`
- `M` `tests/test_phase_a_complete_integration.py`
- `M` `tests/test_pr104_storage_abstraction.py`
- `M` `tests/test_pr105_postgres_persistence.py`
- `M` `tests/test_pr106_cloud_api_s3_worker.py`
- `M` `tests/test_pr108_local_agent.py`
- `M` `tests/test_pr110_phase5_closure.py`
- `M` `tests/test_pr115_release_bundle.py`
- `M` `tests/test_pr121_e2e_journeys_and_schema_parity.py`
- `M` `tests/test_pr2_opportunity_proposal.py`
- `M` `tests/test_pr3_product_factory.py`
- `M` `tests/test_pr5_finance_reconciliation.py`
- `M` `tests/test_product_specifications.py`
- `M` `tests/test_product_workspace.py`
- `M` `tests/test_service_workspace.py`

### Feature 001 — AI Product Factory specification/checklist

- `untracked` `specs/001-ai-product-factory/checklists/requirements.md`
- `untracked` `specs/001-ai-product-factory/spec.md`

### Feature 002 — Product Factory milestone/specification

- `untracked` `specs/002-ai-product-factory-milestone/capability-matrix.md`
- `untracked` `specs/002-ai-product-factory-milestone/checklists/requirements.md`
- `untracked` `specs/002-ai-product-factory-milestone/contracts/api.md`
- `untracked` `specs/002-ai-product-factory-milestone/data-model.md`
- `untracked` `specs/002-ai-product-factory-milestone/milestones.md`
- `untracked` `specs/002-ai-product-factory-milestone/plan.md`
- `untracked` `specs/002-ai-product-factory-milestone/quickstart.md`
- `untracked` `specs/002-ai-product-factory-milestone/research.md`
- `untracked` `specs/002-ai-product-factory-milestone/spec.md`
- `untracked` `specs/002-ai-product-factory-milestone/tasks.md`
- `untracked` `specs/002-ai-product-factory-milestone/threat-model.md`

### Feature 003 — fit evaluation and generation gate

- `untracked` `specs/003-fit-evaluation-generation-gate/checklists/requirements.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/contracts/api.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/data-model.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/plan.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/quickstart.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/research.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/spec.md`
- `untracked` `specs/003-fit-evaluation-generation-gate/tasks.md`

### Feature 004 audit addendum

- `untracked` `docs/AUDIT_2026-12-14_post_merge_feature_004.md`

### Feature 004 — AI product creation engine/lifecycle

- `untracked` `specs/004-ai-product-creation-engine/checklists/requirements.md`
- `untracked` `specs/004-ai-product-creation-engine/contracts/api.md`
- `untracked` `specs/004-ai-product-creation-engine/data-model.md`
- `untracked` `specs/004-ai-product-creation-engine/plan.md`
- `untracked` `specs/004-ai-product-creation-engine/quickstart.md`
- `untracked` `specs/004-ai-product-creation-engine/research.md`
- `untracked` `specs/004-ai-product-creation-engine/spec.md`
- `untracked` `specs/004-ai-product-creation-engine/tasks.md`

### Feature 005 / P1.4 / P1.5 overlap

- `M` `dashboard/app.js`

### Feature 005 evidence

- `untracked` `docs/BROWSER_QA_SMOKE_EVIDENCE.md`

### Feature 005 plus P1.4 dashboard regression

- `M` `dashboard/qa_preview_runtime.js`
- `untracked` `tools/browser_qa/.gitignore`
- `untracked` `tools/browser_qa/package-lock.json`
- `untracked` `tools/browser_qa/package.json`
- `untracked` `tools/browser_qa/smoke.mjs`

### Feature 005 — isolated preview browser smoke

- `untracked` `specs/005-browser-qa-smoke/plan.md`
- `untracked` `specs/005-browser-qa-smoke/spec.md`
- `untracked` `specs/005-browser-qa-smoke/tasks.md`

### Feature 006 evidence

- `untracked` `docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md`

### Feature 006 generated-app browser suite

- `untracked` `tools/generated_app_browser_qa/.gitignore`
- `untracked` `tools/generated_app_browser_qa/README.md`
- `untracked` `tools/generated_app_browser_qa/browser.mjs`
- `untracked` `tools/generated_app_browser_qa/package-lock.json`
- `untracked` `tools/generated_app_browser_qa/package.json`
- `untracked` `tools/generated_app_browser_qa/test_generated_apps.py`

### Feature 006 — generated-app browser validation

- `untracked` `specs/006-generated-app-browser-validation/plan.md`
- `untracked` `specs/006-generated-app-browser-validation/spec.md`
- `untracked` `specs/006-generated-app-browser-validation/tasks.md`

### Features 003–004 generation/fit/lifecycle

- `untracked` `ai_earn/generation/__init__.py`
- `untracked` `ai_earn/generation/accept.py`
- `untracked` `ai_earn/generation/ai_generator.py`
- `untracked` `ai_earn/generation/artifacts.py`
- `untracked` `ai_earn/generation/attempts.py`
- `untracked` `ai_earn/generation/build.py`
- `untracked` `ai_earn/generation/errors.py`
- `untracked` `ai_earn/generation/inspection.py`
- `untracked` `ai_earn/generation/jobs.py`
- `untracked` `ai_earn/generation/plan.py`
- `untracked` `ai_earn/generation/preview.py`
- `untracked` `ai_earn/generation/provider_factory.py`
- `untracked` `ai_earn/generation/providers.py`
- `untracked` `ai_earn/generation/repair.py`
- `untracked` `ai_earn/generation/routes.py`
- `untracked` `ai_earn/generation/validation.py`
- `untracked` `ai_earn/generation/validators.py`
- `untracked` `ai_earn/generation/worker.py`
- `untracked` `ai_earn/lifecycle_states.py`
- `untracked` `ai_earn/migrations/v37.py`
- `untracked` `ai_earn/migrations/v38.py`
- `untracked` `ai_earn/migrations/v39.py`
- `untracked` `ai_earn/product_fit.py`
- `untracked` `ai_earn/product_lifecycle.py`

### Features 003–004 generation/fit/lifecycle tests

- `untracked` `tests/test_ai_provider_live.py`
- `untracked` `tests/test_generation_acceptance.py`
- `untracked` `tests/test_generation_ai_source.py`
- `untracked` `tests/test_generation_artifacts.py`
- `untracked` `tests/test_generation_attempt_cap.py`
- `untracked` `tests/test_generation_build.py`
- `untracked` `tests/test_generation_cancellation.py`
- `untracked` `tests/test_generation_durability.py`
- `untracked` `tests/test_generation_plan_and_provider.py`
- `untracked` `tests/test_generation_preview.py`
- `untracked` `tests/test_generation_provider_wiring.py`
- `untracked` `tests/test_generation_repair.py`
- `untracked` `tests/test_generation_routes.py`
- `untracked` `tests/test_generation_validation.py`
- `untracked` `tests/test_generation_validation_template.py`
- `untracked` `tests/test_generation_worker_dispatch.py`
- `untracked` `tests/test_product_fit.py`
- `untracked` `tests/test_product_fit_acknowledgment.py`
- `untracked` `tests/test_product_fit_gate.py`
- `untracked` `tests/test_product_lifecycle.py`
- `untracked` `tests/test_scenario_d_repair_ai_output.py`
- `untracked` `tests/test_state_migration_v37.py`
- `untracked` `tests/test_state_migration_v38.py`
- `untracked` `tests/test_state_migration_v39.py`

### Features 004 and 006 generated-app/template work

- `M` `ai_earn/app_generator/assets/app.js`
- `M` `ai_earn/app_generator/database.py`
- `M` `ai_earn/app_generator/runtime/api.py`
- `M` `ai_earn/app_generator/runtime/frontend.py`
- `M` `ai_earn/app_generator/runtime/server.py`
- `M` `ai_earn/app_generator/templates.py`
- `M` `ai_earn/app_generator/tests.py`

### P0 mission evidence/reconciliation

- `untracked` `docs/COMPLETION_LEDGER.md`
- `untracked` `docs/MAIN_CI_EVIDENCE.md`
- `untracked` `docs/PROJECT_COMPLETION_PROMPT.md`

### P1.3 recovery / SQLite worker companion backup

- `untracked` `ai_earn/worker/backup.py`
- `untracked` `tests/test_sqlite_worker_backup.py`
- `untracked` `tools/sqlite_worker_backup.py`

### P1.4 dashboard terminal-state regression

- `M` `tests/test_pr7_dashboard_e2e.py`

### P1.5 outbound HTTP safety

- `untracked` `ai_earn/connectors/safe_http.py`
- `untracked` `tests/test_safe_http.py`

### P1.5 staging transport separation

- `untracked` `tests/test_staging_http_clients.py`
- `untracked` `tools/staging_http.py`

### Spec Kit repository setup

- `untracked` `.agents/commands/speckit.analyze.md`
- `untracked` `.agents/commands/speckit.checklist.md`
- `untracked` `.agents/commands/speckit.clarify.md`
- `untracked` `.agents/commands/speckit.constitution.md`
- `untracked` `.agents/commands/speckit.converge.md`
- `untracked` `.agents/commands/speckit.github.taskstoissues.md`
- `untracked` `.agents/commands/speckit.implement.md`
- `untracked` `.agents/commands/speckit.plan.md`
- `untracked` `.agents/commands/speckit.specify.md`
- `untracked` `.agents/commands/speckit.tasks.md`
- `untracked` `.specify/.gitignore`
- `untracked` `.specify/extensions.yml`
- `untracked` `.specify/extensions/.registry`
- `untracked` `.specify/extensions/github/README.md`
- `untracked` `.specify/extensions/github/commands/speckit.github.taskstoissues.md`
- `untracked` `.specify/extensions/github/extension.yml`
- `untracked` `.specify/extensions/github/scripts/bash/resolve-tasks.sh`
- `untracked` `.specify/extensions/github/scripts/powershell/resolve-tasks.ps1`
- `untracked` `.specify/extensions/github/scripts/python/resolve_tasks.py`
- `untracked` `.specify/init-options.json`
- `untracked` `.specify/integration.json`
- `untracked` `.specify/integrations/generic.manifest.json`
- `untracked` `.specify/integrations/speckit.manifest.json`
- `untracked` `.specify/memory/.constitution-template.json`
- `untracked` `.specify/memory/constitution.md`
- `untracked` `.specify/scripts/bash/check-prerequisites.sh`
- `untracked` `.specify/scripts/bash/common.sh`
- `untracked` `.specify/scripts/bash/create-new-feature.sh`
- `untracked` `.specify/scripts/bash/markdown_sections.py`
- `untracked` `.specify/scripts/bash/resolve-template.sh`
- `untracked` `.specify/scripts/bash/setup-plan.sh`
- `untracked` `.specify/scripts/bash/setup-tasks.sh`
- `untracked` `.specify/scripts/python/check_prerequisites.py`
- `untracked` `.specify/scripts/python/common.py`
- `untracked` `.specify/scripts/python/create_new_feature.py`
- `untracked` `.specify/scripts/python/markdown_sections.py`
- `untracked` `.specify/scripts/python/resolve_template.py`
- `untracked` `.specify/scripts/python/setup_plan.py`
- `untracked` `.specify/scripts/python/setup_tasks.py`
- `untracked` `.specify/templates/checklist-template.md`
- `untracked` `.specify/templates/constitution-template.md`
- `untracked` `.specify/templates/plan-template.md`
- `untracked` `.specify/templates/spec-template.md`
- `untracked` `.specify/templates/tasks-template.md`
- `untracked` `.specify/workflows/speckit/workflow.yml`
- `untracked` `.specify/workflows/workflow-registry.json`

## Known overlap and preservation risks

- `dashboard/app.js`, `tools/browser_qa/smoke.mjs`, and `tests/test_pr7_dashboard_e2e.py` contain overlapping Feature 005 / P1.4 work; do not replace or stage whole files for another task.
- `.github/workflows/tests.yml`, `README.md`, `ai_earn/app_generator/*`, `ai_earn/product_factory.py`, `ai_earn/product_qa.py`, `ai_earn/workspace_api.py`, and several shared test modules mix tasks and require hunk-level inspection.
- Feature 006 depends on its browser package/lockfile, generated-app runner, WSGI body-length fix, workflow step, and evidence docs. CI changes are not isolated from the other workflow edits in this checkout.
- Features 003–004 generation/lifecycle work depends on migrations v37–v39, fit/specification and Product Factory APIs, generation worker routes, storage, and corresponding test modules.
- P1.5 runtime transport and operator staging transport are intentionally separate: `safe_http.py` versus `tools/staging_http.py`; do not merge their security policies.
- P1.1 `specs/007` fit-disclosure work was created after this baseline; its paths and subsequent implementation edits are not counted in the 259-path enumeration and must not be treated as part of a Feature 006 candidate.

## Inventory limitations

The table maps every status path to its closest feature/task family, but a changed file may contain hunks from more than one family. Before staging any future candidate, inspect each selected diff hunk and compare it with its feature tasks. This file is an inventory, not authorization to stage or commit any listed path.

## P0.1 resumed refresh — content-level comparison with fetched `origin/main`

**Observation context:** supplied session date 2026-12-11 UTC. GitHub returned raw PR/Actions timestamps from 2026-12-14 through 2026-12-16; the chronology discrepancy remains unresolved and those timestamps are not backdated. The existing PR/CI observations and this refresh are recorded in [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).

### Ref and worktree identity

- Active branch and local `HEAD`: `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`.
- Fetched `origin/main`: `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`.
- Fetched `origin/arena/47701250-ai-earn`: `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`; this is PR #144's head and is already merged into `main` by commit `72802fe3...`.
- After fetching full history (Git ref/history metadata only; no index or worktree update), `git merge-base HEAD origin/main` is the local `HEAD`. `git rev-list --left-right --count HEAD...origin/main` is `0 62`; local `HEAD` is 62 commits behind `main`. `git rev-list --left-right --count HEAD...origin/arena/47701250-ai-earn` is `0 61`; local `HEAD` is 61 commits behind the same-name remote branch. `origin/arena/47701250-ai-earn...origin/main` is `0 1` (the merge commit on `main`). The repository is no longer shallow.
- `gh pr list --state open` returned `[]`. PR #144 is `MERGED`; no new PR or candidate commit exists.
- `git status --porcelain=v1 --untracked-files=all`: **297 entries** relative to the old local `HEAD`: **110 modified tracked paths**, **187 untracked paths**, **0 staged paths**, **0 deletions**. This status count must not be treated as 297 local changes relative to current `main`.

### Actual filesystem delta against `origin/main`

To avoid counting upstream content as local edits, a temporary archive of fetched `origin/main` was compared byte-for-byte with the checkout's files (excluding `.git`, dependency/build/cache directories). The comparison found **590 files** in `origin/main`, **660 files** in the worktree, **0 main files missing**, **105 existing paths with different content**, and **70 worktree-only paths**: **175 actual content/path deltas** versus current `main`. Of the 187 paths reported untracked relative to old `HEAD`, **117 already exist with identical content in `origin/main`**; they are upstream additions absent from the old local commit, not extra local feature files. This is why the status count and candidate inventory have different totals.

The 175 current content/path deltas are mapped below by primary workstream. Evidence and historical documentation are grouped separately because many files describe more than one increment. Files called out as shared still require hunk-level review; this map is not permission to stage them.

#### Root and CI integration — 3 paths

- `.dockerignore`
- `.github/workflows/tests.yml` — the content difference is the adjacent Product QA renderer and generated-app browser CI block. The generated-app install/audit/test lines can be separated from the renderer-smoke lines, but no partial staging or candidate verification was performed.
- `README.md`

#### Feature 006 — generated-app browser validation — 10 code/spec/tooling paths

- `ai_earn/app_generator/runtime/server.py`
- `specs/006-generated-app-browser-validation/plan.md`
- `specs/006-generated-app-browser-validation/spec.md`
- `specs/006-generated-app-browser-validation/tasks.md`
- `tools/generated_app_browser_qa/.gitignore`
- `tools/generated_app_browser_qa/README.md`
- `tools/generated_app_browser_qa/browser.mjs`
- `tools/generated_app_browser_qa/package-lock.json`
- `tools/generated_app_browser_qa/package.json`
- `tools/generated_app_browser_qa/test_generated_apps.py`

The related `docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md` is in the documentation group below; the generated-app CI lines are in the shared workflow path above. At the time of this initial inventory, T010/T011 were not yet completed; see the later P0.2 follow-up.

#### Feature 005 — data-only Product QA renderer smoke — 8 code/spec/tooling paths

- `dashboard/qa_preview_runtime.js`
- `specs/005-browser-qa-smoke/plan.md`
- `specs/005-browser-qa-smoke/spec.md`
- `specs/005-browser-qa-smoke/tasks.md`
- `tools/browser_qa/.gitignore`
- `tools/browser_qa/package-lock.json`
- `tools/browser_qa/package.json`
- `tools/browser_qa/smoke.mjs`

`dashboard/app.js`, the adjacent workflow additions, and the historical renderer evidence are shared with other slices and therefore are not attributed exclusively to Feature 005 here.

#### Feature 004 — generation/lifecycle — 16 paths

- `ai_earn/generation/artifacts.py`
- `ai_earn/generation/attempts.py`
- `ai_earn/generation/jobs.py`
- `ai_earn/generation/repair.py`
- `ai_earn/generation/routes.py`
- `ai_earn/generation/validators.py`
- `ai_earn/generation/worker.py`
- `ai_earn/lifecycle_states.py`
- `ai_earn/migrations/v39.py`
- `ai_earn/product_lifecycle.py`
- `specs/004-ai-product-creation-engine/checklists/requirements.md`
- `specs/004-ai-product-creation-engine/spec.md`
- `specs/004-ai-product-creation-engine/tasks.md`
- `tests/test_generation_worker_dispatch.py`
- `tests/test_product_lifecycle.py`
- `tests/test_state_migration_v39.py`

#### Features 007–011 — Product Factory owner/browser work — 34 paths

- `ai_earn/product_factory.py` (shared with Feature 004)
- `ai_earn/product_qa.py`
- `ai_earn/workspace_api.py` (shared with Feature 004 and other API work)
- `dashboard/app.css`
- `dashboard/app.html`
- `dashboard/product-specifications.js`
- `specs/007-product-factory-owner-browser-evidence/contracts/api.md`
- `specs/007-product-factory-owner-browser-evidence/plan.md`
- `specs/007-product-factory-owner-browser-evidence/spec.md`
- `specs/007-product-factory-owner-browser-evidence/tasks.md`
- `specs/008-product-factory-job-browser-evidence/contracts/api.md`
- `specs/008-product-factory-job-browser-evidence/plan.md`
- `specs/008-product-factory-job-browser-evidence/spec.md`
- `specs/008-product-factory-job-browser-evidence/tasks.md`
- `specs/009-product-factory-generated-job-chromium-evidence/contracts/api.md`
- `specs/009-product-factory-generated-job-chromium-evidence/plan.md`
- `specs/009-product-factory-generated-job-chromium-evidence/spec.md`
- `specs/009-product-factory-generated-job-chromium-evidence/tasks.md`
- `specs/010-product-factory-dashboard-build-action/plan.md`
- `specs/010-product-factory-dashboard-build-action/spec.md`
- `specs/010-product-factory-dashboard-build-action/tasks.md`
- `specs/011-product-factory-owner-review-export/plan.md`
- `specs/011-product-factory-owner-review-export/spec.md`
- `specs/011-product-factory-owner-review-export/tasks.md`
- `tests/test_frontend_spa.py`
- `tests/test_pr3_product_factory.py`
- `tests/test_product_factory_generated_job_browser_e2e.py`
- `tests/test_product_factory_owner_build_browser_e2e.py`
- `tests/test_product_specification_fit_browser_e2e.py`
- `tools/browser_qa/product_factory_job_chromium.mjs`
- `tools/browser_qa/product_factory_job_runner.py`
- `tools/browser_qa/product_factory_owner_build.mjs`
- `tools/browser_qa/product_factory_review_export.mjs`
- `tools/browser_qa/product_spec_fit.mjs`

Feature 011's local T001–T008 acceptance remains complete as already recorded; this inventory does not repeat or reclassify its journey. Shared API/dashboard/specification tests above contain more than one feature increment.

#### P1.3 — SQLite worker companion backup — 3 paths

- `ai_earn/worker/backup.py`
- `tests/test_sqlite_worker_backup.py`
- `tools/sqlite_worker_backup.py`

#### P1.5 — outbound/staging transport separation — 11 paths

- `ai_earn/agent/local_agent.py`
- `ai_earn/agent_orchestrator.py`
- `ai_earn/connectors/auth.py`
- `ai_earn/connectors/safe_http.py`
- `ai_earn/connectors/sources.py`
- `ai_earn/marketplace_engine.py`
- `ai_earn/product_research.py`
- `tests/test_safe_http.py`
- `tests/test_staging_http_clients.py`
- `tools/audit_e2e_demo.py`
- `tools/staging_http.py`

#### Cross-feature runtime/storage/worker/tests/tooling — 37 paths requiring hunk review

- `ai_earn/ai_assistant.py`
- `ai_earn/cloud_api/app.py`
- `ai_earn/cloud_api/runtime.py`
- `ai_earn/cloud_api/security.py`
- `ai_earn/doctor_cli.py`
- `ai_earn/local_server.py`
- `ai_earn/observability.py`
- `ai_earn/state_storage.py`
- `ai_earn/storage/postgres_schema.py`
- `ai_earn/storage/sqlite_backend.py`
- `ai_earn/worker/__init__.py`
- `ai_earn/worker/__main__.py`
- `ai_earn/worker/cloud_worker.py`
- `dashboard/app.js`
- `tests/test_ai_assistant.py`
- `tests/test_ai_provider_live.py`
- `tests/test_ai_tool_execution.py`
- `tests/test_crm.py`
- `tests/test_doctor_cli.py`
- `tests/test_earn_os_engines.py`
- `tests/test_phase5_completion.py`
- `tests/test_pr104_storage_abstraction.py`
- `tests/test_pr105_postgres_persistence.py`
- `tests/test_pr108_local_agent.py`
- `tests/test_pr110_phase5_closure.py`
- `tests/test_pr115_release_bundle.py`
- `tests/test_pr121_e2e_journeys_and_schema_parity.py`
- `tests/test_pr2_opportunity_proposal.py`
- `tests/test_pr5_finance_reconciliation.py`
- `tests/test_pr7_dashboard_e2e.py`
- `tests/test_product_workspace.py`
- `tests/test_service_workspace.py`
- `tests/test_state_migration_v38.py`
- `tools/phase5_rehearsal.py`
- `tools/phase5_release_gate.py`
- `tools/release_bundle.py`
- `tools/staging_smoke.py`

#### Cross-feature documentation/evidence — 53 paths

- `docs/AI_ASSISTANT.md`
- `docs/AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`
- `docs/AI_PRODUCT_FACTORY_MASTER_AUDIT.md`
- `docs/ARCHITECTURE.md`
- `docs/AUDIT_2026-12-14_post_merge_feature_004.md`
- `docs/BACKUP_AND_RECOVERY.md`
- `docs/BROWSER_QA_SMOKE_EVIDENCE.md`
- `docs/BUILD_READINESS_AUDIT.md`
- `docs/COMMERCIAL_READINESS_AND_SIGNOFF.md`
- `docs/COMPLETION_LEDGER.md`
- `docs/CURRENT_RELEASE_CHECKPOINT.md`
- `docs/DATABASE.md`
- `docs/DEPLOYMENT.md`
- `docs/END_TO_END_ACCEPTANCE_REPORT.md`
- `docs/FEATURE_MATRIX.md`
- `docs/FINAL_BUSINESS_E2E_REPORT.md`
- `docs/FINAL_CODE_AUDIT.md`
- `docs/FINAL_INFRASTRUCTURE_ACCEPTANCE_REPORT.md`
- `docs/FINAL_PERFORMANCE_RELIABILITY_REPORT.md`
- `docs/FINAL_RELEASE_BASELINE_AUDIT.md`
- `docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md`
- `docs/HYBRID_ARCHITECTURE.md`
- `docs/IMPLEMENTATION_ROADMAP.md`
- `docs/INTEGRATIONS.md`
- `docs/KNOWN_LIMITATIONS.md`
- `docs/LAUNCH_READINESS.md`
- `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md`
- `docs/MAIN_CI_EVIDENCE.md`
- `docs/MASTER_IMPLEMENTATION_PLAN.md`
- `docs/OPERATIONAL_RUNBOOKS.md`
- `docs/PAYMENTS.md`
- `docs/PENTEST_HANDOFF.md`
- `docs/PHASE_4_ACCEPTANCE_REPORT.md`
- `docs/PHASE_4_ENGINEERING_AUDIT.md`
- `docs/PHASE_5_ACCEPTANCE_REPORT.md`
- `docs/PHASE_STATUS.md`
- `docs/POST_PHASE3_PRODUCTION_READINESS_AUDIT.md`
- `docs/PRODUCTION_DEPLOYMENT.md`
- `docs/PRODUCTION_READINESS.md`
- `docs/PRODUCT_FACTORY_BROWSER_EVIDENCE_BINDING.md`
- `docs/PRODUCT_FACTORY_DASHBOARD_BUILD_ACTION_EVIDENCE.md`
- `docs/PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md`
- `docs/PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`
- `docs/PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md`
- `docs/PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md`
- `docs/PROJECT_COMPLETION_PROMPT.md`
- `docs/REQUIREMENTS.md`
- `docs/SECURITY_REVIEW.md`
- `docs/STATE_MIGRATIONS.md`
- `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md`
- `docs/TESTING.md`
- `docs/USER_GUIDE.md`
- `docs/WORKTREE_INVENTORY_2026-12-11.md`

### Candidate formation decision at the pre-P0.2 P0.1 checkpoint

A **Feature 006 path set is identifiable**: the 10 code/spec/tooling paths above, `docs/GENERATED_APP_BROWSER_QA_EVIDENCE.md`, and only the generated-app install/audit/test lines in the shared workflow. The WSGI body-length fix, generated-app package, and focused docs/spec are separable from unrelated file groups at content level. The workflow also contains adjacent Feature 005 renderer steps, which must not be swept in by whole-file staging. No selected-path diff was staged or committed in that initial inventory refresh.

At that checkpoint, a safe candidate SHA had not been established. Local `HEAD` was 62 commits behind `origin/main`; the remote same-name branch was already the merged PR #144 head and 61 commits ahead of local `HEAD`. At the same time, 105 tracked file contents and 70 additional paths differed from current `main`, including edits to shared API, dashboard, storage, worker, tests, docs, and tooling. A normal push of a commit based on the old local `HEAD` would not safely advance the remote branch; integrating current `main` into the dirty checkout had not been shown safe without disturbing owner work. These statements describe that pre-P0.2 checkpoint only. The later main-anchored Feature 006 candidate and exact CI/PR evidence are in the follow-up above.

Validation of this documentation-only refresh: `git diff --check` passed. An inline Python check of the four updated Markdown files found valid UTF-8/final newlines, no trailing whitespace, and 53 resolvable local links. A second inventory check compared the path bullets above with the current archive diff: all 175 actual delta paths were listed exactly once (no missing or extra paths). No code tests were rerun because no code or test files were changed.

This refresh used read-only comparisons plus Git fetches (which updated ref/history metadata only); the index and worktree were not altered by those fetches. It did not rerun Feature 006's already recorded local browser suite or Feature 011's completed journey. The inventory is a preservation record, not a candidate commit or a claim of exact-SHA CI.
