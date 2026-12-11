"""Fit acknowledgment persistence, strict mismatch rejection and isolation.

Covers Phase 1 (T027 persistence) and the FR-008a strict-comparison contract:
requirement ids, fit statuses and missing-functionality text must match the
current fit evaluation exactly, and a rejection must leave the database
byte-identical so a failed attempt can never unlock generation later.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_earn.auth import AuthService, AccessDenied
from ai_earn.auth_storage import AuthStorage
from ai_earn.product_specifications import (
    FitAcknowledgmentMismatch,
    ProductSpecificationEngine,
    ProductSpecificationError,
)
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage


def _fit(requirements):
    """Build a fit evaluation shape as data-model.md defines it."""
    return [
        {
            "requirement_id": requirement_id,
            "text": text,
            "status": status,
            "reason": "mapped to the emitted template configuration",
            "missing": missing,
            "evidence": [] if status == "unsupported" else ["route:/items"],
        }
        for requirement_id, text, status, missing in requirements
    ]


class FitAcknowledgmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.private = Path(self.tmp.name) / "private"
        if os.name == "nt":
            from ai_earn.windows_security import create_private_directory

            create_private_directory(self.private)
        else:
            self.private.mkdir(mode=0o700)
        self.password_patch = patch("ai_earn.auth.PASSWORD_ITERATIONS", 1000)
        self.password_patch.start()
        self.addCleanup(self.password_patch.stop)
        self.auth = AuthService(AuthStorage(self.private / "auth.sqlite3", create=True))
        self.auth.register("alice", "StrongPass!1234")
        self.auth.register("bob", "StrongPass!5678")
        self.alice = self.auth.login("alice", "StrongPass!1234")
        self.bob = self.auth.login("bob", "StrongPass!5678")
        self.state = StateStorage(self.private / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(
                self.private / f"before-v{version}.sqlite3", confirmed=True
            )
        self.products = Products(self.auth, self.state)
        self.product_id = self.products.create(
            self.alice,
            "Study Planning Toolkit",
            "A practical and accessible study planning product.",
            "1.0.0",
            49900,
            operation_key="fit_product_alice",
        )
        self.engine = ProductSpecificationEngine(self.auth, self.state)
        self.fit = _fit(
            [
                ("req-1", "Weekly study plan", "supported", ""),
                ("req-2", "Quiz grading", "partially_supported", "Only manual grading."),
                ("req-3", "Payments", "unsupported", "All payment collection and settlement."),
            ]
        )
        self.engine.set_fit_evaluator(lambda model: self.fit)
        self.spec = self.engine.create(
            self.alice,
            idea="Create a study planner with quizzes and weekly progress tracking for students.",
            product_type="website_asset",
            product_id=self.product_id,
            operation_key="fit_create_case",
        )
        self.acknowledged = [
            {"requirement_id": "req-2", "status": "partially_supported", "missing": "Only manual grading."},
            {"requirement_id": "req-3", "status": "unsupported", "missing": "All payment collection and settlement."},
        ]

    # -- helpers ---------------------------------------------------------

    def _acknowledge(self, entries, *, key="fit_ack_case", spec=None, token=None):
        target = self.spec if spec is None else spec
        return self.engine.acknowledge_fit(
            self.alice if token is None else token,
            target["id"],
            revision_id=target["revision_id"],
            content_hash=target["content_hash"],
            blocking_requirements=entries,
            confirmed=True,
            operation_key=key,
        )

    def _event_count(self) -> int:
        with self.state.transaction() as conn:
            return conn.execute(
                "SELECT count(*) FROM product_specification_events WHERE event_type='fit_acknowledged'"
            ).fetchone()[0]

    def _snapshot(self):
        """Full fingerprint of the rows a rejected acknowledgment must not touch."""
        with self.state.transaction() as conn:
            events = conn.execute(
                "SELECT id,event_type,content_hash,operation_key,details_json FROM product_specification_events ORDER BY id"
            ).fetchall()
            audit = conn.execute("SELECT id,event,resource_id FROM state_audit ORDER BY id").fetchall()
        return [tuple(row) for row in events], [tuple(row) for row in audit]

    # -- persistence -----------------------------------------------------

    def test_acknowledgment_persists_every_required_field(self) -> None:
        self._acknowledge(self.acknowledged)
        stored = self.engine.fit_acknowledgment(self.alice, self.spec["id"])
        self.assertIsNotNone(stored)
        self.assertEqual(stored["revision_id"], self.spec["revision_id"])
        self.assertEqual(stored["content_hash"], self.spec["content_hash"])
        self.assertEqual(stored["operation_key"], "fit_ack_case")
        self.assertEqual(stored["details"]["acknowledged"], self.acknowledged)
        self.assertGreaterEqual(stored["created_at"], 0)

    def test_acknowledgment_is_audited(self) -> None:
        self._acknowledge(self.acknowledged)
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT event FROM state_audit WHERE event='product_specification_fit_acknowledged'"
            ).fetchone()
        self.assertIsNotNone(row)

    def test_missing_acknowledgment_returns_none(self) -> None:
        self.assertIsNone(self.engine.fit_acknowledgment(self.alice, self.spec["id"]))

    def test_idempotent_replay_does_not_duplicate(self) -> None:
        self._acknowledge(self.acknowledged)
        before = self._event_count()
        self._acknowledge(self.acknowledged)
        self.assertEqual(self._event_count(), before)

    def test_idempotency_key_cannot_be_reused_for_another_operation(self) -> None:
        self._acknowledge(self.acknowledged)
        with self.assertRaises(ProductSpecificationError):
            self.engine.approve(
                self.alice,
                self.spec["id"],
                revision_id=self.spec["revision_id"],
                content_hash=self.spec["content_hash"],
                confirmed=True,
                operation_key="fit_ack_case",
            )

    # -- strict mismatch (FR-008a) ---------------------------------------

    def test_altered_missing_text_is_rejected(self) -> None:
        tampered = [dict(entry) for entry in self.acknowledged]
        tampered[0]["missing"] = "Only manual grading"  # trailing period removed
        with self.assertRaises(FitAcknowledgmentMismatch) as caught:
            self._acknowledge(tampered)
        self.assertEqual(caught.exception.mismatches[0]["field"], "missing")

    def test_altered_status_is_rejected(self) -> None:
        tampered = [dict(entry) for entry in self.acknowledged]
        tampered[0]["status"] = "supported"
        with self.assertRaises(FitAcknowledgmentMismatch) as caught:
            self._acknowledge(tampered)
        self.assertIn("status", [m["field"] for m in caught.exception.mismatches])

    def test_omitted_blocking_requirement_is_rejected(self) -> None:
        with self.assertRaises(FitAcknowledgmentMismatch) as caught:
            self._acknowledge(self.acknowledged[:1])
        self.assertEqual(caught.exception.mismatches[0]["submitted"], "omitted")

    def test_extra_non_blocking_requirement_is_rejected(self) -> None:
        extra = self.acknowledged + [
            {"requirement_id": "req-1", "status": "supported", "missing": "nothing"}
        ]
        with self.assertRaises(FitAcknowledgmentMismatch) as caught:
            self._acknowledge(extra)
        self.assertEqual(caught.exception.mismatches[0]["current"], "not blocking")

    def test_unknown_field_is_rejected(self) -> None:
        tampered = [dict(entry) for entry in self.acknowledged]
        tampered[0]["priority"] = "high"
        with self.assertRaises(FitAcknowledgmentMismatch):
            self._acknowledge(tampered)

    def test_duplicate_requirement_is_rejected(self) -> None:
        with self.assertRaises(FitAcknowledgmentMismatch):
            self._acknowledge(self.acknowledged + [self.acknowledged[0]])

    def test_stale_content_hash_is_rejected(self) -> None:
        with self.assertRaises(ProductSpecificationError):
            self.engine.acknowledge_fit(
                self.alice,
                self.spec["id"],
                revision_id=self.spec["revision_id"],
                content_hash="0" * 64,
                blocking_requirements=self.acknowledged,
                confirmed=True,
                operation_key="fit_ack_stale",
            )

    def test_confirmation_is_required(self) -> None:
        with self.assertRaises(ProductSpecificationError):
            self.engine.acknowledge_fit(
                self.alice,
                self.spec["id"],
                revision_id=self.spec["revision_id"],
                content_hash=self.spec["content_hash"],
                blocking_requirements=self.acknowledged,
                confirmed=False,
                operation_key="fit_ack_unconfirmed",
            )

    # -- atomicity (SC-011) ----------------------------------------------

    def test_rejected_acknowledgment_writes_nothing(self) -> None:
        before = self._snapshot()
        tampered = [dict(entry) for entry in self.acknowledged]
        tampered[1]["missing"] = "Payments are mostly fine."
        with self.assertRaises(FitAcknowledgmentMismatch):
            self._acknowledge(tampered)
        self.assertEqual(self._snapshot(), before)
        self.assertIsNone(self.engine.fit_acknowledgment(self.alice, self.spec["id"]))

    def test_repeated_rejections_leave_no_residue(self) -> None:
        before = self._snapshot()
        for _ in range(3):
            with self.assertRaises(FitAcknowledgmentMismatch):
                self._acknowledge(self.acknowledged[:1], key="fit_ack_repeat")
        self.assertEqual(self._snapshot(), before)

    # -- binding / invalidation ------------------------------------------

    def test_edit_after_acknowledgment_invalidates_it(self) -> None:
        self._acknowledge(self.acknowledged)
        edited = self.engine.patch(
            self.alice,
            self.spec["id"],
            patch={"description": "Add a note after acknowledging the fit."},
            operation_key="fit_patch_after_ack",
            expected_revision_id=self.spec["revision_id"],
            expected_hash=self.spec["content_hash"],
        )
        self.assertNotEqual(edited["content_hash"], self.spec["content_hash"])
        # The current revision carries no acknowledgment, so generation stays
        # blocked after any edit (FR-008, SC-011).
        self.assertIsNone(self.engine.fit_acknowledgment(self.alice, self.spec["id"]))
        # The old record survives, still bound to the hash it was made against,
        # and cannot be transplanted onto the new revision.
        old = self.engine.fit_acknowledgment(
            self.alice, self.spec["id"], revision_id=self.spec["revision_id"]
        )
        self.assertEqual(old["content_hash"], self.spec["content_hash"])
        self.assertNotEqual(old["content_hash"], edited["content_hash"])

    def test_acknowledgment_is_bound_to_the_acknowledged_revision(self) -> None:
        self._acknowledge(self.acknowledged)
        edited = self.engine.patch(
            self.alice,
            self.spec["id"],
            patch={"description": "Second revision of the specification."},
            operation_key="fit_patch_binding",
            expected_revision_id=self.spec["revision_id"],
            expected_hash=self.spec["content_hash"],
        )
        newer = self.engine.fit_acknowledgment(self.alice, self.spec["id"], revision_id=edited["revision_id"])
        self.assertIsNone(newer)

    # -- isolation -------------------------------------------------------

    def test_other_owner_cannot_read_acknowledgment(self) -> None:
        self._acknowledge(self.acknowledged)
        with self.assertRaises(AccessDenied):
            self.engine.fit_acknowledgment(self.bob, self.spec["id"])

    def test_other_owner_cannot_acknowledge(self) -> None:
        with self.assertRaises(AccessDenied):
            self._acknowledge(self.acknowledged, token=self.bob, key="fit_ack_bob")

    def test_no_fit_evaluator_refuses_instead_of_inventing_a_fit(self) -> None:
        bare = ProductSpecificationEngine(self.auth, self.state)
        with self.assertRaises(ProductSpecificationError):
            bare.acknowledge_fit(
                self.alice,
                self.spec["id"],
                revision_id=self.spec["revision_id"],
                content_hash=self.spec["content_hash"],
                blocking_requirements=self.acknowledged,
                confirmed=True,
                operation_key="fit_ack_no_evaluator",
            )
        self.assertIsNone(self.engine.fit_acknowledgment(self.alice, self.spec["id"]))


if __name__ == "__main__":
    unittest.main()
