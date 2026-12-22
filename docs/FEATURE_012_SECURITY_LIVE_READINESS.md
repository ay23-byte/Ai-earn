# Feature 012 — Security & Live Provider Readiness

**Current evidence:** main `695c7d2ad14b4ed7d68c5d068cc906fa31b0b880`; PR #155 merged from tested head `6d67c02085bb90897f5c935a947b85b07a30a46c`.

## Current gate summary

| Gate | Status | Evidence / boundary |
|---|---|---|
| Deterministic generation/build/isolated preview | **PASSED — FIXTURE ONLY** | Authenticated real Chromium journey used a deterministic in-process provider; persisted artifacts and ready state were read after restart, scripts were blocked and no external requests occurred. This is not live-provider evidence. |
| PR #155 security fixes | **MERGED / EXACT-HEAD CI PASSED** | PR Python run [50857236859](https://github.com/ay23-byte/Ai-earn/actions/runs/50857236859) passed all six jobs, including PostgreSQL 16/RLS, cap proof, Linux/Windows Python 3.11/3.13 and Cloud API/S3/Worker. Cloud/Staging run [50857236853](https://github.com/ay23-byte/Ai-earn/actions/runs/50857236853) passed Docker build and Compose smoke. |
| Post-merge main CI | **PASSED** | Python [50975987384](https://github.com/ay23-byte/Ai-earn/actions/runs/50975987384) passed six jobs; Cloud/Staging [50975987408](https://github.com/ay23-byte/Ai-earn/actions/runs/50975987408) passed container build and smoke. No live provider is called by these tests. |
| Independent post-merge audit | **FOLLOW-UP FIXES IN CANDIDATE; CI PENDING** | See [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md): completed-response replay, automatic staging deploy-hook condition, and duplicate JSON keys have focused candidate fixes. |
| Ollama runtime/model | **NOT CONFIGURED / NOT PROBED** | Relevant process env vars are unset; root `.env`, `.env.local`, `.env.production` absent. No endpoint/model-list request. The `llama3.1` code fallback is not installation or compatibility evidence. |
| Live-provider acceptance | **PENDING OWNER AUTHORIZATION** | No provider call, model download or paid request. Fixture evidence remains separate. |
| Production/commercial readiness | **PENDING** | Real-provider generation, exact-artifact browser QA, complete owner review, and operational sign-off are outstanding. |

## Security controls reviewed

- Exact consent binds owner, generation, approved revision ID/hash, configured provider/model/mode, provider configuration digest and disclosure version/digest. Readiness is authenticated and reports that it made no provider probe.
- PostgreSQL provider-call starts serialize on the generation row before checking the distinct call count; the ceiling remains 12. Consent revocation is ordered against each durable start marker using the grant row lock. An already admitted/in-flight request cannot be recalled.
- Ollama and OpenAI-compatible transport failures that may occur after dispatch are recorded as `outcome_unknown`; interrupted starts consume budget and are not resent on recovery. A second gap for completed response-before-attempt recovery has been identified and a no-resend fix is under review.
- Provider events store hashes, bounded usage and sanitized error codes rather than raw prompts, responses, credentials or raw exception strings. These application records are not cryptographically signed or tamper-evident against a privileged database operator.
- Generated apps are path/import/size/secret validated and executed only in the existing Linux network-disabled sandbox. Preview uses an isolated network namespace, restrictive script-blocking CSP, private materialized artifacts, and owner-scoped access. If isolation is unavailable, execution remains unverified.
- Main merge CI reported success for the staging deploy-hook job. The workflow had an automatic main-push condition; available tooling could not establish whether a remote webhook was sent. The audit candidate changes it to explicit manual dispatch. The owner should check staging deployment history; this report does not assert deployment occurred or did not occur.

## Current readiness decision

Feature 012 remains `PARTIALLY_IMPLEMENTED`. The independent report documents findings, exact files/functions, reproduction, fixes, local test counts, CI gaps, Ollama setup, runtime topology, bounded digital-services website scenario, owner commands and acceptance criteria. No endpoint probe, provider generation, model download, paid request, deployment, publishing, payment, customer contact or merge was performed by this audit. The live run remains deferred pending explicit owner authorization.

See [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md) for the complete evidence-based audit and prepared first-provider plan, and [`FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`](FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md) for fixture acceptance details.
