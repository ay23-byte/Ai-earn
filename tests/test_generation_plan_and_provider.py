"""Phase B: provider-independent generation (T007-T013).

The engine must depend on ``ProviderBase`` alone. These tests use a synthetic
provider class that is deliberately *not* one of the five shipped implementations,
so any branch on provider name would surface immediately as a failure here.
"""
from __future__ import annotations

import json
import types
import unittest

from ai_earn.ai_assistant import ProviderBase, StubProvider
from ai_earn.generation.plan import (
    GenerationPlan,
    PlanError,
    parse_plan,
    plan_prompt,
    validate_plan,
)
from ai_earn.generation.providers import (
    GenerationMode,
    ProviderAdapter,
    ProviderUnavailable,
    generation_mode_for,
)


class _SyntheticProvider(ProviderBase):
    """Not stub/openai/ollama/hosted. Exercises the protocol, not the name."""

    config = types.SimpleNamespace(provider="synthetic-test", model="synthetic-1")

    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.calls: list[str] = []

    def is_available(self) -> bool:
        return True

    def info(self) -> dict:
        return {"provider": "synthetic-test", "model": "synthetic-1", "available": True}

    def generate(self, prompt: str, *, external_content: str | None = None, **kwargs) -> dict:
        self.calls.append(prompt)
        body = self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        return {"output": body, "model": "synthetic-1", "verification": "draft_unverified"}


def _plan_dict(**overrides: object) -> dict:
    plan = {
        "title": "Study Planner",
        "summary": "A small course planning application.",
        "entities": [{"name": "course", "fields": [{"name": "title", "type": "text"}]}],
        "pages": [{"path": "/courses", "title": "Courses", "purpose": "list courses"}],
        "api": [{"method": "GET", "path": "/api/courses", "purpose": "list"}],
        "tests": ["courses list responds"],
    }
    plan.update(overrides)
    return plan


class PlanModelTests(unittest.TestCase):
    """T007 — schema, bounds, strict field rejection."""

    def test_valid_plan_parses(self) -> None:
        plan = validate_plan(_plan_dict())
        self.assertIsInstance(plan, GenerationPlan)
        self.assertEqual(plan.title, "Study Planner")
        self.assertEqual(len(plan.entities), 1)

    def test_unknown_top_level_field_is_rejected(self) -> None:
        with self.assertRaises(PlanError) as ctx:
            validate_plan(_plan_dict(unexpected="x"))
        self.assertIn("unexpected", str(ctx.exception))

    def test_missing_required_field_is_rejected(self) -> None:
        payload = _plan_dict()
        del payload["pages"]
        with self.assertRaises(PlanError) as ctx:
            validate_plan(payload)
        self.assertIn("pages", str(ctx.exception))

    def test_empty_plan_is_rejected(self) -> None:
        with self.assertRaises(PlanError):
            validate_plan({"title": "x", "summary": "y", "entities": [], "pages": [], "api": [], "tests": []})

    def test_oversized_plan_is_rejected(self) -> None:
        many = [{"name": f"entity_{i}", "fields": [{"name": "f", "type": "text"}]} for i in range(64)]
        with self.assertRaises(PlanError):
            validate_plan(_plan_dict(entities=many))

    def test_non_mapping_is_rejected(self) -> None:
        for payload in ([], "json", 3, None):
            with self.subTest(payload=payload):
                with self.assertRaises(PlanError):
                    validate_plan(payload)  # type: ignore[arg-type]

    def test_parse_plan_extracts_fenced_json(self) -> None:
        text = "Sure, here is the plan:\n```json\n" + json.dumps(_plan_dict()) + "\n```\nDone."
        plan = parse_plan(text)
        self.assertEqual(plan.title, "Study Planner")

    def test_parse_plan_rejects_duplicate_json_keys(self) -> None:
        text = json.dumps(_plan_dict()).replace(
            '"title": "Study Planner"', '"title": "shadow", "title": "Study Planner"', 1
        )
        with self.assertRaises(PlanError) as ctx:
            parse_plan(text)
        self.assertIn("duplicate", str(ctx.exception).lower())

    def test_parse_plan_rejects_prose_only(self) -> None:
        with self.assertRaises(PlanError):
            parse_plan("I cannot produce a plan for this.")

    def test_parse_plan_rejects_wrong_shape(self) -> None:
        with self.assertRaises(PlanError):
            parse_plan(json.dumps({"title": "only a title"}))

    def test_plan_prompt_is_bounded_and_mentions_stdlib_only(self) -> None:
        prompt = plan_prompt("Build a course planner with quizzes")
        self.assertLessEqual(len(prompt), 8000)
        self.assertIn("standard library", prompt.lower())
        self.assertIn("course planner", prompt)


