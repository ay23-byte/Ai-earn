# API Contract: Fit Acknowledgment Lookup

## `GET /api/v1/workspace/product-specifications/{id}/fit/acknowledgment`

Returns the persisted acknowledgment for the requested revision, or `null` when no owner acknowledgment exists. If `revision_id` is omitted, the current specification revision is used.

### Query

- `revision_id` (optional): 32-character lowercase hexadecimal immutable revision ID.

### Success

```json
{
  "ok": true,
  "data": {
    "fit_acknowledgment": {
      "specification_id": "…",
      "revision_id": "…",
      "content_hash": "…64 hex…",
      "operation_key": "…",
      "details": {
        "revision_number": 1,
        "acknowledged": [
          {"requirement_id": "…", "status": "unsupported", "missing": "…"}
        ],
        "confirmed": true
      },
      "created_at": 0
    }
  },
  "error": null
}
```

When the revision has no stored acknowledgment, `fit_acknowledgment` is `null`.

### Status and security

- `200`: authenticated owner lookup succeeded (including the `null` case).
- `401`: no valid session, as enforced by the existing local server.
- `404 not_found`: specification or revision is not owned by the caller; do not reveal existence.
- `400`: malformed revision identifier.

This route is read-only. It neither evaluates nor changes fit, creates an event, nor acknowledges gaps. The write remains `POST .../fit/acknowledge`, which performs exact revision/hash/blocking-set validation and requires `confirmed: true`.
