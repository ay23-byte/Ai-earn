# Feature 012 — live-acceptance readiness

**No live-provider acceptance has occurred.** No real provider, model list or Ollama endpoint was contacted while preparing this. Every test below uses fixtures or a loopback stand-in for the provider.

This document succeeds [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md), which was written before PR #156 merged.

## Baseline

- `main` is at `57a5850b51fb10fe7b01a3f40ea24de28a5ca6a0`, the merge of PR #161 (a separate provider for each request).
- The code evidence below was taken at `184ec0747780cfc9a6d1caef4f54b863d0a07d74`, the merge commit of PR #158 (head `8f5be04fe133c0343ba7ba054724eebaa095d7f7`, merged 2026-12-24T03:03:28Z).
- PR #158 head CI: Python `51395396241` and `51395390923`, Cloud Staging `51395396142` and `51395390901`, all successful.
- Post-merge `main` CI: Python run `51496924492` succeeded on 2026-12-24 at 05:44 UTC, first attempt, 6/6 jobs: Linux 3.11 (`159145944293`), Linux 3.13 (`159145944807`), Windows 3.11 (`159145944499`), Windows 3.13 (`159145944470`), Cloud API/S3/Worker (`159145944609`) and PostgreSQL 16/RLS (`159145944776`). Cloud Staging run `51496924503` succeeded: non-root image and dependency audit `159145943653` and Compose smoke test `159146270208` passed. Its deploy hook `159146918764` was skipped because it needs a manual dispatch, so nothing was deployed. No job failed or was cancelled.
- A successful merge and CI run is not live acceptance.

### Earlier baseline, PR #157

