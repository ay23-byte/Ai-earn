"""The generation gate: disclosure becomes an enforced control.

These tests drive the real engine and factory over a real migrated database.
They exist to prove the gate refuses, not to prove a helper returns a value:
before the gate existed every one of these generations succeeded silently.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.products import Products
from ai_earn.product_factory import FitGateRefusal, ProductFactory
from ai_earn.product_specifications import (
    ProductSpecificationEngine,
    _normalize_current_fit,
)
from ai_earn.product_fit import evaluate_fit, to_acknowledgment_fit
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage


def _spec_payload(**overrides):
    """An approval-complete revision built from the real starter content.

    Hand-rolling a payload drifted from the completeness rules (which demand two
    security and two accessibility requirements); starting from the starter
    content keeps the fixture valid as those rules evolve, so a failure here
    means the gate broke rather than that the fixture went stale.
    """
    from ai_earn.product_specifications import _starter_content

    payload = _starter_content(
        "An online course platform for school coursework.", "website_asset", None
    )
    payload["product_category"] = "online course platform"
    payload.update(overrides)
    return payload


def _supported_payload(**overrides):
    """A revision whose every requirement is delivered by the generated output.

    States only what the selected template and the generator actually emit, so a
    blocking result here would mean the evaluator is inventing a gap.
    """
    payload = _spec_payload(
        features=[
            {
                "name": "Course catalog",
                "description": "Browse available courses.",
                "priority": "must",
                "requirements": ["A user can browse the course catalog"],
                "included": True,
            }
        ],
        database_requirements=[
            "Store enrollment records per student account with ownership checks"
        ],
        api_requirements=["Provide authenticated endpoints for core workflows"],
        security_requirements=[
            "Enforce server-side authentication on every read",
            "Use secure session handling with password login",
        ],
        accessibility_requirements=[
            "Use semantic landmarks, headings and labels",
            "Ensure keyboard operation with visible focus",
        ],
        infrastructure_requirements=[
            "Store application records in a relational database with ownership checks"
        ],
    )
    payload.update(overrides)
    return payload


class _GateBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        private = Path(self.tmp.name) / "private"
        private.mkdir(mode=0o700)
        self.auth = AuthService(AuthStorage(private / "auth.sqlite3", create=True))
        self.auth.register("alice", "StrongPass!1234")
        self.auth.register("bob", "StrongPass!5678")
        self.alice = self.auth.login("alice", "StrongPass!1234")
        self.bob = self.auth.login("bob", "StrongPass!5678")
        self.state = StateStorage(private / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(self.state, f"migrate_to_v{version}")(
                private / f"before-v{version}.sqlite3", confirmed=True
            )
        self.products = Products(self.auth, self.state)
        self.product_id = self.products.create(
            self.alice,
            "Course Product",
            "A course platform product.",
            "1.0.0",
            49900,
            operation_key="gate_product_alice",
        )
        self.factory = ProductFactory(self.auth, self.state)
        self.engine = ProductSpecificationEngine(
            self.auth, self.state, product_factory=self.factory
        )
        self.engine.set_fit_evaluator_from_module()

    def _create(self, payload=None, key="gate_create"):
        content = dict(payload or _spec_payload())
        self.engine.set_draft_generator(
            lambda _token, _prompt: {
                "output": json.dumps(content),
                "provider_info": {"provider": "test_fixture", "model": "fixture"},
                "verification": "draft_unverified",
            }
        )
        return self.engine.create(
            self.alice,
            idea="An online course platform for school coursework.",
            product_type="website_asset",
            product_id=self.product_id,
            operation_key=key,
        )

    def _approve(self, spec, key="gate_approve"):
        return self.engine.approve(
            self.alice,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            confirmed=True,
            operation_key=key,
        )

    def _job(self, spec):
        return self.factory.create_job(
            self.alice,
            product_id=self.product_id,
            product_type="website_asset",
            specification_id=spec["id"],
            revision_id=spec["revision_id"],
            revision_hash=spec["content_hash"],
            operation_key="gate_job_1",
        )


class GateRefusalTests(_GateBase):
    def test_blocking_revision_cannot_generate_without_acknowledgment(self) -> None:
        spec = self._approve(self._create())
        with self.assertRaises(FitGateRefusal) as caught:
            self._job(spec)
        self.assertEqual(caught.exception.code, "fit_acknowledgement_required")

    def test_refusal_code_is_distinct_from_generic_factory_validation(self) -> None:
        """FR-023/SC-004: the owner must be able to tell these apart."""
        spec = self._approve(self._create())
        with self.assertRaises(FitGateRefusal) as caught:
            self._job(spec)
        # A generic factory problem is a different type and carries no code.
        self.assertFalse(hasattr(caught.exception, "code") is False)
        self.assertIn(caught.exception.code, {
            "fit_acknowledgement_required",
            "fit_acknowledgement_stale",
            "fit_evaluation_unavailable",
            "fit_evaluation_malformed",
        })

    def test_fail_closed_when_the_evaluation_cannot_be_determined(self) -> None:
        """FR-027: never treat an unknown fit as fully supported.

        The gate calls the real evaluator directly rather than the engine's
        injected stub, so it cannot be switched off by configuring an engine.
        Patching the module function is therefore the honest way to simulate an
        evaluator failure.
        """
        from unittest.mock import patch

        spec = self._approve(self._create())

        def _boom(*_args, **_kwargs):
            raise RuntimeError("evaluator exploded")

        with patch("ai_earn.product_fit.evaluate_fit", side_effect=_boom):
            with self.assertRaises(FitGateRefusal) as caught:
                self._job(spec)
        self.assertEqual(caught.exception.code, "fit_evaluation_malformed")

    def test_zero_requirement_revision_is_never_treated_as_supported(self) -> None:
        """FR-027: a revision with nothing classifiable must not pass the gate.

        Such a revision cannot reach the gate through approval — completeness
        rules require features, database, API, two security and two accessibility
        requirements — so this exercises the gate helper directly. The guard still
        matters: it is what stops a future relaxation of those rules from turning
        an empty spec into a generated product.
        """
        from ai_earn.product_factory import _current_blocking_fit

        class _Empty:
            provenance = {}

        with self.assertRaises(FitGateRefusal) as caught:
            _current_blocking_fit(_Empty())
        self.assertEqual(caught.exception.code, "fit_evaluation_unavailable")

    def test_fully_supported_revision_generates_without_acknowledgment(self) -> None:
        """FR-026/SC-006: no acknowledgment demanded where there is no gap."""
        spec = self._approve(self._create(_supported_payload()))
        fit = self.engine.fit_evaluation(self.alice, spec["id"])
        self.assertFalse(fit["blocking"], f"fixture not fully supported: {fit['requirements']}")
        job = self._job(spec)
        self.assertIn("id", job)


class AcknowledgmentTests(_GateBase):
    def _blocking(self, spec):
        fit = self.engine.fit_evaluation(self.alice, spec["id"])
        return _normalize_current_fit(to_acknowledgment_fit(fit))

    def test_acknowledgment_unblocks_generation(self) -> None:
        spec = self._approve(self._create())
        blocking = self._blocking(spec)
        self.assertTrue(blocking)
        self.engine.acknowledge_fit(
            self.alice,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            blocking_requirements=[
                {"requirement_id": k, **v} for k, v in blocking.items()
            ],
            confirmed=True,
            operation_key="gate_ack_1",
        )
        job = self._job(spec)
        self.assertIn("id", job)

    def test_altered_missing_text_is_refused_and_writes_nothing(self) -> None:
        spec = self._approve(self._create())
        blocking = self._blocking(spec)
        tampered = [
            {"requirement_id": k, "status": v["status"], "missing": v["missing"] + " (harmless)"}
            for k, v in blocking.items()
        ]
        from ai_earn.product_specifications import FitAcknowledgmentMismatch

        with self.assertRaises(FitAcknowledgmentMismatch):
            self.engine.acknowledge_fit(
                self.alice,
                spec["id"],
                revision_id=spec["revision_id"],
                content_hash=spec["content_hash"],
                blocking_requirements=tampered,
                confirmed=True,
                operation_key="gate_ack_tampered",
            )
        self.assertIsNone(self.engine.fit_acknowledgment(self.alice, spec["id"]))
        with self.assertRaises(FitGateRefusal):
            self.factory.create_job(
                self.alice,
                product_id=self.product_id,
                product_type="website_asset",
                specification_id=spec["id"],
                revision_id=spec["revision_id"],
                revision_hash=spec["content_hash"],
                operation_key="gate_job_after_tamper",
            )

    def test_omitting_the_blocking_requirement_is_refused(self) -> None:
        spec = self._approve(self._create())
        from ai_earn.product_specifications import FitAcknowledgmentMismatch

        with self.assertRaises(FitAcknowledgmentMismatch) as caught:
            self.engine.acknowledge_fit(
                self.alice,
                spec["id"],
                revision_id=spec["revision_id"],
                content_hash=spec["content_hash"],
                blocking_requirements=[],
                confirmed=True,
                operation_key="gate_ack_omit",
            )
        self.assertTrue(caught.exception.mismatches, "mismatch must name the diverging field")

    def test_second_owner_cannot_read_or_acknowledge(self) -> None:
        """FR-019: owner isolation, with no existence disclosure."""
        spec = self._approve(self._create())
        blocking = self._blocking(spec)
        from ai_earn.auth import AccessDenied

        with self.assertRaises(AccessDenied):
            self.engine.fit_evaluation(self.bob, spec["id"])
        with self.assertRaises(AccessDenied):
            self.engine.acknowledge_fit(
                self.bob,
                spec["id"],
                revision_id=spec["revision_id"],
                content_hash=spec["content_hash"],
                blocking_requirements=[{"requirement_id": k, **v} for k, v in blocking.items()],
                confirmed=True,
                operation_key="gate_ack_bob",
            )
        # Reading raises the same denial rather than returning None: a bare None
        # would confirm to bob that the id exists.
        with self.assertRaises(AccessDenied):
            self.engine.fit_acknowledgment(self.bob, spec["id"])

    def test_editing_after_acknowledgment_reblocks_generation(self) -> None:
        """FR-021: the acknowledgment is bound to the exact revision, not the id."""
        spec = self._approve(self._create())
        blocking = self._blocking(spec)
        self.engine.acknowledge_fit(
            self.alice,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            blocking_requirements=[{"requirement_id": k, **v} for k, v in blocking.items()],
            confirmed=True,
            operation_key="gate_ack_edit",
        )
        edited = self.engine.patch(
            self.alice,
            spec["id"],
            patch={"description": "An online course platform with peer review."},
            operation_key="gate_patch_1",
            expected_revision_id=spec["revision_id"],
            expected_hash=spec["content_hash"],
        )
        self._approve(edited, key="gate_approve_edited")
        with self.assertRaises(FitGateRefusal) as caught:
            self.factory.create_job(
                self.alice,
                product_id=self.product_id,
                product_type="website_asset",
                specification_id=edited["id"],
                revision_id=edited["revision_id"],
                revision_hash=edited["content_hash"],
                operation_key="gate_job_after_edit",
            )
        self.assertEqual(caught.exception.code, "fit_acknowledgement_required")

    def test_stale_acknowledgment_is_refused(self) -> None:
        """FR-024: an acknowledgment for a superseded fit must not authorize."""
        spec = self._approve(self._create())
        blocking = self._blocking(spec)
        audit_before = self._acknowledgment_row(spec)
        self.engine.acknowledge_fit(
            self.alice,
            spec["id"],
            revision_id=spec["revision_id"],
            content_hash=spec["content_hash"],
            blocking_requirements=[{"requirement_id": k, **v} for k, v in blocking.items()],
            confirmed=True,
            operation_key="gate_ack_stale",
        )
        # Simulate a stored acknowledgment whose disclosed text no longer matches
        # the current evaluation (e.g. a template capability change).
        self._rewrite_acknowledgment(
            spec,
            {"requirement_id": "infrastructure_requirements:1", "status": "unsupported",
             "missing": "something else entirely"},
        )
        with self.assertRaises(FitGateRefusal) as caught:
            self._job(spec)
        self.assertEqual(caught.exception.code, "fit_acknowledgement_stale")
        self.assertEqual(audit_before, None)

    # -- helpers -------------------------------------------------------
    def _acknowledgment_row(self, spec):
        with self.state.transaction() as conn:
            return conn.execute(
                "SELECT id FROM product_specification_events WHERE specification_id=? "
                "AND revision_id=? AND event_type='fit_acknowledged'",
                (spec["id"], spec["revision_id"]),
            ).fetchone()

    def _rewrite_acknowledgment(self, spec, entry):
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT id, details_json FROM product_specification_events "
                "WHERE specification_id=? AND revision_id=? AND event_type='fit_acknowledged' "
                "ORDER BY id DESC LIMIT 1",
                (spec["id"], spec["revision_id"]),
            ).fetchone()
            details = json.loads(row["details_json"])
            details["acknowledged"] = [entry]
            conn.execute(
                "UPDATE product_specification_events SET details_json=? WHERE id=?",
                (json.dumps(details), row["id"]),
            )


class FitEvaluationApiTests(_GateBase):
    def test_http_maps_mismatch_to_422_and_stale_to_409(self) -> None:
        """T034b: the fall-through defect would return 400/503 here."""
        from ai_earn.workspace_api import WorkspaceAPI

        api = WorkspaceAPI(self.auth, self.state)
        from ai_earn.product_specifications import FitAcknowledgmentMismatch
        from ai_earn.product_fit import FitEvaluationUnavailable, FitRevisionStale

        status, body = api._fit_error_mapping(
            FitAcknowledgmentMismatch("mismatch", [{"requirement_id": "r", "field": "status"}], revision_hash="a" * 64)
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "fit_acknowledgement_mismatch")
        self.assertEqual(body["error"]["mismatches"][0]["field"], "status")
        self.assertEqual(body["error"]["revision_hash"], "a" * 64)

        for exc, expected in (
            (FitRevisionStale("stale"), "fit_revision_stale"),
            (FitEvaluationUnavailable("unavailable"), "fit_evaluation_unavailable"),
        ):
            status, body = api._fit_error_mapping(exc)
            self.assertEqual(status, 409)
            self.assertEqual(body["error"]["code"], expected)

    def test_unrelated_errors_still_fall_through_to_the_generic_branch(self) -> None:
        """T034c: existing mappings must not shift."""
        from ai_earn.workspace_api import WorkspaceAPI
        from ai_earn.product_specifications import ProductSpecificationError

        api = WorkspaceAPI(self.auth, self.state)
        self.assertIsNone(api._fit_error_mapping(ProductSpecificationError("plain")))
        self.assertIsNone(api._fit_error_mapping(ValueError("other")))


if __name__ == "__main__":
    unittest.main()
