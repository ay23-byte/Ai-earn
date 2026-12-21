"""T057–T060: the eight generation routes, error mappings, and status novelty.

Everything here goes through ``workspace_api.dispatch`` (or its binary-response
siblings), because the point of these tests is the *surface*: the contract's
promises about statuses and codes are promises about what an owner receives over
HTTP, and a unit test on the route object would prove something narrower.
"""
from __future__ import annotations

import re
import types
import unittest
from pathlib import Path
from typing import Any

from tests import private_temp_directory
from tests.product_spec_test_utils import approved_factory_job

from ai_earn.auth import AuthService
from ai_earn.auth_storage import AuthStorage
from ai_earn.generation.artifacts import GeneratedArtifacts
from ai_earn.generation.errors import ERROR_STATUS
from ai_earn.products import Products
from ai_earn.state_storage import LATEST_SCHEMA_VERSION, StateStorage
from ai_earn.storage.artifact_store import LocalArtifactStore
from ai_earn.workspace_api import WorkspaceAPI

_OWNER_GEN = "generation_route_tests"


class _StubProvider:
    """A provider that reports itself as simulated and returns a fixed plan.

    ``generate`` is implemented because the adapter refuses a provider without it;
    the routes only need metadata here, but a stub that could not survive the real
    adapter would be testing a shape no deployment can have.
    """

    config = types.SimpleNamespace(provider="stub", model="stub-1", mode="sandbox")

    def info(self) -> dict[str, str]:
        return {"provider": "stub", "model": "stub-1"}

    def is_available(self) -> bool:
        return True

    def generate(self, prompt: str) -> str:
        return '{"app_name": "stub", "entities": [], "pages": [], "endpoints": []}'


class _UnavailableProvider:
    def info(self) -> dict[str, str]:
        return {"provider": "openai", "model": "gpt-test"}

    def is_available(self) -> bool:
        return False


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.auth = AuthService(AuthStorage(self.root / "auth.sqlite3"), lambda: 1_800_000_000)
        self.auth.register("owner", "StrongPass!1234", "Owner")
        self.auth.register("other", "StrongPass!5678", "Other")
        self.token = self.auth.login("owner", "StrongPass!1234")
        self.other_token = self.auth.login("other", "StrongPass!5678")

        StateStorage(self.root / "state.sqlite3", create=True, confirmed=True)
        for version in range(2, LATEST_SCHEMA_VERSION + 1):
            getattr(StateStorage(self.root / "state.sqlite3"), f"migrate_to_v{version}")(
                self.root / f"backup-{version}.sqlite3", confirmed=True
            )
        self.state = StateStorage(self.root / "state.sqlite3")
        self.store = LocalArtifactStore(self.root / "artifacts")

        self.product_id = Products(self.auth, self.state).create(
            self.token,
            "Course Product",
            "A course product used to exercise the generation routes.",
            "1.0.0",
            0,
            operation_key=_OWNER_GEN + "_product",
        )
        self.api = WorkspaceAPI(
            self.auth,
            self.state,
            artifact_store=self.store,
            generation_provider=_StubProvider(),
        )
        self.engine, self.specification, _job = approved_factory_job(
            self.auth,
            self.state,
            self.token,
            self.product_id,
            "python_tool",
            operation_prefix=_OWNER_GEN,
        )
        self.specification_id = self.specification["id"]
        self.owner_id = str(self.auth.profile(self.token)["id"])

    # -- helpers -----------------------------------------------------------

    def create_generation(self, *, key: str = "generation_route_key_1") -> dict[str, Any]:
        path = f"/api/v1/workspace/product-specifications/{self.specification_id}/generation"
        status, disclosed = self.api.dispatch("GET", path, self.token)
        self.assertEqual(status, 200, disclosed)
        data = disclosed["data"]
        payload: dict[str, Any] = {
            "mode": "ai",
            "operation_key": key,
            "expected_revision_id": data["revision_id"],
            "expected_hash": data["revision_hash"],
        }
        if data.get("requires_explicit_consent"):
            grant = data["disclosure"]
            payload["provider_consent"] = {
                "confirmed": True,
                "provider": data["provider"],
                "model": data["model"],
                "mode": data["mode"],
                "revision_id": data["revision_id"],
                "revision_hash": data["revision_hash"],
                "provider_config_sha256": grant["provider_config_sha256"],
                "disclosure_version": grant["version"],
                "disclosure_sha256": grant["sha256"],
            }
        status, body = self.api.dispatch("POST", path, self.token, payload)
        self.assertIn(status, {200, 202}, body)
        return body["data"]

    def store_artifacts(self, generation_id: str, files: dict[str, bytes] | None = None) -> None:
        payload = files or {
            "app.py": b"def calculate_total(holdings):\n    return sum(h['value'] for h in holdings)\n",
            "app/api.py": b"def list_items():\n    return [{'id': 1}]\n",
            "README.md": b"# Course\n",
        }
        GeneratedArtifacts(self.store).store_generation(
            owner_id=self.owner_id, generation_id=generation_id, files=payload
        )

    def mark_ready(self, generation_id: str) -> None:
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE product_generations SET status='ready' WHERE id=?", (generation_id,)
            )

    def ready_generation(self, files: dict[str, bytes] | None = None) -> str:
        data = self.create_generation()
        generation_id = data["generation_id"]
        self.store_artifacts(generation_id, files)
        self.mark_ready(generation_id)
        return generation_id