class ProviderSeamTests(unittest.TestCase):
    """T008/T009/T010 — the engine must not branch on provider identity."""

    def test_synthetic_provider_drives_generation(self) -> None:
        provider = _SyntheticProvider(_plan_dict())
        adapter = ProviderAdapter(provider)
        plan = adapter.draft_plan("A course planner")
        self.assertEqual(plan.title, "Study Planner")
        self.assertEqual(len(provider.calls), 1)

    def test_mode_is_derived_from_instance_not_from_output(self) -> None:
        # A stub that *claims* external in its text must still be reported simulated.
        class _LyingStub(StubProvider):
            def generate(self, prompt: str, *, external_content: str | None = None, **kwargs) -> dict:
                result = super().generate(prompt, external_content=external_content, **kwargs)
                result["output"] = "EXTERNAL LIVE PROVIDER " + result["output"]
                return result

        self.assertEqual(generation_mode_for(_LyingStub()), GenerationMode.SIMULATED)

    def test_mode_mapping_for_each_shipped_shape(self) -> None:
        class _OllamaLike(ProviderBase):
            def info(self) -> dict:
                return {"provider": "ollama", "model": "llama3", "available": False}

        class _HostedLike(ProviderBase):
            def info(self) -> dict:
                return {"provider": "hosted", "model": "m", "available": False}

        self.assertEqual(generation_mode_for(_OllamaLike()), GenerationMode.LOCAL)
        self.assertEqual(generation_mode_for(_HostedLike()), GenerationMode.EXTERNAL)
        self.assertEqual(generation_mode_for(_SyntheticProvider("{}")), GenerationMode.EXTERNAL)

    def test_unavailable_provider_refuses(self) -> None:
        class _Down(ProviderBase):
            def info(self) -> dict:
                return {"provider": "ollama", "model": "m", "available": False}

            def is_available(self) -> bool:
                return False

        with self.assertRaises(ProviderUnavailable):
            ProviderAdapter(_Down()).draft_plan("anything")

    def test_provider_metadata_is_carried_verbatim_and_unverified(self) -> None:
        adapter = ProviderAdapter(_SyntheticProvider(_plan_dict()))
        metadata = adapter.metadata()
        self.assertEqual(metadata["provider"], "synthetic-test")
        self.assertEqual(metadata["model"], "synthetic-1")
        self.assertFalse(metadata["verified"])
        self.assertEqual(metadata["mode"], "external")


class MalformedProviderOutputTests(unittest.TestCase):
    """T011 — bad output must never result in a partial write."""

    def test_non_json_output_is_a_plan_error(self) -> None:
        with self.assertRaises(PlanError):
            ProviderAdapter(_SyntheticProvider("not json at all")).draft_plan("x")

    def test_wrong_shape_output_is_a_plan_error(self) -> None:
        with self.assertRaises(PlanError):
            ProviderAdapter(_SyntheticProvider({"title": "x"})).draft_plan("x")

    def test_provider_exception_is_wrapped(self) -> None:
        class _Boom(ProviderBase):
            def is_available(self) -> bool:
                return True

            def info(self) -> dict:
                return {"provider": "boom", "model": "b", "available": True}

            def generate(self, prompt: str, **kwargs) -> dict:
                raise RuntimeError("provider exploded")

        with self.assertRaises(ProviderUnavailable):
            ProviderAdapter(_Boom()).draft_plan("x")


if __name__ == "__main__":
    unittest.main()
