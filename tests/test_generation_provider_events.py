"""Durable provider-call evidence stores hashes/usage, never prompts or output."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import types
import unittest

from tests.test_generation_routes import _Base

from ai_earn.generation.provider_events import MAX_PROVIDER_CALLS_PER_GENERATION, ProviderCallRecorder, ProviderEventError, list_provider_events
from ai_earn.generation.provider_consent import insert_provider_consent, provider_disclosure, revoke_provider_consent
from ai_earn.ai_assistant import ProviderOutcomeUnknownError
from ai_earn.generation.providers import ProviderAdapter, ProviderUnavailable


class ProviderEventPersistenceTests(_Base):
    def _bind_openai(self) -> dict:
        generation = self.create_generation(key="provider_events_generation_01")
        provider = types.SimpleNamespace(
            config=types.SimpleNamespace(provider="openai", model="gpt-test")
        )
        disclosure = provider_disclosure(
            provider,
            revision_id=generation["revision_id"],
            revision_hash=generation["revision_hash"],
        )
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE product_generations SET provider='openai',model='gpt-test',generation_mode='external' "
                "WHERE id=? AND owner_id=?",
                (generation["generation_id"], self.owner_id),
            )
            insert_provider_consent(
                conn,
                owner_id=self.owner_id,
                generation_id=generation["generation_id"],
                revision_id=generation["revision_id"],
                revision_hash=generation["revision_hash"],
                disclosure=disclosure,
                consented_at=1_800_000_000,
            )
        self.provider_config_sha256 = disclosure["provider_config_sha256"]
        return generation

    def _recorder(self, generation: dict) -> ProviderCallRecorder:
        class TestRecorder(ProviderCallRecorder):
            def start(self, **kwargs):
                kwargs.setdefault("provider_config_sha256", self.test_config_sha256)
                return super().start(**kwargs)

        recorder = TestRecorder(
            self.state,
            owner_id=self.owner_id,
            generation_id=generation["generation_id"],
            revision_id=generation["revision_id"],
            revision_hash=generation["revision_hash"],
            clock=lambda: 1_800_000_000,
        )
        recorder.test_config_sha256 = self.provider_config_sha256
        return recorder

    def test_adapter_records_start_and_redacted_response_evidence(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)

        class Provider:
            config = types.SimpleNamespace(provider="openai", model="gpt-test")

            def is_available(self) -> bool:
                return True

            def generate(self, prompt: str) -> dict:
                self.prompt = prompt
                return {
                    "output": "secret generated source that is never stored",
                    "usage": {"prompt_tokens": 9, "completion_tokens": 12},
                }

        provider = Provider()
        returned = ProviderAdapter(provider, evidence=recorder).draft_source("owner brief")
        self.assertEqual(returned, "secret generated source that is never stored")
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual([event["event_kind"] for event in events], ["started", "response_received"])
        self.assertEqual(events[0]["stage"], "source")
        self.assertEqual(events[0]["provider"], "openai")
        self.assertEqual(events[1]["usage"], {
            "completion_tokens": 12,
            "prompt_tokens": 9,
            "provenance": "provider_reported",
        })
        self.assertEqual(len(events[0]["request_sha256"]), 64)
        self.assertEqual(len(events[1]["response_sha256"]), 64)
        encoded = json.dumps(events)
        self.assertNotIn("owner brief", encoded)
        self.assertNotIn("secret generated source", encoded)

    def test_ambiguous_transport_outcome_is_recorded_without_retry_claim(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)

        class Provider:
            config = types.SimpleNamespace(provider="openai", model="gpt-test")

            def generate(self, _prompt: str) -> dict:
                raise ProviderOutcomeUnknownError("private transport detail must not be stored")

        with self.assertRaises(ProviderUnavailable):
            ProviderAdapter(Provider(), evidence=recorder).draft_source("owner brief")
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual([event["event_kind"] for event in events], ["started", "outcome_unknown"])
        self.assertEqual(events[-1]["error_code"], "transport_outcome_unknown")
        self.assertNotIn("private transport detail", json.dumps(events))

    def test_orphaned_started_event_is_reported_as_unknown(self) -> None:
        generation = self._bind_openai()
        self._recorder(generation).start(
            stage="plan",
            prompt="private idea text",
            provider="openai",
            model="gpt-test",
            mode="external",
        )
        with self.state.transaction() as conn:
            conn.execute("UPDATE product_generations SET status='failed' WHERE id=?", (generation["generation_id"],))
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_kind"], "outcome_unknown")
        self.assertEqual(events[0]["error_code"], "worker_interrupted")
        self.assertNotIn("private idea text", json.dumps(events))

    def test_provider_call_budget_counts_durable_started_calls(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)
        for number in range(MAX_PROVIDER_CALLS_PER_GENERATION):
            recorder.start(
                stage="plan",
                prompt=f"bounded request {number}",
                provider="openai",
                model="gpt-test",
                mode="external",
            )
        with self.assertRaisesRegex(ProviderEventError, "budget"):
            recorder.start(
                stage="plan",
                prompt="must not start",
                provider="openai",
                model="gpt-test",
                mode="external",
            )
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual(len(events), MAX_PROVIDER_CALLS_PER_GENERATION)
        self.assertEqual(len({event["provider_call_id"] for event in events}), MAX_PROVIDER_CALLS_PER_GENERATION)

    def test_concurrent_sqlite_call_admission_never_exceeds_budget(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)

        def start_call(index: int) -> str:
            try:
                recorder.start(
                    stage="source",
                    prompt=f"concurrent request {index}",
                    provider="openai",
                    model="gpt-test",
                    mode="external",
                )
            except ProviderEventError as exc:
                self.assertIn("budget", str(exc))
                return "refused"
            return "started"

        with ThreadPoolExecutor(max_workers=16) as pool:
            outcomes = list(pool.map(start_call, range(16)))
        self.assertEqual(outcomes.count("started"), MAX_PROVIDER_CALLS_PER_GENERATION)
        self.assertEqual(outcomes.count("refused"), 16 - MAX_PROVIDER_CALLS_PER_GENERATION)
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual(len({event["provider_call_id"] for event in events}), MAX_PROVIDER_CALLS_PER_GENERATION)

    def test_provider_events_are_owner_scoped(self) -> None:
        generation = self._bind_openai()
        self._recorder(generation).start(
            stage="plan",
            prompt="private",
            provider="openai",
            model="gpt-test",
            mode="external",
        )
        self.assertEqual(
            list_provider_events(
                self.state,
                owner_id=str(self.auth.profile(self.other_token)["id"]),
                generation_id=generation["generation_id"],
            ),
            [],
        )
        path = f"/api/v1/workspace/generation/{generation['generation_id']}/provider-events"
        status, body = self.api.dispatch("GET", path, self.token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]["events"]), 1)
        foreign_status, foreign_body = self.api.dispatch("GET", path, self.other_token)
        self.assertEqual(foreign_status, 404)
        self.assertEqual(foreign_body["error"]["code"], "not_found")

    def test_recorder_refuses_call_after_owner_revokes_consent(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)
        with self.state.transaction() as conn:
            self.assertTrue(revoke_provider_consent(
                conn,
                owner_id=self.owner_id,
                generation_id=generation["generation_id"],
                now=1_800_000_001,
            ))
        with self.assertRaisesRegex(ProviderEventError, "consent"):
            recorder.start(
                stage="source",
                prompt="this must never reach the provider",
                provider="openai",
                model="gpt-test",
                mode="external",
                provider_config_sha256=self.provider_config_sha256,
            )
        events = list_provider_events(
            self.state, owner_id=self.owner_id, generation_id=generation["generation_id"]
        )
        self.assertEqual(events, [])

    def test_recorder_refuses_config_or_revision_mismatch(self) -> None:
        generation = self._bind_openai()
        recorder = ProviderCallRecorder(
            self.state,
            owner_id=self.owner_id,
            generation_id=generation["generation_id"],
            revision_id=generation["revision_id"],
            revision_hash="0" * 64,
        )
        with self.assertRaisesRegex(Exception, "binding"):
            recorder.start(
                stage="plan",
                prompt="private",
                provider="openai",
                model="gpt-test",
                mode="external",
                provider_config_sha256=self.provider_config_sha256,
            )

    def test_terminal_event_is_idempotent_but_conflict_is_refused(self) -> None:
        generation = self._bind_openai()
        recorder = self._recorder(generation)
        call_id = recorder.start(
            stage="plan",
            prompt="private",
            provider="openai",
            model="gpt-test",
            mode="external",
        )
        recorder.finish(call_id, event_kind="response_received", response="plan")
        recorder.finish(call_id, event_kind="response_received", response="plan")
        with self.assertRaisesRegex(Exception, "Conflicting"):
            recorder.finish(call_id, event_kind="response_received", response="different")


if __name__ == "__main__":
    unittest.main()
