# AI Product Factory End-to-End Acceptance Report

**Assessment date:** 2026-12-10 (UTC; historical acceptance snapshot) · **Initial baseline:** `6d912464bc1f6fb17eb9c91045fded3a11fc1ef8` · **Active branch base at assessment:** `ca174c122a1c667c9643f7da355055be9856d386`<br>
**Scope:** Verification of the user's 16-point AI Product Factory acceptance list across local implementation, automated tests, and mock integrations.<br>
**Overall status at the assessment snapshot:** **IMPLEMENTED FOR THE LOCAL/OFFLINE ACCEPTANCE SCOPE — all 16 user-provided points are mapped below and backed by repository evidence. This does not certify live provider operations, production deployment, or public-launch readiness.**

> **Prior pre-PR-146 reconciliation note (historical snapshot; repository-ref statement superseded below):** This report preserves its 2026-12-10 acceptance evidence and test counts. At that checkpoint, Feature 006 candidate `8774495c47c9d22ad53db94b6091958f4fa20797` and fetched `origin/main` were at schema v38; the mixed local worktree's v39 and worker-backup changes had 11 focused local tests and no exact-SHA CI. That note does not alter the dated 16-point acceptance scope.
>
> **Post-merge repository-status addendum — session date 2026-12-11; raw GitHub metadata 2026-12-18:** PR #145 merged at `4baf1881798d1424c71fe21fc61f4831f6067c63`; PR #146 merged at `01d679e27ea3b7ca13f952780785f7d46ee32045` and remote `main` now points to that merge commit. The GitHub merge timestamps postdate the supplied session date and remain unresolved. P0.3's defined schema-v39/SQLite worker-file-backup scope is now merged, but no coordinated multi-store backup or real-data restore is established. Post-merge Cloud Staging run `50314777576` succeeded, with actual deployment unconfirmed; Python run `50314777519` completed success on the merge SHA with all six jobs passing, including the Windows Python 3.13 strict gate. Windows conditional skips and the reported duration/timestamp discrepancy are recorded in `MAIN_CI_EVIDENCE.md`. This repository-status update does not revise or broaden the report's 2026-12-10 acceptance tests, nor does it establish live provider operations, deployment, or launch readiness. See [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md), [`STATE_MIGRATIONS.md`](STATE_MIGRATIONS.md), and [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md).

**Definition-of-done source:** The 16 criteria below are the user's authoritative acceptance list. The repository's 30-check A–F matrix and eight-phase plan are retained later as supplementary repository evidence, not substituted for these 16 points.

## Executive summary

The implementation supports natural-language product ideas, typed and editable specifications, explicit revision approval, generated websites/SaaS and digital-product packages, safe project repair, isolated previews, generated behavior tests, QA/security reporting, package export, manual deployment preparation, owner-gated production distribution, auditable provider read-back, and durable worker retry/recovery. The new regressions specifically cover student-management generation, strict JSON boolean boundaries, S3-artifact-to-Etsy upload bytes, AI-structured editable specifications, and a Product Factory worker build that resumes after a transient error in a fresh worker instance.

Acceptance evidence is local and synthetic: the model-generation test uses a deterministic fake structured provider; Etsy/S3 behavior uses fakes; deployment preparation creates a manual handoff and does not deploy infrastructure. Browser/human review, live provider calls, real PostgreSQL concurrency/RLS, Windows ACL APIs, external penetration testing, and production provisioning remain outside this acceptance run. No production-readiness claim is made.

## User-provided 16-point acceptance mapping

