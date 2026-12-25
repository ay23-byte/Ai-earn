# Completion Ledger — Ai-earn

**Status vocabulary:** `IMPLEMENTED_AND_VERIFIED` · `IMPLEMENTED_NOT_END_TO_END_VERIFIED` · `PARTIALLY_IMPLEMENTED` · `SIMULATED` · `MANUAL` · `BLOCKED` · `NOT_IMPLEMENTED`

A row may only be marked `IMPLEMENTED_AND_VERIFIED` when its acceptance criterion
has been **demonstrated against merged code**, with the evidence named. A passing
unit test whose subject is a stub is not verification.

## Current security checkpoint — a replaced Ollama model cannot forward text (2026-12-24)

- **Base:** `main` at `57a5850b51fb10fe7b01a3f40ea24de28a5ca6a0`, the merge of PR #161 (merged 2026-12-24T17:44:53Z). PR #161 head CI succeeded: Python runs [`51608487292`](https://github.com/ay23-byte/Ai-earn/actions/runs/51608487292) and [`51608478126`](https://github.com/ay23-byte/Ai-earn/actions/runs/51608478126), Cloud Staging runs [`51608487438`](https://github.com/ay23-byte/Ai-earn/actions/runs/51608487438) and [`51608478329`](https://github.com/ay23-byte/Ai-earn/actions/runs/51608478329). The fix below is PR #162, a candidate until it is merged. Its CI runs are in that pull request.
- **Issue:** the app asked Ollama where a model runs, and then sent the text in a second request that named only the model. Anything that replaced the model in between turned the second request into a cloud request.
- **Was it exploitable?** Yes, in a short window, if Ollama's cloud features were on, which is the default. Any program or user that can reach Ollama's port can replace a model, because the API needs no login. An ordinary `ollama` command could also do it by accident. Sign-in was not needed: Ollama sends the whole request to ollama.com before it learns whether the user is signed in. The older notes below that say "signed-in Ollama" understate this. No real occurrence is known.
- **Reproduced:** with a stand-in for Ollama, chat, specification draft and fit proposal each forwarded the full text on the merged code.
- **Fix:** Ollama must report that its cloud features are off, and the request that carries the text is marked local-only (`name:tag:local`). Ollama applies that marker inside the same request. An application lock could not do this, because other programs talk to Ollama directly. Details: [Local-only boundary](AI_ASSISTANT.md#local-only-boundary).
- **Also fixed:** the availability check gave Ollama one second to answer, so chat could call a busy local service "unavailable". The limit is now five seconds. This is the likely cause of the one failed job in the CI run on `main` after PR #161, Python run [`51637149875`](https://github.com/ay23-byte/Ai-earn/actions/runs/51637149875): a browser test on Linux 3.13 did not get its chat answer. The other five jobs passed. The job log is not conclusive.
- **Behaviour change:** `OLLAMA_NO_CLOUD=1` (or the matching `server.json` setting) and Ollama 0.18.0 or later are now **required**. Without them the app refuses to send text. They were only recommended before.

Approaches compared:

| Approach | Finding |
|---|---|
| A. Checks in the app only | Cannot close the gap, whatever is compared, if the text goes in a later unmarked request. Pinning a model digest is possible in current Ollama, but adds nothing to locality over the marker |
| B. A dedicated Ollama service with cloud off | Strong while that process runs. Alone, it depends on nobody restarting it differently. It needs no new code or provider, so it is now a requirement |
| C. The operator confirms the setting | Not enforceable by itself. The app now reads it from Ollama instead of asking a person |
| **D. Chosen: B, read by the app, plus Ollama's own local-only marker on the request** | Two independent refusals inside Ollama. Neither relies on the app's earlier check still being true |

| Protection | Classification | Boundary |
|---|---|---|
| No text is sent unless Ollama reports cloud off and the model as local-only | `IMPLEMENTED_AND_VERIFIED` once merged | Decided in this app from Ollama's answers |
| A model or service changed after the checks does not forward text | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | Ollama enforces it. In the source of eight releases from 0.18.0 to 0.40.25, the refusal comes before any forwarding code. Tested with a stand-in. No real Ollama was contacted |
| Requests keep one owner's setting from check to send | `IMPLEMENTED_AND_VERIFIED` once merged | Tested with a setting changed in the middle of a request |
| The service at the address is a genuine Ollama | `NOT_IMPLEMENTED` | Assumed. The app cannot prove it |

## Previous security checkpoint — each dashboard request keeps its own AI provider (2026-12-24, merged as PR #161)

- **Base:** `main` at `fb92e727b253b45247efc8800dedabe243e92a3a`, the merge of PR #160 (merged 2026-12-24T14:01:37Z). PR #160 head CI succeeded: Python runs [`51571008325`](https://github.com/ay23-byte/Ai-earn/actions/runs/51571008325) and [`51571000847`](https://github.com/ay23-byte/Ai-earn/actions/runs/51571000847), Cloud Staging runs [`51571008302`](https://github.com/ay23-byte/Ai-earn/actions/runs/51571008302) and [`51571000849`](https://github.com/ay23-byte/Ai-earn/actions/runs/51571000849). Merged as PR #161.
- **Issue:** PR #160 checks the model, but not which owner's settings were in use. `AIWorkspaceAPI` kept one assistant and replaced it on every request, and the local dashboard server handles requests in parallel. If a second signed-in owner's request arrived at the wrong moment, the first owner's text went to the second owner's provider.
- **Reach:** the dashboard and its settings API can save only the built-in stub or Ollama, so through them the text could reach another owner's local model or the stub. The test reproduced a send to an external-style provider, but that needs a setting saved outside the dashboard and `AI_EARN_LIVE_AI_APPROVED=1`. No real occurrence is known.
- **Fix:** the assistant is now held per request thread in `ai_earn/ai_api.py`. This covers chat, specification drafts and AI fit proposals. There is still one provider path and one locality rule.
- **Also fixed:** when the local model was missing or did not answer the check, a draft said "no structured specification". It now says that the text was not sent and that Ollama and the model need checking. Error text from the service is not repeated.
- **Tests:** five added to `tests/test_ollama_locality.py`, now 21. Two of the five fail on the merged code: the two-owner test and the unavailable-model test. The other three confirm existing behaviour: no prompt or key in errors, eight remote or lookalike addresses refused, and no connection from features without a provider setting.

| Protection | Classification | Boundary |
|---|---|---|
| A concurrent request cannot change another owner's provider | `IMPLEMENTED_AND_VERIFIED` | Two owners, real threads, the real API object and loopback fixtures |
| Remote and lookalike addresses refused when saved and again when used | `IMPLEMENTED_AND_VERIFIED` | Decided in this app before any connection |

## Previous security checkpoint — local Ollama models must really be local (2026-12-24, merged as PR #160)

Its claim that text goes to no other destination did not cover two owners at once. The checkpoint above corrects that.

- **Base:** `main` at `37f574e2d00a49cce5c4d9af0a149165cc950158`, the merge of PR #159 (merged 2026-12-24T10:09:28Z). Merged as PR #160.
- **Issue:** a signed-in Ollama forwards cloud models to ollama.com, even when it is called on `127.0.0.1`. The dashboard writing assistant called its Ollama model "on this computer", but checked only the address. It accepted cloud models and ignored a reported remote host.
- **`OLLAMA_NO_CLOUD=1` was never enforced by this app.** Ollama reads it, and this app cannot see how the service was started. PR #162 later made it a requirement that the app reads from Ollama.
- **Affected paths:** assistant chat, specification drafts, AI fit proposals and the local agent's `ollama_inference` job. Product Factory already refused two name endings, but an alias could still send one prompt out.
- **Fix:** one server-side rule in `ai_earn/ollama_locality.py`, applied by every Ollama caller:
  1. A cloud or malformed name is refused with no request.
  2. Ollama is asked about the model by name only (`/api/show`). A remote model, or anything short of local weights, is refused before the prompt is sent.
  3. An answer that reports a remote host is discarded.
- **Also fixed:** a refused draft was described as "no structured specification". The API, chat and draft provenance now give the real reason. A cloud model saved earlier is refused, and the owner can still open the settings and replace it.

| Protection | Classification | Boundary |
|---|---|---|
| Cloud and malformed names refused before any request | `IMPLEMENTED_AND_VERIFIED` | Decided in this app, so no Ollama is needed to prove it |
| Alias of a cloud model refused before the prompt is sent | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | Proven with a loopback stand-in built from Ollama's published source. No real Ollama was contacted |
| No redirect, proxy, retry or other destination after an error | `IMPLEMENTED_AND_VERIFIED` | Redirects, proxy settings and HTTP errors are tested over real loopback sockets |
| Dashboard and API explain the refusal | `IMPLEMENTED_AND_VERIFIED` | Real Chromium against the real local server, with the stand-in |

- **Tests:** `tests/test_ollama_locality.py`, 16 tests. Twelve of them fail on the code before this fix; the other four test the new name rules directly.
- **Limits:** the app trusts what the Ollama service reports. A modified service, or another program on that port, could lie. A model replaced between the check and the prompt was caught only after sending; PR #162 closes that.

## Historical Feature 012 checkpoint — PR #158 merged, live run not performed (2026-12-24)

PR #159 later recorded this checkpoint. Its two rows about Ollama aliases and the dashboard assistant are superseded by the checkpoint above.

- **No live-provider acceptance has occurred.** Feature 012 stays `PARTIALLY_IMPLEMENTED`. Merged code and passing CI do not change that.
- **Main:** `184ec0747780cfc9a6d1caef4f54b863d0a07d74`, the merge of PR #158 (head `8f5be04fe133c0343ba7ba054724eebaa095d7f7`, merged 2026-12-24T03:03:28Z).
- **PR head CI:** Python runs `51395396241` and `51395390923`, Cloud Staging runs `51395396142` and `51395390901`, all successful.
- **Post-merge CI on that exact commit:** Python run `51496924492` succeeded on 2026-12-24 at 05:44 UTC, first attempt, 6/6 jobs: Linux 3.11 (`159145944293`), Linux 3.13 (`159145944807`), Windows 3.11 (`159145944499`), Windows 3.13 (`159145944470`), Cloud API/S3/Worker (`159145944609`) and PostgreSQL 16/RLS (`159145944776`). Cloud Staging run `51496924503` succeeded: non-root image and dependency audit `159145943653` and Compose smoke test `159146270208` passed. Its deploy hook `159146918764` was skipped because it needs a manual dispatch, so nothing was deployed. No job failed or was cancelled.
- **Audited in the merged code and tests:**

| Protection | Classification | Boundary |
|---|---|---|
| `prepare-scenario` cannot contact the saved writing assistant | `IMPLEMENTED_AND_VERIFIED` | The assistant is detached while the draft is created. The test counts requests for an Ollama and an OpenAI-compatible setting |
| Product Factory refuses Ollama `:cloud` and `-cloud` models | `IMPLEMENTED_AND_VERIFIED` | Decided from the model name before sign-in |
| An answer reporting a remote host stops the run | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | Proven with a loopback stand-in: one call, then `failed`. An alias can still send that one prompt out, so `OLLAMA_NO_CLOUD=1` is required |
| Time limit is explicit and shown | `IMPLEMENTED_AND_VERIFIED` | The acceptance command only. It is on the disclosure screen and in the consented configuration hash, but not in the consent text itself. A run started from the dashboard still defaults to 30 seconds |
| Owner approval and disclosure binding | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | No owner has read and authorized a real disclosure |
| Artifact lineage, repair, preview and browser checks | `IMPLEMENTED_NOT_END_TO_END_VERIFIED` | Fixture provider only |
| The same cloud-model protection for the dashboard writing assistant | `NOT_IMPLEMENTED` | It accepts a cloud model and ignores a reported remote host, although the screen says the model is "on this computer". Set `OLLAMA_NO_CLOUD=1` until this is fixed |

- **Still open:** the ten blockers in the [production blocker register](COMMERCIAL_READINESS_AND_SIGNOFF.md#production-blocker-register-2026-12-24).
- **Setup, owner decisions and test results:** [`FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md).

## Historical Feature 012 checkpoint — PR #157 merged, first live run prepared (2026-12-23; superseded)

- **No live-provider acceptance has occurred.** Feature 012 stays `PARTIALLY_IMPLEMENTED`.
- **Main:** `2bbc3c912da0493d9adf85b794375674d40af005`, the merge of PR #157 (head `6ab5cad5df718749089d1dc84ac48e640caab3bd`).
- **CI:** Python runs `51304279643`, `51304263642` and post-merge `51310690273` passed 6/6 jobs each, including Windows, PostgreSQL/RLS and Cloud API/S3/Worker. Cloud Staging runs `51304279506`, `51304263628` and `51310690046` passed with the deploy hook skipped.
- **Runner audit:** two undisclosed ways to reach a provider were found in the merged code and fixed in the follow-up change. `prepare-scenario` could contact the saved writing assistant, and a local Ollama could forward cloud models to ollama.com. The time limit must now be set explicitly.
- **Limitations:** local SQLite, unattested provider identity and evidence the operator could alter do not block a first owner-operated run. They limit what it proves.
- **Scenario:** ready, with five owner-review placeholders. Created only in a disposable database.
- **Provider:** Local Ollama is the first candidate. It is not configured, contacted or assumed to be installed.
- **Task list:** T001–T013 and T015–T018 are done with fixture-provider evidence. T014 and T020 need the owner's authorized run; T019 is per-commit CI; T021 closes after that run.
- **Setup, owner decisions, 12-row matrix and test results:** [`FEATURE_012_LIVE_ACCEPTANCE_READINESS.md`](FEATURE_012_LIVE_ACCEPTANCE_READINESS.md).

## Historical Feature 012 checkpoint — PR #156 candidate (superseded; #156 is merged)

- **Main baseline:** fetched `origin/main` at `695c7d2ad14b4ed7d68c5d068cc906fa31b0b880`; PR #155 merged with tested head `6d67c02085bb90897f5c935a947b85b07a30a46c`. Exact-head PR Python run `50857236859` passed 6/6 jobs; Cloud/Staging run `50857236853` passed 2/2 build/smoke jobs. Post-merge main runs `50975987384` passed 6/6 Python/PostgreSQL/Cloud jobs and `50975987408` passed Docker build and Compose smoke. CI is not live-provider acceptance.
- **Current gate state:** deterministic fixture acceptance `PASSED`; consent/revocation serialization, 12-call cap, ambiguous transport handling and PostgreSQL/RLS have merged exact-head evidence; Local Ollama `NOT CONFIGURED / NOT PROBED`; live-provider acceptance `PENDING OWNER AUTHORIZATION`; commercial/production readiness `PENDING`.
- **Independent post-merge audit:** [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md) records five candidate fixes: completed-response worker replay, automatic staging deployment, duplicate-key provider JSON, external API-key rotation binding, and hidden endpoint-query semantics. Regression coverage is present. On exact candidate SHA `21df7dab33b5529383366609615a32752a663dff`, Cloud/Staging run `51016631070` passed; Python run `51016630097` passed Linux/Python 3.11, PostgreSQL 16/RLS, and Cloud API/S3/Worker gates; Linux/Python 3.13 and both Windows jobs were in progress at last check. Provider-reported model attestation, full owner/browser review, runtime/model setup and a dedicated live acceptance runner remain open.
- **Ollama:** runtime vars are unset and root runtime `.env` files are absent; no endpoint or model-list request was made. Code supports loopback-only `/api/chat` and 1,024 output tokens per call, but the default `llama3.1` tag is only a fallback—not evidence of a configured or installed model. Owner model/license/retention and shared API-worker loopback topology remain undecided.
- **Prepared business scenario:** one-page responsive digital-services business website using only owner-supplied facts, with landing/services/pricing/about/contact sections and accessible navigation; no invented testimonials/claims, external resources, data submission, payments, tracking or publication. Not run. Expected 2 provider calls; with three total build attempts, at most 4 nominal calls; absolute durable ceiling remains 12, including unknown outcomes.
- **Evidence boundary:** current local candidate run: 154 tests (148 passed, 6 skipped, 0 failed) plus deployment-staging checks 8 run (7 passed, 1 skipped, 0 failed); the six/single skips are PostgreSQL-configuration-dependent. Chromium ran against a deterministic in-process fixture and is not real-provider evidence. Exact-head candidate Cloud/Staging CI passed; PostgreSQL/RLS and Cloud API/S3/Worker Python gates passed, with Linux/Python 3.13 and both Windows jobs still running at the last status check (Linux/Python 3.11 passed). No live provider request or model download occurred. Main workflow's staging deploy-hook job succeeded on merge, but whether it sent a webhook is unverified; owner should inspect staging history. This audit did not manually deploy or merge.

## 2026-12-19 P1.2 reconciliation against merged main

**Implementation status at that date:** P1.2's product-build artifact-recovery implementation is already present in merged `main` at `fd7397acad320b0fbe870590706de9e3fb5954f0`. PR #149 merged the Product Factory lifecycle/reliability work; PR #150 is the current main merge containing the dashboard race fix. The active checkout is `arena/5ccc5ae3-ai-earn` at `898400ce1a3a1abae027ce372feca4c0b0c7ebd9`; its tree (`539569c5e58efc725b4ac7e3710f4faa9610bdcb`) exactly matches current main's tree. No worker code needs copying from PR #147, and no P1.2-specific source delta remains to isolate.

**PR #147 reconciliation:** PR #147 remains open at `8fc21b0121bcd33fddd12968206f07de5db73c51`, with stale base `01d679e27ea3b7ca13f952780785f7d46ee32045` and GitHub state `DIRTY`. Its full tree differs from current main on six paths only: `dashboard/app.js`, this ledger, `tests/test_pr7_dashboard_e2e.py`, `tests/test_product_factory_generated_job_browser_e2e.py`, `tools/browser_qa/product_factory_job_runner.py`, and `tools/browser_qa/smoke.mjs`. The worker/factory/storage implementation, P1.2 tests, and relevant specs/docs compared in the audit have no tree diff. On the residual paths, PR #147 removes the dashboard stale-refresh guard and race assertions already retained on main via #150, and removes or reverts the generated-job browser fixture/runtime corrections. Those are not unique worker-reliability changes; do not merge #147 as-is. After confirming the merged #149/#150 code path and opening a focused documentation replacement, PR #147 was closed on 2026-12-20 without merge. The documentation-only reconciliation PR is [#151](https://github.com/ay23-byte/Ai-earn/pull/151) and remains open; see GitHub for its current head and exact-SHA check status.

The merged P1.2 path includes a durable `prepared`/`accepted` artifact-effect receipt, content-address verification/read-back, write-once local/in-memory/S3 interfaces (S3 conditional create fails closed), digest conflict refusal, factory and queue lease heartbeats, lease-expiry reclaim, and fenced stale completion. The guarantee remains **at-least-once delivery**; durable receipts reconcile the product-build artifact effect and do not establish exactly-once semantics for arbitrary external providers.

| Evidence on current-main tree | Result / boundary |
|---|---|
| `python -m unittest -v tests.test_pr106_cloud_api_s3_worker tests.test_pr3_product_factory tests.test_product_lifecycle tests.test_generation_worker_dispatch tests.test_generation_durability tests.test_state_operation_integrity` | **112 tests run; 107 passed, 5 skipped, 0 failed.** The five skips are optional FastAPI/httpx tests; the crash-after-store-acceptance, lease-expiry/reclaim, stale fencing, digest conflict, concurrent duplicate, and worker/factory heartbeat regressions passed. |
| `python -m unittest discover -s tests` | **1,767 tests run; 1,714 passed, 53 skipped, 0 failed** on Python 3.11.2 (local full-suite run, 1,270.978s). Skips remain skips, not passes. |
| Ruff 0.17.5, Mypy 2.4.1 (regular and both repository strict scopes), `python -m compileall -q ai_earn tests tools`, `python -m tools.security_check`, `PYTHONPATH=. python tools/security_verification.py`, `git diff --check` | All passed; security verification **12/12**, `live_blocked=true`, `external_pentest_completed=false`. Tools were installed in `/tmp/ai-earn-p12-checks`, not the repository. |
| Exact-main Python Actions run [50586064578](https://github.com/ay23-byte/Ai-earn/actions/runs/50586064578), SHA `fd7397acad320b0fbe870590706de9e3fb5954f0` | At last poll PostgreSQL 16/RLS, Cloud API/S3/Worker, Ubuntu Python 3.11 and Ubuntu Python 3.13 jobs had passed; Windows Python 3.11 and 3.13 jobs were still running. Static-analysis, compilation, and security steps had passed in all four matrix jobs. This run is not yet an all-green exact-SHA result. |
| Exact-main staging run [50586064589](https://github.com/ay23-byte/Ai-earn/actions/runs/50586064589), same SHA | Docker non-root/dependency audit and disposable Docker Compose staging (PostgreSQL + MinIO + API + Worker) passed. The deploy-hook workflow completed, but no remote production deployment is claimed. |
| Earlier PR #147 run [50472131292](https://github.com/ay23-byte/Ai-earn/actions/runs/50472131292) and staging run [50472131324](https://github.com/ay23-byte/Ai-earn/actions/runs/50472131324) | All listed Linux/Windows, PostgreSQL/RLS, Cloud API/S3/Worker, Docker/staging checks passed on old PR head `8fc21b...`; this is corroborating evidence only, not a substitute for current-main exact-SHA CI. |

**Open evidence boundary:** deterministic crash/reclaim and duplicate-write tests use SQLite plus in-memory/fake-S3 clients. The real PostgreSQL CI integration covers queue contention, `SKIP LOCKED`, lease reclaim, and RLS; the dedicated artifact-acceptance crash injection is not a PostgreSQL test. Staging uses disposable MinIO, not AWS S3 or a live third-party provider. No live S3 conditional-write contract, arbitrary external provider idempotency, or exactly-once effect is proved. Overall P1.2 is therefore **implemented on merged main for the current product-build artifact path, but not release-approved/fully closed** pending all exact-main platform jobs and any externally required storage contract evidence. No new source implementation, branch, PR, close, merge, deployment, payment, publication, customer contact, or spending occurred in this audit.

## 2026-12-20 exact-SHA CI completion for P1.2 reconciliation

**Exact-SHA Python run for `main` at that date:** [50586064578](https://github.com/ay23-byte/Ai-earn/actions/runs/50586064578) completed `success` on `fd7397acad320b0fbe870590706de9e3fb5954f0`. All six jobs passed: PostgreSQL 16 integration/RLS, Cloud API/S3/Worker, and Python 3.11/3.13 on Ubuntu and Windows. Both Windows jobs passed, including the Python 3.13 strict Phase 3 gate. Exact-main staging [50586064589](https://github.com/ay23-byte/Ai-earn/actions/runs/50586064589) also completed `success`: Docker non-root/dependency audit and disposable PostgreSQL + MinIO + API + Worker smoke passed. Its main-only deploy hook did not perform a remote deployment.

**PR #151 exact head:** `88690e4d7f6c8b375c0817d34ff9b70a2f9f2227`. PR-event Python run [50588841780](https://github.com/ay23-byte/Ai-earn/actions/runs/50588841780) completed `success` on that exact SHA with all six jobs green, including Windows 3.11 and the Windows 3.13 strict gate. PR-event staging run [50588841875](https://github.com/ay23-byte/Ai-earn/actions/runs/50588841875) completed `success`; Docker build/security and disposable staging smoke passed. `Staging deploy hook (main only)` was skipped as intended for a PR. A duplicate push-event run [50588836180](https://github.com/ay23-byte/Ai-earn/actions/runs/50588836180) initially failed only its Python 3.13 Ubuntu `Run unit tests` step (exit 1); the same-SHA failed-job rerun completed `success`, and the run's current conclusion is `success` with all six jobs passing. The original failed attempt's annotation exposed only generic exit code 1. Its test log/artifact could not be retrieved because GitHub redirected to log/artifact hosts outside this sandbox's outbound allowlist. The root cause of that first attempt is therefore **unconfirmed**; no code/test change or skip was made. The independent PR-event Python 3.13 Ubuntu job on the same SHA also passed.

PR #151 is still **OPEN, unmerged, and `CLEAN`/mergeable** at the above head. Its complete remote diff was reviewed: exactly six documentation/spec paths (`docs/AI_PRODUCT_FACTORY_MASTER_AUDIT.md`, `docs/BACKUP_AND_RECOVERY.md`, `docs/COMPLETION_LEDGER.md`, and three `specs/002-ai-product-factory-milestone/` files); no source, dashboard, test, or browser-QA protection changes. Do not merge until owner authorization. These completed runs supersede the preceding in-progress checkpoints; they do not close remaining P1.2 external-evidence gaps: no live AWS S3 conditional-write test or arbitrary provider idempotency proof, and delivery remains at-least-once. No production deployment, payment, publication, customer contact, or spending occurred.

## 2026-12-19 stabilization follow-up — generated-job Chromium fixture and runtime fixed

This record is on active branch `arena/5ccc5ae3-ai-earn`, based on
`01d679e27ea3b7ca13f952780785f7d46ee32045`. Per the user's explicit selection, the
PR #147 candidate tree was copied onto this branch for stabilization; this is not a
PR merge. PR #148 was merged into PR #147 on `2026-12-19T09:42:29Z` at merge commit/head
`8fc21b0121bcd33fddd12968206f07de5db73c51`; PR #147 remains OPEN on `main` at that
head. Its current Docker, disposable staging, PostgreSQL 16, and Cloud API/S3/Worker
checks passed; its Python 3.11/3.13 Linux and Windows jobs were still in progress at
last inspection. The main-only deployment hook was skipped.

**Defect found and corrected without relaxing the browser acceptance assertions:**
`tests/test_product_factory_generated_job_browser_e2e.py` built a private runner config
without the `owner_username`, `other_username`, and `inject_failed_browser_case` keys
that `product_factory_job_runner.py` indexed. Those explicit values are now supplied
(`chromium_owner`, `chromium_other`, and `false`). After that correction exposed a
second integration issue, the Node browser environment's `TMPDIR` override was removed
for the trusted Chromium driver only. The generated application itself retains its
private temporary directory. This is required because the pinned `@sparticuz/chromium`
fontconfig archive is configured to load fonts from `/tmp/fonts`; directing its
extraction to the fixture's private TMPDIR caused Chromium to abort with
`SkFontMgr_FontConfigInterface::matchFamilyStyle: Not implemented` when loading the
contact page. With the package's supported `/tmp` extraction layout, the existing
browser journey passed unmodified in its navigation and six-check assertions.

Evidence on the copied candidate plus these fixes:

| Command | Result |
|---|---|
| `python -m unittest -v tests.test_product_factory_generated_job_browser_e2e` | **1 passed, no skips** with real headless Chromium and the required isolated namespace. The run captured all six browser checks, no failed/external requests, read-only generated package tree, local contact-message persistence, cross-owner GET/POST **404/404**, stale-package write **400**, and persisted evidence readback. |
| `python -m unittest -v tests.test_product_factory_generated_job_browser_e2e tests.test_product_factory_owner_build_browser_e2e tests.test_product_specification_fit_browser_e2e tests.test_product_lifecycle tests.test_pr3_product_factory tests.test_safe_http tests.test_generation_worker_dispatch` | **45 passed, no skips** (205.7 s). |
| `python -m unittest discover -s tests -v` | **1,767 tests, OK, 53 skipped** (1,576.1 s). The skips are not counted as passes. |
| `python -m compileall -q ai_earn tests tools`, `node --check tools/browser_qa/product_factory_job_chromium.mjs`, `git diff --check`, `python -m tools.security_check` | All passed. |

The browser evidence proves one deterministic, local-template `business_website` build
and owner QA write/readback, not live provider-backed idea-to-product generation. The
Product Specification UI journey records `draft_provider=local_template` and
`draft_verification=draft_unverified`; QA remains `pending_review` where gates are not
verified. The full suite did not include a live provider, marketplace, payment, or
production deployment. Ruff was unavailable locally; no local Docker/PG CLI was
available, so those gates rely on the GitHub CI evidence, not this host.

**Milestone remains NOT COMPLETE.** The current active-branch candidate has no exact-SHA
GitHub CI yet. The in-progress/passing PR #147 jobs above are tied to its separate head
`8fc21b0121bcd33fddd12968206f07de5db73c51`, not this branch's corrected tree. No PR was
merged to `main` by this work.

**Commit/push completed:** active-branch commit
`2da881054450c014f4f43f9b4caa4afdcec9a057` was pushed to
`arena/5ccc5ae3-ai-earn`. Exact-SHA workflow run `50475861816` (Python tests) and run
`50475861858` (Cloud Staging Build, Security & Smoke) were queued for that commit when
this ledger was updated. The earlier PR #147 checks do not substitute for these runs.

**Exact next unfinished task:** verify that every required job passes for the active
branch's latest pushed SHA (the first candidate run on `2da881054450c014f4f43f9b4caa4afdcec9a057`
was queued when recorded; any subsequent ledger commit also needs exact-SHA CI). Resolve
failures without weakening tests, then repeat the integrated Product Factory flow against
the final SHA. Provider-backed lifecycle generation and owner/commercial acceptance remain
separate open requirements after CI.

---

The prioritized repo-wide implementation brief is [`PROJECT_COMPLETION_PROMPT.md`](PROJECT_COMPLETION_PROMPT.md); it supplements this ledger and does not replace feature acceptance sources.

## P0.4 post-merge evidence reconciliation — session date 2026-12-11; raw GitHub observations 2026-12-18

This additive record supersedes the pre-merge PR/CI status in the checkpoint sections below; those sections remain historical snapshots. GitHub reports PR [#145](https://github.com/ay23-byte/Ai-earn/pull/145) merged at `2026-12-18T09:53:44Z` to `4baf1881798d1424c71fe21fc61f4831f6067c63` (head `8774495c47c9d22ad53db94b6091958f4fa20797`) and PR [#146](https://github.com/ay23-byte/Ai-earn/pull/146) merged at `2026-12-18T14:23:50Z` to `01d679e27ea3b7ca13f952780785f7d46ee32045` (head `53b538d364cd6bf2f027a5e077d602176691eda8`). `git ls-remote` reports remote `main=01d679e...` and the active same-name branch at `53b538d...`. These raw timestamps are later than the supplied session date; the chronology remains unresolved and is not backdated.

**P0.3 is complete for its defined schema-v39/SQLite worker-file-backup scope via merged PR #146.** Its exact-head checks passed; the final focused archive group passed 15 tests with no skips, and the Phase 5 release gate passed at schema v39 (90 state tables, 88 RLS tables, 4 auth tables, 96 required artifacts, no security offenders). This does not establish a coordinated auth/state/worker/artifact/workspace backup or a real-data restore drill. Post-merge Cloud Staging run [50314777576](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777576) completed successfully on `01d679e`; its disposable staging/restore checks and deploy-hook step succeeded, but actual remote deployment is unconfirmed. Post-merge Python run [50314777519](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777519) completed with `success` on `01d679e27ea3b7ca13f952780785f7d46ee32045` (`updatedAt=2026-12-18T16:16:07Z`); all six jobs concluded successfully. Cloud API/S3/Worker, PostgreSQL/RLS, and Ubuntu Python 3.11/3.13 passed. Windows Python 3.11 unit tests passed and its strict Phase 3 step was skipped by design; Windows Python 3.13 unit tests were skipped by design and its strict Phase 3 gate passed. Timing caveat: the JSON job records returned identical `completedAt=2026-12-18T14:43:29Z`, while `gh run watch` reported Windows durations of 1h32m17s (Python 3.11) and 1h52m10s (Python 3.13); preserve this inconsistency without inferring a corrected time. This run attests only its exact merge SHA, not the dirty local worktree or a remote deployment.

The local active checkout remains `arena/47701250-ai-earn` at `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; the latest status query counted 110 modified tracked paths, 61 untracked paths, and 0 staged. Remote `main` and branch refs are newer; no mixed-worktree CI, remote deployment, payment, publication, customer contact, or live-data restore is established here. The worker side-effect/idempotency acceptance (P1.2) remains open and is now unblocked by the successful post-merge Python run. It is the active code milestone; assume at-least-once delivery until a tested implementation proves otherwise.

- **P0.4 documentation sweep (this continuation):** Refreshed current capability/status rows and marked superseded pre-merge P0.2/P0.3 instructions as historical; reconciled the worker-backup records to distinguish the merged single-file procedure from still-open coordinated recovery; corrected the stale Product Factory browser-QA matrix rows; removed `docs/SECURITY_REVIEW.md:8` trailing whitespace. `git diff --check` and a custom UTF-8/final-newline/whitespace/local-link check across 10 Markdown documents (245 local links) passed. No code tests ran because this increment only reconciled evidence; no files were staged or committed. The successful post-merge Python run clears that gate; P1.2 is now active.

Full raw evidence and links: [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).

## P1.2 local implementation and regression evidence — session date 2026-12-11; raw test-log timestamps 2026-12-18

**Status: P1.2 has a tested local implementation increment, but is not complete against merged code and is not release-approved.** The time discrepancy is preserved: commands ran in this continuation under the supplied 2026-12-11 session date, while application log lines emitted raw 2026-12-18 timestamps.

The local build path now persists a job-scoped artifact-effect receipt (`prepared` before storage, `accepted` after read-back SHA-256 verification), uses stable file/deliverable operation keys, verifies/replays completed package receipts, and fences expired factory-job lease reclaim. Artifact stores expose atomic write-once creation: local files use exclusive creation, in-memory writes use a lock, and S3 uses conditional `If-None-Match: *`; retries read back and verify an existing object, rejecting digest conflicts. Product-build queue and factory leases heartbeat while work runs. A false fenced worker finish is reported as `lease_lost`, not as a false completion; the generation worker's separate self-settlement path is checked against its durable queue status.

Fault injection covers (1) a crash after the object store accepted the package but before the call returned, followed by lease expiry/reclaim and digest-verified reuse without another accepted write; (2) reclaim after factory completion but before worker fencing, where the stale finish returns false and the reclaimed worker verifies/replays the durable package, with exactly one file and deliverable; (3) concurrent retries that both observe an absent key but produce one accepted conditional S3 write; and (4) worker plus factory lease renewal during a deliberately delayed build. These are local fake-store/SQLite tests, not live S3 behavior.

Final selected local checks on the dirty working tree:

| Command group | Result |
|---|---|
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr106_cloud_api_s3_worker` | **17 run: 12 passed, 5 skipped, 0 failed**; skips require optional FastAPI/httpx. |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory tests.test_product_lifecycle` | **27 passed, no skips, 0 failed.** |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr104_storage_abstraction tests.test_generation_worker_dispatch tests.test_generation_durability tests.test_state_operation_integrity` | **78 passed, no skips, 0 failed.** |
| `PYTHONPATH=. python3 -m unittest -v tests.test_pr105_postgres_persistence tests.test_pr121_e2e_journeys_and_schema_parity` | **15 run: 11 passed, 4 skipped, 0 failed**; three require disposable PostgreSQL DSNs, one requires optional FastAPI/httpx. |
| `python3 tools/security_check.py` and `PYTHONPATH=. python3 tools/security_verification.py` | Security scan passed; verification **12/12**, `live_blocked=true`, `external_pentest_completed=false`. |
| `python3 -m compileall -q` on the six touched Python source/test files; `git diff --check`; Ruff 0.17.5 on the same six files | All passed. Ruff was installed into `/tmp/ai-earn-p12-ruff`, not the repository. |

Combined selected-suite total: **137 tests; 128 passed, 9 skipped, 0 failed.** This is not a full repository test discovery, exact-SHA CI, live PostgreSQL service run, live S3 contract test, external pentest, or release attestation. No marketplace publishing, payment, deployment, customer contact, or live provider action occurred.

After the P1.2 ledger entry and active-prompt status refresh, documentation validation passed for these two Markdown files: UTF-8 decoding, final newlines, no trailing whitespace, 59 local links resolved, and `git diff --check` clean. This is documentation validation only.

The active branch remains `arena/47701250-ai-earn` at `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`. The worktree is still mixed (110 modified tracked paths, 61 untracked `git status` entries representing 187 untracked files, 0 staged); the P1.2 files themselves contain broader concurrent work. A safe focused candidate has **not** been isolated, so no PR was prepared. No staging, commit, push, PR, or merge occurred. Keep P1.2 open until candidate isolation and the appropriate exact-candidate checks are established.

### P1.2 GitHub and branch-status recheck — session date 2026-12-11; raw GitHub observations 2026-12-18

`git ls-remote origin refs/heads/main refs/heads/arena/47701250-ai-earn` returned `main=01d679e27ea3b7ca13f952780785f7d46ee32045` and remote same-name branch `53b538d364cd6bf2f027a5e077d602176691eda8`. Local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` is 68 commits behind `origin/main` and 67 behind the same-name remote branch after fetching full history; that fetch did not modify the worktree. `gh pr list --state open` returned no open PRs; PRs #145 and #146 are merged. Main's exact-SHA Python run [50314777519](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777519) and Cloud Staging run [50314777576](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777576) both remain successful on `01d679e...`. The latest remote-branch Python run `50276496169` and Cloud Staging run `50276496316` are also successful on `53b538d...`; none tests this local worktree. On this continuation, the same refs, no-open-PR state, and remote CI conclusions were rechecked. No source/test files changed, so the prior 137-test local run remains the latest local code evidence and was not repeated.

No PR was opened: the six P1.2 source/test files contain broad overlapping work (1,232 additions and 117 deletions relative to `origin/main`), the worktree has 110 modified tracked paths and 187 untracked files, and the active local branch is substantially behind the remote. Under the no-rebase/no-mixed-commit boundary, a safe focused candidate and exact-SHA CI have not been established. P1.2 remains the active milestone; no implementation priority was changed.

After this status reconciliation, documentation validation passed for [`COMPLETION_LEDGER.md`](COMPLETION_LEDGER.md), [`PROJECT_COMPLETION_PROMPT.md`](PROJECT_COMPLETION_PROMPT.md), and [`AI_PRODUCT_FACTORY_MASTER_AUDIT.md`](AI_PRODUCT_FACTORY_MASTER_AUDIT.md): UTF-8, final newlines, no trailing whitespace, 213 local links resolved, and `git diff --check` clean.

### P1.2 broad candidate validation — session date 2026-12-11; raw test-log timestamps 2026-12-18

The user explicitly authorized a one-time broad candidate from all current local worktree changes and syncing this active branch with `main`; this supersedes the earlier no-mixed-candidate hold for this operation only. No PR merge or live action is authorized. Candidate content is based on `origin/main=01d679e27ea3b7ca13f952780785f7d46ee32045` overlaid with the current worktree. All 607 tracked `origin/main` paths were present in the checkout. The initial candidate tree changed 148 paths (53 added, 95 modified, no deletions), with 16,387 insertions and 673 deletions. After `git diff --check` identified two whitespace-only issues, those were corrected; the final code-candidate tree differed only by removing trailing whitespace in `ai_earn/product_lifecycle.py` and an extra blank EOF line in `specs/004-ai-product-creation-engine/tasks.md`.

Checks on the broad candidate:

| Check | Result |
|---|---|
| `PYTHONPATH=. python3 -m unittest discover -s tests` on the pre-cleanup candidate archive | **1,765 run, 1,706 passed, 59 skipped, 0 failed.** The non-verbose invocation did not capture individual skip reasons. |
| `PYTHONPATH=. python3 -m unittest tests.test_product_lifecycle` on the final whitespace-cleaned candidate archive | **17 passed, no skips, 0 failures.** |
| Ruff 0.17.5 on all 53 changed Python files | Passed. |
| `python3 -m compileall -q ai_earn tools tests` | Passed. |
| `python3 tools/security_check.py` | Passed. |
| `PYTHONPATH=. python3 tools/security_verification.py` | **12/12**, `live_blocked=true`, `external_pentest_completed=false`. |
| `git diff --check` against `origin/main` | Passed after the two whitespace-only fixes. |
| Changed-document validation | 80 Markdown files; 363 relative links resolved; UTF-8, final newlines, and link checks passed. Historical Markdown hard-break whitespace is preserved; added-line whitespace is covered by `git diff --check`. |

The initial full-suite result above was on an archive without Git metadata and before two whitespace-only cleanups; it is local candidate evidence, not exact-commit CI. No live S3 contract test, real PostgreSQL service run, external pentest, launch sign-off, or release approval is claimed.

### Three-way merge preflight and final broad candidate — session date 2026-12-11; raw test-log timestamps 2026-12-18

After fetching full history, `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` was an ancestor of `origin/main=01d679e27ea3b7ca13f952780785f7d46ee32045`; the remote same-name branch `53b538d364cd6bf2f027a5e077d602176691eda8` was also an ancestor of main. A temporary snapshot of all addable local worktree paths captured 297 paths (110 modified tracked, 187 untracked). `git merge-tree` preflight against `origin/main` found 32 conflicted paths. The proposed resolution preserves the current local-worktree version at those conflict paths and uses Git's three-way auto-merge result for the remaining paths; this avoids overwriting owner work and is recorded here so the merge resolution is reviewable.

The auto-merged `tools/phase5_release_gate.py` combined local and main artifact inventories but repeated 12 overlapping paths. The first merged-candidate full-suite run caught the integration issue: one failure in `test_evaluate_phase5_closure_passes_on_repo` (stale expected count 113 vs merged list length 133), while the other tests passed. The candidate was corrected by deduplicating the combined required-artifact tuple to **121 unique paths** and updating `tests/test_pr110_phase5_closure.py` to compare the report total to the tuple length, assert uniqueness, and require the v37–v39/worker-backup/PostgreSQL inventory paths. The focused `tests.test_pr110_phase5_closure` suite then passed **4 tests, no skips**.

The tested code/test tree is `439fae0388d6e71a09a6ec7098b2a906e787efc2` (660 tracked paths; 148 changed vs `origin/main`: 53 added, 95 modified, no deletions; +16,422/−665). The subsequent edits in this ledger and the AI Product Factory master audit are documentation-only. Exact local validation on an archive of the code/test tree:

| Check | Result |
|---|---|
| `PYTHONPATH=. python3 -m unittest discover -s tests` | **1,765 run, 1,706 passed, 59 skipped, 0 failed** (1,238.390 seconds). Individual skip reasons were not retained in the non-verbose log. |
| `PYTHONPATH=. python3 -m unittest tests.test_pr110_phase5_closure` | **4 passed, no skips.** |
| Ruff 0.17.5 on all 53 changed Python files | Passed. |
| `python3 -m compileall -q ai_earn tools tests` | Passed. |
| `python3 tools/security_check.py` | Passed. |
| `PYTHONPATH=. python3 tools/security_verification.py` | **12/12**, `live_blocked=true`, `external_pentest_completed=false`. |
| `git diff --check origin/main <tree>` | Passed. |
| Changed-document validation | 80 Markdown files; 364 relative links resolved; UTF-8 and final newlines passed. |

The merge was completed on the active branch. Snapshot commit `5e32bb16064a0442615560ef1ff6a1eb3c930553` preserves the local worktree; merge commit `8579935935a5c036fb52e0e041f820e65f89117d` has parents `5e32bb1` and `origin/main=01d679e27ea3b7ca13f952780785f7d46ee32045`, with tree `ca350add3faacb00c94429d7b8ec710b8359e675`. The remote active branch was advanced fast-forward from `53b538d364cd6bf2f027a5e077d602176691eda8`. GitHub PR [#147](https://github.com/ay23-byte/Ai-earn/pull/147) was opened against `main` (raw API timestamp `2026-12-18T19:36:58Z`), remains open/non-draft, and has not been merged. Initial push run `50373185072` and PR run `50373229219` on head `8579935` reported Windows static-analysis failures; both also reported a Cloud API/S3/Worker suite failure. PostgreSQL/RLS passed on both; the PR Cloud Staging run `50373229260` and push Cloud Staging run `50373184997` passed their disposable checks (main-only deploy hook skipped). The Windows jobs failed before unit tests. Direct Actions logs were redirected to Azure Blob and returned EOF; annotations were generic.

Local diagnosis identified two candidate causes and they were corrected in follow-up commit `3d27fe5774f1990c9019bc4d03d670d313514d31`, pushed fast-forward to the same branch. `ai_earn/worker/cloud_worker.py` again uses the upstream `_current_euid()` compatibility helper (with a fail-closed `None` check) rather than direct `os.geteuid()`, which local Windows-platform Mypy checking had flagged. `tests/test_pr118_cloud_rate_limit_and_ops_hardening.py` now supplies the exact revision/hash/package binding and a data-only observation source when asserting an authenticated request to a nonexistent browser-QA job; before the fixture update it failed with the intended 400 missing-binding validation rather than reaching the intended 404 not-found check.

After those fixes, the exact 15-module Cloud API/S3/Worker CI command was reproduced locally with optional `requirements-cloud.txt` installed only under `/tmp`: **110 tests, 109 passed, 1 skipped, 0 failures** (Python 3.11). The focused worker/storage group passed **31 tests, 5 skipped**; the isolated PR #106 cloud suite passed **17/17 with no skips**. Full Ruff passed; Mypy default passed (247 files), strict groups passed (61 files and 30 files with a Win32-target check for the worker group), compilation and `git diff --check` passed. These do not replace exact Windows/3.13 CI. On the new head `3d27fe5`, the latest PR checks were pending at the last query (Python 3.11/3.13 Ubuntu and Windows, Cloud API/S3/Worker, PostgreSQL/RLS, and Docker build/audit). The 1,765-test full-suite result (59 skipped) was on the prior code/test tree before these two narrow fixes; the latest 110-test Cloud suite and 31-test worker/storage group are post-fix. PR #147 remains open and unmerged. Live S3/PostgreSQL service acceptance, external/human gates, and release approval remain open. No live publishing or other irreversible operation occurred.

---

## Inherited baseline claim — 2026-12-14, `main` @ `17163c5` (future-dated; not current evidence)

> Retained as a repository-supplied audit record, not endorsed as an as-of-date baseline: 2026-12-14 is after this session's supplied date, 2026-12-11, and the fetched remote `main` is now reported at a different SHA. Its counts and merge history below require exact-SHA/chronology reconciliation before reuse.

Claimed merged history: PR #142 (`403a4f8`, Phases A–D) → PR #143 (`17163c5`, Phases E–H).
Schema v38, 38 migrations, 70,372 lines under `ai_earn/`, 132 test modules.

### Measured baseline (this audit, on `17163c5`)

| Gate | Result |
|---|---|
| Full test suite | `Ran 1666` → **OK (skipped=53)**, 0 failures (902 s) |
| A1–A9 acceptance (`ai_earn.generation.accept`) | **9/9 passed**, exit 0 |
| ruff (`ai_earn tests tools`) | clean |
| mypy default | clean, 240 files |
| `security_check` | pass |
| `security_verification` | ok=True, 12/12, `live_blocked=True` |
| Post-merge CI (run `49216789392`) | 6 jobs success, **PostgreSQL gate FAILURE** |

---

## Pre-merge checkout verification and blockers — historical snapshot (superseded by the P0.4 addendum above)

- **P0.2 Feature 006 candidate and exact CI (candidate/CI checkpoint; session date 2026-12-11, raw GitHub dates 2026-12-17):** Main-anchored candidate `8774495c47c9d22ad53db94b6091958f4fa20797` was formed from the active branch with an isolated index; its tree differs from `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070` by only 12 Feature 006 paths/hunks. No unrelated mixed-worktree changes were included. Advancing the active branch preserved all 660 pre-existing worktree files/symlinks byte-for-byte; at that verification point the remaining tree was 104 modified, 60 untracked, 0 staged. A clean archive of the exact candidate passed `npm test --prefix tools/generated_app_browser_qa` (**3 tests, no skips**, 25.782s), `npm audit` (**0 vulnerabilities**), Node syntax, Python compilation, Ruff 0.17.5 on the server/harness, and the corrected Feature 006 Markdown-link/whitespace checks. Exact-SHA Python workflow run [50111305759](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305759) completed successfully on the candidate across all six jobs; Linux/Python 3.13 passed generated-app install/audit/tests, and Windows/Python 3.13 passed the strict gate while its general unit-test and Linux-only browser steps were skipped as configured. Exact-SHA Cloud Staging CI run [50111305875](https://github.com/ay23-byte/Ai-earn/actions/runs/50111305875) also passed; it ran disposable CI checks only, with the main-only deploy hook skipped. Focused PR [#145](https://github.com/ay23-byte/Ai-earn/pull/145) is open and unmerged; its head matches the candidate and its diff is 12 paths. PR-event run [50117740639](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740639) completed successfully at `2026-12-17T20:20:12Z`, with all six jobs passing, including the Windows/Python 3.13 strict gate. The PR-event Cloud Staging run [50117740556](https://github.com/ay23-byte/Ai-earn/actions/runs/50117740556) also passed; its main-only deploy hook was skipped. Raw timestamps postdate the supplied session date and are not backdated. At the subsequent documentation-verification refresh, the full worktree had 106 modified tracked paths, 60 untracked paths, and 0 staged; the local task/evidence/ledger follow-up is not part of the remote PR. The presently resumed checkout is separately observed at local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`, with remote same-name branch/PR head still at `8774495c47c9d22ad53db94b6091958f4fa20797`; the current status is 110 modified tracked paths, 187 untracked paths, 0 staged. This session fetched the remote ref but did not advance the local branch. See the Feature 006 evidence/tasks and [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).
- **P0.3 exact-candidate regression reconciliation (historical local archive and checkpoint CI observations; raw GitHub timestamps 2026-12-17):** A clean archive of candidate `8774495c47c9d22ad53db94b6091958f4fa20797` was run with `PYTHONPATH=. python3 -m unittest discover -v` on Python 3.11.2; **1,703 tests ran, 1,650 passed, 53 skipped, 0 failures**, exit 0, in 1,252.393 seconds. This exact-tree run provides a new total for this candidate and does not erase earlier historical snapshots. Skip breakdown: **17** require Windows Win32 APIs and an ACL-capable drive; **27** require optional cloud packages (**17** `fastapi/httpx`, **9** `requirements-cloud.txt` FastAPI/httpx, **1** FastAPI/uvicorn/httpx); **9** require configured disposable PostgreSQL DSNs (**3** DSN not configured, **2** disposable Postgres DSNs, **2** `AI_EARN_POSTGRES_DSN`, **1** both `AI_EARN_POSTGRES_DSN` and `AI_EARN_POSTGRES_APP_DSN`, **1** live `AI_EARN_POSTGRES_DSN`). The exact candidate's Python push run `50111305759` and PR-event run `50117740639` each completed all six jobs successfully; static analysis, compile, security/release checks, required unit-test legs, the Windows/Python 3.13 strict gate, and Linux/Python 3.13 generated-app Chromium/audit steps passed. Separate PostgreSQL/RLS and Cloud API/S3/Worker jobs passed. The cloud-package/PG skips above describe the local archive environment, not the separate CI service gates. **Still open:** candidate `877...` contains migrations only through v38 and no `ai_earn/migrations/v39.py`, v39 tests, or worker-backup implementation. Thus this exact candidate cannot attest schema-v39 Postgres parity or backup-first behavior. Those dirty/untracked changes remain outside focused PR #145 and must not be added to that PR as an unrelated scope. A fresh mixed-worktree v39/worker-backup focused recheck passed **11 tests, no skips** in 4.645s: backup-before-v39 and pre-migration schema assertions, injected partial-DDL rollback, confirmation/exact-version/no-overwrite guards, v39 generated PostgreSQL DDL + owner-RLS parity, all-migration module inventory, worker-store integrity/copy/restore/SHA/no-overwrite/private-file checks, and the storage-boundary architecture regression. These are local tests only; no exact-SHA CI or live PostgreSQL/real-data restore evidence exists for v39/backup. Full skip/test and run details: [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).
- **P0.1 refreshed mixed-worktree inventory (previous checkpoint before P0.2):** At that checkpoint local `HEAD` was `7d1dd9893af782807f38ec9e86204f96a21e2419`; fetched `origin/main` is `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`, and the same-name remote ref is `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (merged PR #144). After fetching full history (without changing the index or worktree), `HEAD` is an ancestor of main and `HEAD...origin/main` is `0/62`; `HEAD...origin/arena/47701250-ai-earn` is `0/61`, so local `HEAD` is 61 commits behind the same-name remote branch. No open PRs were returned. The worktree has 297 porcelain entries versus old `HEAD` (110 modified, 187 untracked, none staged), but content-level comparison against an archive of current main shows 105 changed paths plus 70 worktree-only paths and no main files missing; 117 old-HEAD untracked paths match current main. Feature 006's 10 code/spec/tool paths, one evidence file, and generated-app workflow lines can be identified, but no main-anchored candidate SHA was formed because integrating/pushing the mixed worktree without disturbing owner changes has not been shown safe. T010/T011 remain open; no local Feature 006 or Feature 011 tests were repeated, and no stage/commit/merge/push/PR occurred. `git diff --check` passed; a custom Markdown check passed for UTF-8, final newlines, whitespace, and 53 local links, and the inventory was validated against all 175 filesystem delta paths. No code tests ran because this increment only updates inventory/ledger evidence. See [`WORKTREE_INVENTORY_2026-12-11.md`](WORKTREE_INVENTORY_2026-12-11.md) and the refreshed raw GitHub evidence in [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md). GitHub returned future-dated metadata relative to the supplied session date; timestamps remain unbackdated.
- **Checkout identity / CI evidence at initial pre-P0.2 checkpoint:** active local branch `arena/47701250-ai-earn`; at that checkpoint `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`, dirty worktree. Fetched `origin/main` and `git ls-remote` agree at `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`. Latest retrieved exact-SHA GitHub workflows report Python [49848037353](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037353) and Cloud Staging CI [49848037326](https://github.com/ay23-byte/Ai-earn/actions/runs/49848037326) **completed successfully** on that SHA. Some conditional steps were skipped: Windows 3.13's general unit-test step was skipped while its strict Windows acceptance gate passed; Windows 3.11's strict gate was skipped while unit tests passed; optional accessibility steps were skipped outside Linux/Python 3.13. The Docker/Compose workflow passing is not proof of a remote deployment or soak. GitHub timestamps (Dec 13–16) postdate the supplied 2026-12-11 session date; the chronology discrepancy remains unresolved, so these are raw latest API observations, not backdated evidence. At that checkpoint, remote ref `arena/47701250-ai-earn` was at merged PR #144 head `81efe371...`, while the active local session branch was at `7d1dd989...`; do not force-push or overwrite the old remote ref. At that checkpoint, the local browser/lifecycle edits had no exact-SHA CI attestation. Feature 006's later exact candidate is recorded in the P0.2 follow-up above; other dirty-worktree work remains without exact-SHA CI evidence. See [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).
- **P1.1 Product Factory dashboard build action (Feature 010; local dirty-worktree increment, session date 2026-12-11):** The authenticated Chromium regression starts from a disposable owner-approved queued `website_asset` job. It confirms Start build is shown; cancel sends zero run POSTs and a jobs read confirms the same job remains queued/package-free; confirmation dispatches exactly one existing authenticated run POST with CSRF/idempotency headers; the button is disabled before dispatch and disappears after the transition; no external HTTP(S), failed requests, unexpected console errors, or page errors occur. Server-side QA passed and the job reached `quality_review` / `completed`, while the QA report correctly remained `pending_review` with preview-browser gate `not_run`. The existing Product QA Studio opened for the same revision, displayed its exact ID and the bound SHA-256 prefix, and labeled its sandboxed preview data-only. One optional `/api/v1/pilot/policy` 404 fallback was accounted for. `python3 -m unittest -v tests.test_product_factory_owner_build_browser_e2e tests.test_pr3_product_factory tests.test_frontend_spa` — **40 tests, no skips**; `tests.test_app_generator tests.test_product_lifecycle` — **22, no skips**; `tests.test_product_specification_fit_browser_e2e tests.test_product_factory_generated_job_browser_e2e` — **4, no skips**. Node syntax, Python compilation, Spec Kit prerequisites, and `git diff --check` passed. Exact run details and limitations: [`PRODUCT_FACTORY_DASHBOARD_BUILD_ACTION_EVIDENCE.md`](PRODUCT_FACTORY_DASHBOARD_BUILD_ACTION_EVIDENCE.md), Feature 010 spec/tasks, and this dirty worktree only; no exact-candidate CI is claimed. That isolated action test starts from a Python-created queued job; the separate browser-driven journey below covers its create/fit-ack/approve/queue-to-QA gap.
- **P1.1 UI-created Spec Studio-to-QA Studio journey (Feature 010 T005; local dirty-worktree increment, session date 2026-12-11):** `tests.test_product_specification_fit_browser_e2e` passed **4 tests, no skips**, including a real authenticated Chromium journey that created the linked specification in Spec Studio, acknowledged 16 fit blockers, reloaded and verified the acknowledgment, approved and queued the same revision/hash, canceled one Start build confirmation with zero run requests, then confirmed exactly one run for that job and opened its QA Studio. Python created only the disposable owner-scoped product prerequisite; no specification, approval, or factory job was constructed in Python. The same revision ID/hash was observed in approval, queue request, run-bound QA preview and authenticated backend readback. Server QA passed; the job reached `quality_review` / `completed`; QA remained `pending_browser` with browser gate `not_run`; the data-only QA Studio showed the same job/revision and did not claim generated-app Chromium or sale approval. The browser reported no external HTTP(S), failed requests, or page errors; three optional pilot-policy 404s were accounted for. See [`PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md`](PRODUCT_SPEC_FACTORY_BROWSER_JOURNEY_EVIDENCE.md). A later Feature 011 continuation covers owner review/export and the failed-browser/request/provider cases locally; exact-candidate CI and broader owner acceptance remain open. See [`PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`](PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md).
- **P1.1 owner review/export (Feature 011; local dirty worktree, session date 2026-12-11):** The full authenticated Chromium journey passed **1 test, no skips** (60.373s) using the same UI-created job/revision/package through the isolated generated-job browser runner and review/export leg. For job `747ca728bb69529dc33997a9773b0a96`, revision `19c3ed45434bf18076ca964e6860c6cc` / SHA-256 `bef2a8056aaaa03e4bdb19de0648f5b2e91a09f93cef81d07c2bb768d5388908`, package SHA-256 `a21a8e8a2d42e233745813d78dc09789f6835900892eff9ca91816ae4cef98b5`, the injected browser failure persisted and blocked approval before real browser recovery; no-provider generation returned 409 without changing `draft_unverified` provenance; the synthetic review-write 503 produced no false sign-off or automatic readback, while explicit retry/readback succeeded; the owner ZIP response and browser download matched the QA digest and manifest revision, and stale QA revision ID/hash were each refused with 400. Final state stayed `quality_review` / `pending_review` with acceptance incomplete; no sale approval, provider call, external browser HTTP(S), or publication. The focused Product Factory/specification/frontend/S3 fake-store group passed **64 tests, no skips** after enabling optional FastAPI/httpx from a temporary target; three additional fit regressions passed with no skips. Pinned Chromium smoke passed and `npm audit` found 0 vulnerabilities. Full details and the previous failed assertion diagnosis are in [`PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`](PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md). This is not hosted CI or exact-candidate CI.
- **GitHub/candidate check at the previous pre-P0.2 checkpoint:** `gh pr list --state open` returned no open PR. `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419` remains dirty; `origin/main=72802fe3faeb8b6bdc53132f1c9ad841a94ee070`; the same-name remote branch is `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8` (merged PR #144) and `git rev-list --left-right --count HEAD...origin/arena/47701250-ai-earn` returned `0 61`. Latest retrieved main workflows are success on `72802fe3` (run IDs `49848037353` and `49848037326`), but their GitHub timestamps postdate the supplied 2026-12-11 session date; chronology remains unresolved. None validates this worktree. A focused PR/push was not attempted because the local tree contains mixed prior edits, has no candidate SHA, and the remote same-name ref is already advanced/merged; no force-push or branch change was made. See [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md).
- **Product QA preview renderer smoke (dirty worktree):** `npm ci --prefix tools/browser_qa --ignore-scripts --no-audit --no-fund` and `node tools/browser_qa/smoke.mjs` passed in the earlier browser-smoke increment. It exercises production preview code/assets with synthetic data: opaque-origin isolation, CSP, text-safe untrusted input, six data-only preview checks, keyboard focus, browser-native form validity, preview-only synthetic submit, responsive viewport negotiation, no external HTTP(S) requests, and no console/page errors. It does not execute generated project code or record Product Factory QA evidence. See [`BROWSER_QA_SMOKE_EVIDENCE.md`](BROWSER_QA_SMOKE_EVIDENCE.md).
- **Generated-app real Chromium suite (dirty worktree, current local follow-up):** `npm test --prefix tools/generated_app_browser_qa` passed **3/3 browser tests, no skips**; `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate` reported **0 vulnerabilities**. In addition to the detailed deterministic `business_website` and `subscription_saas` journeys and the browser-measured responsive defect/repair, the new registry-driven smoke generated and rendered all **8** allow-listed template homepages in Chromium, checking the expected title/heading, primary navigation, visible main content, local CSS/JS 200 responses, and no console/page errors, failed requests, or external HTTP(S) requests. `node --check`, `py_compile`, Ruff 0.17.5 on the Python harness, and `git diff --check` passed. The earlier clean `origin/main` baseline reproduction remains limited to the original detailed two tests: it failed on the contact POST, and applying only the WSGI `Content-Length` correction made those two tests pass. At that local-development checkpoint, CI installation/audit/test steps were configured but had **not** run on a commit containing them. The later exact-candidate results are documented in the P0.2 follow-up above. The all-template test is homepage smoke coverage only: it is not full role/workflow coverage for all templates, live-provider output, Product Factory owner-job QA evidence, M7 A–H owner acceptance, OS sandbox proof, or human accessibility sign-off. See [`GENERATED_APP_BROWSER_QA_EVIDENCE.md`](GENERATED_APP_BROWSER_QA_EVIDENCE.md) and [`specs/006-generated-app-browser-validation/`](../specs/006-generated-app-browser-validation/).
- **P1.1 Spec Studio fit disclosure (dirty worktree, local first slice):** Added the owner-scoped read-only fit-acknowledgment lookup, revision/hash-bound blocking-set disclosure and explicit acknowledgment controls, and draft/provider/provenance labels. The authenticated Chromium/API regression `PYTHONPATH=. python3 -m unittest -v tests.test_product_specification_fit_browser_e2e` passed **3 tests, no skips** (22.867s): real fit/ack write and reload, unsaved-edit fail-closed controls, cross-owner 404 and stale revision 409/no write, plus a controlled evaluator-unavailable response that leaves acknowledgment disabled/hidden. Focused existing fit/specification suites passed **90 tests, no skips**; frontend structure tests passed **29 tests, no skips**. Node checks, Python compilation, Ruff 0.17.5 on changed Python files, Spec Kit prerequisite check (no feature metadata persisted), and `git diff --check` passed. The browser runner separately reports the existing optional `/api/v1/pilot/policy` 404 fallback; no other failed local requests, page errors, or external HTTP(S) requests occurred. Evidence: [`PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md`](PRODUCT_SPECIFICATION_FIT_DISCLOSURE_EVIDENCE.md) and [`specs/007-product-factory-owner-browser-evidence/`](../specs/007-product-factory-owner-browser-evidence/). This is a local dirty-worktree fit-disclosure slice only—not a Product Factory owner job, generated-app QA/evidence write, preview/export, exact-candidate CI, or full P1.1 acceptance.
- **P1.1 per-job browser-QA binding/readback (dirty worktree, synthetic API/UI slice):** Feature 008 adds the owner-scoped `GET .../factory/jobs/{job_id}/browser-qa`, requires the observed revision ID/hash and package SHA-256 on writes, persists the job ID with the evidence, rejects stale bindings, validates current package/report context on read, and makes the dashboard verify GET readback before reporting success. `PYTHONPATH=. python3 -m unittest -v tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_browser_qa_persists_exact_job_revision_and_package_binding tests.test_pr3_product_factory.PR3ProductFactoryTests.test_factory_all_formats_manifest_verify_and_http_lifecycle` passed **2 tests, no skips** (8.585s on final rerun), including a disposable owner/job/package, synthetic observations, fresh-service readback, stale revision-ID/hash/package refusal before write, stale-digest refusal on attempted overwrite, and cross-owner GET/POST 404; the existing HTTP lifecycle also exercised session-authenticated POST/GET and cross-owner GET 404 over loopback. `PYTHONPATH=. python3 -m unittest -v tests.test_frontend_spa` passed **29 tests, no skips**; relevant Product QA browser gate/repair/lifecycle regressions passed **4 tests, no skips**. Node syntax, Python compilation, and `git diff --check` passed. Ruff was unavailable in the current environment and was not run. This is synthetic local API/UI evidence only: no Chromium observations were collected for the Product Factory job, and the complete approved build/preview/review/export journey, failed-browser/request/provider matrix, exact-candidate CI, and PR remain open. Evidence: [`PRODUCT_FACTORY_BROWSER_EVIDENCE_BINDING.md`](PRODUCT_FACTORY_BROWSER_EVIDENCE_BINDING.md) and [`specs/008-product-factory-job-browser-evidence/`](../specs/008-product-factory-job-browser-evidence/).
- **P1.1 generated-job Chromium evidence write/readback (Feature 009, dirty local worktree; evidence dated 2026-12-17):** A real headless Chromium session opened one verified generated `business_website` package in a disposable namespace, captured all six browser checks, submitted them through the production dashboard helper, and verified authenticated persisted readback for the exact owner/job/revision/package. The generated contact form persisted a synthetic message in a separate temporary database; the package project tree was read-only; the summary reported zero external and failed browser requests. Cross-owner GET/POST both returned 404; a stale-package overwrite returned 400 without replacing evidence. The source value `generated_application_chromium` is owner-claimed, not independently attested. `python3 -m unittest -v tests.test_product_factory_generated_job_browser_e2e` passed **1 test, no skips** (17.659s). Full focused Product Factory/frontend modules (`tests.test_pr3_product_factory tests.test_frontend_spa`) passed **39 tests, no skips**; service/lifecycle/deployment regressions passed **5 tests, no skips**. Node syntax, Python compilation, Spec Kit prerequisites, and `git diff --check` passed; Ruff was unavailable. This does not complete the owner-facing specification/fit/build/preview/review/export journey or failed-browser/request/provider acceptance, and has no exact-candidate CI. Evidence: [`PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md`](PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md) and [`specs/009-product-factory-generated-job-chromium-evidence/`](../specs/009-product-factory-generated-job-chromium-evidence/).
- **Feature 004 M2 focused lifecycle/migration recheck (dirty worktree, this increment):** `PYTHONPATH=. python3 -m unittest -v tests.test_product_lifecycle tests.test_state_migration_v37 tests.test_state_migration_v38 tests.test_state_migration_v39` — **42 tests, OK, no skips** in 64.992s. This confirms focused local lifecycle and v37–v39 migration tests only; no full-suite total, live PostgreSQL, cross-platform, or exact-SHA CI result is claimed. Existing full-suite records differ (1,658, 1,727, and 1,747; each reported 53 skips) and remain historical snapshots, not a current total. See [`specs/004-ai-product-creation-engine/tasks.md`](../specs/004-ai-product-creation-engine/tasks.md).
- **Focused frontend/Product QA/security regression group:** `PYTHONPATH=. python3 -m unittest -q tests.test_frontend_spa tests.test_product_specifications tests.test_pr3_product_factory tests.test_pr4_marketplace tests.test_earn_os_engines tests.test_pr8_security_hardening tests.test_pr118_cloud_rate_limit_and_ops_hardening` — **103 tests, OK (skipped=6)** in 154.556s. Six optional cloud tests were skipped because `fastapi/httpx` are not installed. The first run caught stale local/cloud CSP allowlist hashes after the runtime evidence-copy edit; all seven suites passed after synchronizing the hashes and rerunning.
- **Browser dependency audit:** `npm audit --prefix tools/browser_qa --audit-level=moderate` — **0 vulnerabilities**. Dependencies are test-only; `npm ci` and the smoke do not change Python/application runtime dependencies.
- **Historical full-suite snapshots (different dirty-worktree identities):** `PYTHONPATH=. python3 -m unittest discover -s tests` recorded **1,727 tests, OK (skipped=53)** in 1,192.980s before manifest-path and SQLite catalog-helper follow-ups; an earlier M2 work log recorded **1,747 tests (53 skipped)**. The earlier `1,658` total is also a separate historical snapshot. These counts are not interchangeable. A later fresh exact-candidate archive run is recorded in P0.3 above: **1,703 run, 1,650 passed, 53 skipped, 0 failed** on candidate `8774495c...`.
- **SQLite storage-boundary/worker backup rerun:** `tests.test_pr104_storage_abstraction tests.test_sqlite_worker_backup` — **14 tests, OK** after `sqlite_user_table_names` moved catalog enumeration into `ai_earn/storage/sqlite_backend.py`; the regression also confirms the worker-backup module contains no direct PRAGMA or `sqlite_master` metadata queries.
- **Release-gate/manifest inventory (historical local results; not rerun in this browser increment):** the prior M2 release-gate result reported schema v39, 90 state tables, 88 tenant/RLS tables, 4 auth tables, and 113 required artifacts. A separate earlier v38 inventory check found 151 unique release-manifest paths with no duplicates or missing files and passed round-trip/tamper tests. Do not combine these snapshots as if they were one run; see Feature 004 tasks for the recorded M2 result. Neither result authorizes release.
- **Outbound HTTP follow-up:** runtime defaults in sources/research, marketplace, OAuth/GitHub, AI, alert webhook, and local-agent paths use the DNS-pinned, no-proxy/no-redirect transport in `ai_earn/connectors/safe_http.py`. Regression coverage uses real loopback servers and checks pinned DNS, private/mixed-answer rejection, redirect refusal, and proxy-environment independence. No live external endpoint was contacted. Operator-run `tools/phase5_rehearsal.py` and `tools/staging_smoke.py` use `tools/staging_http.py`: cookie-aware, bounded, proxy-independent and non-redirecting, but intentionally not DNS-pinned because disposable Docker service names/private staging hosts are supported. `tools/audit_e2e_demo.py` accepts only numeric loopback targets.
- **SQLite worker companion recovery:** Merged PR #146 includes `ai_earn/worker/backup.py` and `tools/sqlite_worker_backup.py`; exact-head focused acceptance passed 15 tests with no skips. The tool provides a verified, no-overwrite, private single-file backup/restore-copy flow, checks owner scope and integrity, and tightens old POSIX file mode to 0600 after confirming a private parent/current ownership. This is not a cross-store atomic snapshot; no coordinated real-data restore was performed.
- **Static checks:** `python3 -m compileall -q ai_earn tools tests` and `git diff --check` passed after the final code and inventory changes.
- **Current post-merge CI status:** Python run [50314777519](https://github.com/ay23-byte/Ai-earn/actions/runs/50314777519) completed `success` on merge SHA `01d679e27ea3b7ca13f952780785f7d46ee32045`; all six jobs passed, with the Windows conditional skips and timing discrepancy recorded in the P0.4 summary above. Cloud Staging run `50314777576` passed its disposable CI checks, but neither its deploy hook nor CI result confirms a remote deployment. These exact-SHA checks do not validate this mixed local worktree; raw GitHub timestamps postdate the supplied session date.
- **M6 marketplace verification:** BLOCKED pending owner-provided Shopify/Etsy sandbox or dev-store credentials and accounts. No live write was made.
- **M7 browser journeys:** PARTIALLY_IMPLEMENTED. Local real-Chromium coverage includes the data-only preview renderer, generated-app homepage smoke for all eight templates, detailed journeys for two templates, a browser-measured responsive repair, authenticated Spec Studio fit disclosure, and the Feature 011 UI-created owner journey through exact-job generated-app browser failure/recovery, provider refusal, manual review/write retry/readback, and bound ZIP export/stale-binding refusal. Feature 009's `generated_application_chromium` source remains owner-claimed, and the new Feature 011 journey is local dirty-worktree evidence rather than exact-commit CI. All-template coverage is homepage-only; full role/workflow coverage, live-provider output, human contrast/keyboard/NVDA review, cross-browser acceptance, and operational sign-off remain open.
- **Remaining operational gaps:** ambiguous worker side effects/exactly-once recovery, coordinated state/auth/worker/artifact restore, documentation evidence drift beyond this reconciliation, real PostgreSQL/Windows operator acceptance, broader authenticated owner browser coverage beyond the locally tested exact-job journey, human keyboard/contrast/NVDA acceptance, and external security review remain open. The standalone SQLite worker-file copy is implemented and locally tested, but has not been exercised against real user data. No deployment, live payment, marketplace publication, or customer contact was performed.

---

## Capability matrix

### A. Platform & security foundations

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Password authentication | IMPLEMENTED_AND_VERIFIED | `ai_earn/auth.py`: PBKDF2-SHA256, 600,000 iterations, 16-byte salt, constant-time compare | Login over real HTTP succeeds; wrong password refused |
| Session & CSRF | IMPLEMENTED_AND_VERIFIED | `local_server.py` origin + `X-CSRF-Token` | Mutation without Origin → `403 origin_rejected` |
| Rate limiting | IMPLEMENTED_AND_VERIFIED | `_attempt()` per-subject + global sliding window; subjects stored as SHA-256 | Burst is refused; throttle is audit-logged |
| Owner isolation | IMPLEMENTED_AND_VERIFIED | Verified live: owner2 → 404 on owner1 package & preview | Cross-owner read returns 404, not 403 |
| Encrypted backup / restore | IMPLEMENTED_AND_VERIFIED | `backup.py` HMAC-derived enc+MAC keys, `verify_backup` | Encrypt→decrypt→integrity round-trip passes |
| State schema migrations | IMPLEMENTED_AND_VERIFIED | Remote `main=01d679e27ea3b7ca13f952780785f7d46ee32045` includes v39 via merged PR #146; exact-head checks passed. The dirty local checkout remains at older `HEAD=7d1dd989...` | Remote-main migration chain is v2→v39 (90 state tables, 88 owner/RLS tables). No live managed-PostgreSQL deployment or real-data restore is implied |
| SQLite worker companion copy | IMPLEMENTED_AND_VERIFIED | Merged PR #146 includes `ai_earn/worker/backup.py`, CLI, and tests; scoped exact-head acceptance passed 15 tests with no skips | Verified single-file no-overwrite copy/restore-to-new-path and integrity checks; not a coordinated multi-store restore or real-data drill |
| Postgres + RLS | **IMPLEMENTED_AND_VERIFIED** | Post-merge Python run `50314777519` PostgreSQL 16/RLS gate passed on `01d679e27ea3b7ca13f952780785f7d46ee32045`; the complete six-job workflow is now successful | Exact merge-SHA integration/RLS checks passed; no live managed-service deployment is implied |
| Backup key rotation | NOT_IMPLEMENTED | No revocation path in `backup.py` | Rotate without losing restore |

### B. AI generation engine (feature 004)

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Provider adapter (mode from instance) | IMPLEMENTED_AND_VERIFIED | `generation/providers.py`; `_LOCAL/_SIMULATED/_EXTERNAL` sets | `generation_mode_for()` never reads provider output |
| **OllamaProvider (real LLM)** | IMPLEMENTED_NOT_END_TO_END_VERIFIED (corrected 2026-12-24: no recorded run against a real Ollama) | `ai_assistant.py:468-596` — real HTTP `POST /api/chat`, real `prompt_eval_count`/`eval_count`, loopback-only, proxy+redirect disabled, 2 MB cap | Reaches a live Ollama; returns non-empty draft with usage |
| **OpenAICompatibleProvider.generate()** | **IMPLEMENTED_AND_VERIFIED** | PR #144 `57e462a`: real `POST /v1/chat/completions`, SSRF-guarded base_url, usage parsed; 18 wire-level tests | No stub path remains |
| **HostedProvider.generate()** | **BLOCKED** (by design, honest) | PR #144 `57e462a`: refuses explicitly instead of fabricating; no protocol is defined for it | Use `provider='openai'` or `'ollama'` |
| Live mode enablement | **IMPLEMENTED_AND_VERIFIED** | PR #144 `57e462a`: `AI_EARN_LIVE_AI_APPROVED=1`, checked at construction and call time; unset by default and opens no socket | Approval is explicit and auditable |
| Generation plan (structured) | IMPLEMENTED_AND_VERIFIED | `generation/plan.py`, FR-002 strict schema | Plan validated before any source |
| Eight generation routes | IMPLEMENTED_AND_VERIFIED | Probed live: ids → 404 `not_found`; no provider → `409 generation_provider_unavailable` | All eight answer per contract |
| Provider configured on local server | **IMPLEMENTED_AND_VERIFIED** | PR #144 `d2145d2`: `provider_factory.py` + `EarnOSHTTPServer(generation_provider=...)`; 13 tests | Server resolves a provider from env, or returns 409 |
| Sandboxed execution (QA) | IMPLEMENTED_AND_VERIFIED | `unshare --user --map-root-user --net --mount --pid --fork`, ro mounts; "5 generated tests passed in 0.551s inside … namespace" | Generated tests execute and are reported truthfully |
| Bounded repair | IMPLEMENTED_AND_VERIFIED | A6 green; **scenario D (`9f9627b`): broken provider output FAILED → repaired → PASSED in 2 attempts in the real sandbox** | Attempts bounded; each recorded with a diff |
| Attempt cap atomicity (SQLite) | IMPLEMENTED_AND_VERIFIED | 8/8 `SqliteCapTests` incl. concurrent threads | Cap exact under contention |
| Attempt cap atomicity (Postgres) | **IMPLEMENTED_AND_VERIFIED** | Exact fetched-main Python run `49848037353` reports the PostgreSQL cap-proof step successful; 3 cap tests executed against the CI PostgreSQL server | Cap exact under READ COMMITTED on the tested CI database; local dirty branch was not independently run against a DSN |
| Isolated preview, 300 s | IMPLEMENTED_AND_VERIFIED | Live: real HTML served, host **cannot** reach the port, PID dead after expiry | Expires ≤300 s; dies cleanly |
| One preview per owner | IMPLEMENTED_AND_VERIFIED | Live `PreviewLimit` on second request | Second request refused |
| Restart → fresh session | IMPLEMENTED_AND_VERIFIED | Live: new PID; `live_owners()==()` after shutdown | No session survives restart |
| Artifact versioning / diff | IMPLEMENTED_AND_VERIFIED | `generation/artifacts.py`; hash-based bounded diff (FR-021) | Modified files only, bounded |
| Readiness invariant | IMPLEMENTED_AND_VERIFIED | Live: approval refused **400** with browser QA `not_run`, while `server_passed=True` | Never `ready` without execution |

### C. Product Factory (template engine)

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| 5 product formats (PDF/XLSX/Notion/Python/site) | IMPLEMENTED_AND_VERIFIED | 56-file real ZIP over HTTP; `product_factory.py` 2947 lines | Package downloads and verifies |
| 23-check QA pipeline | IMPLEMENTED_AND_VERIFIED | Live report: 17 passed, 6 `not_run`, 1 n/a, severities | Report persisted with evidence |
| Owner-scoped package download | IMPLEMENTED_AND_VERIFIED | Live HTTP 200, 59,624 bytes; cross-owner 404 | Only owner may download |
| `app_generator` (runnable apps) | IMPLEMENTED_AND_VERIFIED | `app_generator/runtime/entrypoint.py`; used by preview tests | Generated app boots and serves |
| Product Factory per-job Browser QA (6 checks) | **PARTIALLY_IMPLEMENTED** | Feature 008 binds writes/readback to exact revision ID/hash and package digest. Feature 009 runs one verified generated `business_website` package in a read-only disposable namespace, captures six local Chromium observations, verifies authenticated readback, and checks cross-owner 404 plus stale-package no-overwrite. Feature 011 now passes the local authenticated UI-created exact-revision owner journey through browser failure/recovery, no-provider refusal, review retry/readback, exact ZIP/manifest, and stale-revision refusal. | Exact-candidate CI, all-template role/workflow coverage, human accessibility, and broader owner/operational acceptance remain open. Feature 009's observation-source metadata is still an owner claim. See [`PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md`](PRODUCT_FACTORY_GENERATED_JOB_CHROMIUM_EVIDENCE.md) and [`PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md`](PRODUCT_FACTORY_OWNER_REVIEW_EXPORT_EVIDENCE.md). |

### D. Business operating system

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Opportunity discovery (GitHub + RSS) | IMPLEMENTED_AND_VERIFIED | `connectors/sources.py`: real `api.github.com` search, RSS, SSRF guard, canonical dedupe | Real fetch returns deduped opportunities |
| Opportunity scoring | IMPLEMENTED_AND_VERIFIED | `opportunities.py`, `opportunity_intel.py` | Score decomposed into visible factors |
| CRM | IMPLEMENTED_AND_VERIFIED | `crm.py` 1519 lines, 11 classes | Customer CRUD owner-scoped |
| Services & proposals | IMPLEMENTED_AND_VERIFIED | `service_workspace.py` 1545 lines | Proposal lifecycle persisted |
| Projects, tasks, milestones | IMPLEMENTED_AND_VERIFIED | `product_workspace.py`, `task_associations.py` | Task dependencies tracked |
| Finance (invoices, payments, fees) | IMPLEMENTED_AND_VERIFIED | `finance.py` 1907 lines | Invoice ≠ payment ≠ settlement |
| Razorpay/Stripe webhook verification | IMPLEMENTED_AND_VERIFIED | `payment_providers.py`: HMAC-SHA256, Stripe `t=,v1=`, constant-time | Bad signature refused |
| Settlement reconciliation | IMPLEMENTED_AND_VERIFIED | `settlement_reconciliation.py` | Reconciled against provider evidence |
| Live payments | **BLOCKED** by design | `ProviderConfig.__post_init__` raises for `mode='live'` | Requires explicit approval |
| AI workspace tools | **PARTIALLY_IMPLEMENTED** | `ToolRegistry` is a validated preview catalog; execution limited to an isolated dev allow-list | Tools execute through permission boundaries |

### E. Marketplace & distribution

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Shopify publisher adapter | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `marketplace_engine.py:870-874`; needs `AI_EARN_SHOPIFY_SHOP` + token | Authenticated listing against a real dev store |
| Etsy publisher adapter | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `:875-880`; needs shop id + api key + oauth | Authenticated listing against a real shop |
| Sales sync / reconciliation | **IMPLEMENTED_NOT_END_TO_END_VERIFIED** | `_resolve_sales_fetcher`, readback verification | Orders reconcile against provider |
| Listing drafts, no external action | IMPLEMENTED_AND_VERIFIED | `create_listing_draft`; FR-023 asserts no route publishes | Draft mode takes no external action |
| Live publishing | **BLOCKED** | Requires configured credentials + explicit approval | Owner-approved publish with real evidence |
| Deployment engine | **MANUAL** | `deployment_engine.py` — export + health check, no hosting integration | Documented as manual only |

### F. Experience & operations

| Capability | Status | Evidence | Acceptance criterion |
|---|---|---|---|
| Dashboard (static SPA) | IMPLEMENTED_AND_VERIFIED | `dashboard/*.js/html/css` | Renders from real records |
| Browser-driven E2E | PARTIALLY_IMPLEMENTED | HTTP E2E modules plus local real-Chromium coverage for the data-only preview, all eight template homepages, detailed `business_website` / `subscription_saas` journeys and a measured responsive repair, authenticated Spec Studio fit disclosure, Feature 009's generated Product Factory job evidence write/readback, and Feature 010/T005's authenticated UI-created specification → fit acknowledgment → exact-revision approval/queue → dashboard build → QA-Studio journey. | Full owner-facing specification-to-export journey, failed-browser/request/provider cases, all-template role/workflow matrix, exact-candidate CI, and human accessibility review remain open. |
| Durable job queue + worker | IMPLEMENTED_AND_VERIFIED | `worker/cloud_worker.py`, `agent/agent_hub.py` | Leases, retries, recovery tested |
| Observability | IMPLEMENTED_AND_VERIFIED | `observability.py` 714 lines | Alerts dispatch |
| Production readiness gate | IMPLEMENTED_AND_VERIFIED | `production_readiness.py` 796 lines | Fails closed when checks missing |

---

## Remaining blockers at the pre-merge checkpoint — historical (see current status above)

| # | Blocker | Severity | Why it blocks |
|---|---|---|---|
| 1 | P0.3 exact-candidate parity for schema v39 and worker backup remains open | **HIGH** | PR #145's Feature 006 candidate `8774495c...` is open/unmerged and its push/PR CI matrices are green, but it contains only schema through v38 and no worker-backup changes. The dirty v39/backup work cannot be attested by this 12-path PR and must not be mixed into it. Current local checkout remains on old `HEAD=7d1dd989...` with a mixed worktree; no safe separate candidate is established. |
| 2 | M6 marketplace verification | **BLOCKED** | Shopify/Etsy sandbox or dev-store credentials and owner authorization are required; no live write was made. |
| 3 | M7 owner browser journeys and human accessibility walkthrough | **PARTIALLY IMPLEMENTED / MANUAL** | Local Chromium covers the data-only renderer, all eight template homepages, detailed workflows for two templates, a measured responsive repair, authenticated Spec Studio fit disclosure, one generated Product Factory job with bound evidence write/readback, and the Feature 010/011 UI-created owner journey through build, generated-job browser recovery, review/export, and stale-binding refusal. Feature 009's evidence remains dirty-worktree-only and owner-claimed. Exact-candidate CI for the separate owner-job browser work, full all-template role/workflow coverage, live-provider output, and human keyboard/contrast/NVDA acceptance remain open. |
| 4 | Worker side-effect ambiguity and coordinated multi-store recovery | **HIGH** | The companion SQLite file can be copied/verified alone, but no atomic state/auth/worker/artifact/workspace snapshot or real-data restore drill was performed; exactly-once external side effects are not established. |
| 5 | Production, payment, pilot, and external security gates | **BLOCKED** | Infrastructure is not provisioned; live payments remain blocked; independent pentest, documented acceptance, human sign-off, and real-user pilot are incomplete. |
| 6 | Backup key rotation | **NOT_IMPLEMENTED** | No key-revocation/rotation procedure is implemented; the stdlib encryption helper remains explicitly non-production. |

---

## Milestones

| Milestone | Objective | Exit criteria | Depends on |
|---|---|---|---|
| **M1** | CI truth: `main` green, PG guard honest | PG guard green; guard fails only on a real skip | — |
| **M2** | Real OpenAI-compatible generation | `generate()` performs a real HTTP call; tests prove no stub path | M1 |
| **M3** | Wire a provider into the server | `python -m ai_earn serve` can be given Ollama/OpenAI; `/generation` returns a real draft | M2 |
| **M4** | Scenario D: deliberate failure → bounded repair on AI output | A broken generated project is repaired within the cap | M3 |
| **M5** | Postgres cap proof | PG gate proves READ COMMITTED atomicity | M1 |
| **M6** | Marketplace verification | Shopify/Etsy adapters verified against a dev store (needs credentials → owner action) | — |
| **M7** | Browser-driven journeys | At least one real browser session executes A→H scenarios | — |

---

## Progress log

### M1 — CI truth (PR #144, commit `25991a2`)

- **Defect:** `test_postgres_cap_is_exact_under_concurrent_read_committed` asserted attempt
  numbers were `1..cap`, while `allocate_attempt` always inserts `MAX+1` and a worker that
  loses the UNIQUE tie never consumes a number. Stored is then `1..stored` with
  `stored < cap` — an outcome that test's own preamble calls legitimate. The assertion
  contradicted its documented contract and failed nondeterministically.
- **Fix:** density anchored to `1..stored` (still exact, still gap-free). Bound, allocation
  correspondence, anti-starvation and outcome checks untouched.
- **Regression test:** `AttemptDensityInvariantTests` — verified to fail against the old
  assertion and pass against the fix.
- **CI guard narrowed:** reads `PostgresCapTests` result lines instead of grepping the word
  "skipped"; validated against four synthetic logs, including a case where the old guard
  false-failed while the cap tests actually ran.
- **CI evidence:** PostgreSQL gate **pass** on run `49233411796` (was failure at `17163c5`).

### M2 — Real AI provider (PR #144, commit `57e462a`)

- **Defect:** `OpenAICompatibleProvider.generate()` and `HostedProvider.generate()` both
  returned `StubProvider(...).generate(...)`. A provider reporting `provider: openai` could
  return a deterministic placeholder indistinguishable from a real draft in any report.
- **Fix:** real `POST /v1/chat/completions`; `HostedProvider` refuses explicitly; `base_url`
  passed through the SSRF guard (metadata/private/link-local refused, loopback allowed for a
  local server, HTTPS required off-loopback, embedded credentials refused); no proxy, no
  redirects; explicit `AI_EARN_LIVE_AI_APPROVED=1` approval switch.
- **Tests:** `tests/test_ai_provider_live.py`, 18 tests asserting on the wire with a real
  loopback HTTP server. Sabotage check: reinstating the stub delegation fails 10 of 18.
- **Still open:** no live paid-provider run is recorded. `LIVE-PROVIDER-RUN` remains
  `NOT_IMPLEMENTED` until an owner approves one.

### M3 — Provider wired into the server (PR #144, `d2145d2`)

- **Defect:** `WorkspaceAPI` accepted `generation_provider`, but nothing ever constructed one,
  so every `POST /product-specifications/{id}/generation` answered `409`. The AI generation
  path was unreachable from the running application.
- **Fix:** `generation/provider_factory.py` resolves `AI_EARN_GENERATION_PROVIDER`
  (`stub|ollama|openai|hosted`), with **no silent default** (unset ⇒ `None` ⇒ 409),
  **no silent downgrade** (unusable ⇒ typed error), the key read only from
  `AI_EARN_LIVE_AI_API_KEY` and never persisted, and `AI_EARN_LIVE_AI_APPROVED=1` as a
  separate approval switch. `EarnOSHTTPServer` passes the result into `WorkspaceAPI`.
- **Also fixed:** `ai_api._load_assistant()` mapped any non-`stub`/`ollama` provider to
  `stub`, so a workspace configured for `openai` received stub drafts while still reporting
  `configured: true` for `openai`. Unsupported providers now raise; supported ones are built
  as configured.
- **Evidence:** 13 tests; end-to-end `generate_source → build_project` returning
  `BuildOutcome.PASSED` in the real namespace sandbox on this host.

### M4 — Scenario D: bounded repair on AI output (PR #144, `9f9627b`)

- **Evidence:** provider → `generate_source` → real sandbox → `FAILED` (genuine assertion
  failure) → permitted fix to `app.py` → rebuild → `PASSED` in 2 attempts.
- **Honest-repair properties asserted:** a repair that deletes the failing assertion is
  refused (`proposed_change_is_permitted` rejects test files); with no permitted repair the
  loop terminates at the cap, reports `FAILED`, and the ledger row count equals the number
  of builds executed.
- **Test defect found and fixed (`62a026f`):** both new suites asserted `PASSED` on a host
  where GitHub's runner refuses the user namespace, producing `NOT_EXECUTED` honestly. The
  product was right; the tests were wrong. They now follow the actual `BuildOutcome` and
  skip with the reason when execution is unavailable — the same "unverified is not passed"
  rule the product enforces.

### Known environment constraint

GitHub `ubuntu-latest` has `unshare` but **refuses the user namespace**, so every
sandbox-dependent assertion is `NOT_EXECUTED` in CI and only ever runs locally. CI therefore
proves the refusal path; it cannot prove execution. This is stated rather than papered over,
and it is why the sandbox evidence above is local.

### Product QA isolated-preview Chromium smoke — local increment (session; wall-clock discrepancy noted)

- **Boundary:** Implements a real headless Chromium smoke for the existing sandboxed,
  data-only Product QA preview renderer. It loads production `qaPreviewDocument` and
  `qaHandlePreviewMessage` from `dashboard/app.js`, plus the production runtime and CSS, with
  synthetic website metadata. It does not run generated product code, attach a report to a
  Product Factory job, or complete the M7 authenticated owner A–H journey.
- **Containment and behavior:** Chromium reports the iframe's opaque `null` origin and blocks
  parent DOM reads; CSP integrity and directives, untrusted-text rendering, source/channel
  checks, six preview checks, keyboard focus, native required/email validity, prevented
  synthetic submit, 1280/768/390 viewport checks, blocked HTTP(S), and no console/page errors
  passed. No native form submission was invoked because `allow-forms` remains absent. Chromium
  launches with package security/site-isolation overrides removed; `--no-sandbox` remains an
  environment limitation and is not OS sandbox evidence.
- **Observed local commands:** `npm ci --prefix tools/browser_qa --ignore-scripts --no-audit --no-fund` succeeded;
  `node tools/browser_qa/smoke.mjs` passed with `HeadlessChrome/158.0.8127.0`;
  `npm audit --prefix tools/browser_qa --audit-level=moderate` found **0 vulnerabilities**.
  The focused frontend/Product QA/security group ran **103 tests, OK (skipped=6)**; six
  optional FastAPI/httpx cases were not executed. Its initial run exposed stale outer CSP
  allowlist hashes after the runtime evidence wording changed; local and cloud CSP hashes were
  updated and the full focused group then passed.
- **Evidence boundary:** This worktree remains dirty at local `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`; it has no commit SHA of its own. The renderer-smoke CI step is only a local workflow edit. The latest retrieved main workflows on separate SHA `72802fe3faeb8b6bdc53132f1c9ad841a94ee070` report success, but do not validate this worktree. GitHub timestamps postdate the supplied 2026-12-11 date; see [`MAIN_CI_EVIDENCE.md`](MAIN_CI_EVIDENCE.md). Per-file hashes and limits for this renderer smoke are in [`BROWSER_QA_SMOKE_EVIDENCE.md`](BROWSER_QA_SMOKE_EVIDENCE.md).
- **Still open for this renderer:** authenticated owner journey, live performance/LCP, contrast review, keyboard acceptance by an operator, NVDA, cross-browser coverage, production readiness, and release authorization. Generated-app Chromium coverage is described separately in [`GENERATED_APP_BROWSER_QA_EVIDENCE.md`](GENERATED_APP_BROWSER_QA_EVIDENCE.md); it does not close the Product Factory per-job or M7 owner-journey gates.

### Generated-app real-Chromium validation — initial local increment (pre-P0.2; dirty worktree)

- **Scope:** The existing `tools/generated_app_browser_qa/` suite runs deterministic allow-listed `business_website` and `subscription_saas` projects over loopback in disposable directories and databases. Chromium covers navigation, native form validity, a real local contact POST, sign-up/session behavior, persistent workspace data after reload, responsive navigation, logout, and a browser-measured mobile-overflow defect repaired with the existing allow-listed `responsive_layout` recipe. The suite does not call provider, marketplace, payment, deployment, or Product Factory browser-QA write APIs.
- **Regression found:** The suite first ran against a clean exported copy of exact `origin/main` with only the test files added. The browser contact POST stayed at `Submitting securely…`: the generated WSGI server attempted to read `Content-Length + 1` bytes from a live request stream. A second clean copy with only the `ai_earn/app_generator/runtime/server.py` correction to read exactly `Content-Length` passed both browser tests. No unrelated dirty generator changes were present in that baseline experiment.
- **Local checks:** `npm ci --prefix tools/generated_app_browser_qa --ignore-scripts --no-audit --no-fund` succeeded; `npm test --prefix tools/generated_app_browser_qa` passed **2/2**; `npm audit --prefix tools/generated_app_browser_qa --audit-level=moderate` reported **0 vulnerabilities**. No test was skipped.
- **CI status at this initial local checkpoint:** The local `.github/workflows/tests.yml` installed the pinned package, ran the audit, and ran the browser suite on Linux/Python 3.13 with Node 22, but that workflow edit had not run on an exact commit at the time. The later exact-candidate and PR-event observations are recorded under P0.2 above.
- **Evidence identity at the initial local checkpoint:** branch `arena/47701250-ai-earn`, pre-candidate `HEAD=7d1dd9893af782807f38ec9e86204f96a21e2419`, fetched main `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`, worktree dirty and no candidate commit SHA at that time. Exact source/lockfile hashes and clean-baseline reproduction are in [`GENERATED_APP_BROWSER_QA_EVIDENCE.md`](GENERATED_APP_BROWSER_QA_EVIDENCE.md); the later candidate and CI record is in its P0.2 follow-up. This generated-app suite by itself is not all-template verification, live-provider output, real Chromium Product Factory per-job QA evidence, an authenticated owner A–H journey, OS-level browser sandbox evidence, human accessibility acceptance, or production/release approval.

## Historical pre-merge Strict Execution Control checkpoint — P0.3 (chronology unresolved; superseded by the P0.4 addendum above)

**Requirement at this historical checkpoint:** P0.3 exact-candidate acceptance for schema v39 and SQLite worker-backup behavior. The source and regression tests are already present in the mixed local worktree; this checkpoint did not add a second implementation or duplicate tests. The remaining criterion is exact-candidate CI / PR evidence, not another local-only pass.

- **Fresh focused local recheck:** on Python 3.11.2, `PYTHONPATH=. python3 -m unittest -v tests.test_state_migration_v39 tests.test_migration_modules tests.test_sqlite_worker_backup tests.test_pr121_e2e_journeys_and_schema_parity.Phase9SchemaParityAndBackupDRTests.test_latest_sqlite_postgres_schema_and_rls_parity tests.test_pr104_storage_abstraction.StorageConfigAndDialectTests.test_no_direct_pragma_calls_remain_in_domain_services` — **11 tests, OK, no skips**, 4.468 seconds, exit 0. `python3 -m py_compile` passed for the v37–v39 migrations, worker backup code/CLI, and focused tests. Ruff 0.17.5 passed on the 13 relevant migration, backup, schema, storage, and regression-test files (installed into a temporary directory; no project/runtime dependency change). Mypy 2.4.1 `--strict ai_earn/migrations` passed with no issues in 39 source files (also installed into a temporary directory). `python3 -m tools.security_check` passed. `git diff --check` passed on the relevant tracked migration/schema/storage files. These results describe the dirty local worktree only; no exact commit SHA is claimed.
- **Refs/PRs at this checkpoint:** `git ls-remote origin refs/heads/main` returned `72802fe3faeb8b6bdc53132f1c9ad841a94ee070`. Local active branch remains `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`; the remote same-name branch is `8774495c47c9d22ad53db94b6091958f4fa20797` (local is two commits behind). GitHub lists only PR [#145](https://github.com/ay23-byte/Ai-earn/pull/145), open, clean/mergeable, with that remote head and the focused generated-app Chromium scope. Its applicable Python, PostgreSQL, Cloud API/S3/Worker, Docker, and Compose checks report success; the main-only staging deploy hook is skipped. Latest reported `main` workflows are Python run `49848037353` and Cloud Staging run `49848037326`, both success on `72802fe3`. PR-event runs `50117740639` and `50117740556` report success, with the PR deploy hook skipped. These CI observations do not include the local v39/worker-backup files and do not evidence deployment.
- **Worktree boundary:** `HEAD=7d1dd989...`, 110 modified tracked files, 187 untracked files, 0 staged. The v39/backup implementation and several regression tests are among those local changes. The index remains empty. No branch switch, stage, commit, push, merge, deployment, or new PR occurred.
- **Blocker / status at this historical checkpoint (superseded):** P0.3 exact-candidate verification was then OPEN / NOT VERIFIED because adding v39/worker-backup files to PR #145 would have broadened its Feature 006 scope and no separate candidate route was established. PR #146 later merged the defined schema-v39/SQLite worker-file-backup scope with exact-head evidence, as recorded in the P0.4 addendum above. Do not treat this checkpoint blocker as current; coordinated multi-store recovery and real-data restore remain open, and P1.2 is the next code milestone after the pending Python run resolves.
- **Clock caveat:** the supplied session date is 2026-12-11, but this test invocation's raw sandbox clock returned `2026-12-18T09:44:52Z`; GitHub PR/Actions metadata also reports Dec 16–17. Preserve these raw observations without backdating them; chronology remains unresolved.

### Feature 012 — provider-call evidence and bounded provider repair (historical PR #152 increment)

- **Historical identity:** branch `arena/5ccc5ae3-ai-earn`, code commit `b646e832c0bb872c81eca0219c58f8c7167d0e64`; PR [#152](https://github.com/ay23-byte/Ai-earn/pull/152) has since merged at `36a5d97`. Results below apply only to that v40/provider-repair increment; the v41 consent follow-up is listed separately.
- **Implemented locally:** SQLite v40 append-only provider-call events with backup-first migration and generated PostgreSQL/RLS parity; durable pre-I/O start and terminal evidence; hashed-only request/response; bounded usage metadata; owner-scoped event readback; interrupted-call `outcome_unknown`; 12-call budget; provider repair only from actual isolated test/compile failures, with bounded/redacted context, strict one-file replacement, project/permission validation, candidate snapshots and full rerun.
- **Verification:** the combined generation/provider/migration/repair/lifecycle/schema/release-gate regression run passed **130 tests in 195.3 seconds**, with no skips; an additional provider/evidence/repair/parity run passed **100 tests in 152.3 seconds**. A schema-version follow-up passed **64 tests with 1 existing E2E skip** in 145.3 seconds because FastAPI/httpx are not installed. Feature 012 source/tests were added to the release/phase-5 artifact inventories; the release manifest covers 160 artifacts and the phase-5 gate passes with all 132 required artifacts present. `python -m compileall` on changed Python modules and `git diff --check` passed. Ruff and Mypy are not installed in this checkout, so no result is claimed for them.
- **Historical PR #152 status:** PR #152 merged at `36a5d97`; its earlier checks do not cover the later v41 consent changes.
- **Consent-enforcement follow-up (uncommitted; partial):** Added v41 durable generation-bound consent, no-network readiness/disclosure, explicit queue confirmation, worker and event-time consent/fingerprint checks, explicit revocation/cancellation revocation, and generated PostgreSQL/RLS schema parity. The combined focused consent/event/route/worker/cancellation/durability/migration/schema-parity/provider-wiring/dashboard-contract run passed 143 tests with no skips on Python 3.11.2. The dashboard consent UX is implemented but lacks real-browser verification. The local phase-5 release gate also passes at schema v41 / 92 state tables / 90 RLS tables / 137 required artifacts, with zero secret-scan offenders; this is not exact-commit CI. Exact test command and remaining limitations are in `docs/FEATURE_012_CONSENT_ACCEPTANCE_REPORT.md`.
- **Still blocked at that checkpoint:** real-browser verification of the dashboard consent journey, live-provider generation and browser acceptance, Windows CI, and real PostgreSQL/RLS execution remained open. The authenticated API-to-artifact-to-preview journey has since been added below; dashboard UX and live-provider gates remain blocked.

### Feature 012 — authenticated browser acceptance and PostgreSQL owner binding (historical local addendum)

- **Identity/status:** branch `arena/5ccc5ae3-ai-earn`, based on merged main `b344b287fc32ee925ea83982248c181232f2e9ac`; focused PR [#154](https://github.com/ay23-byte/Ai-earn/pull/154) is open and not merged. Local results are not exact-head CI evidence until its checks complete.
- **Implemented:** added authenticated HTTP-to-worker-to-artifact-to-preview Chromium acceptance (`tests/test_generation_browser_e2e.py`, `tools/browser_qa/generation_preview_chromium.mjs`), wired explicitly into Linux/Python 3.13 CI. It exercises owner login, exact revision/hash consent, durable generation acceptance, actual isolated build, close/reopen persistence, artifact retrieval, real generated-product preview, rendering and anchor navigation, CSP script blocking, no external requests, other-owner 404s, unauthenticated 401, redacted provider-event evidence, and a persisted `product_generation_ready` audit record. Provider output is a deterministic in-process fixture only; no provider endpoint/network was contacted.
- **RLS fix and test:** generation routes, durable queue/state transitions, provider-event writes/readback, and bounded attempt writes now bind the authenticated/verified worker owner to PostgreSQL transaction-local RLS before touching tenant tables. Added a PostgreSQL RLS integration path that creates a real consent-bound generation through `WorkspaceAPI`, checks v41 and RLS/FORCE RLS, queue/consent/generation visibility and persistence after a fresh connection, cross-tenant denial, and owner-scoped artifact retrieval. It passed PostgreSQL 16/NOBYPASSRLS CI on candidate `ec1748c3b6fe2b867fcecd3f1a9bf433bb78023f` (run `50742245134`, job `156579930087`). No local PostgreSQL service/DSNs were available.
- **Latest post-adjustment local test:** the focused consent/event/route/worker/cancellation/durability/acceptance/v41 migration/schema-parity/real-Chromium suite passed **121 tests, no skips**, in 230.835 seconds. Ruff on changed Python modules/tests, compileall, Node syntax check, regular mypy across 253 source files, and `git diff --check` passed. An exploratory strict mypy run failed only on transitive baseline errors in `windows_security.py`, `generation/build.py`, `opportunities.py`, and `ai_assistant.py`; no changed file was reported after removing the obsolete ignore in `generation/repair.py`.
- **Browser evidence:** `FEATURE_012_AUTHENTICATED_E2E_RESULT` reports `passed`, persisted `ready` after state/server restart, build `passed`, 3 artifacts, unauthenticated `401`, other-owner `404` on lifecycle/files/artifact/preview, Chromium `200`, title “Northstar Tutor Studio,” `#features`/`#pricing` navigation, scripts blocked, zero external requests, and `linux-user-net-mount-namespace` isolation. The real local run passed; its fixture evidence is not live-provider acceptance.
- **Open gates at report update:** PostgreSQL 16/RLS passed on recorded candidate SHA; remaining PR #154 Python/Windows/Docker checks were still in progress. The dashboard consent/revocation UI and owner review/export are not covered by this browser journey. Live provider use remains unauthorized. Separate post-merge run `50727708296` still has Windows Python 3.11 unit-test failure and Windows Python 3.13 in progress at last poll; Windows 3.11 artifact download failed from the restricted blob host. The failure is not diagnosed.
- **Actions not taken:** no live provider calls, Ollama probes, deployment, payment, publication, customer contact, or merge.
