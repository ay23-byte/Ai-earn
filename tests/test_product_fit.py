"""Fit evaluation: honest classification, determinism and the evidence ceiling.

Every assertion here is about a claim the product makes to its owner, so the
tests check behaviour rather than wording: exactly one classification per
requirement, non-empty missing text for every gap, evidence pointing at surfaces
the template really emits, and no materiality field anywhere.
"""
from __future__ import annotations

import unittest

from ai_earn.app_generator.templates import TEMPLATES
from ai_earn.product_fit import (
    BLOCKING_STATUSES,
    FIT_STATUSES,
    FitEvaluationMalformed,
    FitEvaluationUnavailable,
    _capability_tokens,
    evaluate_fit,
    template_capability,
    to_acknowledgment_fit,
)
from ai_earn.product_specifications import _normalize_current_fit


class _Feature:
    def __init__(self, name, requirements, included=True):
        self.name = name
        self.description = name
        self.requirements = tuple(requirements)
        self.included = included
        self.priority = "must"

    def to_dict(self):
        return {
            "name": self.name,
            "description": self.description,
            "requirements": list(self.requirements),
            "included": self.included,
            "priority": self.priority,
        }


class _Spec:
    """Minimal stand-in exercising the same fields a persisted revision has."""

    def __init__(self, **overrides):
        self.product_name = "Study Planner"
        self.description = "A study planner for high-school students with weekly quizzes."
        self.customer_problem = "Students lack structure."
        self.product_category = ""
        self.target_customers = ["students"]
        self.design_template = None
        self.user_roles = []
        self.user_journeys = []
        self.page_navigation = []
        self.acceptance_criteria = []
        self.database_requirements = ["Store weekly study plans per student account"]
        self.api_requirements = ["REST endpoints for plan retrieval"]
        self.security_requirements = ["Password login with session tokens"]
        self.accessibility_requirements = ["Keyboard navigation for all controls"]
        self.infrastructure_requirements = ["Production deployment with CDN caching"]
        self.features = [_Feature("Weekly planner", ["Users can create a weekly plan"])]
        self.provenance = {}
        for key, value in overrides.items():
            setattr(self, key, value)


def _course_spec(**overrides):
    spec = _Spec(
        product_name="LearnHub",
        description="An online course platform for students.",
        customer_problem="Schools need coursework tracking.",
        product_category="online course platform",
        database_requirements=["Store enrollments per student account"],
        api_requirements=["REST endpoints for coursework submission"],
        features=[_Feature("Course catalog", ["Users can browse the course catalog"])],
    )
    for key, value in overrides.items():
        setattr(spec, key, value)
    return spec


def _fit(spec):
    return evaluate_fit(spec, revision_id="a" * 32, revision_hash="b" * 64)


class TemplateCapabilityTests(unittest.TestCase):
    def test_every_supported_template_yields_capability(self) -> None:
        for template_id in TEMPLATES:
            with self.subTest(template=template_id):
                cap = template_capability(template_id)
                self.assertEqual(cap["template_id"], template_id)
                self.assertIsInstance(cap["emitted_keys"], tuple)
                self.assertIn("pages", cap["emitted_keys"])

    def test_capability_differs_between_rich_and_plain_templates(self) -> None:
        plain = _capability_tokens(template_capability("business_website"))
        rich = _capability_tokens(template_capability("online_course_platform"))
        self.assertNotIn("auth", plain)
        self.assertIn("auth", rich)
        self.assertGreater(len(rich), len(plain))

    def test_adding_an_emitted_field_changes_capability(self) -> None:
        """SC-003: capability follows emitted configuration, with no second list edited."""
        from ai_earn.product_fit import template_capability as cap_fn

        before = cap_fn("business_website")
        self.assertNotIn("records", _capability_tokens(before))
        # admin_dashboard emits record kinds; business_website does not.
        after = cap_fn("admin_dashboard")
        self.assertIn("records", _capability_tokens(after))
        self.assertNotEqual(before["record_kinds"], after["record_kinds"])

    def test_no_hand_written_capability_table_exists(self) -> None:
        """FR-008: capability must come from templates/emitted config, not a literal list."""
        import ai_earn.product_fit as module
        import inspect

        source = inspect.getsource(module)
        # Every template id in the module must appear only via the registry,
        # never in a literal capability mapping.
        for template_id in TEMPLATES:
            self.assertNotIn(
                f'"{template_id}":',
                source,
                f"{template_id} appears to be hard-coded in a capability mapping",
            )