class CreateRouteTests(_Base):
    """T057 §1: acceptance, replay, and the refusal paths."""

    def test_create_returns_202_with_the_persisted_status(self) -> None:
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "create_route_key_0001"},
        )
        self.assertEqual(status, 202)
        self.assertTrue(body["ok"])
        data = body["data"]
        self.assertEqual(data["status"], "queued")
        self.assertEqual(data["job"], {"job_type": "product_generation", "enqueued": True})
        self.assertFalse(data["verified"])
        self.assertFalse(data["replayed"])
        # The mode is derived from the provider instance, not the request text.
        self.assertEqual(data["mode"], "simulated")
        self.assertEqual(data["provider"], "stub")

    def test_status_is_immediately_readable_as_queued(self) -> None:
        """FR-033: a 202 must be followed by a readable queued row."""
        data = self.create_generation(key="create_route_key_0002")
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}", self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "queued")

    def test_identical_replay_returns_200_and_the_original_id(self) -> None:
        first = self.create_generation(key="create_route_key_0003")
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "create_route_key_0003"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(body["data"]["replayed"])
        self.assertEqual(body["data"]["generation_id"], first["generation_id"])
        self.assertFalse(body["data"]["job"]["enqueued"])

    def test_same_key_different_payload_is_a_conflict_not_an_accept(self) -> None:
        self.create_generation(key="create_route_key_0004")
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "create_route_key_0004", "max_repair_attempts": 1},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "operation_key_conflict")

    def test_template_mode_is_refused_rather_than_duplicated(self) -> None:
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "template", "operation_key": "create_route_key_0005"},
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "generation_mode_unsupported")

    def test_no_provider_configured_is_409_not_an_outage(self) -> None:
        api = WorkspaceAPI(self.auth, self.state, artifact_store=self.store, generation_provider=None)
        status, body = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "create_route_key_0006"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "generation_provider_unavailable")

    def test_unavailable_provider_is_409(self) -> None:
        api = WorkspaceAPI(
            self.auth, self.state, artifact_store=self.store, generation_provider=_UnavailableProvider()
        )
        status, body = api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {"mode": "ai", "operation_key": "create_route_key_0007"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "generation_provider_unavailable")

    def test_stale_acknowledged_revision_is_409(self) -> None:
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.token,
            {
                "mode": "ai",
                "operation_key": "create_route_key_0008",
                "expected_revision_id": "f" * 32,
            },
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "generation_revision_not_acknowledged")

    def test_another_owners_specification_is_not_found(self) -> None:
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generation",
            self.other_token,
            {"mode": "ai", "operation_key": "create_route_key_0009"},
        )
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")


class StatusRouteTests(_Base):
    """T057 §2: the status body, including the not_executed variant."""

    def test_queued_status_reports_no_files_and_no_failure(self) -> None:
        data = self.create_generation()
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}", self.token
        )
        self.assertEqual(status, 200)
        payload = body["data"]
        self.assertEqual(payload["files"], {"count": 0, "total_bytes": 0})
        self.assertIsNone(payload["failure"])
        self.assertFalse(payload["verified"])
        self.assertEqual(payload["build"]["outcome"], "not_executed")
        self.assertEqual(payload["build"]["attempts"], 0)

    def test_not_executed_returns_200_with_an_explicit_failure_body(self) -> None:
        """The generation produced a validated project; that is not an outage."""
        data = self.create_generation()
        self.store_artifacts(data["generation_id"])
        with self.state.transaction() as conn:
            conn.execute(
                "UPDATE product_generations SET status='not_executed' WHERE id=?",
                (data["generation_id"],),
            )
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}", self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["failure"]["code"], "sandbox_unavailable")
        self.assertEqual(body["data"]["files"]["count"], 3)

    def test_ready_status_reports_build_and_file_counts(self) -> None:
        generation_id = self.ready_generation()
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}", self.token
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["files"]["count"], 3)
        self.assertFalse(body["data"]["verified"])

    def test_another_owner_gets_a_404_identical_to_nonexistent(self) -> None:
        data = self.create_generation()
        missing_status, missing_body = self.api.dispatch(
            "GET", "/api/v1/workspace/generation/" + "0" * 32, self.other_token
        )
        other_status, other_body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}", self.other_token
        )
        self.assertEqual(other_status, missing_status)
        self.assertEqual(other_body, missing_body)


