# Local HTTP API — Earn OS

**Status:** Implemented loopback-only local API for existing authenticated services. This is not a hosted or production deployment interface.

## Start

Set AI_EARN_AUTH_DB and AI_EARN_STATE_DB to the existing absolute database paths in the same private directory, then run:

```powershell
python -m ai_earn serve
```

The server binds only to 127.0.0.1:8765 and serves the SPA and /api/v1 from the same origin. It opens existing databases only: it does not create accounts, initialize stores, or run migrations. Create an account using the existing interactive auth register command first. Ctrl+C stops the server.

## Routes

- GET /api/v1/csrf — issue a same-site CSRF token cookie and return its value to the same-origin UI.
- POST /api/v1/auth/login — authenticate through AuthService.login; the service token is placed only in an HttpOnly, SameSite=Strict cookie.
- POST /api/v1/auth/logout — revoke the session through AuthService.logout and clear the cookie.
- GET /api/v1/me — validate the cookie-backed session and return the signed-in account profile.
- GET /api/v1/dashboard/metrics — validate the session and call DashboardMetrics.get; returns the same snapshot-compatible metrics shape used by offline exports.

All POST requests require a same-origin Origin header and matching CSRF cookie/header. Request bodies are bounded, unknown login fields are rejected, and API responses use {ok,data,error}. JavaScript never receives the authentication token. The server rejects non-loopback Host headers, has no CORS support, and sets no-store, nosniff, frame-denial and restrictive CSP headers.

## Security boundaries and limitations

- Domain reads continue through DashboardMetrics and _authorized_transaction; the HTTP layer does not query business tables directly.
- AuthService retains password hashing, login throttling, expiry and revocation.
- Existing owner-scoped metrics and financial verification semantics are unchanged.
- The server is intentionally local-machine oriented and must not be exposed through a reverse proxy, LAN bind, tunnel, or public internet. It is plain HTTP on loopback; do not use it for remote access.
- The dashboard metrics endpoint remains read-only and snapshot-compatible. Authenticated workspace and AI endpoints are documented below. The existing JSON snapshot loader/export remains available as an offline fallback.

## Authenticated local workspace API (v1)

All workspace routes are served only by the local loopback server started with the Earn OS CLI. They require the HttpOnly authenticated session cookie. Mutating requests require the same-origin Origin, the CSRF cookie/header pair, and a JSON object. Supply an Idempotency-Key header for safe retries; the server generates one when omitted. All domain authorization, validation, status transitions and audit writes are delegated to the existing domain service.

- GET /api/v1/workspace/{resource}?limit=20&after_id=...&status=...
- GET /api/v1/workspace/{resource}/{id}
- POST /api/v1/workspace/{resource}
- PATCH /api/v1/workspace/services/{id} (service content only)
- PATCH /api/v1/workspace/proposals/{id} (draft proposals only; resets pending human approval when `requires_approval` is enabled)
- GET /api/v1/workspace/proposals?opportunity_id=... (filters proposals linked to a specific opportunity)
- POST /api/v1/workspace/proposals/{id}/actions/approve (human approval gate for AI/gated drafts; optional `note`)
- POST /api/v1/workspace/proposals/{id}/actions/request_changes (records change request `note` and marks `changes_requested`)
- POST /api/v1/workspace/proposals/{id}/actions/send (local status transition only; requires `submitted_externally: true`, meaning the operator already submitted it elsewhere; optional `channel`, `submission_ref`, `submission_url`, `follow_up_at`, `notes`; Ai-earn does not send/upload the proposal)
- POST /api/v1/workspace/communications/{id}/actions/send (local status transition only; requires `sent_externally: true`, meaning the operator already sent it elsewhere; Ai-earn does not transmit email/SMS/chat)
- POST /api/v1/workspace/proposals/{id}/actions/track_submission (local tracking fields only; updates `submission_status`, `submission_channel`, `submission_ref`, `submission_url`, `follow_up_at`, `submission_notes` on sent/outcome proposals; does not submit the proposal or verify client outcomes)
- POST /api/v1/workspace/opportunities/{id}/actions/select (validates source URL/deadline, evaluates radar score, and advances to `pursuing`)
- POST /api/v1/workspace/{resource}/{id}/actions/{action}
- GET /api/v1/workspace/ledger/summary