| # | Acceptance criterion | Result | Implementation and evidence / qualification |
|---:|---|---|---|
| 1 | A user can describe an idea in natural language. | **PASS** | `ProductSpecificationEngine.create()` accepts the owner's free-text `idea`; the authenticated workspace route and `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle` exercise idea-to-spec creation. |
| 2 | AI produces an editable product specification. | **PASS — configured provider path** | `AIWorkspaceAPI` connects the draft-only provider to the typed specification engine; local Ollama is supported and its JSON output is schema-validated. `tests.test_product_specifications.ProductSpecificationTests.test_ai_structured_product_draft_from_natural_language_is_editable` verifies structured AI output, unverified provenance, and owner editing. The test uses a fake provider; the default no-model fallback is labeled `structured_template`, and no live model was run here. |
| 3 | User can approve that specification. | **PASS** | Approval binds the owner's confirmation to the exact current `revision_id` and `content_hash`; stale/rejected revisions cannot queue a build. Evidence: `tests.test_product_specifications.ProductSpecificationTests.test_factory_job_requires_exact_current_approved_revision` and the factory HTTP lifecycle test. |
| 4 | AI generates actual working project files. | **PASS — deterministic generator** | Product Factory writes real deliverable/source files and `ApplicationGenerator` emits runnable project files. Evidence: `tests.test_app_generator.ApplicationGeneratorTests.test_generated_projects_build_launch_and_run_behavior_tests` and `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle`. Generated source uses allow-listed templates; arbitrary model code is not executed. |
| 5 | Websites and SaaS applications can be built. | **PASS** | The app generator builds all eight allow-listed templates with frontend, WSGI API, SQLite migration, auth/role checks where configured, tests, and local launch checks. Evidence: `tests.test_app_generator` generated-project tests; the student-management brief additionally exercises coursework roles/routes and cross-student isolation. |
| 6 | Digital products can be generated. | **PASS** | The factory supports PDF/e-book, XLSX spreadsheet, Notion-compatible template, Python tool, and website-asset packages. Evidence: `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle` and `::test_educational_course_payload_flows_into_pdf_and_course_workbook`. |
| 7 | AI can safely edit and repair projects. | **PASS — approval-bound, constrained changes** | The Development Engine exposes a fixed authenticated allow-list and applies only the stored, approved change set; Product Factory repair uses an allow-listed recipe, exact-diff approval, and retest. Evidence: `tests.test_ai_tool_execution` and `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package`. This is not autonomous unrestricted code editing. |
| 8 | Products can be previewed. | **PASS** | Owner-scoped preview reads the verified package and serves static/script-disabled or data-only content without executing generated project code. Evidence: factory HTTP preview assertions in `test_factory_all_formats_manifest_verify_and_http_lifecycle`; browser-QA is a separate gate. |
| 9 | Automated tests can verify functionality. | **PASS** | Generated application tests are executed in the QA sandbox; all allow-listed templates are built, tested, and locally launched. Evidence: `tests.test_app_generator.ApplicationGeneratorTests.test_generated_projects_build_launch_and_run_behavior_tests`. |
| 10 | QA and security reports are available. | **PASS** | Product packages contain `QA_REPORT.json`/`QA_REPORT.md`, format/test/manifest evidence, and secret/placeholder scans. Repository security verification reports 12/12 automated checks; evidence includes `tests.test_pr3_product_factory` and `tools.security_verification --json`. Automated checks are not a pentest or human content review. |
| 11 | Complete products can be exported. | **PASS** | Owner-scoped ZIP download verifies the current approval binding, archive integrity, and manifest SHA-256 values. Evidence: `test_factory_all_formats_manifest_verify_and_http_lifecycle` and `tests.test_deployment_engine` export/download tests. |
| 12 | Deployment can be prepared. | **PASS — manual handoff only** | `DeploymentEngine` prepares a QA-bound deployment ZIP, plan, and environment-variable names; it does not provision infrastructure or remotely deploy. Evidence: `tests.test_deployment_engine.DeploymentEngineTests.test_staging_export_health_check_and_approved_rollback_are_manual_only` and `::test_workspace_api_routes_create_list_and_download_manual_release`. |
| 13 | Production publishing requires owner approval. | **PASS** | Production release exports and rollback exports stay unavailable until explicit owner confirmation; marketplace publication requires explicit owner confirmation bound to the current QA-approved package/revision. Evidence: `tests.test_deployment_engine` production approval tests and `tests.test_pr4_marketplace` exact-package approval tests. |
| 14 | External actions are audited and verifiable. | **PASS — mock/provider contract evidence** | Owner-bound distribution approvals, state-audit events, and provider read-back/mismatch handling are implemented. Evidence: `tests.test_pr4_marketplace.test_field_level_readback_mismatch_blocking_and_downgrade`, `tests.test_deployment_engine.test_marketplace_publish_creates_bound_distribution_approval`, and `tests.test_pr104_storage_abstraction.ArtifactStoreTests.test_s3_factory_package_is_uploaded_to_fake_etsy_from_artifact_store`. No live provider action was attempted. |
| 15 | The entire workflow survives worker restarts and errors. | **PASS — local durable queue evidence** | Durable leases, transient retry/backoff, stale-worker fencing, and artifact persistence are tested. `tests.test_pr106_cloud_api_s3_worker.TestCloudWorker.test_approved_factory_build_recovers_after_transient_error_and_worker_restart` retries a spec-approved Product Factory build in a fresh worker instance and verifies the resulting package; `tests.test_pr109_production_rehearsal.TestWorkerCrashRecoveryAndS3Versioning.test_worker_expired_lease_recovery_and_stale_fence` covers lease expiry and recovery. Real PostgreSQL worker contention remains unrun. |
| 16 | End-to-end acceptance tests pass. | **PASS — local/fake integrations** | The Product Factory HTTP lifecycle, Phase 5 local live-HTTP rehearsal, Cloud API/S3 worker journeys, generated-app tests, and full unittest discovery pass in this candidate; exact current counts are recorded below. Optional platform/DB tests are reported as skips, not passes. |


