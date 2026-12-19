# Tasks: Headless Browser Smoke for Product QA Preview

**Spec:** `spec.md` · **Plan:** `plan.md`
**Branch:** `arena/47701250-ai-earn`

- [x] **T001 — Pin isolated browser-test tooling.** Added exact test-only dependencies, lockfile and local `node_modules` ignore; verified no Python/application runtime dependency change.
- [x] **T002 — Exercise production preview code.** `tools/browser_qa/smoke.mjs` extracts production document/message functions and loads the production runtime/CSS in a real Chromium sandboxed iframe.
- [x] **T003 — Assert browser contract.** The smoke verifies opaque origin, CSP, source/channel checks, six check results, navigation, native form validity, keyboard focus, 1280/768/390 responsiveness, console errors and forbidden network requests; it fails closed.
- [x] **T004 — Add focused CI gate.** Added the pinned Node install and smoke command on Linux/Python 3.13 only. **The new CI step has not yet been observed on this dirty worktree.**
- [x] **T005 — Verify and document precisely.** The smoke and focused frontend/Product QA/security tests passed after the CSP integrity correction; captured branch/base, per-file SHA-256 values, limitations, and exact local/remote evidence boundaries in `docs/BROWSER_QA_SMOKE_EVIDENCE.md`; updated the ledger, feature matrix, README, and testing history. This worktree remains dirty and has no exact commit SHA or CI attestation.
