# Research — Feature 012

**Source baseline:** active branch `88690e4d7f6c8b375c0817d34ff9b70a2f9f2227`; current `origin/main` `2af9c95a87bca199615866c2246ea68b3c6a29a1`. PR #151 merged to main at `2af9c95`; its source diff was documentation/spec-only. The checkout tree already contains the merged source baseline; no feature branch switch is permitted.

## Findings and decisions

| Question | Evidence | Decision |
|---|---|---|
| Are provider implementations missing? | `ai_earn/ai_assistant.py` contains `OllamaProvider` and `OpenAICompatibleProvider`; `generation/provider_factory.py` resolves explicit config; `tests/test_ai_provider_live.py` exercises the HTTP wire against a real loopback server and asserts zero requests without approval. | Reuse both provider implementations. Do not make a new provider SDK or provider registry. The wire server is contract evidence, not a live AI model run. |
| Is AI-authored generation missing? | `generation/plan.py`, `ai_generator.py`, `validation.py`, `generation/worker.py` implement strict plan/source generation and validated file manifests. Existing Feature 004 acceptance includes real provider-wire and isolated build/repair scenarios; completion ledger says no live model run. | Extend the existing provider call seam and lifecycle integration; do not create a second generator. |
| Is persistence/worker durability missing? | Durable generation jobs, cancellation, lease heartbeat/reclaim, attempt allocation and artifact effect recovery are in place. PR #151 is merged. At-least-once only. | Preserve current queue, artifact receipts, recovery/fencing; add only provider-call evidence that is absent. |
| Is unified lifecycle missing? | Feature 004 M2 / schema v39 binds owner idea/spec/fit/generation/repair/build/test/preview/release approval; `product_lifecycle.py` reconciles AI-generation artifacts. Features 010–011 cover dashboard build and owner review/export. | Reuse lifecycle records and event stream; do not add a second lifecycle table/state machine. |
| Is test/build/repair missing? | `generation/build.py` uses `product_qa` isolated test runner; `generation/repair.py` enforces database attempt cap and immutable snapshots but defaults to one deterministic allow-listed responsive CSS recipe. | Add an opt-in provider-backed repair strategy using bounded genuine failure evidence; keep current failure/integrity gates and retest every candidate. |
| Is artifact integrity/version history missing? | `GeneratedArtifacts`, `GeneratedAttemptArtifacts`, package manifests/digests and P1.2 prepared/accepted receipts are implemented. | Reuse write-once artifact storage; provider events link by digest. Do not duplicate storage. |
| Is real browser QA missing? | Real Chromium is available in pinned `tools/browser_qa/` suites, including generated-app and Product Factory owner journeys, but evidence/ledger describes deterministic template artifacts and owner-claimed observation source. | Extend a real browser harness to execute the actual provider-generated artifact, capture observations in the trusted runner, and bind exact artifact/revision digest. No mock-only claim. |
| Is owner approval missing? | Existing fit acknowledgement, exact-revision approval, lifecycle queue, owner-review, and release-approval actions are implemented. | Require explicit provider-specific disclosure/confirmation at generation initiation; preserve all current approvals and never infer release permission. |
| Is live proof present? | Ledger explicitly says no live-provider run; loopback HTTP tests make real sockets but return test-server completions. | Do not claim live success. Add opt-in acceptance tooling; require separately configured and authorized provider for completion. |

## Constraints / unknowns

- The selected model name, operator-supplied endpoint, data retention terms, and any usage cap for a real acceptance run are runtime/operator decisions. The implementation must fail closed and expose explicit bounds; it must not provision a paid service or guess credentials.
- A live OpenAI-compatible run can incur spend. No such call is part of regular tests or this implementation pass unless separately authorized with a hard cap.
- Namespace sandbox availability is host-specific. A compiled project with unavailable isolation remains `not_executed`/unverified.
- Real Chromium QA is expected to run in the existing Linux test environment; Windows coverage must retain all applicable Python/API/security tests and explicitly report the browser boundary.
- Provider-reported usage/correlation data is not independently verified. Persist provenance labels and hashes, not raw content.