### Acceptance-check counts (after the current candidate remediation)

| Scenario | Total | Pass | Fail | Skip |
|---|---:|---:|---:|---:|
| A — Website | 5 | 4 | 0 | 1 |
| B — Full-stack SaaS | 4 | 3 | 0 | 1 |
| C — E-book | 4 | 3 | 0 | 1 |
| D — AI-assisted repair | 4 | 4 | 0 | 0 |
| E — Approval and publishing | 7 | 6 | 0 | 1 |
| F — Security and recovery | 6 | 5 | 0 | 1 |
| **Total** | **30** | **25** | **0** | **5** |

A **Pass** is limited to the behavior and evidence stated in its row; it does not imply live deployment, external-provider success, or human review. A **Skip** is unverified, not a pass.

## Acceptance matrix

### A — Website

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| A1 | Synthetic product specification can be created, explicitly approved at an exact revision, and used for a factory job. | **PASS** | `tests/test_product_specifications.py::test_all_product_types_creation_idempotency_and_persistence`, `::test_factory_job_requires_exact_current_approved_revision`; `tests/test_pr3_product_factory.py::test_factory_all_formats_manifest_verify_and_http_lifecycle`. |
| A2 | Generated website pages and internal routes build, pass generated behavior tests, and serve a local health/page smoke check. | **PASS** | `tests/test_app_generator.py::test_generated_projects_build_launch_and_run_behavior_tests` builds, tests, and launches all eight allow-listed templates. This verifies local generated-app behavior, not production hosting. |
| A3 | Contact-form validation, CSRF rejection, and local persistence work in generated-app tests. | **PASS** | Generated test `test_contact_form_validation_and_local_persistence` is emitted by `ai_earn/app_generator/tests.py` into `tests/test_generated_application.py`; `tests/test_app_generator.py::test_generated_projects_build_launch_and_run_behavior_tests` executes it. |
| A4 | Factory preview, QA artifacts, package download, ZIP reopen/integrity, and manifest file digests are exercised. | **PASS** | `tests/test_pr3_product_factory.py::test_factory_all_formats_manifest_verify_and_http_lifecycle`; website preview routes and downloaded ZIP are checked. |
| A5 | Real browser visual/responsive checks at desktop, tablet, and mobile widths; keyboard/screen-reader and actual browser-interaction walkthrough. | **SKIP** | No browser automation or human accessibility walkthrough was run in this assessment. Tests of the browser-QA submission gate use synthetic evidence; they are not visual/browser observations. |

