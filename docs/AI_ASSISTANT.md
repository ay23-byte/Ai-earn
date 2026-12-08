# AI Assistant — current behavior (2026-12-07)

## Supported local draft generation

The authenticated AI workspace supports the built-in deterministic stub and optional Ollama inference on the same machine. The stub makes no network calls. Ollama is restricted to numeric loopback HTTP; redirects and environment proxies are disabled, requests and responses are bounded, and local token usage may be recorded per account. Hosted/OpenAI-compatible providers and live mode remain disabled.

Generated model output is **`draft_unverified`**. If the selected provider is unavailable, chat returns `verification: not_generated` and does not substitute a stub draft. Supplied reference content is treated as untrusted data, not authority. Chat output and `AIAssistant.history()` are process-memory only and are not restored after a restart; approval records are persisted separately.

## Tool catalog is preview-only

`ToolRegistry.list()` exposes capability descriptions and scopes for previews. Every listed tool reports `execution_available: false`. These are not implemented execution handlers: the local app does not read business records through those tool entries, create persistent tool drafts, send messages, publish listings, place orders, make purchases, initiate payments, issue refunds, delete records, or update external systems through `ToolRegistry`.

- `ToolRegistry.preview()` and `AIAssistant.propose_tool()` validate arguments and create a displayable preview.
- Read/draft-scope proposals are transient previews; they do not execute or persist a business record.
- Consequential proposals can create an owner-scoped, durable approval request in the SQLite state store. `ApprovalQueue.decide(..., confirmed=True)` records the operator's consent decision, not execution.
- `ToolRegistry.execute()` validates the authenticated session and (for consequential tools) the approval binding, then fails closed with `ToolError`. It never reports synthetic success. There is no AI execution endpoint in the HTTP API; the legacy CLI choice 41 explicitly reports that execution is disabled.
- Emergency stop blocks approval requests/decisions. It is not a substitute for an executor, which is disabled.

For local business actions, use the specific workspace APIs and domain workflows. Those actions update local records; they do not imply external delivery. External send/publish/payment integrations are separate release work and must not be inferred from an AI approval.

## Persistent approval queue

`ApprovalQueue` stores owner-scoped approval requests, decisions, revocations, expiry, emergency-stop state, audit events, and idempotency operations. Pending approval expiry is derived from timestamps. Arguments are bounded and strictly validated; unknown fields and instruction-like keys are rejected. The queue and preview are workflow/audit features only while tool execution remains disabled.

## User-facing checks

- The AI page labels the tool catalog **preview-only** and explains that approval records consent only.
- The local CLI prints `preview-only (no action runs)` for each catalog entry; choice 41 is disabled.
- `GET /api/v1/ai/status` returns `tool_execution_enabled: false` and `execution_available: false` for every listed tool.
- `POST /api/v1/ai/proposals` creates a preview or a pending approval record. Approval routes do not execute the tool.

Useful verification:

```sh
python -m unittest -v tests.test_ai_assistant tests.test_ai_api
```

Until executable, owner-scoped handlers are implemented and tested against persistent state, keep every tool unavailable for execution. Do not interpret an approved request as an external action, a completed workflow, or evidence of earnings.
