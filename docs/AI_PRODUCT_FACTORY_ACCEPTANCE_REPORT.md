# AI Product Factory End-to-End Acceptance Report

**Assessment date:** 2026-12-10 (UTC) · **Code under test:** `6d912464bc1f6fb17eb9c91045fded3a11fc1ef8` (`Fix Windows ACL setup in deployment tests`)<br>
**Scope:** Synthetic, local acceptance of the product specification, generation, QA, repair, approval, packaging, security, and manual distribution workflows.<br>
**Overall status:** **PARTIAL — one scenario-specific functional failure and material browser, live-integration, and human-review checks remain unverified. Not ready for public production or commercial launch.**

## Executive summary

The local automated test suite is green, and the exercised gates confirm important fail-closed, ownership, archive-integrity, approval, and recovery controls. This is not full acceptance of every requested scenario: the student-management SaaS brief is generated as a generic customer portal and loses its required `student` role and coursework records. No real browser-based responsive/accessibility walkthrough, PDF-reader review, live provider operation, live cloud API/S3 journey, real PostgreSQL tenant-isolation run, or external penetration test was performed.

### Acceptance-check counts

| Scenario | Total | Pass | Fail | Skip |
|---|---:|---:|---:|---:|
| A — Website | 5 | 4 | 0 | 1 |
| B — Full-stack SaaS | 4 | 2 | 1 | 1 |
| C — E-book | 4 | 3 | 0 | 1 |
| D — AI-assisted repair | 4 | 4 | 0 | 0 |
| E — Approval and publishing | 7 | 6 | 0 | 1 |
| F — Security and recovery | 6 | 5 | 0 | 1 |
| **Total** | **30** | **24** | **1** | **5** |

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
| B4 | Student-management brief preserves `student`/`admin` roles and creates student/coursework-specific routes and records. | **FAIL** | A synthetic brief with student/admin roles, coursework, and an own-record privacy criterion selected `customer_portal`; generated config contains roles `admin/customer`, default role `customer`, record kind `support_request`, and routes `/portal` and `/requests`, not a student workspace/coursework model. Its generated four-test suite passes, but it does not meet this brief. This is the acceptance blocker. |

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
| E2 | Rejected, expired, revoked, tool-mismatched, argument-mismatched, or changed-diff approvals cannot execute the proposed action. | **PASS** | `tests/test_ai_assistant.py::test_rejected_flow`, `::test_expiry_virtual`, `::test_args_binding_and_idempotent_event_check`; `tests/test_ai_tool_execution.py::test_expired_and_revoked_proposals_cannot_apply_changes` and `::test_development_approval_binds_stored_change_set_and_is_replay_safe`. |
| E3 | Production release/rollback and marketplace publication require explicit owner approval bound to the current QA-approved artifact/revision; no automated deployment is claimed. | **PASS** | `tests/test_deployment_engine.py::test_production_requires_explicit_approval_and_never_claims_deployed`, `::test_staging_export_health_check_and_approved_rollback_are_manual_only`; `tests/test_pr4_marketplace.py::test_factory_publication_requires_explicit_approval_and_current_revision`, `::test_publication_rejects_package_changed_after_factory_approval`. |
| E4 | Provider-success/read-back evidence and mismatch blocking are exercised at the adapter contract level. | **PASS — MOCKS ONLY** | `tests/test_pr4_marketplace.py::test_field_level_readback_mismatch_blocking_and_downgrade` and `::test_controlled_live_marketplace_harness` use fake provider responses/adapters. This does not evidence a real external operation. |
| E5 | Duplicate/replayed requests do not repeat actions; same-key/different-arguments conflicts are rejected. | **PASS** | `tests/test_ai_assistant.py::test_idempotency_same_key`, `::test_concurrent_same_key`; `tests/test_ai_tool_execution.py::test_exact_idempotency_replay_conflict_and_owner_scoped_history`; marketplace duplicate-listing tests. |
| E6 | Live marketplace/provider actions and externally verifiable provider evidence. | **SKIP** | Provider credentials were not configured or used; no live publish, payment, email, or other provider-side effect was attempted. |
| E7 | Prompt 7 manual-only distribution boundary: owner-scoped exports from the exact QA-approved website package, production/rollback approval, and archive/checksum validation. | **PASS** | `tests/test_deployment_engine.py::test_staging_export_health_check_and_approved_rollback_are_manual_only`, `::test_production_requires_explicit_approval_and_never_claims_deployed`, `::test_workspace_api_routes_create_list_and_download_manual_release`. Exports remain manual handoffs; there is no provider provisioning or remote-deployment claim. |