### B — Full-stack SaaS

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| B1 | Generated application includes frontend, WSGI backend/API, SQLite schema migration, tests, and a runnable local server. | **PASS** | `tests/test_app_generator.py::test_all_allowlisted_templates_build_complete_projects` and `::test_generated_projects_build_launch_and_run_behavior_tests`; all eight supported template projects are built/tested/launched. |
| B2 | Generic supported SaaS templates exercise authentication/session handling, role checks, record persistence, and owner scoping. | **PASS** | The generated application tests cover signup/session, forbidden admin access, local record persistence, and `owner_id`; the all-template generated-project test executes them. This is generic template coverage, not proof that arbitrary brief-specific roles/data models are honored. |
| B3 | Browser-driven login and user-journey acceptance for the requested SaaS brief. | **SKIP** | Generated WSGI/API tests and local HTTP smoke checks ran, but no real browser-driven journey ran. |
| B4 | Student-management brief preserves `student`/`admin` roles and creates student/coursework-specific routes and records. | **PASS** | `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle` now submits a student-management SaaS idea through the authenticated Spec Studio/factory routes, edits the specification, approves the exact revision, generates and QA-checks the project, and asserts the packaged `online_course_platform` config, `/coursework` route, coursework migration, and generated privacy/admin-review test. `tests.test_app_generator.ApplicationGeneratorTests.test_student_management_brief_selects_coursework_saas_template` executes the generated student isolation/admin-review behavior, including an admin-read-only route. |

### C — E-book

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| C1 | Synthetic book content, editable Markdown source, preview, and package assets are generated. | **PASS** | `tests/test_pr3_product_factory.py::test_educational_course_payload_flows_into_pdf_and_course_workbook` and `::test_factory_all_formats_manifest_verify_and_http_lifecycle`; the direct synthetic package probe also found the source, preview, and QA files. Generated content remains draft/template content, not independently fact-checked material. |
| C2 | PDF structure and metadata are validated. | **PASS** | Direct synthetic build passed `validate_pdf_bytes`: PDF 1.4 structure, page tree, xref, EOF, 5 pages / 16 objects; `/Title`, `/Author`, and `/Subject` matched the synthetic inputs. |
| C3 | ZIP reopen/CRC, manifest SHA-256 entries, and download/package integrity are verified. | **PASS** | Direct synthetic e-book package passed `ZipFile.testzip()` and every manifest file digest. Factory lifecycle tests also verify/download packages and check manifest digests. |
| C4 | Visual PDF rendering, typography/wrapping, contrast, reading order, accessibility, and editorial/subject-matter review in a PDF reader. | **SKIP** | No PDF-reader rendering or human editorial/subject-matter review was performed. The structural validator cannot establish visual quality or factual correctness. |

### D — AI-assisted repair

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| D1 | Controlled failure is detected and diagnosed. | **PASS** | `tests/test_development_engine.py::test_failed_build_diagnosis_repair_approval_and_rerun` injects invalid Python and checks a source-location diagnostic. |
| D2 | Repair proposal is reviewable and bound to the exact change set; altered approval/hash is rejected. | **PASS** | `tests/test_ai_tool_execution.py::test_development_approval_binds_stored_change_set_and_is_replay_safe`; `tests/test_pr3_product_factory.py::test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package`. |
| D3 | Approved controlled modification is applied and a regression run succeeds. | **PASS** | Development-engine test reruns the synthetic failed build after an explicitly approved change. The factory safe-repair test also rebuilds and re-tests; its generated-app test runner is stubbed in that focused test. |
| D4 | Revision/change history and package hash evidence reflect the modification. | **PASS** | Development-engine history/compare-and-swap tests and factory repair assertions verify changed package hashes, repair metadata, retest status, and package verification. |