Initial resource adapters: opportunities, services, proposals, customers, products, tasks, customer-linked projects, order drafts (create/get only), invoices, payments, refunds, fees, expenses, chargebacks, fx-differences, and ledger entries. Client notes and requirements are exposed as owner-scoped customer subresources. Supported transitions are intentionally allowlisted in the adapter and enforced again by each domain service. Financial amounts are integer paise. Verified status is never inferred from payment status.

The current domain model does not expose generic deletion for these resources, so the HTTP API does not invent delete endpoints. Project records are represented by existing project_tasks linked to customers through customer_projects; the API creates the task and relationship using deterministic idempotency keys.

### Earn OS Intelligence, Product Factory, Marketplace, Reconciliation & Agents (v1)

- `GET /api/v1/workspace/intel/profile`, `POST /api/v1/workspace/intel/profile`
- `GET /api/v1/workspace/intel/sources`, `POST /api/v1/workspace/intel/sources`
- `POST /api/v1/workspace/intel/sources/{id}/sync`, `/pause`, `/resume`, `/revoke`
- `GET /api/v1/workspace/intel/sync-runs`, `POST /api/v1/workspace/intel/sync-runs/{id}/cancel`, `GET /api/v1/workspace/intel/radar`
- `POST /api/v1/workspace/intel/import-url`, `GET /api/v1/workspace/intel/duplicates`, `POST /api/v1/workspace/intel/duplicates/link`
- `GET /api/v1/workspace/opp-agent/analyses` (supports `?opportunity_id=...`), `POST /api/v1/workspace/opp-agent/analyze`, `POST /api/v1/workspace/opp-agent/draft` (links `opportunity_id`/`analysis_id`, enforces `requires_approval`, blocks duplicate active drafts unless `allow_multiple: true`)
- `GET /api/v1/workspace/product-research` (supports `?idea_id=...`), `POST /api/v1/workspace/product-research`, `POST /api/v1/workspace/product-research/{id}/verify`, `GET /api/v1/workspace/product-research/{id}/freshness`
- `GET /api/v1/workspace/product-specifications` (summary list; `?limit=1..100`), `POST /api/v1/workspace/product-specifications`, `GET /api/v1/workspace/product-specifications/{id}`, `PATCH /api/v1/workspace/product-specifications/{id}`, `POST /api/v1/workspace/product-specifications/{id}/research|regenerate|approve|reject|factory-job`, `GET /api/v1/workspace/product-specifications/{id}/revisions[/{revision_id}]` (history supports `?limit=1..100`, default 50). Each mutation is owner-scoped and idempotent; revision writes are append-only through these APIs, and new revisions hash content, provenance, owner locks, and generation metadata. Storage integrity checks verify revision hashes and factory references, but there are no v34 database triggers: a database administrator can bypass the service API, so this is not a tamper-proof audit ledger. Pre-hardening v34 revisions remain readable and retain their existing approval/job hashes, but responses mark `generation_integrity_verified: false` because their generation metadata was not covered by the legacy digest. Editing such a revision creates a generation-bound revision. Factory-job queueing requires the current explicitly approved revision hash. Source checks record reachability/page metadata only, not proof of a claim or market demand.
- `GET /api/v1/workspace/factory/jobs`, `POST /api/v1/workspace/factory/jobs` (requires product ID/type plus the exact approved specification ID, revision ID, and hash; free-form build payloads are rejected), `POST /api/v1/workspace/factory/jobs/{id}/run`, `POST /api/v1/workspace/factory/jobs/{id}/retry`, `POST /api/v1/workspace/factory/jobs/{id}/verify`, `POST /api/v1/workspace/factory/jobs/{id}/approve`, `GET /api/v1/workspace/factory/jobs/{id}/download` (revalidates the current approved binding and verifies archive & `MANIFEST.json` SHA-256 checksums before serving)
- `GET /api/v1/workspace/marketplace/channels`, `POST /api/v1/workspace/marketplace/channels/{provider}/validate`
- `GET /api/v1/workspace/marketplace/listings`, `POST /api/v1/workspace/marketplace/listings`, `PATCH /api/v1/workspace/marketplace/listings/{id}` (blocks duplicate active listings per product/provider)
- `POST /api/v1/workspace/marketplace/listings/{id}/publish`, `POST /api/v1/workspace/marketplace/listings/{id}/confirm-manual`, `POST /api/v1/workspace/marketplace/listings/{id}/verify`, `POST /api/v1/workspace/marketplace/listings/{id}/archive` (field-level read-back verification on provider GET)
- `POST /api/v1/workspace/marketplace/sales-sync`
- `GET /api/v1/workspace/deployments/releases?product_id=...&limit=1..100`, `GET /api/v1/workspace/deployments/releases/{id}` — owner-scoped release history.
- `POST /api/v1/workspace/deployments/releases` — prepare a `preview`, `staging`, or `production` handoff from a current, owner-approved Product Factory `website_asset`. Optional fields: DNS hostname (not a URL), `https_required`, public `public_env` names, `secret_env_names`, owner-provided cost estimate/basis. Variable values are rejected; staging/production require HTTPS.
- `POST /api/v1/workspace/deployments/releases/{id}/approve` with `{"confirmed":true}` — for production releases and all rollbacks, explicitly authorizes preparation of a manual export only.
- `POST /api/v1/workspace/deployments/releases/{id}/health-check` checks the local archive and QA-bound package digest only. `POST /api/v1/workspace/deployments/releases/{id}/rollback` creates a rollback request that must be separately approved. `GET /api/v1/workspace/deployments/releases/{id}/download` serves the owner-scoped ZIP only after its recorded archive checksum and embedded QA-bound package are validated; exports marked failed by a local integrity check are not downloadable.
- **No deployment provider is integrated.** These endpoints never provision infrastructure, publish a website, verify DNS/TLS, fetch a public URL, or claim a remote health check or deployment succeeded. `provider_status` remains unverified for manual exports.
- `GET /api/v1/workspace/marketing/assets`, `POST /api/v1/workspace/marketing/pack`, `PATCH /api/v1/workspace/marketing/assets/{id}`
- `GET /api/v1/workspace/refunds`, `POST /api/v1/workspace/refunds` (enforces cumulative refund cap <= payment amount), `POST /api/v1/workspace/refunds/{id}/actions/verify`, `GET /api/v1/workspace/payments/{id}/refund-summary`
- `GET /api/v1/workspace/fees`, `POST /api/v1/workspace/fees`, `POST /api/v1/workspace/fees/{id}/actions/verify`
- `GET /api/v1/workspace/chargebacks`, `POST /api/v1/workspace/chargebacks`, `GET /api/v1/workspace/chargebacks/{id}`, `POST /api/v1/workspace/chargebacks/{id}/actions/resolve` (`outcome`: `won` | `lost`), `POST /api/v1/workspace/chargebacks/{id}/actions/verify`
- `GET /api/v1/workspace/fx-differences`, `POST /api/v1/workspace/fx-differences`, `GET /api/v1/workspace/fx-differences/{id}`, `POST /api/v1/workspace/fx-differences/{id}/actions/verify`
- `GET /api/v1/workspace/finance/eleven-concepts` — 11-concept financial lifecycle report (including verified/unverified refunds, lost chargebacks, and FX differences)
- `GET /api/v1/workspace/reconciliation` — full financial verification & discrepancy report (orders, fees by type, partial/full refunds, chargebacks, FX differences, taxes, expenses, duplicate ref detection, settlement evidence & variance, realized profit)
- `POST /api/v1/workspace/settlement/reconcile` (supports optional `tolerance_paise`, `tolerance_bps`, `allow_fx_adjustment`, and CSV columns `source_currency`, `source_amount_minor`, `note`), `POST /api/v1/workspace/settlement/{payment_id}/confirm`, `GET /api/v1/workspace/settlement/{payment_id}/evidence`
- `GET /api/v1/workspace/earnings-intel`
- `GET /api/v1/workspace/agents`, `POST /api/v1/workspace/agents/run`, `POST /api/v1/workspace/agents/cycle`, `POST /api/v1/workspace/agents/recover`, `POST /api/v1/workspace/agents/emergency-stop`
- `GET /api/v1/workspace/agents/scheduler`, `POST /api/v1/workspace/agents/scheduler/pause`, `POST /api/v1/workspace/agents/scheduler/resume`, `POST /api/v1/workspace/agents/scheduler/start`, `POST /api/v1/workspace/agents/scheduler/stop`
- `POST /api/v1/workspace/agents/runs/{id}/approve`, `POST /api/v1/workspace/agents/runs/{id}/cancel`, `POST /api/v1/workspace/agents/runs/{id}/retry`, `GET /api/v1/workspace/agents/runs/{id}/classification`