### F — Security and recovery

| ID | Check | Result | Evidence / qualification |
|---|---|---|---|
| F1 | Local authentication/authorization and cross-owner access boundaries. | **PASS** | `tests/test_auth.py`, `tests/test_state_authorization.py`, `tests/test_state_audit.py`, generated-app owner-scope tests, and `tests/test_workspace_http_e2e.py::test_browser_session_workspace_persistence_metrics_and_owner_isolation`. |
| F2 | Secret protection, redaction, security guards, and static tenant-RLS coverage checks. | **PASS** | `python -m tools.security_verification --json`: 12/12 checks passed, no repository-secret offenders, sensitive logs redacted, and 84 tenant tables reported with forced RLS coverage. This is not a live PostgreSQL isolation run. |
| F3 | Workspace path isolation and audit/history integrity. | **PASS** | `tests/test_development_engine.py::test_path_traversal_and_sensitive_paths_are_rejected`, `::test_sensitive_host_files_never_enter_history_or_build_copy`, and state/audit integrity tests. |
| F4 | Cancellation, emergency stop, and worker/build recovery. | **PASS** | `tests/test_development_engine.py::test_running_and_queued_cancellation_and_emergency_stop`, `::test_expired_worker_lease_recovers_and_terminates_orphan_attempt`; AI execution cancellation/recovery tests. |
| F5 | Local backup/restore, corruption rejection, and record-recovery comparison. | **PASS** | `tests/test_recovery_drill.py`, `tests/test_state_recovery_comparison.py`, and deployment backup/recovery comparisons. |
| F6 | Live PostgreSQL RLS/concurrency, optional cloud API/S3 journeys, actual Windows ACL APIs, and independent external pentest. | **SKIP** | Environment did not provide optional FastAPI/httpx for the skipped cloud API journeys, a disposable PostgreSQL DSN, or Windows APIs/ACL-capable drive. `tools.security_verification` reports `external_pentest_completed: false`. Windows ACL enforcement was not weakened. |

## Test execution and gate results

### Automated suites

| Run | Total | Pass | Fail | Skip | Notes |
|---|---:|---:|---:|---:|---|
| Full `unittest` discovery (`unittest.defaultTestLoader.discover('.')`) | 1,340 | 1,290 | 0 | 50 | Skips are optional cloud dependencies, real PostgreSQL/disposable DSNs, and Windows-only APIs/ACL tests. |
| Focused factory/generator/specification/development/marketplace/deployment/AI/security/recovery suite | 257 | 248 | 0 | 9 | The skipped subset is optional FastAPI/httpx and live PostgreSQL coverage. This focused run is included in, not additive to, the full suite. |

### Readiness/security commands

- `python -m tools.phase5_release_gate --json` — **`ok: true`**; schema v36, 86 state tables, 4 auth tables, 84 RLS tables; live payments remain blocked.
- `python -m tools.security_verification --json` — **12/12 checks passed**; external pentest is explicitly not completed; live actions remain blocked.
- `python -m tools.production_deploy_gate --json` — repository artifacts/guard checks **`ok: true`**, but `infra_provisioned: false` and `live_blocked: true`. This is not a deployment.
- `python -m tools.launch_readiness --skip-load-benchmark --json` — local gates **`ok: true`**; load benchmark was explicitly skipped; `ready_for_public_launch: false`. Reported public-launch blockers include infrastructure, external pentest, human accessibility walkthrough, documented acceptance, payment approval/sign-off, and operational readiness.
- A synthetic direct e-book package probe verified PDF metadata, five-page structural validation, source/preview/QA inclusion, ZIP CRC, and every manifest SHA-256. A separate synthetic student-management probe reproduced the Scenario B mismatch and confirmed its generated four-test suite passes despite the feature/role mismatch.

## Verified capabilities