**Repair limitation:** this verifies a controlled repair workflow, not autonomous general-purpose AI code repair. The website repair path tested is an allow-listed deterministic recipe; model output is not executed. The development-engine failure/repair uses a synthetic runner.

### E — Approval and publishing

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| E1 | Preview/consent does not itself publish or execute a consequential action. | **PASS** | `tests/test_ai_assistant.py::test_approval_lifecycle`, `::test_approved_preview_only_tool_never_reports_success_or_mutates_state`; marketplace publication tests require an explicit action and gates. |
| E2 | Rejected, expired, revoked, tool-mismatched, argument-mismatched, or changed-diff approvals cannot execute the proposed action. | **PASS** | `tests/test_ai_assistant.py::test_rejected_flow`, `::test_expiry_virtual`, `::test_args_binding_and_idempotent_event_check`; `tests/test_ai_tool_execution.py::test_expired_and_revoked_proposals_cannot_apply_changes` and `::test_development_approval_binds_stored_change_set_and_is_replay_safe`; `tests.test_pr106_cloud_api_s3_worker` verifies a generic `publish_service` consent cannot authorize a CloudWorker `product_build`. |
| E3 | Production release/rollback and marketplace publication require explicit owner approval bound to the current QA-approved artifact/revision; no automated deployment is claimed. | **PASS** | `tests/test_deployment_engine.py::test_production_requires_explicit_approval_and_never_claims_deployed`, `::test_staging_export_health_check_and_approved_rollback_are_manual_only`; `tests/test_pr4_marketplace.py::test_factory_publication_requires_explicit_approval_and_current_revision`, `::test_publication_rejects_package_changed_after_factory_approval`. |
| E4 | Provider-success/read-back evidence and mismatch blocking are exercised at the adapter contract level. | **PASS — MOCKS ONLY** | `tests/test_pr4_marketplace.py::test_field_level_readback_mismatch_blocking_and_downgrade` and `::test_controlled_live_marketplace_harness` use fake provider responses/adapters. `tests.test_pr104_storage_abstraction.ArtifactStoreTests.test_s3_factory_package_is_uploaded_to_fake_etsy_from_artifact_store` verifies the exact QA-digested S3 package bytes reach the fake Etsy upload and read-back path. This does not evidence a real external operation. |
| E5 | Duplicate/replayed requests do not repeat actions; same-key/different-arguments conflicts are rejected. | **PASS** | `tests/test_ai_assistant.py::test_idempotency_same_key`, `::test_concurrent_same_key`; `tests/test_ai_tool_execution.py::test_exact_idempotency_replay_conflict_and_owner_scoped_history`; marketplace duplicate-listing tests. |
| E6 | Live marketplace/provider actions and externally verifiable provider evidence. | **SKIP** | Provider credentials were not configured or used; no live publish, payment, email, or other provider-side effect was attempted. |
| E7 | Prompt 7 manual-only distribution boundary: owner-scoped exports from the exact QA-approved website package, production/rollback approval, and archive/checksum validation. | **PASS** | `tests/test_deployment_engine.py::test_staging_export_health_check_and_approved_rollback_are_manual_only`, `::test_production_requires_explicit_approval_and_never_claims_deployed`, `::test_workspace_api_routes_create_list_and_download_manual_release`. Exports remain manual handoffs; there is no provider provisioning or remote-deployment claim. |