## AI assistant API

All AI routes require the authenticated session cookie and same-origin CSRF protection for POST requests. Chat is text-only: model output never dispatches a tool. The generic business-tool catalog is preview/consent-only; the only executable AI-tool API is a fixed, authenticated development-workspace allow-list when a `DevelopmentEngine` is configured.

- `GET /api/v1/ai/status` — provider/config summary, approval count, tool catalog, emergency-stop state, and owner-scoped usage. `tool_execution_enabled` remains `false` for chat and generic business tools. The response separately reports `authenticated_tool_execution_enabled` / `development_tool_execution_enabled`, plus `business_approval_execution_enabled: false`, `production_payment_execution_enabled: false`, and `generic_approval_semantics: "consent_only"`.
- `POST /api/v1/ai/provider` — configure only `stub` or `ollama` with `provider`, `model`, and optional `base_url`. The Ollama endpoint must be plain HTTP on a numeric loopback address (default `http://127.0.0.1:11434`). Remote providers and API-key fields are rejected by this route.
- `POST /api/v1/ai/chat` — generate an unverified text draft. Optional reference content is passed as untrusted data. Ollama usage counters are persisted when the local server reports them. Chat cannot call tools.
- `POST /api/v1/ai/previews` — validate and preview an enabled development-tool request; it does not dispatch it.
- `POST /api/v1/ai/proposals` — prepare a preview. Consequential generic business tools may create a durable approval/consent record; no business handler runs.
- `GET /api/v1/ai/approvals`, approval detail/preview, `POST` approval decision/revoke, and `POST` emergency stop/clear — owner-scoped consent controls. Explicit confirmation is required for decisions and emergency controls. Generic approval never authorizes a business action.
- `GET /api/v1/ai/development/tools` — report whether the isolated development engine is enabled and return its fixed schemas.
- `POST /api/v1/ai/development/tools` — explicitly dispatch one allow-listed development operation. The body accepts only `tool_name` and `args`; tenant/actor identity is session-derived. Supply `Idempotency-Key` or `operation_key` (8–128 characters); if both are supplied they must match. A duplicate in-flight request returns HTTP 202 with the existing execution. Build submission queues a job; a separately configured development worker must perform the sandboxed build.
- `GET /api/v1/ai/executions?limit=1..100` — list the owner's most recent execution records (default 20; list omits full arguments). `GET /api/v1/ai/executions/{id}` — retrieve that owner's detail, including arguments. Other owners receive not-found behavior.
- `POST /api/v1/ai/executions/{id}/cancel` — request cancellation of an active development dispatch/build; requires an idempotency key. Cancellation is best-effort once adapter work is underway.
- `GET /api/v1/ai/development/proposals?limit=1..100` and `GET /api/v1/ai/development/proposals/{id}` — list or inspect the owner's deletion/repair proposals. `POST /api/v1/ai/development/proposals/{id}/decision` accepts `{"decision":"approved|rejected|revoked","confirmed":true}` plus an idempotency key. Approval applies only the stored change set bound to the stored workspace revision; it does not publish or deploy.

The v35 execution ledger persists owner scope, canonical request hash, idempotency key, status, bounded result/error, timeout and cancellation state, and audit events. Exact same-request retries replay the existing record; same-key/different-request conflicts return HTTP 409. Timed-out dispatches are not automatically repeated because side effects may be uncertain. Storage integrity checks are consistency checks, not proof against a database administrator with direct file/database access.

The Ollama adapter calls only local `/api/tags` and `/api/chat`, uses bounded JSON responses and configured timeouts, and never streams. Local model output remains `draft_unverified`; it cannot send messages, publish services, modify finance records, initiate production payments, or dispatch tools by itself. OpenAI-compatible and hosted network providers remain disabled through the local provider-settings API.
