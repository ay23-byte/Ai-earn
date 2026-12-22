"""Explicit, durable and generation-bound provider consent acceptance tests.

These tests use a provider-shaped fixture that deliberately has no network methods
called by the workflow. They verify deterministic consent enforcement only; they are
not live-provider acceptance evidence.
"""
from __future__ import annotations

import types
import unittest

from tests.test_generation_routes import _Base

from ai_earn.generation.provider_consent import (
    ProviderConsentError,
    assert_active_provider_consent,
    validate_consent_payload,
)
from ai_earn.generation.providers import ProviderAdapter, ProviderUnavailable
from ai_earn.workspace_api import WorkspaceAPI


class _ConfiguredExternalFixture:
    def __init__(self) -> None:
        # The key exists only to assert that no credential is returned or persisted.
        self.config = types.SimpleNamespace(
            provider="openai",
            model="model-fixture-v1",
            mode="live",
            base_url="https://api.example.invalid/v1",
            api_key=b"test-only-secret-key-never-persist",
            timeout_seconds=17,
            temperature=0.2,
        )
        self.calls = 0

    def info(self) -> dict[str, str]:
        raise AssertionError("Provider info/availability must not be probed before consent.")

    def generate(self, prompt: str) -> dict:
        self.calls += 1
        raise AssertionError("Deterministic consent tests must never invoke a provider.")


class ProviderConsentRouteTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.provider = _ConfiguredExternalFixture()
        self.api = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.store,
            generation_provider=self.provider,
        )
        self.path = f"/api/v1/workspace/product-specifications/{self.specification_id}/generation"

    def _readiness(self) -> dict:
        status, body = self.api.dispatch("GET", self.path, self.token)
        self.assertEqual(status, 200, body)
        return body["data"]

    def _consent(self, ready: dict) -> dict:
        disclosure = ready["disclosure"]
        return {
            "confirmed": True,
            "provider": ready["provider"],
            "model": ready["model"],
            "mode": ready["mode"],
            "revision_id": ready["revision_id"],
            "revision_hash": ready["revision_hash"],
            "provider_config_sha256": disclosure["provider_config_sha256"],
            "disclosure_version": disclosure["version"],
            "disclosure_sha256": disclosure["sha256"],
        }

    def _accept(self, ready: dict, consent: dict | None, key: str = "consent_route_key_001"):
        payload = {
            "mode": "ai",
            "expected_revision_id": ready["revision_id"],
            "expected_hash": ready["revision_hash"],
        }
        if consent is not None:
            payload["provider_consent"] = consent
        return self.api.dispatch("POST", self.path, self.token, payload, operation_key=key)

    def test_adapter_refuses_supported_provider_without_durable_evidence(self) -> None:
        with self.assertRaisesRegex(ProviderUnavailable, "persisted generation consent"):
            ProviderAdapter(self.provider).draft_source("must not be sent")
        self.assertEqual(self.provider.calls, 0)

    def test_get_discloses_exact_revision_without_provider_probe_or_secret(self) -> None:
        ready = self._readiness()
        self.assertFalse(ready["network_probe_performed"])
        self.assertTrue(ready["requires_explicit_consent"])
        self.assertEqual(ready["provider_call_ceiling"], 12)
        self.assertEqual(ready["output_token_ceiling"], 1024)
        self.assertIn(ready["revision_hash"], ready["disclosure"]["text"])
        self.assertNotIn("test-only-secret", repr(ready))
        self.assertEqual(self.provider.calls, 0)

    def test_missing_or_stale_consent_never_queues(self) -> None:
        ready = self._readiness()
        status, body = self._accept(ready, None)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "provider_consent_required")
        bad = self._consent(ready)
        bad["disclosure_sha256"] = "0" * 64
        status, body = self._accept(ready, bad)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "provider_consent_required")
        with self.state.transaction() as conn:
            row = conn.execute("SELECT COUNT(*) FROM product_generations").fetchone()
        self.assertEqual(int(row[0]), 0)
        self.assertEqual(self.provider.calls, 0)

    def test_exact_consent_is_persisted_and_survives_state_reopen(self) -> None:
        ready = self._readiness()
        status, body = self._accept(ready, self._consent(ready))
        self.assertEqual(status, 202, body)
        generation_id = body["data"]["generation_id"]
        state_after_restart = type(self.state)(self.root / "state.sqlite3")
        with state_after_restart.transaction() as conn:
            grant = conn.execute(
                "SELECT owner_id,generation_id,revision_id,revision_hash,provider,model,mode,"
                "provider_config_sha256,disclosure_text,disclosure_sha256,revoked_at "
                "FROM product_generation_provider_consents WHERE generation_id=?",
                (generation_id,),
            ).fetchone()
            active = assert_active_provider_consent(
                conn,
                owner_id=self.owner_id,
                generation_id=generation_id,
                revision_id=ready["revision_id"],
                revision_hash=ready["revision_hash"],
                provider="openai",
                model="model-fixture-v1",
                mode="external",
                provider_config_sha256=ready["disclosure"]["provider_config_sha256"],
            )
        self.assertEqual(grant["owner_id"], self.owner_id)
        self.assertEqual(grant["generation_id"], generation_id)
        self.assertIn(ready["revision_hash"], grant["disclosure_text"])
        self.assertIsNone(grant["revoked_at"])
        self.assertEqual(active["disclosure_sha256"], grant["disclosure_sha256"])
        self.assertNotIn("test-only-secret", grant["disclosure_text"])
        self.assertEqual(self.provider.calls, 0)

    def test_changed_provider_config_invalidates_displayed_consent(self) -> None:
        ready = self._readiness()
        consent = self._consent(ready)
        self.provider.config.model = "model-fixture-v2"
        status, body = self._accept(ready, consent)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "provider_consent_required")
        self.assertEqual(self.provider.calls, 0)

    def test_external_key_rotation_changes_opaque_config_fingerprint(self) -> None:
        import copy

        before = ProviderAdapter(self.provider).configuration_sha256()
        rotated = copy.copy(self.provider)
        rotated.config = copy.copy(self.provider.config)
        rotated.config.api_key = b"another-test-only-secret-key-never-persist"
        after = ProviderAdapter(rotated).configuration_sha256()
        self.assertNotEqual(before, after)
        self.assertEqual(len(after), 64)
        self.assertNotIn("test-only-secret", after)
        self.assertNotIn("another-test-only-secret", after)

    def test_provider_endpoint_query_is_refused_before_disclosure(self) -> None:
        from ai_earn.generation.provider_consent import provider_disclosure

        self.provider.config.base_url = "https://api.example.invalid/v1?tenant=hidden-route"
        with self.assertRaises(ProviderConsentError):
            provider_disclosure(
                self.provider,
                revision_id="a" * 32,
                revision_hash="b" * 64,
            )

    def test_owner_isolation_and_cancel_revocation(self) -> None:
        status, body = self.api.dispatch("GET", self.path, self.other_token)
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")
        ready = self._readiness()
        status, accepted = self._accept(ready, self._consent(ready))
        self.assertEqual(status, 202)
        generation_id = accepted["data"]["generation_id"]
        cancel_status, cancel_body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{generation_id}/cancel",
            self.token,
            {},
            operation_key="consent_cancel_key_001",
        )
        self.assertEqual(cancel_status, 200, cancel_body)
        with self.state.transaction() as conn:
            row = conn.execute(
                "SELECT revoked_at,revocation_code FROM product_generation_provider_consents "
                "WHERE owner_id=? AND generation_id=?",
                (self.owner_id, generation_id),
            ).fetchone()
            with self.assertRaises(ProviderConsentError):
                assert_active_provider_consent(
                    conn,
                    owner_id=self.owner_id,
                    generation_id=generation_id,
                    revision_id=ready["revision_id"],
                    revision_hash=ready["revision_hash"],
                    provider="openai",
                    model="model-fixture-v1",
                    mode="external",
                    provider_config_sha256=ready["disclosure"]["provider_config_sha256"],
                )
        self.assertIsNotNone(row["revoked_at"])
        self.assertEqual(row["revocation_code"], "owner_revoked")
        replay_status, replay_body = self._accept(ready, self._consent(ready))
        self.assertEqual(replay_status, 409)
        self.assertEqual(replay_body["error"]["code"], "provider_consent_required")

    def test_explicit_revocation_blocks_future_generation_without_cancelling(self) -> None:
        ready = self._readiness()
        status, accepted = self._accept(ready, self._consent(ready))
        self.assertEqual(status, 202)
        generation_id = accepted["data"]["generation_id"]
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{generation_id}/consent/revoke",
            self.token,
            {},
            operation_key="consent_revoke_key_01",
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["changed"])
        status, state = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}", self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(state["data"]["status"], "queued")
        replay_status, replay_body = self._accept(ready, self._consent(ready))
        self.assertEqual(replay_status, 409)
        self.assertEqual(replay_body["error"]["code"], "provider_consent_required")

    def test_changed_revision_hash_makes_old_consent_stale(self) -> None:
        ready = self._readiness()
        old_consent = self._consent(ready)
        changed = dict(ready)
        changed["revision_hash"] = "f" * 64
        with self.assertRaises(ProviderConsentError):
            validate_consent_payload(old_consent, {
                "provider": ready["provider"],
                "model": ready["model"],
                "mode": ready["mode"],
                "provider_config_sha256": ready["disclosure"]["provider_config_sha256"],
                "version": ready["disclosure"]["version"],
                "sha256": ready["disclosure"]["sha256"],
                "revision_id": ready["revision_id"],
                "revision_hash": changed["revision_hash"],
            })
        self.assertEqual(self.provider.calls, 0)


if __name__ == "__main__":
    unittest.main()