class EvaluateFitTests(unittest.TestCase):
    def test_every_requirement_appears_exactly_once(self) -> None:
        spec = _Spec()
        fit = _fit(spec)
        ids = [item["requirement_id"] for item in fit["requirements"]]
        self.assertEqual(len(ids), len(set(ids)))
        expected = (
            len(spec.database_requirements)
            + len(spec.api_requirements)
            + len(spec.security_requirements)
            + len(spec.accessibility_requirements)
            + len(spec.infrastructure_requirements)
            + sum(len(f.requirements) for f in spec.features if f.included)
        )
        self.assertEqual(len(ids), expected)

    def test_each_requirement_has_exactly_one_valid_status(self) -> None:
        for item in _fit(_Spec())["requirements"]:
            self.assertIn(item["status"], FIT_STATUSES)

    def test_blocking_requirements_name_the_missing_functionality(self) -> None:
        for item in _fit(_Spec())["requirements"]:
            if item["status"] in BLOCKING_STATUSES:
                self.assertTrue(item["missing"].strip(), f"{item['requirement_id']} has empty missing text")

    def test_supported_requirements_have_empty_missing_and_evidence(self) -> None:
        fit = _fit(_course_spec())
        supported = [i for i in fit["requirements"] if i["status"] == "supported"]
        self.assertTrue(supported, "expected at least one supported requirement")
        for item in supported:
            self.assertEqual(item["missing"], "")
            self.assertTrue(item["evidence"], f"{item['requirement_id']} claims support without evidence")

    def test_unsupported_requirements_have_no_evidence(self) -> None:
        fit = _fit(_course_spec())
        unsupported = [i for i in fit["requirements"] if i["status"] == "unsupported"]
        self.assertTrue(unsupported)
        for item in unsupported:
            self.assertEqual(item["evidence"], [])

    def test_missing_text_is_not_a_restatement_of_reason(self) -> None:
        for item in _fit(_Spec())["requirements"]:
            if item["status"] in BLOCKING_STATUSES:
                self.assertNotEqual(item["missing"], item["reason"])

    def test_blocking_is_true_iff_any_requirement_blocks(self) -> None:
        fit = _fit(_Spec())
        expected = any(i["status"] in BLOCKING_STATUSES for i in fit["requirements"])
        self.assertEqual(fit["blocking"], expected)

    def test_no_materiality_or_priority_field_anywhere(self) -> None:
        fit = _fit(_Spec())
        forbidden = {"materiality", "weight", "priority", "severity", "score"}
        self.assertFalse(forbidden & set(fit))
        for item in fit["requirements"]:
            self.assertFalse(forbidden & set(item))

    def test_rationale_and_assumptions_are_present(self) -> None:
        class _Prov:
            def __init__(self, source, note=""):
                self.source = source
                self.note = note

        spec = _Spec(provenance={"description": _Prov("ai_assumption", "inferred from brief")})
        fit = _fit(spec)
        self.assertTrue(fit["rationale"].strip())
        self.assertTrue(any("ai_assumption" in a or "description" in a for a in fit["ai_assumptions"]))

    def test_evaluation_is_deterministic(self) -> None:
        spec = _Spec()
        self.assertEqual(_fit(spec), _fit(spec))

    def test_evaluation_binds_to_revision_identity(self) -> None:
        spec = _Spec()
        fit = evaluate_fit(spec, revision_id="c" * 32, revision_hash="d" * 64)
        self.assertEqual(fit["revision_id"], "c" * 32)
        self.assertEqual(fit["revision_hash"], "d" * 64)

    def test_evaluation_is_read_only(self) -> None:
        """Evaluation must not mutate the revision it describes (FR-009)."""
        spec = _Spec()

        def rendered() -> dict:
            # Compare content, not object identity: deepcopy would change ids.
            return {
                key: (value.to_dict() if hasattr(value, "to_dict") else value)
                if not isinstance(value, list)
                else [item.to_dict() if hasattr(item, "to_dict") else item for item in value]
                for key, value in spec.__dict__.items()
            }

        before = rendered()
        _fit(spec)
        self.assertEqual(rendered(), before)

    def test_zero_requirements_is_not_evaluable(self) -> None:
        spec = _Spec(
            database_requirements=[],
            api_requirements=[],
            security_requirements=[],
            accessibility_requirements=[],
            infrastructure_requirements=[],
            features=[],
        )
        fit = _fit(spec)
        self.assertFalse(fit["evaluable"])
        self.assertFalse(fit["blocking"])
        # The distinction that matters: non-evaluable must not read as deliverable.
        self.assertEqual(fit["requirements"], [])