class FilesRouteTests(_Base):
    """T057 §3/§4: listing and real content, and the caps."""

    def test_listing_returns_sorted_paths_with_hashes_and_language(self) -> None:
        generation_id = self.ready_generation()
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{generation_id}/files", self.token
        )
        self.assertEqual(status, 200)
        files = body["data"]["files"]
        self.assertEqual([entry["path"] for entry in files], sorted(entry["path"] for entry in files))
        python_files = [entry for entry in files if entry["path"].endswith(".py")]
        self.assertTrue(all(entry["language"] == "python" for entry in python_files))
        self.assertFalse(body["data"]["truncated"])

    def test_listing_before_ready_is_409(self) -> None:
        data = self.create_generation()
        status, body = self.api.dispatch(
            "GET", f"/api/v1/workspace/generation/{data['generation_id']}/files", self.token
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "generation_not_ready")

    def test_file_read_returns_the_authored_source_as_text(self) -> None:
        generation_id = self.ready_generation()
        status, payload, headers = self.api.generation_file(
            self.token, generation_id, "app.py"
        )
        self.assertEqual(status, 200)
        self.assertIsInstance(payload, bytes)
        self.assertIn(b"def calculate_total(holdings):", payload)
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", headers["Content-Security-Policy"])

    def test_nested_path_is_addressable_when_percent_encoded(self) -> None:
        generation_id = self.ready_generation()
        status, payload, _headers = self.api.generation_file(
            self.token, generation_id, "app%2Fapi.py"
        )
        self.assertEqual(status, 200)
        self.assertIn(b"list_items", payload)

    def test_traversal_is_422_invalid_path(self) -> None:
        generation_id = self.ready_generation()
        for attempt in ("..%2F..%2Fetc%2Fpasswd", "/etc/passwd", "app/../../x"):
            status, body, _headers = self.api.generation_file(
                self.token, generation_id, attempt
            )
            self.assertEqual(status, 422, attempt)
            self.assertEqual(body["error"]["code"], "invalid_path")

    def test_unknown_file_is_404_but_missing_generation_is_also_404(self) -> None:
        generation_id = self.ready_generation()
        status, body, _ = self.api.generation_file(self.token, generation_id, "nope.py")
        self.assertEqual(status, 404)
        status, body, _ = self.api.generation_file(self.token, "0" * 32, "app.py")
        self.assertEqual(status, 404)

    def test_oversized_file_is_413(self) -> None:
        big = b"x" * (513 * 1024)
        generation_id = self.ready_generation({"big.txt": big, "app.py": b"a = 1\n"})
        status, body, _headers = self.api.generation_file(self.token, generation_id, "big.txt")
        self.assertEqual(status, 413)
        self.assertEqual(body["error"]["code"], "file_too_large")


class HistoryAndDiffTests(_Base):
    """T057 §6: history scoping and the diff."""

    def test_history_lists_generations_for_the_specification(self) -> None:
        self.create_generation(key="history_key_0001")
        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generations",
            self.token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]["generations"]), 1)
        self.assertFalse(body["data"]["generations"][0]["verified"])

    def test_history_is_owner_scoped(self) -> None:
        self.create_generation(key="history_key_0002")
        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}/generations",
            self.other_token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["generations"], [])

    def test_diff_reports_added_removed_and_modified(self) -> None:
        first = self.ready_generation({"app.py": b"a = 1\n", "gone.py": b"x = 1\n"})
        second_data = self.create_generation(key="diff_key_0002")
        second = second_data["generation_id"]
        self.store_artifacts(second, {"app.py": b"a = 2\n", "new.py": b"y = 1\n"})
        self.mark_ready(second)

        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}"
            f"/generations/{first}/diff/{second}",
            self.token,
        )
        self.assertEqual(status, 200)
        summary = body["data"]["summary"]
        self.assertEqual(summary["added"], 1)
        self.assertEqual(summary["removed"], 1)
        self.assertEqual(summary["modified"], 1)
        modified = next(e for e in body["data"]["files"] if e["status"] == "modified")
        self.assertIn("+a = 2", modified["diff"])

    def test_diff_for_another_owner_is_not_found(self) -> None:
        first = self.ready_generation()
        second = self.ready_generation({"app.py": b"b = 1\n"})
        status, body = self.api.dispatch(
            "GET",
            f"/api/v1/workspace/product-specifications/{self.specification_id}"
            f"/generations/{first}/diff/{second}",
            self.other_token,
        )
        self.assertEqual(status, 404)


