"""T006: the existing template output must pass the same validator the AI path uses.

The validator is applied to *both* generation paths (plan.md section 1). These tests
pin that: if a template family ever emits something the new rules would reject, the
AI path must not be the only one graded.
"""
from __future__ import annotations

import unittest

from ai_earn.app_generator import ApplicationGenerator
from ai_earn.app_generator.templates import TEMPLATES
from ai_earn.generation import GenerationValidationError, validate_project
from ai_earn.product_qa import _secret_scan


class TemplateOutputPassesValidatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.generator = ApplicationGenerator()

    def test_every_template_family_validates_clean(self) -> None:
        families = sorted(TEMPLATES)
        self.assertGreaterEqual(len(families), 8, "expected the full template set")
        for template_id in families:
            with self.subTest(template=template_id):
                result = self.generator.generate(
                    {"product_category": template_id, "name": "Validation Fixture", "template_id": template_id}
                )
                validated = validate_project(result.files)
                self.assertGreater(validated.file_count, 0)
                self.assertGreater(validated.total_bytes, 0)
                # Every emitted path must already be a normalised relative path.
                for path in validated.paths:
                    self.assertFalse(path.startswith("/"), path)
                    self.assertNotIn("..", path.split("/"))

    def test_template_output_has_no_secret_like_material(self) -> None:
        # Not a new rule: the existing scanner is the authority, this pins that the
        # template path still satisfies it once the engine starts calling it.
        result = self.generator.generate({"product_category": "online_course_platform", "name": "Fixture"})
        ok, hits = _secret_scan(result.files)
        self.assertTrue(ok, f"template output tripped the secret scanner: {hits}")

    def test_third_party_import_injected_into_a_template_is_still_caught(self) -> None:
        # Proves the validator is actually inspecting template output, not skipping it.
        result = self.generator.generate({"product_category": "online_course_platform", "name": "Fixture"})
        tampered = dict(result.files)
        tampered["app/api.py"] = tampered["app/api.py"] + b"\nimport requests\n"
        with self.assertRaises(GenerationValidationError):
            validate_project(tampered)


if __name__ == "__main__":
    unittest.main()
