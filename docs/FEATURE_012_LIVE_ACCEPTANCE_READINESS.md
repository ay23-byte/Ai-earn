# Feature 012 — live-acceptance readiness

**No live-provider acceptance has occurred.** No real provider, model list or Ollama endpoint was contacted while preparing this. Every test below uses fixtures or a loopback stand-in for the provider.

This document succeeds [`FEATURE_012_POST_PR155_AUDIT.md`](FEATURE_012_POST_PR155_AUDIT.md), which was written before PR #156 merged.

## Baseline

- `main` at `3d559b4e16fbc69ba678809a5bbf10ac11bcbce0`, the merge commit of PR #156 (head `56196f2357630725aed3bed3dce880654306ae65`, merged 2026-12-22).
- PR #156 head CI: Python `51056555205` and `51056544257`, Cloud Staging `51056555180` and `51056544266`, all successful.
- Post-merge `main` CI: Python `51123851088` (6/6 jobs) and Cloud Staging `51123851345`, both successful. The staging deploy-hook job was skipped.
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

No migration, second consent system, queue or evidence store was added.

## Requirement matrix

`IMPLEMENTED_AND_VERIFIED` needs merged code with evidence. The new code is not merged, so it is classed `IMPLEMENTED_NOT_END_TO_END_VERIFIED` at most. "Live" is `tests/test_generation_live_acceptance.py`.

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
   | `AI_EARN_GENERATION_TIMEOUT_SECONDS` | optional, 1–600 | optional, 1–600 |
   | `AI_EARN_LIVE_AI_APPROVED` | leave unset | `1` |
   | `AI_EARN_LIVE_AI_API_KEY` | leave unset | load from your secret manager |

   A one-page site has to fit in one response, so 1024 output tokens is probably too few. A response cut at the limit fails the run and is not resent.
4. `python -m ai_earn generation prepare-scenario` creates a draft. In the app, review it, approve it and acknowledge its fit.
5. `python -m ai_earn generation accept-live --specification <id>` prints the disclosure and contacts nobody.
6. Add `--approve-live` to be asked for the exact confirmation phrase. This is the step that contacts the provider. Expect two calls, or up to four with repairs. The hard limit is 12.
7. `python -m ai_earn generation live-report --generation <id> --export <new directory>` exports the report, screenshots and source.
8. `python -m ai_earn generation live-review --generation <id>` records your decision. It does not approve a release, publish or deploy.

After an interruption or timeout, run `live-verify --generation <id>`. It never calls the provider. Do not authorize a second run until you have checked whether the first one was charged.

## Results a run can report

`passed`, `failed`, `blocked` (host or browser unavailable), `cancelled` and `outcome_unknown`. A failure also names its stage: provider, generation, generation validation, build, repair, provenance, artifact or browser.

## Limits

- Provider and model names are what the endpoint reports. They are not attested. If the `external` address is loopback, only the owner can confirm that a real model is listening there.
- Local SQLite evidence is append-only by convention. It is not tamper-proof against the person running the machine.
- The runner works on the local SQLite stores. It has no PostgreSQL mode. The staging Compose worker is not wired for Ollama.
- The checks for invented prices, contacts and claims match concrete patterns only. The owner must still read the page.
- The scenario uses labelled placeholders where owner facts are missing. The result is a review draft, not a finished site.

## Verification record

Local run on Linux, Python 3.11.2, Node 22, 2026-12-23:

- `python -m unittest discover -v`: 1,848 run, 1,795 passed, 53 skipped, 0 failed.
- This includes real Chromium for the consent screen, the acceptance scenario and a generated application, all with a fixture provider.
- The older Product Factory browser journey that failed in earlier runs now passes. Chromium was aborting because it could not find its unpacked fonts under a private `TMPDIR` on a host without system fonts. `tools/browser_qa/bundled_fonts.mjs` fixes the browser drivers; no assertion changed.
- The preflight builds a trivial project in the real sandbox. The first CI run showed that GitHub's Linux runners refuse the sandbox, so a check for installed tools would have let a billable call go ahead on such a host.
- On hosts that refuse the sandbox, including GitHub's Linux runners, the other tests use a declared fixture build result and tests that execute generated code skip. Their evidence is therefore the local run, not CI.
- Skips: 27 need FastAPI, httpx or uvicorn; 17 need real Windows; 9 need PostgreSQL. CI covers these in separate jobs.
- Ruff, all three Mypy scopes and the phase-5 release gate (143 required artifacts) pass.

CI run IDs for the exact pull-request commit are recorded in the pull request, because adding them here would change the commit they describe.