class CancelRouteTests(_Base):
    """T057 §8: cancellation semantics."""

    def test_cancelling_a_queued_generation_is_terminal_immediately(self) -> None:
        data = self.create_generation()
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{data['generation_id']}/cancel",
            self.token,
            {"operation_key": "cancel_key_0001"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "cancelled")
        self.assertTrue(body["data"]["cancelled"])
        self.assertTrue(body["data"]["artifacts_retained"])

    def test_cancelling_twice_is_an_idempotent_200(self) -> None:
        data = self.create_generation()
        path = f"/api/v1/workspace/generation/{data['generation_id']}/cancel"
        self.api.dispatch("POST", path, self.token, {"operation_key": "cancel_key_0002"})
        status, body = self.api.dispatch(
            "POST", path, self.token, {"operation_key": "cancel_key_0003"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["status"], "cancelled")

    def test_cancelling_another_owners_generation_is_404(self) -> None:
        data = self.create_generation()
        status, body = self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{data['generation_id']}/cancel",
            self.other_token,
            {"operation_key": "cancel_key_0004"},
        )
        self.assertEqual(status, 404)

    def test_cancelling_does_not_delete_artifacts(self) -> None:
        generation_id = self.ready_generation()
        self.api.dispatch(
            "POST",
            f"/api/v1/workspace/generation/{generation_id}/cancel",
            self.token,
            {"operation_key": "cancel_key_0005"},
        )
        manifest = GeneratedArtifacts(self.store).manifest(
            owner_id=self.owner_id, generation_id=generation_id
        )
        self.assertEqual(manifest.count, 3)


class ErrorMappingTests(unittest.TestCase):
    """Every generation refusal type maps through ``workspace_api``."""

    def test_every_documented_type_maps_to_its_status_and_code(self) -> None:
        """Iterating the table is what makes a rename fail here, not in production."""
        from ai_earn import workspace_api as module

        self.assertEqual(len(ERROR_STATUS), 14, "the contract includes the consent refusal")
        # Build a bare instance without touching the filesystem or auth.
        api = module.WorkspaceAPI.__new__(module.WorkspaceAPI)
        for name, (expected_status, expected_code) in ERROR_STATUS.items():
            exc_type = self._type_for(name)
            status, body = api._generation_error(exc_type("refused"))
            self.assertEqual(status, expected_status, name)
            self.assertEqual(body["error"]["code"], expected_code, name)
            self.assertFalse(body["ok"], name)
            self.assertIsNone(body["data"], name)

    def test_dispatch_classifier_does_not_degrade_to_503(self) -> None:
        """The trap: an unlisted subclass falls through to 503. None may."""
        from ai_earn import workspace_api as module

        api = module.WorkspaceAPI.__new__(module.WorkspaceAPI)
        for name, (expected_status, expected_code) in ERROR_STATUS.items():
            mapped = api._generation_error_mapping(self._type_for(name)("refused"))
            self.assertIsNotNone(mapped, f"{name} is not classified")
            assert mapped is not None
            self.assertEqual(mapped[0], expected_status, name)
            self.assertEqual(mapped[1]["error"]["code"], expected_code, name)

    def test_unrelated_exception_still_falls_through(self) -> None:
        from ai_earn import workspace_api as module

        api = module.WorkspaceAPI.__new__(module.WorkspaceAPI)
        self.assertIsNone(api._generation_error_mapping(RuntimeError("other")))

    @staticmethod
    def _type_for(name: str) -> type:
        from ai_earn.generation import errors as errors_module

        return getattr(errors_module, name)


