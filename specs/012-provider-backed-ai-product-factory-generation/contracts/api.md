# API Contract — Feature 012

This contract extends the existing authenticated Workspace API and lifecycle routes. It does not create an unauthenticated provider surface or replace Feature 004 routes.

## Provider readiness / disclosure

`GET /api/v1/workspace/product-lifecycles/{lifecycle_id}/generation-readiness`

Returns owner-scoped, no-store data:

```json
{
  "data": {
    "lifecycle_id": "<32-hex>",
    "revision_id": "<32-hex>",
    "revision_hash": "<64-hex>",
    "provider": "ollama|openai|unavailable",
    "model": "<configured model or null>",
    "mode": "local|external|unavailable",
    "data_disclosure_version": "provider-generation-v1",
    "max_provider_calls": 8,
    "max_repairs": 2,
    "external_consent_required": true,
    "live_approval": false,
    "status": "ready|blocked"
  }
}
```

No endpoint or credential is returned. `live_approval` is a boolean only. Provider readiness must not perform generation; availability probes are explicitly identified and cannot be triggered on page load unless current provider contracts already permit it. Cross-owner lifecycle IDs return 404.

## Explicitly confirmed generation

Extend existing `POST /api/v1/workspace/product-lifecycles/{lifecycle_id}/generation` (exact route name is confirmed from current route inventory before implementation) with a required `provider_consent` object:

```json
{
  "engine": "ai",
  "operation_key": "<8-128 chars>",
  "expected_revision_id": "<32-hex>",
  "expected_revision_hash": "<64-hex>",
  "provider_consent": {
    "confirmed": true,
    "provider": "openai",
    "model": "<configured model>",
    "disclosure_version": "provider-generation-v1"
  }
}
```

Refuse missing/stale/false confirmation, provider/model mismatch, missing exact revision approval/fit acknowledgment, live approval/config failure, owner mismatch, and idempotency conflict before calling the provider. Existing deterministic `engine="factory"` retains its current contract and never sends a provider request. API responses include durable IDs/status, never prompt/output/secrets.

## Provider evidence readback

`GET /api/v1/workspace/generation/{generation_id}/provider-events`

Returns only the authenticated owner's events ordered by occurrence and stable event ID. Fields include call ID, stage, event kind, configured provider/model/mode, request/response hashes, validated usage with provenance label, safe correlation ID, typed error code and timestamp. Never return raw prompt, response, auth header, key, raw exception text, or another owner's row. A started event without terminal evidence is exposed as `outcome_unknown` after recovery reconciliation.

## Browser evidence

Reuse the current owner-authenticated browser QA evidence write/readback endpoints. New acceptance is only granted by the trusted Chromium runner that executes the exact provider-generated artifact; public callers cannot post an arbitrary `passed` observation or choose a source label that elevates status. Require generation ID, lifecycle ID, revision ID/hash and artifact SHA-256 in the evidence binding. Mismatch/staleness returns a typed 409/400 according to existing route semantics and does not overwrite prior evidence.
