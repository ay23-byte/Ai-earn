# AI Product Factory / Master Audit

- **Audit mode:** Historical Prompt 0 read-only baseline review plus a current implementation/acceptance update
- **Baseline audit date:** 2026-12-07 (UTC)
- **Candidate update date:** 2026-12-10 (UTC)
- **Audited baseline:** `d6802e0c169808896d76ddab70cde001f8f32ad3` (`main`; PR #123 merged; historical snapshot)
- **Historical audit delivery:** branch `arena/7d1f1f12-ai-earn`; PR #124 was open and unmerged as of the 2026-12-07 audit update
- **Current candidate:** branch `arena/d598fc26-ai-earn`; the user's authoritative 16-point rubric and current verification are summarized below and mapped in the linked acceptance report.

> This is a repository-level product and implementation audit, not a security certification, commercial-quality assessment, live marketplace test, production deployment report, or earnings claim. Local probes used test fixtures and injected fakes; no live marketplace, research, or production service was contacted.

## Executive assessment

The 2026-12-07 baseline contained a substantial local-first product workflow: product research and scoring, a deterministic five-format product factory, owner-scoped jobs/artifact storage, listing drafts and export packs, Shopify/Etsy adapters, an optional PostgreSQL/S3 Cloud API and worker, and fail-closed release gates. The current candidate extends that baseline with typed/versioned editable product specifications, AI draft integration with unverified provenance, exact-revision approval/build binding, eight allow-listed web/SaaS templates, constrained repair and retest, safe local preview, QA/test reports, a manual-only deployment handoff, and durable worker retry coverage. Concrete criterion-by-criterion evidence is in [`AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`](AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md).

The current repository should **not** be described as commercially validated or as proof of hosted/live or production readiness. The baseline audit's worker-approval mismatch and JSON boolean coercion findings are addressed for the tested CloudWorker/workspace boundaries; the S3-to-Etsy code path has mock integration coverage. Hosted URL-fetch risks, ambiguous worker-side-effect recovery, and other limitations remain. Factory QA is technical/package validation, not proof of content quality, buyer demand, or commercial suitability.

## Candidate reconciliation (working-tree update)

The user has now supplied the authoritative 16-point acceptance list; [`AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md`](AI_PRODUCT_FACTORY_ACCEPTANCE_REPORT.md) maps each point to implementation and test evidence. The repository's 30-check A–F matrix and the eight-phase plan below remain supplementary audit context, not substitutes. The following table reconciles baseline findings against the current candidate change set; baseline descriptions and dated CI evidence elsewhere in this audit remain historical and are not retroactively rewritten.

### Current candidate verification — 2026-12-10

- Full unittest discovery: **1,345 run; 1,322 passed, 0 failed, 23 skipped** (17 Windows ACL-dependent and 6 PostgreSQL-DSN-dependent checks).
- Focused factory/generator/specification/marketplace/storage/deployment/AI/worker/API/E2E/workspace/rehearsal suite: **128 run; 127 passed, 0 failed, 1 skipped** (PostgreSQL DSN unavailable). The structured-draft/edit and fresh-worker retry regressions passed.
- Compileall, both frontend `node --check` checks, and `git diff --check` passed.
- Phase 5 release gate: **76/76 required artifacts**, `ok: true`; security verification: **12/12**, `ok: true`, external pentest not completed.
- Strict production deploy gate remained blocked as intended (`infra_provisioned: false`, `env_ready: false`); launch readiness returned `ready_for_public_launch: false`. Load benchmark was skipped. No provider action, deployment, or public-launch claim is made.

| Finding | Candidate status | Evidence / remaining limitation |
|---|---|---|
| F-01 Worker approval mismatch | **Addressed for CloudWorker** | Generic `approval_id` is rejected at enqueue; `marketplace_publish` was removed from the worker's supported actions; `product_build` is authorized through Product Factory's owner-scoped exact approved specification binding. `tests.test_pr106_cloud_api_s3_worker` and `tests.test_pr121_e2e_journeys_and_schema_parity` exercise this boundary. The separate owner-authenticated marketplace flow remains authoritative for publishing. |
| F-02 JSON boolean coercion | **Addressed for identified workspace/worker flags** | Workspace routes now require actual JSON booleans instead of calling `bool(...)` for consent, publication, retry, research, scheduler, emergency-stop, settlement, and duplicate-work controls; `scheduled_cycle` validates both flags. Endpoint tests sample malformed strings, numbers, and nulls across the affected routes and verify rejection before domain calls; the worker test verifies malformed scheduler flags fail closed. The sampled tests do not cover every malformed type for every field. Domain methods also retain their strict checks. |
| F-03 Hosted URL-fetch SSRF boundary | **Open** | DNS rebinding, redirects, HTTP, and proxy policy are not resolved by this candidate. No live network probe was run. |
| F-04 Worker side-effect recovery | **Partially mitigated; still open** | CloudWorker no longer performs marketplace publication, removing the remote-publish handler from the queue. A worker action still runs before lease-fenced completion, and the candidate does not establish exactly-once artifact writes, lease renewal, or recovery from an ambiguous external storage result. |
| F-05 S3-to-Etsy artifact handoff | **Code path and mock integration regression present** | Current marketplace code reads package bytes through `ArtifactStore.get_bytes()` and compares the QA-bound SHA-256. `tests.test_pr104_storage_abstraction.ArtifactStoreTests.test_s3_factory_package_is_uploaded_to_fake_etsy_from_artifact_store` verifies package-byte upload and read-back through fake S3/Etsy. Live provider upload remains unverified. |
| F-06 Research evidence semantics | **Open** | A successful fetch still does not establish that the source supports a demand claim; scoring semantics need separate review. |
| F-07 Factory QA/commercial quality | **Known limitation** | Structural/package QA and generated-app tests do not substitute for human content, legal/IP, accessibility, or buyer validation. |
| F-08 Status and UX semantics | **Open** | Approval-only agent runs can still be reported as `completed`; the marketplace dashboard still uses a combined “Prepare / Publish” action with draft as the default provider state. |
| F-09 SQLite worker backup | **Open** | The separate `.worker.sqlite3` companion-store backup/restore procedure is still absent from the documented local backup inventory. |
| F-10 Audit/release-document drift | **Historical / not fully rebaselined** | This audit remains a dated baseline. The candidate acceptance report records current local evidence, but several unrelated front-door documents still need a separate evidence-preserving release-reference update. |

The candidate maps and exercises all 16 user-provided criteria in local/fake test environments. That evidence does **not** establish live external-provider success, production deployment, public-launch readiness, or external security certification.

## Scope, method, and boundaries (historical baseline review)

The 2026-12-07 baseline review covered the factory/build and QA flow, product research and source fetching, workspace API and dashboard actions, agent approval UI and orchestration, CloudWorker queue and lease handling, marketplace adapters and read-back, artifact storage, backup/recovery documentation, CI/deploy workflows, and selected tests. The reference paths and line anchors in the historical sections below point to that audited baseline unless a candidate update is explicitly noted.

The baseline focused unittest command was:

```sh
python -m unittest -v tests.test_pr3_product_factory tests.test_product_workspace tests.test_earn_os_engines tests.test_ai_assistant tests.test_ai_api tests.test_pr106_cloud_api_s3_worker tests.test_pr121_e2e_journeys_and_schema_parity
```

That historical run reported **81 tests passed and 6 skipped** because optional FastAPI/httpx dependencies were unavailable; it was not a full-suite run. Current candidate test and gate results are listed above and in the linked acceptance report. The baseline diagnostics used temporary SQLite stores, a fake S3 client, and injected HTTP openers; they did not exercise real external endpoints.

## Product and execution map (baseline plus current candidate)

1. **Idea/specification:** The baseline stored ideas and research notes separately. The candidate adds `ProductSpecificationEngine` with versioned structured content, provenance, owner edits, exact-revision approval, and factory-job binding. AI draft output remains unverified until owner review.
2. **Build:** `ProductFactory` creates owner-scoped digital-product jobs. The candidate adds allow-listed website/SaaS project generation and keeps local workspace execution separate from CloudWorker's `product_build` action.
3. **QA, preview, and artifacts:** The candidate produces technical QA reports, checksums, and test evidence; owner-scoped preview is static/script-disabled or data-only. Generated project templates have build/behavior tests. No isolated browser runtime or human usability review is claimed.
4. **Repair:** The candidate supports constrained, allow-listed repair proposals bound to the exact diff, explicit approval, retest, and history. This is not unrestricted autonomous code editing.
5. **Export/deployment:** Owner-scoped product packages can be verified and downloaded. Deployment preparation is a manual QA-bound export/plan; no remote deployment is implemented or claimed.
6. **Listing and external actions:** Marketplace operations use action-bound owner approval and provider read-back; mock/fake provider evidence is not live provider evidence. Production publishing/activation remains gated.
7. **Agents and workers:** `ToolRegistry`, `AgentOrchestrator`, CloudWorker authorization, factory-spec approval, and marketplace approvals remain distinct flows. Durable queue retry/recovery is covered locally, but ambiguous external-effect recovery is not guaranteed exactly-once.

## Repository inventory and audit evidence (historical baseline)

The baseline `d6802e0c169808896d76ddab70cde001f8f32ad3` contains **405 tracked files**: 298 Python files, 108 files under `tests/`, 82 under `docs/`, 18 under `tools/`, and 6 under `dashboard/` (directory categories overlap). The inventory covered the repository tree; code review focused on the product, AI, workspace, worker, storage, marketplace, security, deployment, and test surfaces named in the audit brief. This is not a line-by-line review of unrelated CRM/accounting modules or an independent penetration test.

Evidence is classified conservatively:

- A passing unit/integration test proves only the tested code path and fixtures.
- A fake provider/opener or fake S3 client is mock evidence, not live integration evidence.
- A dashboard control proves UI availability, not that its backend action has been executed successfully.
- A successful GitHub workflow proves that workflow's checks passed; it does not prove a remote deployment, live marketplace operation, soak, user acceptance, or revenue.

## Source and test map (historical baseline references)

The following links identify the principal implementation and verification surfaces reviewed at the baseline; focused test results are summarized above. A test-file presence is not evidence that every integration path in that file is covered.

| Product-factory capability | Principal source | Relevant tests / gates |
|---|---|---|
| Product catalog and workspace | [`products.py`](../ai_earn/products.py), [`product_workspace.py`](../ai_earn/product_workspace.py), [`workspace_api.py`](../ai_earn/workspace_api.py) | [`test_products.py`](../tests/test_products.py), [`test_product_workspace.py`](../tests/test_product_workspace.py), [`test_workspace_api_business_flow.py`](../tests/test_workspace_api_business_flow.py) |
| Product research and evidence fetch | [`product_research.py`](../ai_earn/product_research.py), [`connectors/sources.py`](../ai_earn/connectors/sources.py) | [`test_earn_os_engines.py`](../tests/test_earn_os_engines.py), [`test_pr3_product_factory.py`](../tests/test_pr3_product_factory.py) |
| Deterministic package builders and technical QA | [`product_factory.py`](../ai_earn/product_factory.py) | [`test_pr3_product_factory.py`](../tests/test_pr3_product_factory.py), [`test_earn_os_engines.py`](../tests/test_earn_os_engines.py) |
| Marketplace draft/publish/read-back | [`marketplace_engine.py`](../ai_earn/marketplace_engine.py), [`workspace_api.py`](../ai_earn/workspace_api.py) | [`test_earn_os_engines.py`](../tests/test_earn_os_engines.py), [`test_pr4_marketplace.py`](../tests/test_pr4_marketplace.py) |
| AI provider, tool preview, and consent | [`ai_assistant.py`](../ai_earn/ai_assistant.py), [`ai_api.py`](../ai_earn/ai_api.py), [`agent_orchestrator.py`](../ai_earn/agent_orchestrator.py) | [`test_ai_assistant.py`](../tests/test_ai_assistant.py), [`test_ai_api.py`](../tests/test_ai_api.py), [`test_pr6_agents_scheduler.py`](../tests/test_pr6_agents_scheduler.py) |
| Worker jobs and approval checks | [`worker/cloud_worker.py`](../ai_earn/worker/cloud_worker.py), [`cloud_api/app.py`](../ai_earn/cloud_api/app.py) | [`test_pr106_cloud_api_s3_worker.py`](../tests/test_pr106_cloud_api_s3_worker.py), [`test_pr121_e2e_journeys_and_schema_parity.py`](../tests/test_pr121_e2e_journeys_and_schema_parity.py) |
| Artifact abstraction and S3 | [`storage/artifact_store.py`](../ai_earn/storage/artifact_store.py), [`storage/s3_store.py`](../ai_earn/storage/s3_store.py) | [`test_pr104_storage_abstraction.py`](../tests/test_pr104_storage_abstraction.py), [`test_pr106_cloud_api_s3_worker.py`](../tests/test_pr106_cloud_api_s3_worker.py) |
| Cloud tenancy/schema and API guards | [`cloud_api/security.py`](../ai_earn/cloud_api/security.py), [`storage/postgres_schema.py`](../ai_earn/storage/postgres_schema.py), [`migrations/v33.py`](../ai_earn/migrations/v33.py) | [`test_pr105_postgres_persistence.py`](../tests/test_pr105_postgres_persistence.py), [`test_pr106_cloud_api_s3_worker.py`](../tests/test_pr106_cloud_api_s3_worker.py), [`test_pr121_e2e_journeys_and_schema_parity.py`](../tests/test_pr121_e2e_journeys_and_schema_parity.py) |
| Workspace dashboard | [`dashboard/app.js`](../dashboard/app.js), [`dashboard/app.html`](../dashboard/app.html), [`workspace_api.py`](../ai_earn/workspace_api.py) | [`test_frontend_spa.py`](../tests/test_frontend_spa.py), [`test_workspace_http_e2e.py`](../tests/test_workspace_http_e2e.py) |
| Release/readiness/security gates | [`tools/security_verification.py`](../tools/security_verification.py), [`tools/production_deploy_gate.py`](../tools/production_deploy_gate.py), [`tools/launch_readiness.py`](../tools/launch_readiness.py) | [`test_pr113_security_pentest_readiness.py`](../tests/test_pr113_security_pentest_readiness.py), [`test_pr111_production_deployment.py`](../tests/test_pr111_production_deployment.py), [`test_pr114_launch_readiness.py`](../tests/test_pr114_launch_readiness.py) |

## Feature inventory (classification at the audited baseline)

**Classification legend:** “Fully implemented and tested” applies only to the bounded behavior explicitly named in that row, based on local tests/code evidence; it does not imply hosting, commercial readiness, or every integration. “Partially implemented” means material acceptance criteria or safe/verified paths remain missing. “Not implemented” means no equivalent feature was found at the audited SHA. “Blocked” identifies a path gated on external infrastructure, credentials, or human approval. “Mock/stub” is called out separately and is never treated as live integration evidence.

**Historical boundary:** The classifications below describe the 2026-12-07 baseline at `d6802e0…`. They intentionally preserve what the original audit found and are not the current status of features added afterward. For current status against the user's 16 acceptance points, use the mapping and candidate reconciliation at the top of this document and the acceptance report.

| Capability | Classification | What exists and evidence boundary |
|---|---|---|
| Product records | **Fully implemented and tested** for current local product CRUD | Owner-scoped product create/read/update/status paths and validation exist in `Products`; tests cover transitions, validation, isolation, and idempotency. This is not product-spec generation or commercial validation. |
| Digital-product workspace | **Partially implemented** as a bounded workspace | Ideas, validations, market-research notes, pricing suggestions, versions, files, deliverables, documentation, and sales records exist. It does not provide the complete structured specification and approval/version-history workflow requested in Prompt 1. |
| Product research | **Partially implemented** | Transparent weighted scoring, URL fetch checks, freshness checks, and a GitHub repository search signal exist. The URL “evidence checked” status is reachability-based; broad competitor/market research and validated demand are not established. |
| Structured Product Specification Engine | **Not implemented** at the audited baseline | There is no canonical full product-spec aggregate with preserved approved decisions, version/revision history, per-field AI-assumption provenance, completeness gate, and approval state. Existing research reports and product documentation are narrower records, not equivalent to the Prompt 1 specification model. |
| Static website assets | **Partially implemented** | `website_asset` packages a deterministic static HTML/CSS asset and associated files. It is not a multi-page routed application, SaaS backend, running preview, or deployment. |
| Full-stack SaaS generation | **Not implemented** | No generator was found for a complete frontend/backend/database/authentication/API SaaS project with build-and-launch verification. |
| AI-powered application generation | **Not implemented** as a project generator | The assistant can produce bounded text drafts via its configured provider. That is not autonomous generation of a working AI application. |
| Digital-product package generation | **Implemented and tested** for five deterministic formats | PDF, XLSX, Notion-compatible Markdown/CSV, Python utility package, and website asset packs are assembled and checked. This is template-based generation, not proof of rich, unique, commercially complete content. |
| Product build jobs | **Implemented but split across execution paths** | Workspace `/run` calls `ProductFactory.run_job()` synchronously; CloudWorker has a separate queued `product_build` action. Unit/integration tests cover both, but there is no unified UI-visible orchestrator with a live preview/build environment. |
| AI-generated code handling | **Not implemented** for arbitrary AI code | The Python product builder emits deterministic source and AST-parses it; it does not execute that source. No arbitrary AI code editing or sandbox execution engine exists. This is safer than in-process execution but does not meet Prompts 2–3. |
| `ToolRegistry` execution | **Preview-only** | Tool descriptions, preview, validated proposals, and consent records exist. `execution_available` is false and the registry does not execute business tools. |
| Fixed CloudWorker actions | **Implemented with candidate authorization correction; recovery remains limited** | At the audited baseline, generic owner-scoped approvals could authorize a mismatched worker job (F-01). The candidate rejects generic `approval_id` values, removes the worker marketplace-publish handler, and relies on Product Factory's exact owner-approved specification revision for builds. Lease fencing still does not prove exactly-once artifact effects (F-04). |
| Agent orchestration | **Partially implemented** | Safe agents execute bounded domain analysis; a consequential `approve_run()` records approval as a completed run and does not execute the consequential handler. Do not equate that status with a completed external action. |
| Preview | **Partially implemented** | A static `preview.svg` and format-specific artifacts are packaged. No isolated, navigable, multi-viewport live application preview was found. |
| Product QA/testing | **Partially implemented** | Format/ZIP/integrity/checksum/secret/placeholder checks exist. Generated Python is not executed; no generated-app browser journey, backend integration, dependency vulnerability, or full runtime acceptance is performed by the factory. |
| Artifact storage/download | **Implemented; provider-path verification is incomplete** | Owner-scoped `ArtifactStore` abstractions support local files and S3. Current marketplace publication retrieves the QA-approved package through `get_bytes()` and verifies its digest, addressing the baseline local-path bug (F-05). Dedicated fake-S3-to-fake-Etsy upload/read-back and live provider verification remain absent. |
| Marketplace publishing | **Implemented but incompletely tested** | Manual export and Shopify/Etsy publisher code exist; adapter tests use injected/fake HTTP responses and an owner-bound distribution approval. The candidate reads factory packages through the artifact-store abstraction and checks the exact QA digest. No live provider result is claimed; a dedicated S3-backed Etsy attachment/read-back test is still desirable. |
| AI assistant and providers | **Implemented but limited** | Stub and optional loopback Ollama/local-provider paths produce drafts; external/hosted/live provider support is restricted. Assistant conversation history is process-memory and not the product-spec persistence model. |
| Approval records | **Implemented with distinct, safer boundaries; agent status semantics remain** | `ApprovalQueue` persists owner-scoped tool/argument consent, and `ToolRegistry` validates tool/argument binding while refusing business execution. Generic consent IDs no longer authorize CloudWorker jobs; Product Factory builds use exact owner-approved revisions and marketplace publication uses its separate action-bound owner approval. Agent-run approval can still be mistaken for completed execution (F-08). |
| Cloud API / tenancy | **Implemented and tested at code/CI level** | FastAPI routes, session/CSRF/Origin/Host controls, PostgreSQL owner/RLS policies, and worker endpoints have tests. This does not certify a deployed service or external penetration test. |
| Production deployment | **Blocked by external infrastructure** | Production manifests and a manual promotion/rollback workflow exist. The local deploy gate reports `infra_provisioned: false` and `env_ready: false`; no production deployment is verified. |
| Live payment execution | **Intentionally blocked** | Provider code and sandbox/reconciliation workflows exist, but live money remains blocked pending separate authorization/sign-off. This audit does not enable payment execution. |

**Mock implementation finding:** no mock-only core product generator was identified. Mocks/fakes are used in provider and storage tests; those prove contract-level behavior only. The deterministic website asset generator is a real package builder, but should not be presented as a full website/SaaS generator.

## Adjacent repository features and prototype boundaries (baseline inventory)

The product factory sits inside a broader local-first business application. This map records adjacent capabilities that can be reused or could be mistaken for factory capabilities; classifications are deliberately limited to the named code paths, not commercial or production readiness.

| Repository area | Baseline implementation and test evidence | Classification / boundary |
|---|---|---|
| Local application, auth, and state | [`local_server.py`](../ai_earn/local_server.py), [`auth.py`](../ai_earn/auth.py), [`state_storage.py`](../ai_earn/state_storage.py); [`test_auth.py`](../tests/test_auth.py), [`test_workspace_http_e2e.py`](../tests/test_workspace_http_e2e.py), [`test_state_migration.py`](../tests/test_state_migration.py) | Implemented and tested for the local authenticated loopback workflow. Local records and authentication do not constitute a deployed hosted service. |
| Opportunities and source intelligence | [`opportunities.py`](../ai_earn/opportunities.py), [`opportunity_intel.py`](../ai_earn/opportunity_intel.py), [`opportunity_agent.py`](../ai_earn/opportunity_agent.py), [`connectors/sources.py`](../ai_earn/connectors/sources.py); [`test_opportunities.py`](../tests/test_opportunities.py), [`test_earn_os_engines.py`](../tests/test_earn_os_engines.py) | Partially implemented: bounded ranking/import and draft proposals exist. Connector fixtures and fetch checks do not prove source quality, demand, legal permission, or revenue. |
| Service catalog, CRM, and customer workflow | [`services.py`](../ai_earn/services.py), [`crm.py`](../ai_earn/crm.py), [`customers.py`](../ai_earn/customers.py), [`communications.py`](../ai_earn/communications.py), [`project_tasks.py`](../ai_earn/project_tasks.py); [`test_services.py`](../tests/test_services.py), [`test_crm.py`](../tests/test_crm.py), [`test_customers.py`](../tests/test_customers.py), [`test_communications.py`](../tests/test_communications.py) | Implemented bounded, owner-scoped local records/state transitions with tests. A local “published,” “sent,” or “fulfilled” status is not proof of external publication, message delivery, or completed customer work. |
| Durable task orchestration | [`task_queue.py`](../ai_earn/task_queue.py), [`task_runner.py`](../ai_earn/task_runner.py), [`task_workflows.py`](../ai_earn/task_workflows.py), [`project_task_runner.py`](../ai_earn/project_task_runner.py); [`test_task_queue.py`](../tests/test_task_queue.py), [`test_task_runner.py`](../tests/test_task_runner.py), [`test_task_associations.py`](../tests/test_task_associations.py), [`test_task_plans.py`](../tests/test_task_plans.py) | Partially implemented: bounded local handlers, leases, retries, and review workflows exist. Queue fencing does not guarantee exactly-once external effects or provide an arbitrary-code sandbox. |
| Finance, invoices, and payment sandbox | [`ledger.py`](../ai_earn/ledger.py), [`invoices.py`](../ai_earn/invoices.py), [`payment_providers.py`](../ai_earn/payment_providers.py), [`durable_sandbox_payments.py`](../ai_earn/durable_sandbox_payments.py), [`settlement_reconciliation.py`](../ai_earn/settlement_reconciliation.py); [`test_ledger.py`](../tests/test_ledger.py), [`test_payment_providers.py`](../tests/test_payment_providers.py), [`test_durable_sandbox_payments.py`](../tests/test_durable_sandbox_payments.py) | Local ledger, signed-event validation, synthetic/sandbox states, and reconciliation workflows exist. Live payments are blocked; synthetic settlement, invoice PDF stubs, and local records are not real-money or bank-settlement evidence. |
| Third-party connector framework | [`connectors/__init__.py`](../ai_earn/connectors/__init__.py), [`connectors/client.py`](../ai_earn/connectors/client.py); [`test_connectors.py`](../tests/test_connectors.py), [`test_connectors_phase12.py`](../tests/test_connectors_phase12.py) | Mixed/stub-first: deterministic Gmail/Drive/GitHub/Calendar/marketplace/payment connectors and manual fallbacks exist; configuration hooks do not prove OAuth or live provider operation. No live connector was exercised in this audit. |
| AI and local workstation agent | [`ai_assistant.py`](../ai_earn/ai_assistant.py), [`agent/local_agent.py`](../ai_earn/agent/local_agent.py), [`agent/agent_hub.py`](../ai_earn/agent/agent_hub.py); [`test_ai_assistant.py`](../tests/test_ai_assistant.py), [`test_pr108_local_agent.py`](../tests/test_pr108_local_agent.py) | Draft generation, preview-only business tools, and a restricted outbound-only agent exist. `LocalAgentExecutor` supports bounded folder reads, loopback Ollama inference, and explicitly registered local handlers; it has no shell capability and is not a general-purpose isolated development engine. |
| Dashboard and analytics | [`dashboard/app.js`](../dashboard/app.js), [`analytics.py`](../ai_earn/analytics.py), [`dashboard_metrics.py`](../ai_earn/dashboard_metrics.py); [`test_frontend_spa.py`](../tests/test_frontend_spa.py), [`test_analytics.py`](../tests/test_analytics.py), [`test_dashboard_metrics.py`](../tests/test_dashboard_metrics.py) | Implemented UI and local/cloud reporting surfaces with automated tests; automated accessibility checks are not a human keyboard/screen-reader acceptance walkthrough, and dashboard presence does not prove live integrations. |
| Cloud API, PostgreSQL, S3, and worker | [`cloud_api/app.py`](../ai_earn/cloud_api/app.py), [`storage/postgres_backend.py`](../ai_earn/storage/postgres_backend.py), [`storage/s3_store.py`](../ai_earn/storage/s3_store.py), [`worker/cloud_worker.py`](../ai_earn/worker/cloud_worker.py); cloud/PostgreSQL/worker tests and CI listed above | Implemented code paths with automated integration/CI evidence. Production infrastructure remains unprovisioned; CI/Compose smoke is not a remote deployment, soak, or managed-service recovery proof. |
| Observability, backup, and release controls | [`observability.py`](../ai_earn/observability.py), [`backup.py`](../ai_earn/backup.py), [`BACKUP_AND_RECOVERY.md`](BACKUP_AND_RECOVERY.md), [`security_verification.py`](../tools/security_verification.py), [`launch_readiness.py`](../tools/launch_readiness.py) | Implemented local/CI verification and runbooks with known recovery/readiness gaps recorded here; no external pentest or production recovery drill is claimed by this audit. |
| Historical feature/release snapshots | [`FEATURE_MATRIX.md`](FEATURE_MATRIX.md), [`ARCHITECTURE.md`](ARCHITECTURE.md), [`CURRENT_RELEASE_CHECKPOINT.md`](CURRENT_RELEASE_CHECKPOINT.md), [`COMPREHENSIVE_PROJECT_AUDIT.md`](COMPREHENSIVE_PROJECT_AUDIT.md) | Most bodies are dated snapshots, not the source of truth for this baseline. The feature matrix's main table remains v31/PR #93-era, with a separate 2026-12-07 product-factory addendum linking to this audit; front-door release references still describe PR #122 although audited `main` includes PR #123. Preserve historical reports; do not repeat their stale status as current. |

The repository also contains broad tracker/CLI, service, reporting, finance, communications, and project/task modules beyond the product-factory journey. This audit inventories those adjacent systems at the subsystem level above; it does not claim line-by-line review of unrelated implementation details. No feature is classified as production-ready solely because it has a module, dashboard view, or test file.

## Existing architecture and trust boundaries (audited-baseline diagram)

```mermaid
flowchart TD
  U[Owner in browser] --> D[Dashboard]
  D --> W[WorkspaceAPI]
  W --> AUTH[AuthService / owner authorization]
  W --> R[ProductResearchEngine]
  W --> P[Product Workspace + ProductFactory]
  W --> M[MarketplaceEngine]
  W --> A[AI API / AIAssistant]
  A --> PROVIDER[Stub or configured local AI provider]
  A --> TR[ToolRegistry: preview-only]
  A --> AQ[ApprovalQueue: persisted consent]
  W --> DB[(StateStorage: SQLite or backend abstraction)]
  P --> ART[ArtifactStore: private local or S3]
  M --> EXT[Configured Shopify/Etsy adapter or manual export]
  CA[Cloud API: FastAPI guards] --> PG[(PostgreSQL with tenant RLS)]
  CA --> CW[CloudWorker]
  CW --> PG
  CW --> P
  CW --> M
  CW --> ART
  ORCH[AgentOrchestrator / agent_runs] --> DB
  CI[GitHub CI + Docker Compose smoke] -. verifies code and isolated stack .-> CA
  CI -. does not prove remote deployment .-> EXT
```

**Trust boundaries:** browser JSON, product briefs, AI/provider output, fetched evidence pages, generated archives, provider responses, and job payloads are untrusted inputs. Owner authorization must be checked on every persisted object and artifact access. `ToolRegistry` consent, `AgentOrchestrator` run approval, CloudWorker authorization, factory QA approval, marketplace draft creation, live activation, and payment verification are distinct decisions; a token or approval from one boundary must not be silently reused at another. CI and mocked adapters are not production service boundaries.

## Database and API dependency map (baseline with current-schema addendum)

| Domain | Existing persistence | Existing API / caller | Main implementation and boundary |
|---|---|---|---|
| Identity and session | Separate `AuthStorage` database (accounts, sessions, recovery/audit records) | Local server/workspace auth; Cloud API `/api/v1/auth/*` and session routes | `AuthService`, `AuthStorage`, cloud security; local tests and cloud auth tests. Never put credentials in product specs or generated packages. |
| Product catalog | `products` (introduced in migration v17) | Workspace `/api/v1/workspace/products/*`; product selectors in the dashboard | `Products`, product workspace. Local publish status is not marketplace publication. |
| Product ideation/workspace | `product_ideas`, `product_validations`, `market_research`, `pricing_suggestions`, `product_versions`, `product_files`, `product_sales`, `product_deliverables`, `product_documentation` (migration v26) | Workspace product and documentation routes | At the baseline these were reusable foundations, not a complete spec/version/approval aggregate; migration v34 adds that separate aggregate for the current candidate. |
| Product specifications (candidate) | `product_specifications`, `product_specification_revisions`, `product_specification_events`, `product_specification_job_bindings` (migration v34) | Authenticated local workspace routes and AI draft integration | `ProductSpecificationEngine` stores schema-validated revisions, provenance/locked fields, owner approval events, and exact revision/hash bindings to builds. SQLite/PostgreSQL schema parity is part of the gate; live PostgreSQL execution was not available in this run. |
| Research/build/marketplace | `product_research_reports`, `product_jobs`, `marketplace_listings`, `marketing_assets`, `agent_runs` (migration v31) | Workspace `/product-research`, `/factory/jobs`, `/marketplace/*`; `/api/v1/ai/*` for AI routes | `ProductResearchEngine`, `ProductFactory`, `MarketplaceEngine`, `AgentOrchestrator`; product packages are referenced separately through an `ArtifactStore`. |
| AI consent | `ai_approvals`, `ai_emergency` (migration v22) | Workspace AI proposal/approval routes under `/api/v1/ai/*` | `ApprovalQueue`, `ToolRegistry`, `AIAssistant`; ToolRegistry is preview-only and its approval record does not execute a tool. |
| Worker queue | PostgreSQL `agent_schedules`/`worker_jobs` in Cloud mode; SQLite `*.worker.sqlite3` companion store when worker is constructed over SQLite | Cloud `/api/v1/worker/jobs` and `/api/v1/worker/schedules` | `CloudWorker`; queue state is not the same database/file as local state in SQLite mode. Backup documentation omits the companion file (F-09). |
| Artifact bytes | Private local artifact store or configured S3 artifact store; relational DB stores artifact references/metadata | Workspace factory download; Cloud API download/presigned URL route | `ArtifactStore`, `LocalArtifactStore`, `S3ArtifactStore`; owner-prefix checks and presign TTL limits exist. Marketplace adapters must read through this abstraction. |
| PostgreSQL schema/security | Audited baseline: schema v33, 78 state + 4 auth tables, 76 tenant/RLS tables. Current candidate: schema v36, 86 state + 4 auth tables, 84 RLS tables (release gate). | Cloud API and CloudWorker use PostgreSQL backend; production preflight validates configuration | `storage/postgres_backend.py`, `storage/postgres_schema.py`, migrations and RLS. Candidate schema parity and CI are not a live managed-DB restore/deployment proof. |
| External marketplace state | Local listing/evidence rows plus provider-side listing IDs/URLs; no provider API is the source of truth until read-back | Workspace listing/publish/verify and sales-sync routes | `MarketplaceEngine` plus Shopify/Etsy adapters; current provider tests are mocked. Manual export requires owner-side confirmation. |

**Dependency summary:** a product idea/research report can inform a product record and `product_jobs`; build output is written to the artifact store and indexed by owner/product references; listing preparation reads the product and latest QA/job metadata and stores a provider/manual-export status; CloudWorker and AI approvals use separate queues/records. There is no single existing aggregate that atomically versions a product specification, preserves approved decisions, links research claims, binds build/QA to that exact revision, and gates listing against it.

## Reusable module inventory

| Reusable component | Reuse for later prompts | Constraint |
|---|---|---|
| `AuthService` / state authorization helpers | Owner checks and session-scoped operations | Do not duplicate auth or accept owner IDs from untrusted payloads. |
| `StateStorage`, `DatabaseBackend`, SQLite/PostgreSQL adapters | Backward-compatible migrations, transactions, tenant context | The baseline predated v34–v36; the current candidate includes those migrations and schema-parity evidence. Future schema changes must preserve v36 data and add migration/restore coverage. |
| `ProductIdeas`, `Products`, product workspace services | Product/spec UI and product relationships | New spec entity should link to product/idea using owner-scoped keys; do not overload free-text research notes. |
| `ProductResearchEngine`, source connectors | Research plan/evidence fetch metadata | Use only safe transport; separate fetch success from claim review and avoid unsupported competitor claims. |
| `ProductFactory` and format validators | Preserve current deterministic package builders | Add formats/tests without replacing working generators; do not imply runtime or commercial QA from current package checks. |
| `ArtifactStore`, local and S3 stores | Versioned package, preview, download, upload | All artifact operations must use the abstraction and owner authorization, not `Path(s3_uri)`. |
| `WorkspaceAPI`, Cloud API app/security | Add authenticated local/cloud routes | Enforce strict payload schemas, CSRF/Origin/Host protections, and tenant scope. |
| `AIAssistant`, provider configuration | Generate editable draft specs using allowed provider | Treat output as untrusted/unverified; validate schema and keep the stub/local-provider behavior truthful. |
| `ApprovalQueue`, `ToolRegistry` | Consent UI and action-specific approval review | Existing registry refuses execution; do not treat its approvals as generic CloudWorker authorization. |
| `CloudWorker`, worker queue, observability | Async spec/build/QA jobs | Bind approvals to job intent; address idempotency, retries, lease recovery, and SQLite companion recovery. |
| Dashboard API helpers/forms/accessibility utilities | Spec editor, history, approval UI | Ensure clear states, keyboard access, accessible errors, no new direct service/localhost dependencies. |

## Security and threat assessment (baseline findings, reconciled above)

The table below records the threat analysis as of the 2026-12-07 audit. Its `Current control/evidence` column is historical for that snapshot. Candidate changes to F-01, F-02, and F-05 are summarized in the current reconciliation at the top; F-03/F-04 and the other named limitations remain relevant.

| Threat / boundary | Baseline control/evidence | Residual risk / required mitigation |
|---|---|---|
| Cross-tenant product, job, or artifact access | Owner-scoped storage queries, PostgreSQL RLS, artifact owner-prefix validation, cross-tenant tests | Preserve owner predicates through new spec revisions and worker access; add negative tests for spec, history, and approval IDs. |
| Approval replay or action substitution | Persisted consent queue and worker approved-status check | Worker does not bind approval to job type/payload; test demonstrates cross-action reuse. Must use typed, immutable approvals before worker actions are trusted. |
| False/ambiguous boolean confirmation | Dashboard currently sends JSON booleans | Workspace API uses `bool(value)`, so strings such as `"false"` become true. Enforce strict booleans before any consequential effect. |
| SSRF and untrusted evidence content | DNS preflight and rejection of common private/local addresses; tests reject representative private URLs | Research default opener can use proxies/follow redirects; DNS is not pinned; HTTP allowed. Add redirect/rebinding tests and egress restrictions before hosted fetch. Treat retrieved page text as data, not instructions. |
| Generated code and build isolation | Current Python tool output is AST-parsed and not executed | No general code generation/execution environment exists. Future build workers require isolated non-root execution, strict path/command/network limits, resource quotas, and cancellation. Never execute generated code in the main app. |
| Artifact exposure/integrity | Owner-scoped stores, ZIP integrity, SHA-256 manifest, S3 presign TTL cap reported at 300 seconds | Live S3 behavior is not established by fake-client tests; Etsy package retrieval from S3 is missing. Add end-to-end fake-store contract tests and live verification only with authorized test accounts. |
| Duplicate external action after retry/lease loss | Worker lease fencing protects queue database updates | Side effect precedes fenced finish; a stale action may already have reached provider. Establish idempotency keys/reconciliation and test failure after remote acceptance. |
| Provider credentials and secrets | Environment/config-based adapters; repository secret scan passed in offline gate | Do not expose credentials in UI, spec, logs, prompts, fixtures, or generated output. Credential provisioning/provider scopes remain operator responsibilities. |
| Deployment and launch claims | Fail-closed deploy/readiness gates; public launch reports false | External pentest and human acceptance are incomplete; production infra unprovisioned. Keep claims limited to CI/local evidence. |
| Local worker recovery | SQLite worker companion path is private to worker store in code | Backup guide inventories auth/state, not `.worker.sqlite3`; define consistent backup/restore or mark SQLite worker non-production. |

This table is a code-level threat assessment, not a penetration test or certification. `tools.security_verification` passed 12/12 automated checks in the audited environment; it explicitly reported `external_pentest_completed: false` and `live_blocked: true`.

## Technical debt and remaining limitations after the candidate update

1. **Specification-provider validation:** the candidate adds typed/versioned specifications, provenance, owner edit/approval, and exact-revision build binding. The structured-generation regression uses a deterministic fake provider; no live model inference or model-quality assessment was performed.
2. **Weak research-evidence semantics:** transport success can still increase demand scoring; claim/source relation and human evidence review are absent.
3. **Build-path fragmentation:** local workspace builds and CloudWorker builds remain distinct execution paths. Retry is tested for the cloud worker, but progress/retry/result semantics are not one shared lifecycle.
4. **Generated-output scope:** eight allow-listed application templates plus deterministic digital-product formats are real project/package outputs, but do not cover arbitrary product types or prove commercial completeness, hosted multi-tenant SaaS readiness, or buyer value.
5. **QA naming/scope:** technical package checks and generated behavior tests do not certify all runtime behavior, content accuracy, accessibility, legal/IP suitability, or market value.
6. **Preview/review depth:** owner-scoped static/script-disabled or data-only preview exists; isolated interactive browser preview, viewport testing, and human accessibility/usability review remain incomplete.
7. **Approval semantics:** the candidate fixes generic approval reuse in CloudWorker and keeps marketplace/deployment approvals action-bound. `ToolRegistry` remains preview-only, and `AgentOrchestrator` approval status can still look complete without execution.
8. **Input validation coverage:** strict booleans were added at identified workspace/worker boundaries and malformed-value tests sample affected routes; not every malformed type for every boolean field was tested exhaustively.
9. **Artifact/provider verification:** artifact-store-aware S3-to-Etsy bytes/digest/read-back have fake integration coverage. Live provider operations, credentials, rate limits, ambiguous outcomes, and provider-side persistence remain unverified.
10. **External-effect recovery:** retry/backoff and fresh-worker recovery are tested, but lease fencing cannot guarantee exactly-once effects after an ambiguous artifact-store/provider result; lease renewal and durable effect reconciliation remain open.
11. **Backup coverage:** SQLite worker companion data remains absent from the documented backup/recovery inventory.
12. **Release-document drift:** some front-door release and historical audit references still describe older PR/schema snapshots. This master audit and the acceptance report now separate current evidence from dated history; rebaseline the remaining current-release references without rewriting evidence.
13. **Readiness gaps:** no remote production/staging deployment, external pentest, human accessibility walkthrough, load benchmark, verified live marketplace smoke, real PostgreSQL/Windows ACL run, or public-launch approval was completed.

## Historical Prompt 1–8 roadmap (supplementary context)

This was the original proposed sequence at the 2026-12-07 baseline, not the user's acceptance rubric and not a current implementation status tracker. The current candidate has addressed capabilities across the phases; use the 16-point traceability report and current verification above for status. The roadmap remains here only as historical/supplementary context, and its phase list must not replace the user's 16 criteria.

| Phase / priority | Scope | Dependencies / stop conditions |
|---|---|---|
| Prompt 0 — audit (complete as documentation) | Inventory, architecture, dependencies, security/debt, roadmap, phase acceptance tests | No application changes; no claims beyond recorded evidence. |
| Prompt 1 — Product Specification Engine (next) | Structured versioned spec model, AI draft with assumption/fact provenance, edit/regenerate preserving approved decisions, completeness validation, owner approval, authenticated editor/history | Use existing workspace/auth/storage; add compatible SQLite/PostgreSQL schema; no arbitrary code generation. Resolve product types, schema fields, lifecycle states, and UX decisions in the Prompt 1 design/review before migration. |
| Prompt 2 — website/SaaS generator | Reusable project templates/generators and actual package outputs for approved initial templates | Only generate files; do not execute generated code until Prompt 3 sandbox is independently available. Build/test claims require representative build/launch verification. |
| Prompt 3 — isolated development engine | Non-root isolated build/test/edit worker, strict commands/filesystem/network/resources/cancellation and audit | Must precede any generated-code execution; threat model and escape/resource-exhaustion tests gate use. |
| Prompt 4 — preview and QA studio | Isolated live preview, viewports, interaction checks, accessibility/performance/security reports, scoped repair/retest | Depends on safe runtime isolation; human review remains required; build success does not auto-approve. |
| Prompt 5 — advanced digital factory | Improve existing formats; courses, lessons, quizzes, editable files, designs, content provenance | Preserve current generators; format-level tests, licensing/attribution and human review; no fabricated citations. |
| Prompt 6 — real AI tool execution/approval | Individually implemented handlers, strict schemas, action-bound approval, idempotency, cancel/history | Fix F-01/F-02/F-04 first; no tool advertised as executable without real tested handler. Keep production/payments gated. |
| Prompt 7 — distribution | Preview/staging/deployment operations, verified provider drafts/publishing, rollback, costs, domain/TLS controls | Requires provisioned/authorized test infrastructure and test stores; no spend/live credentials without explicit authorization. |
| Prompt 8 — end-to-end acceptance | Synthetic-data journeys A–F, test summary, security/recovery/launch blockers | Depends on previous phases; critical skipped/unverified tests block “complete.” No public launch claim until human/external gates pass. |

## Phase acceptance test plan

| Phase | Minimum acceptance evidence before marking complete |
|---|---|
| Prompt 0 | Repository inventory at exact SHA; feature classification with source/test references; architecture and data/API dependency maps; threat/debt inventory; prioritized roadmap and acceptance plan; documentation-only diff; no deployment/integration claims inferred from CI. |
| Prompt 1 | Create/edit/regenerate a typed spec; preserve owner-approved fields; version history and provenance separate AI assumptions from verified facts; completeness validation by product type; approval required before generation; owner isolation; SQLite and PostgreSQL migration/parity/rollback coverage. |
| Prompt 2 | Each supported template creates a real project tree, manifest, docs and tests; clean isolated build/test for representative samples; responsive/navigation/form/API behavior asserted; no placeholder-only project passes; dependency manifests/lockfiles and attribution included. |
| Prompt 3 | Sandbox denies path traversal, symlink escape, host/tenant access, shell injection, network egress, secrets, resource exhaustion; cancellation/timeout/crash/retry and audit logs verified; no Docker socket/host filesystem access. |
| Prompt 4 | Desktop/tablet/mobile preview and navigation; deterministic screenshot/test evidence; links, console, accessibility, performance and dependency findings in report; failures block owner review until repaired/retested; repair diff and audit retained. |
| Prompt 5 | Each file type opens/parses and passes domain-specific content/formula/course tests; generated Python dependencies and tests pass inside sandbox; sample content clearly labeled; no fabricated citations; deterministic version/hash and download integrity. |
| Prompt 6 | Strict tool schemas; missing handler fails closed; exact approval binding; changed arguments, replay, expiry, revocation, duplicate requests, cancel, worker crash and unauthorized tenant tests pass; no production/payment effect without separate approval. |
| Prompt 7 | Test provider/store or staging integration has recorded external IDs and read-back; rate limit/token-expiry/retry/ambiguous response/rollback tested; manual export fallback truthful; production/live paths remain disabled absent operator authorization. |
| Prompt 8 | Synthetic scenarios A–F with passed/failed/skipped counts, evidence, residual risks and launch blockers; successful tests are not conflated with public-launch, commercial, or live-money approval. |



Priority labels are relative to intended use: **P1** means close or explicitly mitigate before relying on the affected hosted/consequential path; **P2** means resolve before broad customer onboarding or make the limitation unmistakable.

| ID | Priority | Area | Finding |
|---|---|---|---|
| F-01 | P1 | Worker approvals | At the audited baseline, an approved owner-scoped record could authorize a mismatched job. The baseline test fixture used `publish_service` consent for `product_build`; the candidate changes that fixture to assert rejection. |
| F-02 | P1 | API inputs | `bool(value)` coercion makes the JSON string `"false"` truthy, including on publish and research options. The dashboard sends booleans today, but the API does not enforce that contract. |
| F-03 | P1 | Research fetch security | DNS is preflight-checked but not pinned to the connection; research uses the default urllib opener, which can use environment proxies and follow redirects without revalidation. HTTP is allowed. |
| F-04 | P1 | Worker side effects | A job action runs before lease-fenced completion. Fencing prevents a stale worker from updating queue state, not from having already performed a remote effect; lease-expiry/idempotency behavior needs explicit verification. |
| F-05 | P1 for cloud Etsy | Artifact handoff | The marketplace path treats the artifact reference as a local `Path`; an S3 URI does not yield `package_bytes`, so Etsy's upload and activation conditions are not met for S3-built packages. |
| F-06 | P2 | Research semantics | An HTTP-successful URL is treated as verified evidence and raises the default demand-evidence score; reachability does not establish that a source supports a demand claim. |
| F-07 | P2 | Factory QA | The checks establish structural and packaging properties, not commercial completeness, runtime correctness of generated code, accessibility, legal/IP suitability, or buyer willingness to pay. |
| F-08 | P2 | Status and UX | Approval-only agent runs are marked `completed`; the marketplace dashboard's combined “Prepare / Publish” action does not set `publish_active`, so a new configured-provider listing is staged rather than explicitly activated. Make these outcomes explicit. |
| F-09 | P2 | Recovery | SQLite-backed CloudWorker uses a separate `*.worker.sqlite3` companion file. The backup guide lists auth/state SQLite stores and does not give a worker-store backup/restore procedure. |
| F-10 | P2 | Documentation | Release and audit documents still identify PR #122 / SHA `9872a620…` or older schema/worktree snapshots as current, while the audited baseline is PR #123 / `d6802e0…`. |

## Detailed findings and recommendations

### F-01 — CloudWorker approval is not bound to the queued action (P1, baseline finding)

**Candidate status:** addressed by removing generic consent as a CloudWorker authorization capability. `enqueue_job()` rejects every non-null `approval_id`; `marketplace_publish` is no longer a supported worker job; `product_build` calls Product Factory, which checks the owner's exact approved specification revision and bound job. The worker/API tests exercise the mismatched-consent rejection and exact-revision build path. This is not a claim that generic AI approvals execute business actions.

The baseline finding below describes the vulnerable pre-remediation path. `CloudWorker._check_approval_and_emergency()` verified an owner-scoped approval ID and `approved` status without comparing the approval's `tool_name` or canonical `args_json` with the worker `job_type` and `payload`. The authenticated enqueue route accepted `job_type`, `payload`, and `approval_id` as separate values ([historical worker check](../ai_earn/worker/cloud_worker.py#L658-L679), [enqueue route](../ai_earn/cloud_api/app.py#L749-L771)).

This was not just a hypothetical mismatch in the baseline fixture: it requested approval for `publish_service` with `service_id=fjob["id"]`, then attached that approval to a `product_build` job for the same ID and observed a completed build. The candidate reverses that regression: `tests.test_pr106_cloud_api_s3_worker` expects the mismatched approval to be rejected, then builds only with Product Factory's exact approved specification. `tests.test_pr121_e2e_journeys_and_schema_parity` now queues the approved factory job without a generic AI approval.

**Risk:** the approval can record consent for an action different from the action actually executed. The same generic gate covers both `product_build` and `marketplace_publish`; do not infer user intent from an arbitrary approved record.

**Recommendation:** use a typed approval intent bound to an immutable action identifier and canonical payload/resource hash, and validate that binding at execution time. Require a deliberate mapping from approval type to worker job type; do not silently reuse preview-tool approvals as worker authorization. Add negative tests for wrong job type, resource ID, changed payload, revoked/expired approval, and cross-owner approval. Correct the existing integration fixture to approve the action it actually enqueues.

### F-02 — JSON string booleans can misstate confirmation (P1, baseline finding)

**Candidate status:** addressed for the explicit workspace truthiness-coercion paths and CloudWorker scheduled-cycle flags. `WorkspaceAPI._bool_value()` accepts JSON booleans only for the identified controls, and `CloudWorker` rejects non-boolean `sync_sources`/`force_sync` values before dispatch. The endpoint regression samples malformed strings, numbers, and nulls across research, publication, manual confirmation, opportunity flags, settlement, scheduler, emergency stop, retry, specification approval, and deployment approval routes and checks rejection before affected domain calls; it does not cover every malformed type for every field. Domain methods also retain strict type checks for their direct flags.

The baseline finding below describes the pre-remediation behavior. Workspace routes used Python `bool(...)` on request fields including `verify_evidence`, `use_ai_summary`, `confirm_publish`, `publish_active`, `verify_url`, and other controls. In Python, `bool("false")` is `True`, so the string could be misread as confirmation or activation. The dashboard sending real booleans was never a substitute for server-side validation.

**Local reproductions:** with the existing marketplace test fixture and a `manual_export` listing, `confirm_publish: "false"` returned HTTP 200 and the manual-export fallback (`manual_publication_required`); no remote publisher was configured or called. With a test research opener injected, `verify_evidence: "false"` caused one stubbed fetch and produced `evidence_checked`. Neither probe made a live external request. The former demonstrates the coercion path, not a live publish.

**Recommendation:** validate fields as JSON booleans (reject other types with a 400/validation error) before calling domain logic. Add endpoint tests for strings, numbers, null, and missing values. Assert that malformed publish confirmation never invokes a publisher and malformed research flags never invoke a fetcher.

### F-03 — URL preflight is not a complete hosted SSRF boundary (P1)

`validate_public_fetch_url()` rejects common private/loopback/link-local IPs after a DNS preflight, but accepts `http` and does not pin the resolved address used by the later connection ([canonicalization/validation](../ai_earn/connectors/sources.py#L105-L166)). Product research calls `urllib.request.urlopen` through its default opener ([research opener](../ai_earn/product_research.py#L35-L36), [fetch path](../ai_earn/product_research.py#L65-L91)); that opener may honor environment proxy settings and follows redirects by default, with no validation of each redirect target. RSS/source connectors disable proxies and redirects, but still connect after a separate DNS check ([source opener](../ai_earn/connectors/sources.py#L64-L81)). Existing tests cover obvious private addresses and localhost, not DNS rebinding, redirects to private targets, or proxy behavior ([SSRF test](../tests/test_earn_os_engines.py#L107-L117)).

**Risk:** a DNS answer can change between validation and connection, and an allowed public URL can redirect to a prohibited target. The practical exposure depends on the deployment's network egress and proxy configuration; this audit did not probe a live network.

**Recommendation:** before enabling user-controlled URL fetching in hosted mode, use a transport that connects to a vetted/pinned public address while preserving TLS hostname checks, revalidates every redirect, rejects non-HTTPS where appropriate, and has an explicit proxy policy. Add DNS-rebinding, redirect-to-loopback/metadata, and hostile-proxy tests; enforce outbound network restrictions as defense in depth.

### F-04 — Lease fencing cannot undo an already-issued external effect (P1)

**Candidate status:** partially mitigated. The worker no longer has a `marketplace_publish` action, removing that direct remote-publication path. However, `execute_claimed_job()` still runs `_run_job_action()` before `_finish_job_fenced()`; product builds may write artifacts to the configured store, and long-running work is not protected by lease renewal in `execute_claimed_job()`. The candidate does not prove exactly-once effects or resolve ambiguous storage outcomes. No duplicate remote effect was observed or tested here.

The baseline `execute_claimed_job()` called `_run_job_action()` and only afterward called `_finish_job_fenced()`; lease fencing conditions the database update on job/owner/lease/status. In the baseline, marketplace publication could call an external adapter during `_run_job_action()`. A stale worker whose lease expired could therefore lose the final state update after an effect had already occurred; retry or another worker could repeat the action. The worker exposes `heartbeat()`, but execution does not renew a lease while running.

**Recommendation:** define the delivery guarantee honestly (at-least-once unless provider idempotency is established), then add provider idempotency keys or a durable effect/outbox record, lease renewal/cancellation policy for long jobs, and reconciliation for ambiguous outcomes. Add fault-injection tests that pause after the remote response but before local completion, expire/reclaim the lease, and prove retries cannot create duplicate listings or uploads.

### F-05 — S3 artifact references do not reach Etsy's upload API (P1 for cloud Etsy, baseline finding)

**Candidate status:** the local-path implementation defect is fixed in current code: `_verified_product_factory_package()` calls `ArtifactStore.get_bytes(owner_id, package_ref)`, checks the 10 MiB bound, and compares the bytes' SHA-256 with the QA-bound package digest before publication. The Etsy adapter receives those bytes and only attempts activation when both `publish_active` and `file_uploaded` are true. `tests.test_pr104_storage_abstraction.ArtifactStoreTests.test_s3_factory_package_is_uploaded_to_fake_etsy_from_artifact_store` builds into fake S3, verifies the digest, asserts the exact package bytes are present in Etsy's multipart upload request, and checks fake provider read-back/activation. This is mock evidence only; no live Etsy operation was run.

The baseline implementation treated the package reference as a local `Path` and omitted `package_bytes` for an `s3://...` reference, preventing Etsy's digital-file attachment in that cloud path. That original failure is not a description of the current candidate implementation.

**Remaining verification:** the injected fake-S3-to-fake-Etsy regression now asserts uploaded bytes match the exact QA-approved object and fake provider read-back confirms the intended active state. Live Etsy behavior, credential rotation, rate limits, ambiguous upload results, and real provider-side persistence remain unverified. Keep a listing inactive until the required digital file is confirmed.

### F-06 — “Evidence checked” means fetch succeeded, not demand validated (P2)

Research considers a URL verified when the HTTP request returns 2xx and a non-empty body. Any such URL raises the default `demand_evidence` factor to 8, and `build_now` is recommended at score 70 or higher when a URL is present ([fetch and scoring](../ai_earn/product_research.py#L65-L91), [defaults/recommendation](../ai_earn/product_research.py#L170-L224)). The output text can say “Verified via live HTTP fetch.” This proves reachability and a body was returned, not that the cited source is relevant, supports the buyer/demand claim, or is independent evidence.

**Recommendation:** distinguish `fetch_succeeded` from `claim_reviewed`/`demand_validated`; avoid increasing the demand score solely because a URL returned 2xx. Preserve source title, fetched timestamp, and reviewer/claim mapping; require explicit evidence review or actual buyer signals before treating the score as commercial validation.

### F-07 — Factory QA validates artifacts, not commercial readiness (P2)

The factory supports five deterministic output families ([product types](../ai_earn/product_factory.py#L39-L45)). Its QA includes format-level checks, ZIP integrity and a 10 MB cap, a manifest with SHA-256 checksums, secret/placeholder scans, and Python AST parsing; generated Python is not executed as part of the build path ([build/format checks](../ai_earn/product_factory.py#L912-L949), [manifest/QA assembly](../ai_earn/product_factory.py#L1187-L1279)). These are useful technical packaging controls, but do not show that a template is complete, formulas are appropriate for a buyer's workflow, generated code behaves correctly at runtime, content is accessible, or a market will pay for it.

**Recommendation:** label the current result as technical/package QA. Add format-specific acceptance tests (including isolated runtime tests for generated code), human content review, and a separate buyer-validation gate. Keep `ready_to_sell`/listing language from implying buyer demand or guaranteed commercial suitability.

### F-08 — Approval and listing statuses need clearer execution semantics (P2)

`AgentOrchestrator.approve_run()` writes an approved result and changes an `approval_required` run to `completed`; it does not execute an agent handler or enqueue a CloudWorker action ([approval method](../ai_earn/agent_orchestrator.py#L364-L399)). The dashboard does post the token and says “Consequential agent run approved,” but a resulting `completed` status can still be mistaken for completed work. The separate `ToolRegistry` remains preview-only, as documented in [`AI_ASSISTANT.md`](AI_ASSISTANT.md).

Marketplace UI similarly labels its action “Prepare / Publish” and sends `confirm_publish: true` while omitting `publish_active` ([button/action](../dashboard/app.js#L2487), [request](../dashboard/app.js#L3011-L3020)). The API defaults `publish_active` to false; for a new Shopify/Etsy listing the adapter stages a provider draft and no explicit activation is requested. The domain logic distinguishes draft/approved from published, which is safer than claiming success, but the combined button and generic “Listing processed” toast do not make that distinction obvious.

**Recommendation:** expose explicit states such as `approved_not_executed`, `provider_draft_created`, `manual_export_ready`, and `live_verified`; use separate, clearly confirmed actions for creating a draft and activating it. Make UI text and tests assert the actual remote state and whether an artifact was attached.

### F-09 — SQLite worker companion store is outside the documented backup set (P2)

When given SQLite-backed state, `_resolve_worker_store()` creates a separate companion store by replacing the state filename suffix with `.worker.sqlite3`; PostgreSQL mode stores worker tables in PostgreSQL ([store selection](../ai_earn/worker/cloud_worker.py#L203-L239)). The backup runbook's SQLite inventory lists auth DB, state DB, migration backups, and snapshots, but not this worker companion DB ([backup inventory](BACKUP_AND_RECOVERY.md#L5-L19)). The Phase 5 PostgreSQL drill does include worker tables, so this gap is specifically about the SQLite-backed worker path, not the PostgreSQL recovery drill.

**Recommendation:** document whether SQLite CloudWorker use is supported. If it is, include a consistent companion-store backup/restore and integrity check, coordinated with the state DB, and define how leased jobs are reconciled after restore. Otherwise state clearly that the SQLite worker store is development/test-only and not covered by production recovery expectations.

### F-10 — Release-reference drift observed at the historical baseline (P2)

Several front-door documents still point to PR #122 / `9872a620…`: `README.md` (release banner), `docs/CURRENT_RELEASE_CHECKPOINT.md` (current-main header and repeated status), `docs/REQUIREMENTS.md` (current-main reference), `docs/FEATURE_MATRIX.md`, and `docs/ARCHITECTURE.md`. `docs/SECURITY_REVIEW.md` still labels schema v31 as current, and `docs/TARGET_3_PUBLIC_COMMERCIAL_LAUNCH.md` names the prior audit branch/worktree. Some files explicitly identify themselves as historical snapshots, but the release checkpoint and README are presented as current. The audited baseline is `d6802e0…`, which includes PR #123.

**Recommendation:** rebaseline the README and current release checkpoint in a separate documentation pass; preserve old snapshots but label them as dated history. Then update or explicitly mark the remaining schema/worktree references as historical. Do not silently rewrite historical evidence or infer a remote deployment from a passing workflow.

## Existing controls and release evidence (baseline history plus current-candidate caveats)

The CI run IDs and `d6802e0…` results below are historical baseline evidence. The current candidate release/security/deploy gate results are recorded in the 2026-12-10 verification summary above.

- **Factory and artifact integrity:** owner-scoped jobs, bounded package size, ZIP/manifest verification, secret/placeholder scans, and owner-scoped artifact reads are present. These controls do not substitute for human/commercial review.
- **Marketplace:** `confirm_publish` is an explicit domain parameter; provider API support is limited to configured Shopify/Etsy adapters while other channels have manual-export behavior. Read-back status is distinguished from confirmed-live status. The candidate's fake-S3-to-fake-Etsy test covers QA-digest-bound file attachment, but no real provider response or operation is claimed.
- **Assistant boundary:** `ToolRegistry` tools report `execution_available: false`; approval in that flow is consent, not action. This boundary is documented, but must remain distinct from the executable worker queue.
- **CI:** Python Tests run [#48090386975](https://github.com/ay23-byte/Ai-earn/actions/runs/48090386975) and Cloud Staging Build, Security & Smoke run [#48090386874](https://github.com/ay23-byte/Ai-earn/actions/runs/48090386874) both succeeded at `d6802e0…`. The staging workflow explicitly exits successfully when `STAGING_DEPLOY_WEBHOOK` is absent ([deploy hook](../.github/workflows/cloud_staging.yml#L133-L149)); CI success is therefore not proof of a remote staging deployment or soak.
- **Local security gate:** `python -m tools.security_verification --json` reported 12/12 checks passed, `external_pentest_completed: false`, and `live_blocked: true`. This is automated repository verification, not an external pentest.
- **Launch/deployment gates:** `python -m tools.launch_readiness --skip-load-benchmark --json` reported `ready_for_controlled_staging_soak: true`, `ready_for_public_launch: false`, and outstanding infrastructure, pentest, human accessibility, documented-acceptance, payment, operational, and M11 gates. The load benchmark was skipped. `python -m tools.production_deploy_gate --check-env --json` reported `infra_provisioned: false`, `env_ready: false`, `live_blocked: true` and exited nonzero. `python -m ai_earn.cloud_api preflight --check-infra` also failed closed under the local development environment. These results do not indicate a production deployment.

## Remaining follow-ups beyond the user's local 16-point acceptance

These are residual security, operations, and commercial-readiness limitations; they do not replace or redefine the user's 16 criteria.

1. Close the hosted URL-fetch SSRF boundary with redirect/DNS-rebinding/proxy tests and explicit egress controls (F-03).
2. Define the worker delivery guarantee and add lease renewal plus durable idempotency/reconciliation for ambiguous storage/provider outcomes (F-04).
3. Separate research reachability from claim review; retain human content, licensing, accessibility, and buyer-validation gates (F-06/F-07).
4. Clarify execution/publishing status in the UI and document coordinated SQLite worker companion-store backup/recovery (F-08/F-09).
5. Complete real PostgreSQL and Windows ACL verification, browser/accessibility review, external penetration testing, load/operational review, infrastructure provisioning, and separately authorized provider checks before any public launch.
6. Rebaseline remaining current-release references while preserving dated historical reports (F-10).

**Audit status:** The 2026-12-07 Prompt 0 document remains a historical, read-only baseline review. This 2026-12-10 candidate update adds implementation/test evidence for all 16 user-provided criteria in the acceptance report; it does not make a production-readiness, external-provider-success, or public-launch claim.