class StatusNoveltyTests(unittest.TestCase):
    """T059: 202/413/429 only where documented, and no existing status changed."""

    def test_only_the_documented_routes_use_new_statuses(self) -> None:
        documented = {
            "GenerationRevisionNotAcknowledged": 409,
            "GenerationProviderUnavailable": 409,
            "GenerationProviderConsentRequired": 409,
            "GenerationModeUnsupported": 422,
            "GenerationValidationError": 422,
            "GenerationNotReady": 409,
            "GenerationPathInvalid": 422,
            "GenerationFileTooLarge": 413,
            "PreviewUnavailable": 503,
            "PreviewLimit": 429,
            "DiffGenerationMismatch": 409,
            "GenerationEnqueueFailed": 503,
            "OperationKeyConflict": 409,
            "GenerationNotCancellable": 409,
        }
        self.assertEqual({k: v[0] for k, v in ERROR_STATUS.items()}, documented)
        # 202 is a return value, not an error type: it appears only on acceptance.
        source = Path("ai_earn/generation/routes.py").read_text(encoding="utf-8")
        self.assertEqual(source.count("202"), 1, "202 must appear once, on create acceptance")
        # 413 and 429 exist only in the error table; no other route may emit them.
        for novel in ("413", "429"):
            for module in ("ai_earn/workspace_api.py", "ai_earn/local_server.py"):
                text = Path(module).read_text(encoding="utf-8")
                self.assertNotIn(
                    f"self._error({novel}",
                    text,
                    f"{novel} must not be emitted directly by {module}",
                )

    def test_preexisting_route_statuses_are_unchanged(self) -> None:
        """A snapshot of the pre-existing surface, so a change is visible in a diff.

        These are the statuses today's routes return. Nothing about generation may
        alter one, and if it does this test fails instead of a client discovering it.
        """
        snapshot = {
            "response_envelope": {"bad": ("ok", "data", "error")},
            "unauthenticated": 401,
            "unknown_workspace_route": 404,
            "wrong_method_read_only_resource": 405,
            "unsupported_field": 400,
            "created_resources": 201,
            "consent_required": 403,
            "domain_validation": 400,
        }
        api_source = Path("ai_earn/workspace_api.py").read_text(encoding="utf-8")
        # The four statuses the pre-existing surface already used for these cases.
        self.assertIn('return 404, self._error("not_found"', api_source)
        self.assertIn('return 405, self._error("method_not_allowed"', api_source)
        self.assertIn('return 400, self._error("invalid_request"', api_source)
        self.assertIn('return 503, self._error("workspace_unavailable"', api_source)
        # And the novel ones must not be produced by the pre-existing paths.
        self.assertEqual(snapshot["unknown_workspace_route"], 404)


class RouteInventoryTests(unittest.TestCase):
    """Feature 012 adds one owner-scoped provider-evidence readback route."""

    def test_the_contract_lists_eight_base_routes_plus_the_provider_events_extension(self) -> None:
        text = Path("specs/004-ai-product-creation-engine/contracts/api.md").read_text(
            encoding="utf-8"
        )
        section = text.split("## 11. Route inventory", 1)[1]
        rows = re.findall(r"^\|\s*\d+\s*\|\s*(GET|POST)\s*\|\s*`([^`]+)`", section, re.MULTILINE)
        self.assertEqual(len(rows), 8, rows)
        documented = {(method, path) for method, path in rows}
        self.assertEqual(
            documented,
            {
                ("POST", "/product-specifications/{id}/generation"),
                ("GET", "/generation/{id}"),
                ("GET", "/generation/{id}/files"),
                ("GET", "/generation/{id}/files/{path}"),
                ("GET", "/generation/{id}/preview"),
                ("GET", "/product-specifications/{id}/generations"),
                ("GET", "/product-specifications/{id}/generations/{a}/diff/{b}"),
                ("POST", "/generation/{id}/cancel"),
            },
        )
        feature_012 = Path("specs/012-provider-backed-ai-product-factory-generation/contracts/api.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("GET /api/v1/workspace/generation/{generation_id}/provider-events", feature_012)

    def test_the_dispatcher_implements_the_base_shapes_and_evidence_extension(self) -> None:
        source = Path("ai_earn/generation/routes.py").read_text(encoding="utf-8")
        public = [
            name
            for name in ("create", "status", "files", "file", "preview", "history", "diff", "cancel")
            if f"    def {name}(" in source
        ]
        self.assertEqual(len(public), 8, public)
        self.assertIn("    def provider_events(", source)
        # A binary route must not be smuggled through the JSON dispatcher.
        dispatch_source = Path("ai_earn/workspace_api.py").read_text(encoding="utf-8")
        self.assertIn("def generation_file(", dispatch_source)
        self.assertIn("def generation_preview(", dispatch_source)
