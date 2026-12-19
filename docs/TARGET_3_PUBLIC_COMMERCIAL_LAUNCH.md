# Target 3 — Public Commercial Launch Acceptance

**Decision:** **BLOCKED — not authorized for public commercial launch or live payments.** This document is an acceptance plan and evidence ledger, not proof of acceptance or permission to transact.

**Candidate integrity note:** This acceptance plan's prior candidate reference (`arena/8388f7c5-ai-earn` / `9872a620…`) is historical. Current local checkout is dirty on `arena/47701250-ai-earn` at `7d1dd9893af782807f38ec9e86204f96a21e2419`; fetched `origin/main` is `17163c5a737122764967e16ffc7684bde0467fa7`; PR #144 is open at remote head `81efe3711d3e3446991a6fbef13cdcc60e4bf9f8`. Freeze and record an exact release SHA before an external assessment, production acceptance, or final sign-off. Do not represent the base SHA as the tested working-tree candidate.

## Selected pilot profile

- **Application/database provider target:** DigitalOcean App Platform. The region, budget, managed PostgreSQL plan, and production endpoints are not yet selected or provisioned. App Platform compatibility with the current Compose-based preflight/migration/API/worker deployment topology is not verified.
- **Artifact storage:** AWS S3. The repository's production controls are AWS-S3-specific; verify least-privilege credentials/identity, TLS, public-access blocks, versioning, encryption, policy, restore, and DigitalOcean-to-AWS connectivity on the actual target.
- **Initial cohort limit:** `AI_EARN_PILOT_MAX_USERS=25`; invite-only registration and the dedicated production ops token remain required.
- **Pilot SLO:** HTTP 5xx rate `<= 1%` after at least 20 requests, HTTP p95 `< 1,500 ms`, and zero unresolved critical alerts. These are target criteria only; no production measurements exist.
- **Payment provider:** Razorpay is selected for future evaluation, but is not approved or enabled. The repository's provider flow is sandbox-only; merchant eligibility/KYC, production credentials, webhook configuration, reconciliation, and M11 approval are still outstanding.

## Acceptance gates

Every row must be **PASS** with evidence tied to the frozen release SHA. A repository document, local test, or CI result alone cannot close an external or human gate.

| Gate | Minimum acceptance evidence | Current status |
|---|---|---|
| **Independent security assessment** | Independent auditor's signed report for the exact candidate and agreed local/cloud scope; severity-ranked findings; zero unresolved critical/high findings; remediation and independent retest evidence. | **NOT PERFORMED.** Use `docs/PENTEST_HANDOFF.md`; automated scans are not an independent assessment. |
| **Production infrastructure** | Provisioned target; DigitalOcean PostgreSQL verified against required version, TLS, role separation/RLS, and PITR/restore requirements; AWS S3 private-access, TLS, encryption, versioning, policy, and restore verified; deployed HTTPS API/worker health and secrets rotation recorded. | **NOT PROVISIONED / NOT VERIFIED.** Provider services, region, endpoints, credentials, and cross-cloud tests are outstanding. |
| **Documented product and human acceptance** | Exact-SHA CI and test evidence; completed operator/customer workflow and accessibility walkthrough; recorded defects and disposition; named reviewers, dates, and signed result. Use `docs/LOCAL_OPERATOR_ACCEPTANCE_DRILL.md` and the release acceptance record. | **PENDING.** Existing acceptance procedures are not completed sign-offs. |
| **Approved payment configuration** | Payment provider selected; merchant eligibility/KYC and production account verified; production webhook setup and reconciliation evidence reviewed; all M11 checks passed; Payments, Security, Ops, and final approver sign-offs recorded. | **NOT APPROVED.** Razorpay is selected for evaluation only; no merchant verification, live credentials, or M11 approval exists. Live mode remains blocked in code. |
| **Operational readiness** | Production probes and authenticated ops telemetry verified; alert delivery and named incident owners tested; backup/restore and rollback drills completed; support/escalation and customer communications ready; pilot SLOs met using production evidence. | **NOT VERIFIED.** No production endpoint, on-call evidence, live telemetry, restore drill, or rollback drill exists. |
| **Onboarding and access controls** | Invite-only or closed mode; cohort cap set to 25; registration cap verified under concurrent registration across replicas; dedicated ops Bearer token available via runtime secrets; access, revocation, and audit checks passed. | **Code/tests present; production configuration and live replica verification pending.** |

## Release decision rule

Public commercial launch requires all acceptance gates above to pass for the **same frozen release SHA**, the launch-readiness command to report `ready_for_public_launch: true`, and final human approval. Live payments additionally require the M11 checklist and explicit code-reviewed enablement. Do not infer approval from `AI_EARN_LIVE_APPROVAL`, successful CI, sandbox transactions, or a client-side payment screen; no credential or approval value should be placed in source control or chat.

The readiness tool now reports specific public-launch blockers in both its JSON output and release evidence bundle. Its current default posture remains fail-closed: staging-soak readiness is distinct from commercial-launch readiness, and live payments remain blocked until genuine evidence and approvals are recorded.

## Evidence record — complete only after the checks are actually performed

| Field | Record |
|---|---|
| Frozen release SHA / image digest | NOT RECORDED |
| Independent auditor / report link / retest result | NOT PERFORMED |
| DigitalOcean App Platform region, budget, and deployment endpoint | NOT SELECTED / NOT PROVISIONED |
| AWS S3 bucket controls, restore drill, and cross-cloud test | NOT PROVISIONED / NOT VERIFIED |
| Full-suite + CI evidence for frozen SHA | NOT RECORDED FOR A FROZEN CANDIDATE |
| Human accessibility / product acceptance result | NOT RUN / NOT SIGNED |
| Live payment provider and merchant approval | Razorpay selected for evaluation / NOT APPROVED |
| Operations owner, alert test, incident and rollback drill | NOT RECORDED |
| Final commercial launch decision | **BLOCKED** |