### F — Security and recovery

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| F1 | Local authentication/authorization and cross-owner access boundaries. | **PASS** | `tests/test_auth.py`, `tests/test_state_authorization.py`, `tests/test_state_audit.py`, generated-app owner-scope tests, and `tests/test_workspace_http_e2e.py::test_browser_session_workspace_persistence_metrics_and_owner_isolation`. |
| F2 | Secret protection, redaction, security guards, and static tenant-RLS coverage checks. | **PASS** | `python -m tools.security_verification --json`: 12/12 checks passed, no repository-secret offenders, sensitive logs redacted, and 84 tenant tables reported with forced RLS coverage. `tests.test_pr3_product_factory.PR3ProductFactoryTests.test_workspace_confirmation_and_research_flags_require_json_booleans` exercises malformed string, numeric, and null boolean values across research, publication, manual-confirmation, opportunity, settlement, scheduler, emergency-stop, retry, specification-approval, and deployment-approval routes, checking rejection before the affected domain calls. The test samples these malformed types across routes; it does not test every type/field combination. This is not a live PostgreSQL isolation run or an external pentest. |
| F3 | Workspace path isolation and audit/history integrity. | **PASS** | `tests/test_development_engine.py::test_path_traversal_and_sensitive_paths_are_rejected`, `::test_sensitive_host_files_never_enter_history_or_build_copy`, and state/audit integrity tests. |
| F4 | Cancellation, emergency stop, and worker/build recovery. | **PASS** | `tests/test_development_engine.py::test_running_and_queued_cancellation_and_emergency_stop`, `::test_expired_worker_lease_recovers_and_terminates_orphan_attempt`; AI execution cancellation/recovery tests; `tests.test_pr106_cloud_api_s3_worker.TestCloudWorker.test_cloud_worker_autonomous_cycle_retries_and_approval_gates` verifies CloudWorker emergency-stop behavior and rejects non-boolean scheduled-cycle flags. Worker lease fencing still does not prove exactly-once external effects. |
| F5 | Local backup/restore, corruption rejection, and record-recovery comparison. | **PASS** | `tests/test_recovery_drill.py`, `tests/test_state_recovery_comparison.py`, and deployment backup/recovery comparisons. |
| F6 | Live PostgreSQL RLS/concurrency, actual Windows ACL APIs, and independent external pentest. | **SKIP** | FastAPI/httpx and cloud test dependencies were installed from the pinned optional `requirements-cloud.txt` in a temporary `.venv`; local Cloud API and S3-adapter E2E tests ran against fake/local clients, with no AWS account or service contacted. A disposable PostgreSQL DSN and Windows ACL-capable environment were not available; `tools.security_verification` reports `external_pentest_completed: false`. Windows ACL enforcement was not weakened. |

## Test execution and gate results

### Automated suites

| Run | Total | Pass | Fail | Skip | Notes |
|---|---:|---:|---:|---:|---|
| Full `.venv/bin/python -m unittest discover -s tests -v` | 1,345 | 1,322 | 0 | 23 | 17 skips require actual Windows ACL APIs; 6 require disposable/live PostgreSQL DSNs. Optional FastAPI/httpx/S3 dependencies were installed from pinned `requirements-cloud.txt`, so local Cloud API and fake-S3 tests ran. |
| Focused factory/generator/specification/marketplace/storage/deployment/AI/worker/API/E2E/workspace/rehearsal suite | 128 | 127 | 0 | 1 | The focused run included app generation, Product Factory/specifications, marketplace/storage/deployment, AI execution/API, CloudWorker/Cloud API, E2E/schema parity, workspace business API, and Phase 5 rehearsal. The one skip requires a live PostgreSQL DSN. |

### Readiness/security commands

- `python -m tools.phase5_release_gate --json` — **`ok: true`**; schema v36, 86 state tables, 4 auth tables, 84 RLS tables; live payments remain blocked.
- `python -m tools.security_verification --json` — **12/12 checks passed**; external pentest is explicitly not completed; live actions remain blocked.
- `.venv/bin/python -m tools.production_deploy_gate --check-env --json` — strict check **blocked as expected** (`ok: false`, exit 1) because `infra_provisioned: false` and `env_ready: false`; live actions remain blocked. This is not a deployment.
- `.venv/bin/python -m tools.launch_readiness --skip-load-benchmark --json` — local gates **`ok: true`**; load benchmark was explicitly skipped; `ready_for_public_launch: false`. The seven remaining blockers are infrastructure, external pentest, human accessibility walkthrough, documented acceptance, payment approval, operational readiness, and live-payment sign-off.
- The earlier synthetic probe documented the student-management mismatch. The current candidate adds a regression that drives an education SaaS brief through Spec Studio, exact-revision approval, package generation and archive assertions, plus a generated-project behavior test for student-owned coursework, cross-student isolation, and admin-only review. The e-book structural probe remains historical evidence; this candidate did not repeat PDF-reader or human editorial review.

