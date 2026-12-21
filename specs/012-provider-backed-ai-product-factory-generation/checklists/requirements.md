# Feature 012 Specification Checklist

- [x] Existing merged providers, generator, lifecycle, worker, artifacts, QA and browser harness were inspected before scoping.
- [x] Reuse decisions explicitly prevent duplicate generator/lifecycle/storage/browser architecture.
- [x] User stories, requirements, acceptance criteria and testable evidence boundaries are defined.
- [x] Approval-first, no-live-default, no paid provisioning, no deploy/publish/payment/contact, tenant isolation and RLS are explicit.
- [x] Real provider, provider-wire server, template, and real Chromium evidence are distinguished.
- [x] Missing live-provider configuration leaves live acceptance blocked rather than falsely passed.
- [ ] Owner/operator chooses exact provider model, endpoint/retention constraints and hard usage cap before any live acceptance call.
- [x] Review v40 migration approach and confirm exact current API route before implementation.
- [x] Add v41 backup-first consent migration with generated PostgreSQL/RLS schema parity.
