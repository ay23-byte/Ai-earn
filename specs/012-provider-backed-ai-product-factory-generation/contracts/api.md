# API Contract — Feature 012

This contract extends the existing authenticated Workspace API. It does not create an unauthenticated provider surface or replace Feature 004 routes. All endpoints below require the current owner's session and return the same generic 404 for a missing versus foreign-owned specification/generation.

## Provider readiness / exact disclosure

`GET /api/v1/workspace/product-specifications/{specification_id}/generation`

Returns the current acknowledged revision, configured provider/model, processing mode and destination, exact displayable disclosure, disclosure version/digest, provider-call/output limits, and `network_probe_performed: false`. It performs no provider availability or generation request. Credentials and raw API keys are never returned. The configured endpoint may be shown as a destination but credentials/query values are excluded from the displayed endpoint. Responses are `Cache-Control: no-store` through the Workspace API response layer.

For supported OpenAI-compatible and Ollama configurations, the response includes:

```json
{
  "data": {
    "specification_id": "<32-hex>",
    "revision_id": "<32-hex>",
    "revision_hash": "<64-hex>",
    "provider": "openai|ollama",
    "model": "<configured model>",
    "mode": "external|local",
    "configured_mode": "<runtime mode>",
    "verified": false,
    "provider_call_ceiling": 12,
    "output_token_ceiling": 1024,
    "requires_explicit_consent": true,
    "network_probe_performed": false,
    "disclosure": {
      "version": "provider-disclosure-v1",
      "text": "<exact user-displayable disclosure>",
      "sha256": "<64-hex>",
      "provider_config_sha256": "<64-hex; non-secret fingerprint>"
    }
  }
}
```

The disclosure identifies the exact revision, provider/model/mode/destination, data scope (approved specification, generation instructions, and bounded generated source/build-test failure context for repair), potential external processing/charges, call and output-token ceilings, and absence of authorization for publication/deployment/payment/customer contact. Local Ollama is loopback-only. Simulated providers do not require external-provider consent. Cross-owner specification IDs return 404.

## Explicitly confirmed generation

`POST /api/v1/workspace/product-specifications/{specification_id}/generation`

The request must include the current revision ID/hash and, for external/local provider modes, an exact `provider_consent` object corresponding to the readiness response:

```json
{
  "mode": "ai",
  "operation_key": "<8-128 chars>",
  "expected_revision_id": "<32-hex>",
  "expected_hash": "<64-hex>",
  "provider_consent": {
    "confirmed": true,
    "provider": "openai",
    "model": "<configured model>",
    "mode": "external",
    "revision_id": "<32-hex>",
    "revision_hash": "<64-hex>",
    "provider_config_sha256": "<64-hex>",
    "disclosure_version": "provider-disclosure-v1",
    "disclosure_sha256": "<64-hex>"
  }
}
```

The owner grant and exact disclosed text/digest are persisted durably with the generation before enqueue. Missing, false, stale, mismatched, revoked, cross-owner or changed-provider configuration consent is refused before provider dispatch. Existing approval and fit-acknowledgment gates remain authoritative; process-level live approval and credentials remain separately required. Responses include durable IDs/status, never prompts, generated content, or secrets.

The lifecycle queue route `POST /api/v1/workspace/product-lifecycles/{lifecycle_id}/generation/queue` accepts the same `provider_consent` object for `engine: "ai"`. Callers obtain it from the specification readiness response; the consent is forwarded to the same generation acceptance gate. Lifecycle queue replay rechecks the generation's durable consent, so a replay after revocation is refused. The `factory` engine does not accept provider consent because it does not make provider calls.

## Explicit consent revocation

`POST /api/v1/workspace/generation/{generation_id}/consent/revoke`

An owner can revoke an active grant without deleting artifacts or changing job status. Repeated revocation is idempotent. Cancellation also revokes the grant and stops future provider requests. A request already in flight cannot be recalled; the adapter rechecks the grant immediately before each subsequent provider request.

## Provider evidence readback

`GET /api/v1/workspace/generation/{generation_id}/provider-events`

Returns only the authenticated owner's events ordered by occurrence and stable event ID. Fields include call ID, stage, event kind, configured provider/model/mode, request/response hashes, validated usage with provenance label, safe correlation ID, typed error code and timestamp. Never return raw prompt, response, auth header, key, raw exception text, or another owner's row. A started event without terminal evidence is exposed as `outcome_unknown` after recovery reconciliation. The 12-call budget is charged at durable start and includes ambiguous outcomes.

## Browser evidence

Reuse the current owner-authenticated browser QA evidence write/readback endpoints. The existing harness records source claims but does not cryptographically attest the browser execution. Feature 012 completion requires a trusted Chromium runner against the exact persisted generated artifact and bindings for owner, generation, lifecycle, revision ID/hash and package SHA-256. Mismatch/staleness must refuse without overwriting prior evidence. Deterministic fixture execution is reported separately and cannot satisfy live-provider acceptance.