## Verified capabilities

- Product specifications support revision history, approval of an exact current revision, and factory-job binding to the approved revision/hash.
- The generator produces allow-listed local applications with generated pages, WSGI APIs, SQLite migrations, authentication/authorization where enabled, generated tests, and locally runnable projects.
- Factory outputs include QA/preview/documentation assets, deterministic manifests, package checksums, and ZIP integrity validation; the synthetic e-book probe confirmed PDF title/author/subject metadata and archive integrity.
- Repair proposals can be constrained to an allow-listed change, bound to exact bytes, explicitly approved, re-tested, and recorded in change/package history.
- Consequential actions are gated by explicit approval and idempotency; mocked provider adapters exercise read-back evidence and mismatch handling.
- Manual distribution controls enforce owner scoping, package integrity, approval binding, and no false claim of remote deployment.
- Local security, workspace, cancellation, audit, and backup/recovery checks passed; static schema/security gates report the current RLS coverage.

## Findings, unverified integrations, and blockers

1. **Browser and visual acceptance is not complete.** No real browser engine or human walkthrough measured responsive widths, visual layout, keyboard behavior, accessibility, console errors, or performance. Tests that submit browser-QA records validate the gate using synthetic evidence only. Website responsive UX and e-book reader rendering remain unverified.
2. **Generated content is not commercially reviewed.** The e-book/course files are deterministic template-generated drafts. No subject-matter, factual, copyright/licensing, or editorial sign-off was performed.
3. **External provider success is unverified.** Provider behavior was tested with fake adapters only. No credentials or live provider actions were used, so there is no real provider receipt/read-back evidence.
4. **Cloud/production infrastructure is not deployed.** Infrastructure is not provisioned; no hosting/provider integration, remote deployment, DNS/TLS provisioning, public health check, live payment, or public launch was attempted or claimed. Deployment preparation is a manual export only.
5. **Platform-specific security verification remains.** Real PostgreSQL tenant isolation/concurrency and Windows ACL API tests were not run, and no external penetration test was conducted. The production Windows ACL validation requirement was not relaxed.
6. **Known hosted-fetch and worker side-effect risks remain.** Product research URL fetching still has the DNS rebinding/redirect/proxy boundary documented as F-03 in the master audit. Lease fencing and retry recovery are tested, but they do not guarantee exactly-once artifact or other effects after an ambiguous external result (F-04).
7. **Load and operations sign-off remain.** The launch-readiness run explicitly skipped its load benchmark; human operational readiness and accessibility sign-off remain outstanding.

## Deployment and commercial readiness

**Not ready for public production or commercial launch.** The offline repository checks are useful evidence, not proof that infrastructure or a product has been deployed. Before launch, at minimum:

- complete browser-based responsive, interaction, accessibility, and e-book visual review;
- review generated content, factual claims, attribution, and licensing with responsible humans;
- run the required PostgreSQL and Windows ACL acceptance on appropriate isolated environments;
- close the hosted URL-fetch SSRF and worker side-effect/recovery risks documented in the master audit;
- provision and validate production infrastructure; the current deployment package is a manual handoff only;
- complete external penetration testing, load/operational readiness, and any required commercial/payment approvals;
- if an external provider is later used, perform a separately authorized controlled operation and retain provider-side evidence. No such operation is part of this report.

`tools.launch_readiness` reports `ready_for_public_launch: false`; its controlled-staging-soak indication is a code/configuration gate only and must not be read as an actual staging deployment or soak result.

## CI snapshot and scope guard

