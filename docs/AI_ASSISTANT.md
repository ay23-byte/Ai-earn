# AI Assistant and tool execution — current behavior

## Draft generation

The authenticated assistant supports the built-in deterministic stub and optional Ollama inference on the same machine. The stub makes no network calls. Ollama is restricted to numeric loopback HTTP; redirects and environment proxies are disabled, requests and responses are bounded, and local token usage may be recorded per account. The HTTP provider-settings API accepts only `stub` and `ollama`; hosted/live provider use remains disabled there.

**Local means local.** A signed-in Ollama forwards cloud models to ollama.com, so a loopback address is not enough. Before any text is sent, the server refuses cloud and malformed model names, then asks Ollama about the model by name only (`/api/show`). It continues only if Ollama reports local weights and no remote host. Chat returns the error code `model_not_local` with the reason. The model must be installed, and it must have a name that `ollama list` shows. Setting `OLLAMA_NO_CLOUD=1` on the Ollama service is a useful second layer; this app cannot see or enforce it. The rule relies on what the Ollama service reports.

If the model is missing or Ollama does not answer the check, the text is not sent and no other provider is tried. Specification drafts then use the built-in template and say why. Each request uses only its own owner's provider setting, also when several owners are active at once.

Generated model output is **`draft_unverified`**. If a selected provider is unavailable, chat returns `verification: not_generated` and does not substitute a stub draft. Supplied reference content is untrusted data, not authority. Chat/tool-preview history is process-memory only and is not restored after a restart; approvals and explicit tool executions are persisted separately.

Chat does not invoke tools. A human or another authenticated caller must explicitly submit a tool dispatch to the API. Model output is not an authorization decision.

## Two distinct tool boundaries

### Generic business tools: preview and consent only

The generic catalog still contains business descriptions for reading or drafting from opportunities, customers, finance, communications, publishing, payments, purchases, and similar capabilities. These entries do not have executable handlers and are not exposed as dispatchable tools. They do not read business records, persist business drafts, send messages, publish listings, place orders, make purchases, initiate payments, issue refunds, delete records, or update external systems.

- `ToolRegistry.preview()` and `AIAssistant.propose_tool()` validate input and return a preview.
- Consequential generic proposals can create an owner-scoped durable approval record. `ApprovalQueue.decide(..., confirmed=True)` records consent only; it does not call a business handler.
- The compatibility `ToolRegistry.execute()` path fails closed for these tools, even after an approval. It does not report synthetic success.
- Business-action and production/payment execution are explicitly disabled in `GET /api/v1/ai/status`.

### Durable CloudWorker boundary

CloudWorker executes owner-scoped sync/reconciliation work and Product Factory builds, but it cannot publish to a marketplace. Generic `ai_approvals` IDs are rejected at worker enqueue: a consent for a different preview tool is never a worker capability. A product build is authorized by Product Factory's current, exact owner-approved specification revision. External marketplace publication stays in the owner-authenticated marketplace flow, which rechecks the approved QA package/revision and records provider read-back or a manual export; a background worker cannot impersonate the owner to confirm publication.

### Isolated development tools: explicit authenticated dispatch

If a `DevelopmentEngine` is explicitly configured, its fixed allow-list is exposed in the authenticated catalog and can be dispatched through `POST /api/v1/ai/development/tools`. This is a separate project-workspace capability, not a business-data integration or general-purpose tool plugin. It includes scoped file/project inspection and edits, and fixed build-job controls. Strict schemas reject unknown fields; tenant and actor IDs come from the authenticated session, never tool arguments.

- Direct file creation/edits are confined to the configured private project workspace and are versioned/audited by the development engine. File deletion is a proposal, not an immediate delete.
- Build submission queues work; a separately configured `DevelopmentWorker` must run it. The worker executes fixed compile/lint/test profiles inside the isolated, resource-limited, no-network sandbox. The API process does not run generated code.
- Repair and deletion proposals bind the stored change set and workspace revision. A separate explicit human decision is required to apply a change; approval is idempotent and replay-safe. These approvals do not authorize publishing, deployment, sending, spending, or payment actions.
- A timeout means the final side effects may be uncertain. The execution is not automatically replayed; inspect the project/build state before starting a new attempt. Cancellation is best-effort for work already in progress.
- No development tools are advertised as available until both the v35 state schema and a configured engine are present. The separate worker, rootless Docker host, and immutable sandbox image require their own secure deployment configuration.

## Durable execution ledger and approvals

Schema v35 adds `ai_tool_executions` to the main state store. The ledger records owner, tool, canonical arguments, operation key and request hash, approval binding, status, timeout, cancellation request, result or bounded error, timestamps, and audit events. Exact same-key retries return the existing execution; reuse of a key for a different request conflicts. Concurrent duplicate dispatches observe the same in-flight record rather than starting a second adapter call. A timed-out/uncertain dispatch is not replayed automatically.

Execution history and detail are owner-scoped. List responses omit the full arguments; detail is available to that owner. Cancellation requests and terminal states are audited. Storage integrity checks validate selected request/result/audit consistency, but this is not a cryptographically tamper-proof ledger: an administrator with direct database/file access can bypass application checks. The dedicated development-engine metadata database and workspace are separate from the main state DB and are **not** covered by its normal export/backup/account-deletion flow; protect and manage those paths separately.

The legacy `ApprovalQueue` stores owner-scoped consent requests, decisions, revocations, expiry, emergency-stop state, audit events, and idempotency operations. Its arguments are bounded and validated. These generic business approvals remain consent-only. Development deletion/repair proposals use their own exact-change-set workflow and must not be represented as a generic business approval.

## HTTP surface and checks

- `GET /api/v1/ai/status` separates `tool_execution_enabled: false` for chat/generic tools from the configured `development_tool_execution_enabled` / `authenticated_tool_execution_enabled` flags. It reports `business_approval_execution_enabled: false`, `production_payment_execution_enabled: false`, and `generic_approval_semantics: consent_only`.
- `GET /api/v1/ai/development/tools` lists the configured development schemas; `POST` to that path explicitly dispatches an operation and requires an idempotency key.
- `GET /api/v1/ai/executions[?limit=1..100]`, `GET /api/v1/ai/executions/{id}`, and `POST /api/v1/ai/executions/{id}/cancel` provide owner-scoped history, detail, and cancellation.
- Development proposals can be listed/read at `/api/v1/ai/development/proposals` and `/api/v1/ai/development/proposals/{id}`; a confirmed decision is submitted to `/api/v1/ai/development/proposals/{id}/decision` with an idempotency key.
- Generic approval routes never execute the approved business tool. There is no generic `/api/v1/ai/execute` route.
- All AI routes require the authenticated session; POST requests use same-origin CSRF protection. Idempotency conflicts are returned as HTTP 409.

Useful verification:

```sh
python -m unittest -v tests.test_ai_tool_execution tests.test_ai_assistant tests.test_ai_api tests.test_development_engine
node --check dashboard/app.js
```

Passing unit tests do not replace a configured rootless-Docker worker integration, deployment review, or human acceptance. Do not claim external delivery, income, production readiness, or complete data erasure based on an approval or execution record.
