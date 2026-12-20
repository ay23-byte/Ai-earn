# Data Model — Feature 012

## Existing authoritative records (reuse)

- `product_specifications` and `product_specification_revisions`: owner-scoped approved spec and immutable revision content/hash.
- `product_lifecycles` and `product_lifecycle_events` (v39): durable owner-scoped lifecycle, revision, generation/factory job binding, artifact digest, transition history and repair budget.
- `product_generations`: generation ID, owner/spec/revision/hash, provider/model/mode, status, verification, cancellation and worker job binding.
- `product_generation_attempts`: append-only build/repair attempt order, outcome, error class, duration and bounded detail.
- `GeneratedArtifacts` / `GeneratedAttemptArtifacts`: write-once per-generation project and candidate versions with content digests/manifests.
- Existing browser QA and owner review evidence bound to Product Factory job/revision/package.

## Implemented v40 provider-call event record

A migration is justified only for provider-call evidence; do not overload build attempts or lifecycle JSON. Proposed table: `product_generation_provider_events` (append-only).

| Field | Meaning / constraint |
|---|---|
| `id` | 32-character random lowercase hex event ID, primary key |
| `owner_id` | 32-character owner ID; every query/write is owner-scoped and PostgreSQL-RLS protected |
| `generation_id` | Existing 32-character generation ID, owner-bound foreign key |
| `revision_id`, `revision_hash` | Exact approved revision and 64-character SHA-256 |
| `provider_call_id` | Random stable call ID, same across started and terminal event pair |
| `stage` | Closed set: `plan`, `source`, `repair` |
| `event_kind` | Closed set: `started`, `response_received`, `failed`, `outcome_unknown` |
| `provider`, `model`, `mode` | Trusted config identity (`ollama`/`openai`; local/external); never parsed from model output |
| `request_sha256` | Hash of canonical bounded provider request; never store raw prompt |
| `response_sha256` | Nullable hash of raw provider completion bytes/text, set only when received |
| `usage_json` | Small validated allow-listed usage counters, tagged provider-reported or unavailable |
| `correlation_id` | Nullable sanitized provider request ID; never includes secret/header |
| `error_code` | Bounded typed error category only; no raw exception detail |
| `occurred_at` | Integer UTC epoch; deterministic clock injection in tests |

Constraints: unique `(owner_id, id)`, indexes on `(owner_id, generation_id, occurred_at)` and `(owner_id, provider_call_id)`, and uniqueness `(owner_id, provider_call_id, event_kind)` to make the two lifecycle events idempotent. Foreign key/composite ownership must prevent a generation belonging to another owner. Apply RLS to the new table. SQLite and generated Postgres schema must be aligned.

## Event lifecycle

- Insert `started` and commit before network I/O.
- On validated response, insert `response_received` with response digest and validated usage.
- On known rejection/failure, insert `failed` with a typed code.
- If a worker restarts with a `started` event but no terminal event, reconciliation inserts `outcome_unknown`; it never asserts the provider did not receive the request.
- A retry uses a new call ID and preserves prior events. Same call ID/event kind replay is idempotent; conflicting binding/digest is refused.
- Only digest/allow-listed metadata persist; project source remains in the existing versioned artifact store.

## Implemented v41 consent record

`product_generation_provider_consents` is one-to-one with a generation and persists the exact owner/revision/provider/model/mode binding, opaque non-secret provider-configuration SHA-256, disclosure version/text/SHA-256, consent timestamp, and nullable revocation timestamp/reason. It is owner-indexed, generation-FK-bound, included in generated PostgreSQL/RLS parity, and created by an explicit backup-first v40→v41 migration.

The readiness route returns configuration and the exact disclosure without calling provider availability endpoints. Queue acceptance accepts only an exact confirmation payload for that disclosed provider config and approved revision. The worker revalidates the active consent/config hash before any provider interaction; each generation request also writes a start record whose transaction independently checks the grant and current persisted generation binding. Owner revocation and cancellation are scoped to the owning generation and retain artifacts. Credentials are excluded from the fingerprint, disclosure, and persisted evidence. Cancellation stops future calls but cannot recall an in-flight request already transmitted.