- Product specifications support revision history, approval of an exact current revision, and factory-job binding to the approved revision/hash.
- The generator produces allow-listed local applications with generated pages, WSGI APIs, SQLite migrations, authentication/authorization where enabled, generated tests, and locally runnable projects.
- Factory outputs include QA/preview/documentation assets, deterministic manifests, package checksums, and ZIP integrity validation; the synthetic e-book probe confirmed PDF title/author/subject metadata and archive integrity.
- Repair proposals can be constrained to an allow-listed change, bound to exact bytes, explicitly approved, re-tested, and recorded in change/package history.
- Consequential actions are gated by explicit approval and idempotency; mocked provider adapters exercise read-back evidence and mismatch handling.
- Manual distribution controls enforce owner scoping, package integrity, approval binding, and no false claim of remote deployment.
- Local security, workspace, cancellation, audit, and backup/recovery checks passed; static schema/security gates report the current RLS coverage.

## Findings, unverified integrations, and blockers

1. **Critical Scenario B requirement mismatch (acceptance FAIL).** Student-management roles and data requirements are silently mapped to a generic customer portal (`admin/customer`, default `customer`, `support_request`). The generated app's generic tests passing does not close this requirement gap. Fixing the selection/configuration behavior and adding an explicit student-management end-to-end regression test is required before claiming SaaS acceptance.
2. **Browser and visual acceptance is not complete.** No real browser engine or human walkthrough measured responsive widths, visual layout, keyboard behavior, accessibility, console errors, or performance. Tests that submit browser-QA records validate the gate using synthetic evidence only. Website responsive UX and e-book reader rendering remain unverified.
3. **Generated content is not commercially reviewed.** The e-book/course files are deterministic template-generated drafts. No subject-matter, factual, copyright/licensing, or editorial sign-off was performed.
4. **External provider success is unverified.** Provider behavior was tested with fake adapters only. No credentials or live provider actions were used, so there is no real provider receipt/read-back evidence.
5. **Cloud/production infrastructure is not deployed.** Infrastructure is not provisioned; no hosting/provider integration, remote deployment, DNS/TLS provisioning, public health check, live payment, or public launch was attempted or claimed. This preserves the manual-only Prompt 7 boundary.
6. **Platform-specific security verification remains.** Real PostgreSQL tenant isolation/concurrency and Windows ACL API tests were skipped locally; optional FastAPI/httpx cloud E2E cases were skipped. No external penetration test was conducted. The production Windows ACL validation requirement was not relaxed.
7. **Load and operations sign-off remain.** The launch-readiness run explicitly skipped its load benchmark; human operational readiness and accessibility sign-off remain outstanding.

## Deployment and commercial readiness

**Not ready for public production or commercial launch.** The offline repository checks are useful evidence, not proof that infrastructure or a product has been deployed. Before launch, at minimum:

- resolve and regression-test the student-management template/role/data-model mismatch;
- complete browser-based responsive, interaction, accessibility, and e-book visual review;
- review generated content, factual claims, attribution, and licensing with responsible humans;
- install/run the optional cloud test dependencies and execute the cloud API/S3 journeys;
- run the required PostgreSQL and Windows ACL acceptance on appropriate isolated environments;
- complete external penetration testing, load/operational readiness, and any required commercial/payment approvals;
- if an external provider is later used, perform a separately authorized controlled operation and retain provider-side evidence. No such operation is part of this report.

`tools.launch_readiness` reports `ready_for_public_launch: false`; its controlled-staging-soak indication is a code/configuration gate only and must not be read as an actual staging deployment or soak result.

## CI snapshot and scope guard

At the 2026-12-10 15:15 UTC CI snapshot, PR [#132](https://github.com/ay23-byte/Ai-earn/pull/132) was open at the code-under-test commit and its Python 3.13 Windows job was pending. It later merged into `main` at 2026-12-10 16:03:22 UTC (merge commit `88b6245c4e4d1008437fd1e7d8eb0e2b2b7e8dc0`). A follow-up check showed all listed jobs passed except the main-only staging deploy hook, which was skipped. This Prompt 8 report does not change the Prompt 7 PR's implementation.

All acceptance inputs were synthetic. No customer data, provider credentials, live payments, or external publish/deploy actions were used. No provider integration, provisioning, remote deployment, DNS/TLS/public-health check, or production Windows ACL relaxation was introduced by this assessment.