At the 2026-12-10 15:15 UTC CI snapshot, PR [#132](https://github.com/ay23-byte/Ai-earn/pull/132) was open at the code-under-test commit and its Python 3.13 Windows job was pending. It later merged into `main` at 2026-12-10 16:03:22 UTC (merge commit `88b6245c4e4d1008437fd1e7d8eb0e2b2b7e8dc0`). A follow-up check showed all listed jobs passed except the main-only staging deploy hook, which was skipped. This Prompt 8 report does not change the Prompt 7 PR's implementation.

All acceptance inputs were synthetic. No customer data, provider credentials, live payments, or external publish/deploy actions were used. No provider integration, provisioning, remote deployment, DNS/TLS/public-health check, or production Windows ACL relaxation was introduced by this assessment.

## Addendum — fit disclosure and generation gate (Feature 003)

Recorded on branch `feature/003-fit-evaluation-generation-gate`. Nothing in the rows above is rewritten; this
addendum states what the gate now enforces and what remains unproven.

**What is enforced (verified by running the tests, not asserted):**

| Behaviour | Evidence |
|---|---|
| Every requirement of a revision is classified `supported` / `partially_supported` / `unsupported` against the template that selection actually picks, with gap text naming absent functionality | `tests/test_product_fit.py` (22 tests) |
| Capability and evidence are read from the emitted `ApplicationTemplate` and built configuration, not a hand-maintained list | `tests/test_product_fit.py` capability tests; `docs/FEATURE_MATRIX.md` row |
| Generation of an approved revision is refused while a blocking revision is unacknowledged, and permitted once the exact disclosed set is acknowledged | `tests/test_product_fit_gate.py` refusal + acknowledgment tests |
| Editing a specification re-blocks generation (acknowledgment bound to revision id and content hash) | `test_editing_after_acknowledgment_reblocks_generation` |
| A rejected acknowledgment writes nothing and generation stays refused | `test_altered_missing_text_is_refused_and_writes_nothing` |
| A second owner cannot read, acknowledge, or propose for another owner's revision | `test_second_owner_cannot_read_or_acknowledge`, `test_proposal_is_owner_scoped` |
| Refusals carry distinct codes (`fit_acknowledgement_required` / `_stale` / `fit_evaluation_unavailable` / `fit_evaluation_malformed`) rather than a generic 503 | `test_http_maps_mismatch_to_422_and_stale_to_409`, `test_refusal_code_is_distinct_from_generic_factory_validation` |
| A fully supported revision generates with no acknowledgment | `test_fully_supported_revision_generates_without_acknowledgment` |
| A proposal is never verified and never satisfies the gate | `ProposalTests` |
| Full regression green | `python3 -m unittest discover -s tests -t .` → `Ran 1413 tests in 848.998s`, `OK (skipped=50)` |

**What is deliberately not done, and must not be read as done:**

- **Disclosure and acknowledgement UI — SKIP.** Out of scope by decision (Clarify Q2, `api_only`). The gate is
  enforced server-side, but there is no screen showing the owner the gaps; an owner using only the dashboard
  would hit a refusal they cannot see the reason for in the UI.
- **Classification is keyword-derived — bounded.** It is conservative by construction and is checked against
  the generated artifact, but it cannot judge a novel requirement semantically. It can therefore understate
  support (blocking where a human would say "supported") and that remains the intended failure direction.
- **AI proposal path — unverified by design.** With no provider configured the route returns an explicit
  unavailable outcome with empty requirements; it never substitutes a classification. No live provider call
  was made in this work and none is claimed.
- **Browser-driven verification — SKIP, unchanged.** The gate was exercised over HTTP (including the
  acknowledge route in the eight-format lifecycle test), but no real browser journey was run.
- For the fit-acknowledgment change in this dated acceptance snapshot, no schema migration was added; at that checkpoint `LATEST_SCHEMA_VERSION` was 37 and the v37 event vocabulary supplied `fit_acknowledged`. A later v38 migration added generation and attempt-ledger tables; see [`STATE_MIGRATIONS.md`](STATE_MIGRATIONS.md) for the current schema chain.