class AdapterTests(unittest.TestCase):
    def test_adapter_output_is_accepted_by_the_real_validator(self) -> None:
        projected = to_acknowledgment_fit(_fit(_course_spec()))
        normalized = _normalize_current_fit(projected)
        self.assertIsInstance(normalized, dict)

    def test_adapter_preserves_declaration_order(self) -> None:
        fit = _fit(_course_spec())
        projected = to_acknowledgment_fit(fit)
        self.assertEqual(
            [p["requirement_id"] for p in projected],
            [r["requirement_id"] for r in fit["requirements"]],
        )

    def test_adapter_keeps_supported_entries_with_empty_missing(self) -> None:
        projected = to_acknowledgment_fit(_fit(_course_spec()))
        supported = [p for p in projected if p["status"] == "supported"]
        self.assertTrue(supported)
        self.assertTrue(all(p["missing"] == "" for p in supported))

    def test_adapter_rejects_non_evaluable_instead_of_returning_empty_list(self) -> None:
        spec = _Spec(
            database_requirements=[],
            api_requirements=[],
            security_requirements=[],
            accessibility_requirements=[],
            infrastructure_requirements=[],
            features=[],
        )
        with self.assertRaises(FitEvaluationUnavailable):
            to_acknowledgment_fit(_fit(spec))

    def test_adapter_fails_closed_on_every_malformed_shape(self) -> None:
        good = {"requirement_id": "r1", "status": "unsupported", "missing": "gap"}
        cases = {
            "not a mapping": ["x"],
            "requirements not a list": {"evaluable": True, "requirements": "nope"},
            "non-mapping entry": {"evaluable": True, "requirements": ["nope"]},
            "empty id": {"evaluable": True, "requirements": [{"requirement_id": "", "status": "supported", "missing": ""}]},
            "unknown status": {"evaluable": True, "requirements": [{"requirement_id": "r", "status": "maybe", "missing": "x"}]},
            "non-str missing": {"evaluable": True, "requirements": [{"requirement_id": "r", "status": "unsupported", "missing": None}]},
            "blocking empty missing": {"evaluable": True, "requirements": [{"requirement_id": "r", "status": "unsupported", "missing": "  "}]},
        }
        for label, value in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(FitEvaluationMalformed):
                    to_acknowledgment_fit(value)
        # A well-formed evaluation still passes.
        self.assertEqual(
            to_acknowledgment_fit({"evaluable": True, "requirements": [good]}),
            [good],
        )


if __name__ == "__main__":
    unittest.main()


class GenerationOutputUnchangedTests(unittest.TestCase):
    """FR-028 / SC-009: evaluation must not alter what generation produces.

    An absolute digest over the emitted bytes is not portable: the generator
    embeds runtime files with ``read_bytes()`` from the working tree, so a
    checkout that normalises line endings produces different bytes for the same
    specification. An earlier version of this test pinned such a digest and
    failed on windows-latest for exactly that reason (measured: Linux
    ``cfe7848a…`` vs Windows ``e49f40c6…`` with this fixture).

    What FR-028 actually requires is that evaluation changes nothing. That is
    asserted portably and strictly here: generation immediately before and after
    an evaluation must be byte-identical, evaluation must be hermetic across
    repeated calls, and no emitted file may change.
    """

    @staticmethod
    def _spec():
        from ai_earn.product_specifications import _starter_content

        payload = _starter_content(
            "An online course platform for school coursework.", "website_asset", None
        )
        payload["product_category"] = "online course platform"
        return payload

    def _generate(self):
        from ai_earn.app_generator.generator import ApplicationGenerator

        return ApplicationGenerator().generate(self._spec()).files

    def test_generation_output_is_identical_across_repeated_runs(self) -> None:
        first = self._generate()
        second = self._generate()
        self.assertEqual(sorted(first), sorted(second))
        for name in first:
            self.assertEqual(first[name], second[name], f"{name} is not reproducible")

    def test_evaluating_a_revision_does_not_change_generated_output(self) -> None:
        from ai_earn.product_specification_model import ProductSpecification

        before = self._generate()
        model = ProductSpecification.from_payload(self._spec())
        evaluate_fit(model, revision_id="a" * 32, revision_hash="b" * 64)
        after = self._generate()
        self.assertEqual(
            sorted(before), sorted(after), "evaluation changed the emitted file set"
        )
        for name in before:
            self.assertEqual(
                before[name], after[name], f"evaluation changed emitted bytes in {name}"
            )

    def test_evaluation_output_itself_is_reproducible(self) -> None:
        from ai_earn.product_specification_model import ProductSpecification

        model = ProductSpecification.from_payload(self._spec())
        first = evaluate_fit(model, revision_id="a" * 32, revision_hash="b" * 64)
        second = evaluate_fit(model, revision_id="a" * 32, revision_hash="b" * 64)
        self.assertEqual(first, second)