- `main` was at `2bbc3c912da0493d9adf85b794375674d40af005`, the merge commit of PR #157 (head `6ab5cad5df718749089d1dc84ac48e640caab3bd`, merged 2026-12-23T10:34:12Z).
- PR #157 head CI: Python `51304279643` and `51304263642` (6/6 jobs each: Windows and Linux on 3.11 and 3.13, PostgreSQL 16/RLS, Cloud API/S3/Worker), Cloud Staging `51304279506` and `51304263628`. All successful.
- Post-merge `main` CI: Python `51310690273` (6/6 jobs) and Cloud Staging `51310690046`, both successful.
- The staging deploy-hook job was skipped in all three Cloud Staging runs. It runs only on a manual dispatch with `deploy_staging` set.
- Whether the earlier deploy hook on run `50975987408` (PR #155) reached a remote service is unverified. The owner should check the staging host's history.

## What was missing and is now in place

| Gap found | Change |
|---|---|
| No live-acceptance command (T018) | `python -m ai_earn generation ...` (`ai_earn/generation_cli.py`, `ai_earn/generation/live_acceptance.py`) |
| Chromium driver only knew one fixture | `tools/browser_qa/generation_acceptance_chromium.mjs` checks an approved scenario on desktop and mobile |
| The prompt asks for `app.py`, but preview only loaded `app/server.py`, so a compliant project built and then could not be previewed | Preview loads either |
| Approved specifications were cut at the prompt limit | Larger limit; a specification that does not fit is refused |
| The source stage saw only the plan, not the approved specification | The full approved specification is sent |
| The plan prompt did not state rules its parser enforces | The rules are in the prompt |
| Truncated provider output could be parsed as complete | Refused as `provider_output_truncated` |
| Every failure looked like a failed build | Distinct, recorded failure classes |
| Artifact authorship rested on a provider label | An append-only record links call, response hash and candidate hash |
| Missing usage appeared as zero | Missing counters stay absent |
| A provider that trickles its answer could hold a run open without limit | The configured timeout now also limits the whole response |
| Timeouts of 121–600 seconds were accepted in settings but refused by the transport, so every such run failed | The transport accepts up to 600 seconds |
| A failed repair call was reported as a refused repair | It keeps its provider failure class |
| After a page reload the dashboard no longer offered to revoke a waiting run | It finds the active run and offers revocation |
| A repair refusal left no reason | The reason is appended to the failed attempt's `detail`. Its outcome and stored snapshot do not change |

Three more gaps were found after PR #157 merged. PR #158 fixed them and is merged:

| Gap found | Change |
|---|---|
| `prepare-scenario` sent a drafting prompt to the writing assistant saved in the dashboard, if one was set. That can be a paid provider, and it happened with no disclosure | The command detaches the assistant while it creates the draft. `test_preparing_the_scenario_never_asks_the_saved_assistant_provider` failed before the change and passes after it |
| A signed-in local Ollama forwards `:cloud` and `-cloud` models to ollama.com, although the disclosure promised a loopback-only destination | Those names are refused before sign-in. An answer that reports `remote_host` or `remote_model` stops the run |
| The time limit silently defaulted to 30 seconds, which a slow local model can exceed. A timeout ends the run as `outcome_unknown` | `AI_EARN_GENERATION_TIMEOUT_SECONDS` must be set for the acceptance command. The disclosure screen shows it, and the consented configuration hash covers it. The consent text does not state it |

One more gap was recorded by PR #159 and is fixed in the change after it:

| Gap found | Change |
|---|---|
| An alias of a cloud model was recognised only from its answer, after one prompt had left. The dashboard writing assistant and the local agent had no check at all | Every Ollama caller first asks Ollama about the model, by name only, and sends the prompt only if it has local weights. The rule is in `ai_earn/ollama_locality.py`; `tests/test_ollama_locality.py` proves it with a stand-in |

A later review found that two owners using the dashboard at the same moment could share one assistant setting. That is fixed in the change after PR #160. The acceptance runner never uses that assistant, so its disclosure and consent are unaffected. See the [ledger](COMPLETION_LEDGER.md).

PR #162 closes the last known gap in the local-model check. A model replaced between the check and the prompt could still send one prompt to ollama.com. Each prompt is now marked local-only, and Ollama enforces that on the request itself. The run is refused unless Ollama also reports that its cloud features are off. See [Local-only boundary](AI_ASSISTANT.md#local-only-boundary).

The checks add two small requests to Ollama before each provider call. They carry no specification text and do not count towards the 12-call limit.

No migration, second consent system, queue or evidence store was added.

## Runner security assessment

| Property | Finding |
|---|---|
| Owner authentication | Every command needs a terminal and a password. Other owners get nothing |
| Disclosure and binding | The typed phrase contains the disclosure hash. The grant binds the revision, provider, model, configuration and disclosure text. Any change makes it stale |
| `--approve-live` alone | Cannot authorize. The phrase is still required |
| Revocation | Checked in the same transaction that records each call. A request already sent cannot be recalled |
| Budget | 12 calls, counted before sending, including calls with an unknown outcome |
| Replay | A call that started is never resent. Job delivery stays at-least-once |
| Evidence | Each attempt is tied to a provider response, its hash and the stored artifact. Chromium must be served that same artifact |
| Isolation | The runner claims only its own job, and every read is scoped to the owner |
| Outside the runner | The dashboard writing assistant and the local agent now use the same Ollama check as the runner. The runner never uses either of them |

### Do the known limitations block a first owner-operated run?

| Limitation | Blocks it? | Effect |
|---|---|---|
| Local SQLite only | No | The proof covers one owner on one machine. It says nothing about the PostgreSQL or hosted deployment |
| Provider and model identity not attested | No | The report shows what was configured, not proof of which model answered. The owner has to confirm that |
| Evidence can be altered by the person running the machine | No | It is good enough for the owner's own decision. It would not convince an outside auditor |
| The app relies on Ollama to report where a model runs | No, with `OLLAMA_NO_CLOUD=1` and Ollama 0.18.0 or later, which are now required | Ollama refuses a cloud model on the request that carries the prompt, even if the model was replaced after the check. A modified Ollama, or another program on its port, could still send text out |
| The sandbox needs Linux with unprivileged user namespaces | Yes, on any other host | The runner refuses before contacting a provider |

## Requirement matrix

`IMPLEMENTED_AND_VERIFIED` needs merged code whose acceptance criterion has been demonstrated. The runner is merged, but no real provider has gone through it, so its rows stay `IMPLEMENTED_NOT_END_TO_END_VERIFIED`. "Live" is `tests/test_generation_live_acceptance.py`.

| # | Requirement | Classification | Source | Tests | Needed for end-to-end proof |
|---|---|---|---|---|---|
| 1 | Fail-closed live runner | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `generation_cli.run`, `require_live_provider`, `require_execution_host`, `clean_code_sha` | Live `RefusalTests` (each asserts zero requests) | One authorized run |
| 2 | Explicit authenticated approval | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `generation_cli._accept`, `LiveAcceptance.authorize` | Live `test_the_flag_alone_is_not_an_authorization`, `test_pipes_are_refused_before_sign_in`, `test_wrong_password_and_other_owner_are_refused` | One authorized run |
| 3 | Exact disclosure first | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `routes.py` readiness route, `provider_consent.py`, `LiveAcceptance.disclose` | `test_get_discloses_exact_revision_without_provider_probe_or_secret`; Live `test_without_the_flag_only_the_disclosure_is_shown` | Owner reads a real disclosure |
| 4 | Owner, generation, revision and hash binding | IMPLEMENTED_AND_VERIFIED | `provider_consent.py`, `ProviderCallRecorder` | `test_missing_or_stale_consent_never_queues`, `test_changed_revision_hash_makes_old_consent_stale`, `test_recorder_refuses_config_or_revision_mismatch` | None for the merged binding |
| 5 | Durable consent, revocation, races | IMPLEMENTED_AND_VERIFIED | `provider_consent.py`, `ProviderCallRecorder.start` | `test_exact_consent_is_persisted_and_survives_state_reopen`, `test_recorder_refuses_call_after_owner_revokes_consent` | A request already in flight cannot be recalled |
| 6 | 12-call ceiling, unknowns included | IMPLEMENTED_AND_VERIFIED | `ProviderCallRecorder.start` | `test_provider_call_budget_counts_durable_started_calls`, `test_concurrent_sqlite_call_admission_never_exceeds_budget` | None |
| 7 | No replay of ambiguous requests | IMPLEMENTED_AND_VERIFIED | `worker.py`, `provider_events.py` | `test_reclaimed_job_does_not_retry_an_ambiguous_provider_call`, `test_reclaimed_job_after_successful_provider_response_does_not_resend` | None. Job delivery stays at-least-once |
| 8 | Provider-authored output | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `record_provider_lineage`, `candidate_authoring_call` | Live `test_a_label_without_lineage_is_not_provenance` | A real model's response |
| 9 | Evidence-based bounded repair | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `repair.py`, `ai_repair.py` | `test_provider_repair_uses_actual_failure_and_preserves_attempt_history`; Live `test_build_failure_repair_and_refused_repair` | A real model's repair, if one is needed |
| 10 | Chromium on the exact artifact | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `LiveAcceptance._browse`, `X-Preview-Artifact-SHA256`, Chromium driver | Live `test_real_chromium_checks_the_exact_artifact` (real Chromium, fixture provider) | A real provider's artifact |
| 11 | Evidence survives restart | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `LiveAcceptance.verify`, `read_report` | Live `test_report_binds_everything_and_survives_restart`, `test_interrupted_run_is_settled_by_verify_without_a_call` | One authorized run |
| 12 | Owner review and lineage | IMPLEMENTED_NOT_END_TO_END_VERIFIED | `LiveAcceptance.review`, `export`, `history` | Live `test_cli_run_report_export_and_review`, `test_replaced_artifact_or_edited_report_is_detected` | The owner's own review |

## Owner procedure

Run this on a Linux machine that allows unprivileged user namespaces and has Node.js, in a clean checkout of the merged commit. Never paste a key into chat, a command argument or a file in the repository.

1. Install the pinned browser: `npm ci --prefix tools/browser_qa`.
2. Set `AI_EARN_AUTH_DB` and `AI_EARN_STATE_DB` to your existing private databases. Use the same `AI_EARN_ARTIFACTS_DIR` as the app if you set one.
3. Choose the provider yourself. Nothing is chosen, installed or downloaded for you.

   | Setting | Local Ollama | OpenAI-compatible (may cost money) |
   |---|---|---|
   | `AI_EARN_GENERATION_PROVIDER` | `ollama` | `openai` |
   | `AI_EARN_GENERATION_MODEL` | exact tag you already installed | exact model you approved |
   | `AI_EARN_GENERATION_BASE_URL` | `http://127.0.0.1:11434` | the approved endpoint |
   | `AI_EARN_GENERATION_MAX_OUTPUT_TOKENS` | required, 256–8192 | required, 256–8192 |
   | `AI_EARN_GENERATION_TIMEOUT_SECONDS` | required, 1–600 | required, 1–600 |
   | `AI_EARN_LIVE_AI_APPROVED` | leave unset | `1` |
   | `AI_EARN_LIVE_AI_API_KEY` | leave unset | load from your secret manager |

   A one-page site has to fit in one response, so 1024 output tokens is probably too few. A response cut at the limit fails the run and is not resent.
4. `python -m ai_earn generation prepare-scenario` creates a draft and contacts nobody. In the app, review it, approve it and acknowledge its fit. Do not use "regenerate": that does ask the saved writing assistant, and the changed text would no longer match the scenario.
5. `python -m ai_earn generation accept-live --specification <id>` prints the disclosure and contacts nobody.
6. Add `--approve-live` to be asked for the exact confirmation phrase. This is the step that contacts the provider. Expect two calls, or up to four with repairs. The hard limit is 12.
7. `python -m ai_earn generation live-report --generation <id> --export <new directory>` exports the report, screenshots and source.
8. `python -m ai_earn generation live-review --generation <id>` records your decision. It does not approve a release, publish or deploy.

After an interruption or timeout, run `live-verify --generation <id>`. It never calls the provider. Do not authorize a second run until you have checked whether the first one was charged.

### Before choosing Local Ollama

Ollama is the first candidate because it needs no key or payment. It has not been contacted, and no model is assumed to be installed.

- **Address:** plain HTTP to a loopback IP address only, with no path or credentials. The app, runner and Ollama must share one loopback. If you use WSL, that means running Ollama inside the same WSL system. WSL has not been tested.
- **Authentication:** none. Any program on the machine can use the Ollama port, so do not expose it to a network.
- **Data sent:** the approved specification and generation instructions. A repair also sends one source file and redacted build or test errors.
- **Version:** Ollama 0.18.0 or later. Older releases are refused before the prompt is sent.
- **Cloud features (required):** set `OLLAMA_NO_CLOUD=1` for the Ollama service and restart it. The app asks Ollama whether they are off and sends nothing if they are not. In Ollama's log, look for `Ollama cloud disabled: true` before you authorize a run: a refusal after authorization uses up one of the 12 calls. [Ollama's FAQ](https://github.com/ollama/ollama/blob/main/docs/faq.mdx) also gives `"disable_ollama_cloud": true` in `~/.ollama/server.json`.
- **Speed:** each answer must finish within the time limit, including model loading. Filling 8192 tokens in 600 seconds needs about 14 tokens per second; 4096 needs about 7.
- **Memory:** the first request asks for a context of about 11,300 tokens at an 8192 output cap, or about 7,200 at 4096. Later requests can reach about 15,400 or 11,300. Check that your model supports that and fits in memory. This was calculated from the code, not measured.
- **Storage:** Ollama keeps the model. This app keeps two databases at the paths you set, plus the generated source and screenshots under `AI_EARN_ARTIFACTS_DIR` (default `~/.ai_earn/artifacts`).

### Stopping or recovering a run

- **Before authorizing:** type anything other than the phrase.
- **While it runs:** start `python -m ai_earn serve` in a second terminal with the same database and artifact settings, open the specification and revoke. No further call starts. A request already sent cannot be recalled.
- **After Ctrl-C, a crash or a timeout:** wait two minutes, then run `live-verify --generation <id>`. It records an unanswered request as `outcome_unknown` and never sends it again. A new attempt needs a new authorization.

## Owner decisions

1. Done: PR #158 is merged. Run from a clean checkout of `main`.
2. Choose the Linux machine and accept the placeholders, or supply the five facts for a new scenario version.
3. Choose the exact local model and accept its licence.
4. Set the output cap and time limit.
5. After reading the disclosure on your own screen, authorize one run or refuse it.

## Results a run can report

`passed`, `failed`, `blocked` (host or browser unavailable), `cancelled` and `outcome_unknown`. A failure also names its stage: provider, generation, generation validation, build, repair, provenance, artifact or browser.

## Limits

- Provider and model names are what the endpoint reports. They are not attested. If the `external` address is loopback, only the owner can confirm that a real model is listening there.
- Local SQLite evidence is append-only by convention. It is not tamper-proof against the person running the machine.
- The runner works on the local SQLite stores. It has no PostgreSQL mode. The staging Compose worker is not wired for Ollama.
- The checks for invented prices, contacts and claims match concrete patterns only. The owner must still read the page.
- The scenario uses labelled placeholders where owner facts are missing. The result is a review draft, not a finished site.

## Scenario status

`ai_earn/generation/acceptance/digital_services_website.json`, version 1, is ready. It asks for hero, services, pricing, about and contact sections, accessible navigation and layouts for phone and desktop. It has no payments, tracking, email, SMS, external requests or publishing.

No business facts have been supplied, so five items stay marked `[OWNER REVIEW REQUIRED: ...]`: business name, service scope, prices, company background and contact details. The runner compares the approved revision with this file. Real facts therefore go into the file as a new version, not into the app.

The scenario has been created only in a disposable local database. The owner still has to create it in their own.

## Verification record

### Local-only requests, PR #162

Local run on Linux, Python 3.11, 2026-12-24. No real provider was contacted. Ollama was a loopback stand-in that copies the rules in its published source.

- Full suite: 1,877 run, 1,824 passed, 53 skipped, 0 failed. Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL. CI covers these in separate jobs.
- `tests/test_ollama_locality.py`: 29 run, 29 passed, including real Chromium. The 29th test, and the longer availability limit it covers, were added after the full suite ran. On the merged code, the model-replacement test shows chat, draft and fit proposal each forwarding the full text.
- Ruff, all three Mypy scopes, compilation, the phase-5 release gate and the security checks pass.

### Separate provider per request, PR #161

Local run on Linux, Python 3.11, 2026-12-24. No real provider was contacted.

- Full suite with the fix: 1,870 run, 1,817 passed, 53 skipped, 0 failed. Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL. CI covers these in separate jobs.
- `tests/test_ollama_locality.py`: 21 run, 21 passed, including real Chromium. On the merged code before this fix, two of the new tests fail.
- Ruff, all three Mypy scopes, compilation, the phase-5 release gate and the security checks pass.

### Local-model check, PR #160

Local run on Linux, Python 3.11, 2026-12-24. No real provider was contacted.

- Full suite: 1,865 run, 53 skipped, 1 error. The error was a timeout test whose fake server also delayed the new check. The fixture now answers the check; its assertions are unchanged. That module and every other changed test module then passed. The full suite was not repeated locally.
- Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL. CI covers these in separate jobs.
- `tests/test_ollama_locality.py`: 16 run, 16 passed, including real Chromium.
- Ruff, all three Mypy scopes, the phase-5 release gate and the security checks pass.

### After PR #158 merged

Local run on Linux, Python 3.11, 2026-12-24, on the merged code. Only documentation differed from `main`. No real provider was contacted.

- Acceptance command, consent, failure recovery, repair, preview, durability, routes, Chromium consent journey and release-gate modules: 200 run, 200 passed, 0 skipped.
- SQLite recovery modules: 31 run, 31 passed, 0 skipped.
- The full suite was not repeated locally for this documentation change.

### PR #158, before merge

Local run on Linux, Python 3.11.2, 2026-12-23. No real provider was contacted.

- `python -m unittest discover -v`: 1,849 run, 1,796 passed, 53 skipped, 0 failed. Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL.
- Every connection and name lookup made by the suite's Python processes was logged. All 804 connections went to `127.0.0.1`, none to Ollama's port 11434. Eight other host names were looked up without a connection; none is an AI service. Processes that replace `PYTHONPATH`, and Chromium itself, are not in that log.
- The test workflow has no AI key or provider setting.
- **Owner-path rehearsal** in a namespace with no external network, using a disposable database, a real terminal session and a placeholder model name:
  - `prepare-scenario` created the draft.
  - `accept-live` refused the unapproved draft. After approval in the disposable database it printed the full disclosure.
  - `--approve-live` with a wrong phrase stopped.
  - A missing model, output cap or time limit, a `:cloud` model, and piped input were each refused.
  - It made no connection attempts and left no generation, consent or provider event.
- Ruff, all three Mypy scopes, the phase-5 release gate and the security check pass.

### PR #157

Local run on Linux, Python 3.11.2, Node 22, 2026-12-23:

- `python -m unittest discover -v`: 1,848 run, 1,795 passed, 53 skipped, 0 failed.
- This includes real Chromium for the consent screen, the acceptance scenario and a generated application, all with a fixture provider.
- The older Product Factory browser journey that failed in earlier runs now passes. Chromium was aborting because it could not find its unpacked fonts under a private `TMPDIR` on a host without system fonts. `tools/browser_qa/bundled_fonts.mjs` fixes the browser drivers; no assertion changed.
- The preflight builds a trivial project in the real sandbox. The first CI run showed that GitHub's Linux runners refuse the sandbox, so a check for installed tools would have let a billable call go ahead on such a host.
- On hosts that refuse the sandbox, including GitHub's Linux runners, the other tests use a declared fixture build result and tests that execute generated code skip. Their evidence is therefore the local run, not CI.
- Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL. CI covers these in separate jobs.
- Ruff, all three Mypy scopes and the phase-5 release gate (143 required artifacts) pass.

CI run IDs for the exact pull-request commit are recorded in the pull request, because adding them here would change the commit they describe.
