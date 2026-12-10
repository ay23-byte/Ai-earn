# Isolated AI Development Engine

The development engine gives an authenticated account a private project workspace and a bounded build queue. It is the only mounted executable AI-tool adapter in this build; generic business-data tools remain preview/consent-only, and chat cannot dispatch tools. Development operations are explicitly submitted through an authenticated API, validated against fixed schemas, owner-scoped, idempotent, time-bounded, and recorded in the v35 `ai_tool_executions` ledger. Deletes and proposed repairs need a separate, explicitly confirmed human decision bound to the stored change set and workspace revision.

## Security boundaries

- Tenant and actor IDs are derived from the authenticated server session. They are not accepted from model-generated tool arguments.
- Workspaces and the metadata database are separate from application/business data. The workspace root must be an absolute, private path; the metadata DB must be outside it.
- Build profiles are fixed (Python compile, Ruff lint, and unit tests). Arbitrary commands, shells, deployments, network calls, and financial/business actions are not exposed.
- The separate worker must run as a non-root POSIX user and use its own rootless Docker Unix socket. Each job gets one disposable read-only workspace mount, no network, a fixed non-root container UID, dropped capabilities, no-new-privileges, and bounded CPU, memory, process count, output, and time.
- Host/provider environment variables and the Docker socket are not mounted into build containers. A workspace copy is retained if the worker cannot verify that its container has stopped; a later worker pass retries cleanup.
- Do not point the engine at a user's home directory, application checkout, production database, or a shared Docker daemon.

## Configure the API and worker

The API creates the engine only when both workspace and metadata paths are configured. The worker requires both paths plus an immutable image reference and a dedicated rootless Docker socket.

Set these values in a protected environment file (the example is `ai_earn/development_engine/ai-earn-dev-worker.env.example`):

```text
AI_EARN_DEV_WORKSPACE_ROOT=/var/lib/ai-earn-dev/workspaces
AI_EARN_DEV_STATE_DB=/var/lib/ai-earn-dev/development.sqlite3
AI_EARN_DEV_DOCKER_HOST=unix:///run/user/<worker-uid>/docker.sock
AI_EARN_DEV_SANDBOX_IMAGE=<private-repository>/ai-earn-dev-sandbox@sha256:<64-hex-manifest-digest>
AI_EARN_DEV_POLL_SECONDS=1
```

Create the directories for the dedicated worker account and keep the environment file readable only by the service administrator/worker. The DB path must not be inside the workspace root. The rootless Docker socket must be owned by the worker and live below `/run/user/<worker-uid>`; the runner rejects other socket locations and mutable image tags. The systemd unit template is `ai_earn/development_engine/ai-earn-dev-worker.service`.

## Build and provision the sandbox image

Build on a trusted builder using a reviewed Python base image pinned by its full SHA-256 digest. The Dockerfile rejects a base reference that is not digest-pinned:

```sh
docker build \
  --file ai_earn/development_engine/Dockerfile.sandbox \
  --build-arg 'PYTHON_BASE_IMAGE=<registry>/python:3.12-slim@sha256:<verified-base-digest>' \
  --tag ai-earn-dev-sandbox:reviewed .
```

Scan and publish the resulting image to the private registry, then pull it using the worker's rootless daemon. Configure `AI_EARN_DEV_SANDBOX_IMAGE` with the registry's exact immutable manifest-digest reference (not a tag). The runner uses `--pull=never`, so it executes only the already-present image and will not pull an image during a build job. Record the base and final image digests in the deployment change record.

## API routes

All routes require the existing authenticated AI-workspace session and its normal CSRF protections for writes:

- `GET /api/v1/ai/development/tools` — report whether the engine is configured and list the fixed tool schemas.
- `POST /api/v1/ai/development/tools` — explicitly dispatch one allow-listed operation. Tenant/actor identity is bound server-side; extra fields are rejected. Supply an `Idempotency-Key` header or `operation_key` in the body (8–128 characters); if both are present they must match.
- `GET /api/v1/ai/executions?limit=1..100` — list owner-scoped executions without full arguments; `GET /api/v1/ai/executions/{id}` returns that owner's detail.
- `POST /api/v1/ai/executions/{id}/cancel` — request best-effort cancellation of an active dispatch/build, with its own idempotency key.
- `GET /api/v1/ai/development/proposals` and `GET /api/v1/ai/development/proposals/{id}` — list or inspect tenant-owned deletion/repair proposals.
- `POST /api/v1/ai/development/proposals/{id}/decision` — approve, reject, or revoke with `{"decision":"approved|rejected|revoked","confirmed":true}` and an idempotency key. The actor is the authenticated human session, not request data.

The v35 state-store ledger records the canonical request hash, result/error, status, timeout, cancellation state, and audit. Same-key/same-request retries replay the existing record; same-key/different-request calls conflict. An in-flight duplicate does not start another adapter call. A timeout is an uncertain outcome and is not automatically retried; inspect the workspace/build before another attempt. The worker and its sandbox-image/daemon configuration are separate and must be independently deployed; a queued build does not run unless a worker is active.

Proposal approvals do not publish or deploy code. An approved repair applies only the stored, revision-bound workspace changes and queues a fresh isolated build. Normal business-tool approvals remain consent records only. The separate development metadata database and workspace are not covered by the main state DB's normal export, backup, or account-deletion flow; protect and handle those paths separately.

## Limits and operational checks

Default limits cap a command at 120 seconds, a job at 300 seconds, memory at 512 MiB, CPU at one core, PIDs at 128, output at 64 KiB, workspace size at 10 MiB, and each file at 1 MiB. The implementation applies hard upper bounds even if an operator supplies lower limits. The development engine uses its own SQLite metadata store and does not add a product-state schema migration.

Before enabling the API configuration, verify the worker account, rootless daemon/socket permissions, private image digest, storage permissions, service shutdown/recovery, and cleanup of cancelled/orphaned jobs in the target deployment. Unit and static tests validate policy construction and lifecycle logic; they are not a substitute for a real rootless-Docker integration test.
