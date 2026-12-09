"""Consistency checks for PR #103 Phase 5 Hybrid Architecture documentation."""

from __future__ import annotations

import pathlib
import re
import unittest

_ROOT = pathlib.Path(__file__).resolve().parent.parent

_DOCS = (
    _ROOT / "docs" / "HYBRID_ARCHITECTURE.md",
    _ROOT / "docs" / "ARCHITECTURE_DECISIONS.md",
    _ROOT / "docs" / "CLOUD_SECURITY_MODEL.md",
    _ROOT / "docs" / "HYBRID_MIGRATION_PLAN.md",
)

_REFERENCED_EXISTING_FILES = (
    "ai_earn/local_server.py",
    "ai_earn/auth.py",
    "ai_earn/auth_storage.py",
    "ai_earn/state_storage.py",
    "ai_earn/state_authorization.py",
    "ai_earn/postgres_adapter.py",
    "ai_earn/config.py",
    "ai_earn/production_config.py",
    "ai_earn/workspace_api.py",
    "ai_earn/agent_orchestrator.py",
    "ai_earn/task_queue.py",
    "ai_earn/task_runner.py",
    "ai_earn/marketplace_engine.py",
    "ai_earn/product_factory.py",
    "ai_earn/invoices.py",
    "ai_earn/ai_provider_config.py",
    "ai_earn/backup.py",
    "ai_earn/migrations/v33.py",
    "ai_earn/migrations/v34.py",
    "requirements-postgres.txt",
    "tools/security_check.py",
    ".github/workflows/tests.yml",
)


class HybridArchitectureDocsTests(unittest.TestCase):
    def test_all_four_deliverable_docs_exist_and_are_substantive(self) -> None:
        for path in _DOCS:
            self.assertTrue(path.is_file(), f"Missing deliverable: {path}")
            content = path.read_text(encoding="utf-8")
            self.assertGreater(len(content.splitlines()), 40, f"Document too short: {path}")

    def test_referenced_repo_files_exist(self) -> None:
        for rel in _REFERENCED_EXISTING_FILES:
            self.assertTrue((_ROOT / rel).is_file(), f"Referenced file missing: {rel}")

    def test_hybrid_architecture_covers_audit_diagrams_and_hosting(self) -> None:
        text = (_ROOT / "docs" / "HYBRID_ARCHITECTURE.md").read_text(encoding="utf-8")
        for needle in (
            "1ea385cd0315e9af44ebdec9f98bae3ee7d16912",
            "PostgresAdapter",
            "System Architecture Diagram",
            "Data-Flow Diagrams",
            "FastAPI",
            "PostgreSQL",
            "S3",
            "Docker",
            "GitHub Actions",
            "Option A",
            "Option B",
            "never silently fall back",
        ):
            self.assertIn(needle, text)

    def test_adrs_and_security_model_preserve_invariants(self) -> None:
        adr = (_ROOT / "docs" / "ARCHITECTURE_DECISIONS.md").read_text(encoding="utf-8")
        sec = (_ROOT / "docs" / "CLOUD_SECURITY_MODEL.md").read_text(encoding="utf-8")
        for needle in ("ADR-001", "ADR-008", "modular monolith", "Kubernetes", "Kafka", "live_blocked: true"):
            self.assertIn(needle, adr)
        for needle in (
            "Trust Boundaries Diagram",
            "FORCE ROW LEVEL SECURITY",
            "NOBYPASSRLS",
            "__Host-ai_earn_session",
            "X-CSRF-Token",
            "validate_public_fetch_url",
            "sanitize_external_text",
            "live_blocked: true",
        ):
            self.assertIn(needle, sec)

    def test_migration_plan_covers_prs_104_through_109(self) -> None:
        plan = (_ROOT / "docs" / "HYBRID_MIGRATION_PLAN.md").read_text(encoding="utf-8")
        for pr in ("PR #104", "PR #105", "PR #106", "PR #107", "PR #108", "PR #109"):
            self.assertIn(pr, plan)
        for section in ("Dependencies:", "Risks & Mitigations:", "Acceptance Criteria:", "Rollback Strategy:"):
            self.assertGreaterEqual(plan.count(section), 6)

    def test_no_secrets_or_fabricated_dollar_prices_in_docs(self) -> None:
        forbidden_secrets = (
            re.compile(r"BEGIN\s+(?:RSA\s+|EC\s+|OPENSSH\s+)?PRIVATE\s+KEY"),
            re.compile(r"\bsk-[A-Za-z0-9]{16,}"),
            re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
            re.compile(r"\$\d+(?:\.\d+)?\s*/\s*(?:mo|month|hr|hour|GB)\b", re.IGNORECASE),
        )
        for path in _DOCS:
            text = path.read_text(encoding="utf-8")
            for pat in forbidden_secrets:
                self.assertIsNone(pat.search(text), f"Forbidden pattern {pat.pattern} matched in {path}")


if __name__ == "__main__":
    unittest.main()
