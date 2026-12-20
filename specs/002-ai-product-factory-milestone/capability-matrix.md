# Capability Matrix — AI Product Factory

**Baseline**: `main` `75892e3` (PR #136 merged), schema v36. Statuses use the vocabulary in
`.specify/memory/constitution.md`: `VERIFIED`, `PARTIAL`, `EXPERIMENTAL`, `NOT_IMPLEMENTED`, `BLOCKED`,
plus qualifiers.

**Method**: every row reflects source read plus, where stated, tests executed on 2026-12-11. Test runs:
`tests.test_product_specifications` **20 passed**; `tests.test_app_generator` **5 passed**. No status
was changed without evidence, in either direction.

**Reading the status.** `VERIFIED` requires implemented, reachable, and covered by automated tests with
evidence against an exact commit. A passing unit test is not evidence of a complete production
workflow, and this matrix does not treat it as such.

---

## Core lifecycle capabilities

| # | Capability | Status | Implementation evidence | Tests | Reusable as-is? | Missing work |
|---|---|---|---|---|---|---|
| C1 | Natural-language idea → typed specification with provenance | **VERIFIED** | `product_specification_model.py` (`SPECIFICATION_SCHEMA_VERSION=1`, `PROVENANCE_SOURCES`), `product_specifications.py:create` | `tests.test_product_specifications` (20) | Yes | Nothing core |
| C2 | Completeness gating on approval | **VERIFIED** | `product_specifications.py: approve/reject`, completeness validator in model | same suite, incomplete-approval tests | Yes | Nothing core |
| C3 | Append-only revisions with content hash | **VERIFIED** | `product_specifications.py:patch/regenerate/revisions`, `_serialize_revision` | revision-history and stale-revision tests | Yes | Nothing core |
| C4 | Exact-revision approval binding | **VERIFIED** | `product_factory.py` hash comparison; approval event lookup by `content_hash` | `test_factory_job_requires_exact_current_approved_revision` | Yes | Nothing core |
| C5 | AI-assisted structured drafting (provider/mode labeling deferred to the AI-generation reliability milestone) | **PARTIAL** | `ai_api.py: _generate_product_specification` → `assistant.provider.generate`, schema-validated; `ai_assistant.StubProvider` is the always-present default | `test_ai_structured_product_draft_from_natural_language_is_editable` uses a **fake** provider; no live model run | Partly | Real provider is opt-in; default output is deterministic and labeled `structured_template`/`draft_unverified` |
| C6 | Brief → template selection | **PARTIAL** | `app_generator/selection.py: build_application_config` → `select_template` over 8 allow-listed templates | `test_student_management_brief_selects_coursework_saas_template`; acceptance B4 `PASS` | Yes | **No unsupported-requirement detection.** A brief is mapped to the nearest template without telling the user what could not be expressed |
| C7 | Generation of runnable projects | **VERIFIED** | `app_generator/` (frontend, backend, database, configuration, tests); 8 templates | `test_generated_projects_build_launch_and_run_behavior_tests` — compile, generated suite, server launch, real HTTP + CSP assertions (**5 passed**) | Yes | Nothing core |
| C8 | Package assembly with manifest checksums | **VERIFIED** | `product_factory.py` builders, `product_qa.build_package`, deterministic ZIP | `test_factory_all_formats_manifest_verify_and_http_lifecycle` | Yes | Nothing core |
| C9 | Deterministic, bounded archive | **VERIFIED** | Fixed `date_time` in ZIP writer; `_MAX_PACKAGE_BYTES`, `_MAX_PROJECT_FILES` | factory packaging tests | Yes | Nothing core |
| C10 | Enumerated QA with per-check statuses | **VERIFIED** | `product_qa.py` `run_product_qa`, ~25 check IDs, `qa_report_valid_for_approval` | factory QA tests | Yes | Check set is good; **requirement-coverage reporting is not part of it** |
| C11 | Honest `unverified` when sandbox absent | **VERIFIED** | `product_qa.py: _test_suite` returns `unverified` with reason when `unshare`/namespaces unavailable | sandbox-unavailable paths | Yes | Nothing core |
| C12 | Secret/placeholder scanning | **VERIFIED** | `_SECRET_PATTERNS`, `_PLACEHOLDER_LEAK_RE` | package tests | Yes | Nothing core |
| C13 | Script-free preview | **PARTIAL** | `product_factory.py: preview_job` — static snapshot in isolated iframe, states "does not run generated project code" | preview assertions in factory HTTP test | Yes | No served/navigable preview; deliberately inert |
| C14 | Approval-bound ZIP export with integrity verification | **VERIFIED** | `read_package_bytes(verify=True)`, manifest verify | factory lifecycle, `tests.test_deployment_engine` | Yes | Nothing core |
| C15 | Manual-only deployment handoff | **EXPERIMENTAL / MANUAL ONLY** | `deployment_engine.py`, `manual_export_ready`, `local_preview_only` | `tests.test_deployment_engine` | Yes | No hosting provider; no remote action — correctly stated |
| C16 | **Unified product lifecycle with enumerable transitions** | **NOT_IMPLEMENTED** | No single lifecycle owner. `product_factory._STAGES` (`idea…archived, failed`) and specification approval events exist separately | — | No | **M2 target (moved out of M1 by decision).** Derived mapping from existing stage + approval + QA + package presence; no new column, no migration |
| C17 | **Per-requirement support reporting** (supported / partially supported / unsupported) | **NOT_IMPLEMENTED** | No such record exists; nothing currently reconciles approved requirements against template capability | — | No | **M1 target.** `product_fit.py` + additive migration v37 widening `product_specification_events.event_type` for `fit_acknowledged`. Both non-supported states block generation (decision 1 as amended) |
| C18 | Revision as exact reviewable change set | **PARTIAL** | `apply_safe_repair`/`preview_safe_repair` for allow-listed recipes, with approval of exact diff; development engine applies stored approved change sets | `test_allowlisted_repair_requires_approval_of_exact_diff_and_retests_package` | Partly | Revisions limited to allow-listed repairs; no general user-requested revision path |

## Execution and isolation

| # | Capability | Status | Evidence | Missing / risk |
|---|---|---|---|---|
| I1 | Generated-code execution in namespace sandbox | **VERIFIED** | `product_qa.py: _test_suite` — `unshare` user/mount/PID/net + `resource` limits | Linux-only; absent elsewhere by design |
| I2 | Docker-sandboxed development execution | **EXPERIMENTAL** | `development_engine/sandbox.py: DockerSandboxRunner` — rootless, digest-pinned, `--network=none`, `--cap-drop=ALL` | **No test starts a live container**; 6/17 tests use stub runners, 2 assert argv/env. Configuration-validated only |
| I3 | 17 allow-listed development tools | **EXPERIMENTAL** | `development_engine/tools.py` | Requires operator-provisioned rootless socket; builds need a separate worker |
| I4 | Live served preview | **NOT_IMPLEMENTED** | — | Would need containerized runtime + new operational dependency |

## Adjacent capabilities (reuse, do not duplicate)

| Capability | Status | Notes |
|---|---|---|
| Research/evidence engine | **PARTIAL** | `product_research.py`; reachability ≠ validated demand |
| Five deterministic package formats | **EXPERIMENTAL** | PDF/XLSX/Notion/Python/website asset; not proof of commercial completeness |
| Marketplace adapters | **EXPERIMENTAL / UNVERIFIED LIVE** | Fakes only; no live listing claimed |
| Production hosting / live payments | **BLOCKED** | `readiness.LIVE_BLOCKED`; infrastructure unprovisioned |
| Cloud worker + durable queue | **EXPERIMENTAL** | Product-build artifact receipts, write-once storage, digest reconciliation, lease renewal/reclaim, and stale-completion fencing are merged on `main` (`fd7397a`). Focused fault-injection and full local tests pass; PostgreSQL CI covers real queue contention/reclaim/RLS, while staging uses disposable MinIO. Exact-main Windows jobs were still running at last check; no live AWS S3 or arbitrary provider exactly-once guarantee. Delivery remains at-least-once. |

---

## Security risk register (factory-specific)

| Risk | Current control | Residual risk |
|---|---|---|
| Arbitrary code execution on host | Namespace sandbox; `unverified` when absent; no host execution | Docker path unexercised live |
| Secret leakage into packages | Regex scanners blocking approval | Pattern-based; novel formats may evade |
| Cross-owner data access | Owner-scoped queries + server-side authz | RLS exercised only in the PostgreSQL gate |
| Fabricated commerce data | `verified` flags + evidence requirements | Depends on discipline of new code |
| AI acting without approval | Tool dispatch gated; approvals bound to exact revision/package | Model output trusted as *input* only |
| Silent capability overstatement | Corrected matrix (PR #137); vocabulary in constitution | **No automated check** that docs match behavior — SC-010 relies on review |

---

## Summary

Counted mechanically across all 27 table rows in this document (22 core, 5 adjacent):

- **VERIFIED — 12**: C1–C4, C7–C12, I1
- **PARTIAL — 5**: C5, C6, C13, C18, research/evidence
- **EXPERIMENTAL — 6**: C15, I2, I3, five-format packaging, marketplace adapters, cloud worker
- **NOT_IMPLEMENTED — 3**: C16 **unified lifecycle**, C17 **per-requirement support reporting**,
  I4 live preview
- **BLOCKED — 1 row** (covering two capabilities): production hosting and live payments

These are row counts, not capability counts: a single row can cover more than one capability (the
BLOCKED row covers two), and this summary is not a readiness score.

The factory is strong where artifacts are produced and validated, and weakest exactly where it is
supposed to tell the user the truth about fit: **C6/C17** are the milestone's core gap. C16 is the
structural gap that makes the pipeline feel like disconnected screens.

---

## Feature 012 consent-enforcement follow-up (local; not exact-SHA CI)

This addendum supplements, but does not rewrite, the historical matrix baseline above. It is based on the uncommitted v41 consent increment on `arena/5ccc5ae3-ai-earn`, whose starting HEAD was `36a5d97` (merged PR #152).

| Capability | Status | Implementation evidence | Deterministic tests | Still missing |
|---|---|---|---|---|
| Durable owner/revision/provider/config/disclosure-bound consent | **PARTIAL** | SQLite v41, backup-first v40→v41 migration, generated PostgreSQL DDL/RLS; no-network readiness route; exact consent before queue; worker/event-time enforcement; explicit revocation and cancellation revocation | Consent route, owner isolation, stale/config mismatch, restart persistence, revocation, provider evidence, dashboard contract and migration/schema parity: part of 143 passed, no skips on Python 3.11.2; local release gate passed with 137 required artifacts | Real-browser verification of dashboard consent UX; full authenticated Chromium journey to generated artifact/review/export; worker crash/race acceptance; real PostgreSQL 16/RLS; Windows CI; exact-PR CI |
| Live provider-generated artifact and browser acceptance | **BLOCKED** | No live provider was invoked; deterministic fixtures are deliberately separate from live acceptance | No live test run is authorized or claimed | Requires separate owner approval naming provider/model/endpoint/data retention/call cap/output cap and cost; then real Chromium against the resulting exact artifact |

The test details and boundaries are recorded in [`docs/FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`](../../docs/FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md). Do not add this addendum to the historical row counts above or claim the overall Feature 012 complete.
