# API Contract: Product Factory Per-Job Browser QA Evidence

## `POST /api/v1/workspace/factory/jobs/{job_id}/browser-qa`

Records bounded browser observations on one owner-scoped Product Factory job. The path supplies the job ID; the authenticated session supplies the owner. A caller-supplied owner ID is not accepted.

### Request

```json
{
  "specification_revision_id": "32 lowercase hexadecimal characters",
  "specification_revision_hash": "64 lowercase hexadecimal characters",
  "package_sha256": "64 lowercase hexadecimal characters",
  "observation_source": "sandboxed_data_preview | generated_application_chromium | manual_owner_review",
  "checks": [
    {"id": "browser_console_errors", "status": "passed", "evidence": "…"}
  ],
  "screenshots": []
}
```

The six website browser check IDs remain the existing allow-list. Screenshot metadata remains unsupported unless verified image bytes are implemented. The three binding fields and `observation_source` are required. The binding must match the authenticated job's current immutable specification binding and server-verified package digest before any QA-report mutation. `observation_source` is an owner-claimed enum: `sandboxed_data_preview`, `generated_application_chromium`, or `manual_owner_review`; the first two require browser-check IDs, while the manual value requires only the manual-review check.

### Success

`200` with the updated owner-scoped job and its QA report. Review metadata is persisted inside that job's `qa_report_json` and includes the job ID, revision ID/hash, package SHA-256, acceptance hash, and timestamp.

## `GET /api/v1/workspace/factory/jobs/{job_id}/browser-qa`

Reads the persisted browser observations for the authenticated owner. It rechecks the owner-scoped job, exact specification binding, QA-report consistency, and current verified package digest before returning evidence.

### Success

No evidence has been recorded:

```json
{"ok": true, "data": {"evidence": null}, "error": null}
```

Evidence exists:

```json
{
  "ok": true,
  "data": {
    "evidence": {
      "job_id": "…",
      "specification_revision_id": "…",
      "specification_revision_hash": "…64 hex…",
      "package_sha256": "…64 hex…",
      "acceptance_hash": "…64 hex…",
      "checks": [
        {"id": "browser_console_errors", "status": "passed", "evidence": "…"}
      ],
      "browser_review": {
        "job_id": "…",
        "specification_revision_id": "…",
        "specification_revision_hash": "…64 hex…",
        "package_sha256": "…64 hex…",
        "acceptance_hash": "…64 hex…",
        "observation_source": "generated_application_chromium",
        "evidence_note": "Owner-claimed observation source; the server validates exact binding but does not independently verify browser provenance.",
        "recorded_at": 0
      }
    }
  },
  "error": null
}
```

The returned checks are server-normalized persisted observations, not proof by themselves that a real browser was run. `browser_review.observation_source` is an owner claim; the server verifies authentication, owner/job binding, approved revision ID/hash, QA-report consistency, and current package SHA-256 but does not independently verify Chromium execution or observation provenance. The surrounding metadata identifies the exact artifact context.

## Status and security

- `200`: authenticated owner read or successful write; a GET with no saved observations returns `evidence: null`.
- `400`: missing/malformed/stale request binding, invalid checks, package verification failure, or stale/unbound persisted evidence.
- `401`: invalid or missing session, as enforced by the local server.
- `404 not_found`: the job is missing or not owned by the authenticated caller; the response does not reveal which.

No route accepts `owner_id`. A mismatched digest or revision is refused before observations are attached. The GET route refuses rather than returns evidence if the persisted job/revision/package context no longer matches.
