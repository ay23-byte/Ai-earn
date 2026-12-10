"""Controlled deployment preparation with explicit approvals and manual-only exports.

No hosting provider is integrated or represented as verified here. Preview,
staging, production, and rollback records are owner-scoped plans and downloadable
bundles; creating one never provisions infrastructure, contacts a provider, or
claims that a remote deployment succeeded.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import ipaddress
import json
import re
import secrets
import zipfile
from typing import Any

from .auth import AccessDenied, AuthService
from .marketplace_engine import MarketplaceEngine, MarketplaceEngineError
from .product_factory import ProductFactoryError
from .state_authorization import _authorized_transaction
from .state_storage import StateStorage, StateStorageError
from .storage.artifact_store import ArtifactStore, ArtifactStoreError
from .storage.backend import schema_version as _schema_version

_MAX_EXPORT_BYTES = 20 * 1024 * 1024
_MAX_PACKAGE_BYTES = 10 * 1024 * 1024
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}\Z")
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_OPERATION_KEY = re.compile(r"[A-Za-z0-9_-]{8,128}\Z")
_COST_PERIODS = frozenset({"month", "year", "once", "unknown"})
_EXPORT_READY = frozenset({"manual_export_ready", "manual_rollback_ready", "local_preview_only"})
class DeploymentError(Exception):
    """Invalid deployment input, unavailable artifact, or blocked workflow."""


def _canonical(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("ascii")
    except (TypeError, ValueError) as exc:
        raise DeploymentError("Invalid deployment request.") from exc


def _hash(value: Any) -> bytes:
    return hashlib.sha256(_canonical(value)).digest()


def _domain(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise DeploymentError("domain must be a DNS hostname, not a URL.")
    clean = value.strip().rstrip(".").lower()
    if not clean:
        return ""
    if len(clean) > 253 or ":" in clean or "/" in clean or "@" in clean or " " in clean:
        raise DeploymentError("Invalid custom domain.")
    try:
        ipaddress.ip_address(clean)
    except ValueError:
        pass
    else:
        raise DeploymentError("Use a DNS hostname rather than an IP address.")
    labels = clean.split(".")
    if len(labels) < 2 or any(
        not label
        or len(label) > 63
        or label.startswith("-")
        or label.endswith("-")
        or re.fullmatch(r"[a-z0-9-]+", label) is None
        for label in labels
    ):
        raise DeploymentError("Invalid custom domain.")
    return clean


def _env_names(value: Any, label: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 40:
        raise DeploymentError(f"{label} must be a list of environment variable names only.")
    output: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise DeploymentError(f"{label} must contain names only; values are never accepted or stored.")
        name = item.strip().upper()
        if _ENV_NAME.fullmatch(name) is None:
            raise DeploymentError(f"Invalid environment variable name in {label}.")
        if name in output:
            raise DeploymentError(f"Duplicate environment variable name in {label}.")
        output.append(name)
    return sorted(output)


class DeploymentEngine:
    """Owner-scoped preview/deployment history and manual distribution bundles."""

    def __init__(
        self,
        auth: AuthService,
        state: StateStorage,
        *,
        marketplace: MarketplaceEngine,
        artifact_store: ArtifactStore,
    ) -> None:
        self._auth = auth
        self._state = state
        self._marketplace = marketplace
        self._artifact_store = artifact_store

    @staticmethod
    def _require_schema(conn: Any) -> None:
        if _schema_version(conn) < 36:
            raise StateStorageError("State schema version 36 is required for controlled distribution.")

    @staticmethod
    def _request_key(value: Any) -> str:
        if not isinstance(value, str) or _OPERATION_KEY.fullmatch(value) is None:
            raise DeploymentError("A valid idempotency key is required.")
        return value

    @staticmethod
    def _parse_release(row: Any) -> dict[str, Any]:
        item = dict(row)
        item["public_env"] = json.loads(item.pop("public_env_json"))
        item["secret_env_names"] = json.loads(item.pop("secret_env_json"))
        raw_hash = item.pop("request_hash", b"")
        item["_request_hash"] = bytes(raw_hash).hex() if raw_hash else ""
        item.pop("owner_id", None)
        return item

    @staticmethod
    def _audit(
        conn: Any, now: int, owner: str, event: str, resource_type: str, resource_id: str
    ) -> None:
        conn.execute(
            "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) VALUES(?,?,?,?,?)",
            (now, owner, event[:120], resource_type[:80], resource_id[:120]),
        )

    @staticmethod
    def _event(
        conn: Any,
        now: int,
        owner: str,
        deployment_id: str,
        event: str,
        status: str,
        details: dict[str, Any],
    ) -> None:
        event_id = secrets.token_hex(16)
        raw = json.dumps(details, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        if len(raw) > 8000:
            raw = json.dumps({"truncated": True}, ensure_ascii=True, separators=(",", ":"))
        conn.execute(
            "INSERT INTO deployment_events(id,owner_id,deployment_id,event,status,details_json,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (event_id, owner, deployment_id, event[:64], status[:40], raw, now),
        )

    def _get_package(self, token: str, product_id: str) -> dict[str, Any]:
        try:
            snapshot = self._marketplace._verified_product_factory_package(token, product_id)
        except (MarketplaceEngineError, ProductFactoryError) as exc:
            raise DeploymentError(str(exc)) from exc
        if snapshot.get("product_type") != "website_asset":
            raise DeploymentError("Only an owner-approved website_asset factory package can be prepared for deployment.")
        package_bytes = snapshot.get("package_bytes")
        if not isinstance(package_bytes, bytes) or not package_bytes or len(package_bytes) > _MAX_PACKAGE_BYTES:
            raise DeploymentError("The QA-approved website package is empty or exceeds the 10 MiB limit.")
        digest = hashlib.sha256(package_bytes).hexdigest()
        if not hmac.compare_digest(digest, str(snapshot.get("package_sha256") or "")):
            raise DeploymentError("The website package changed after QA approval; rerun QA before distribution.")
        return {**snapshot, "package_bytes": package_bytes, "package_sha256": digest}

    def _build_export(self, package_bytes: bytes, release: dict[str, Any]) -> tuple[bytes, str]:
        if not isinstance(package_bytes, bytes) or not package_bytes or len(package_bytes) > _MAX_PACKAGE_BYTES:
            raise DeploymentError("The release package is empty or exceeds the safe archive limit.")
        package_sha = hashlib.sha256(package_bytes).hexdigest()
        if not hmac.compare_digest(package_sha, str(release.get("artifact_sha256") or "")):
            raise DeploymentError("The release package does not match its QA-bound SHA-256 digest.")
        public_env = release.get("public_env")
        secret_env = release.get("secret_env_names")
        if not isinstance(public_env, list) or not isinstance(secret_env, list):
            raise DeploymentError("Deployment environment names are invalid.")
        plan = {
            "format": "ai-earn-manual-deployment-export",
            "version": 1,
            "release_id": release["id"],
            "action": release["action"],
            "target": release["target"],
            "provider": "manual_export",
            "verification": "unverified",
            "package_sha256": package_sha,
            "factory_job_id": release["factory_job_id"],
            "specification_revision_id": release["specification_revision_id"],
            "specification_revision_hash": release["specification_revision_hash"],
            "domain": release["domain"],
            "https_required": bool(release["https_required"]),
            "environment_variable_names": {
                "public": public_env,
                "secret": secret_env,
                "values_included": False,
            },
            "cost_estimate": {
                "amount_minor": release["cost_estimate_minor"],
                "currency": release["cost_currency"],
                "period": release["cost_period"],
                "basis": release["cost_basis"],
                "provider_quote_verified": False,
            },
            "external_deployment_id": "",
            "external_transaction_id": "",
            "note": "This archive is a manual handoff only. It does not deploy or publish the website.",
        }
        instructions = [
            "# Manual deployment handoff",
            "",
            f"Target: **{release['target']}** · Action: **{release['action']}**",
            "",
            "This export is not a deployment. No hosting provider was called, no infrastructure was provisioned, and no public health check was performed.",
            "",
            "## Before you deploy",
            "1. Review `site-package.zip`, its Product Factory QA report, license, attribution, and source files.",
            "2. Choose and review a hosting provider yourself. Provider integration and pricing are unverified in this build.",
            "3. Configure DNS for the requested domain, then enable HTTPS/TLS at the provider. Never disable HTTPS for a public deployment.",
            "4. Set the listed environment-variable names directly in the provider's secret/configuration manager. This archive contains names only, never values.",
            "5. Review the supplied cost estimate. A missing estimate means provider pricing was not checked; any supplied amount is owner-provided and not a quote.",
            "6. For production, the recorded owner approval only authorizes preparation of this manual export; deployment itself remains a separate owner action.",
            "7. After any external action, record provider-returned deployment and transaction IDs through a future verified integration. Do not treat this bundle as a successful deployment.",
            "",
            "## Health checks and rollback",
            "The app's health check verifies this local ZIP and embedded package only. It does not contact the public domain. Rollback exports reproduce the selected previous release; apply them manually at the provider and confirm its response separately.",
            "",
            f"Release ID: `{release['id']}`",
            f"QA-bound package SHA-256: `{package_sha}`",
        ]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("DEPLOYMENT_PLAN.json", json.dumps(plan, ensure_ascii=True, sort_keys=True, indent=2) + "\n")
            archive.writestr("README-DEPLOY.md", "\n".join(instructions) + "\n")
            archive.writestr("site-package.zip", package_bytes)
            archive.writestr("environment/public-variable-names.json", json.dumps(public_env, ensure_ascii=True, indent=2) + "\n")
            archive.writestr("environment/secret-variable-names.json", json.dumps(secret_env, ensure_ascii=True, indent=2) + "\n")
        result = buffer.getvalue()
        if len(result) > _MAX_EXPORT_BYTES:
            raise DeploymentError("Deployment export exceeds the 20 MiB safety limit.")
        return result, hashlib.sha256(result).hexdigest()

    @staticmethod
    def _source_package(export_bytes: bytes, release: dict[str, Any]) -> bytes:
        if not isinstance(export_bytes, bytes) or not export_bytes or len(export_bytes) > _MAX_EXPORT_BYTES:
            raise DeploymentError("Source deployment export is empty or exceeds the archive safety limit.")
        expected_names = {
            "DEPLOYMENT_PLAN.json",
            "README-DEPLOY.md",
            "site-package.zip",
            "environment/public-variable-names.json",
            "environment/secret-variable-names.json",
        }
        try:
            with zipfile.ZipFile(io.BytesIO(export_bytes), "r") as archive:
                infos = archive.infolist()
                if {info.filename for info in infos} != expected_names or len(infos) != len(expected_names):
                    raise DeploymentError("Source deployment export contains unexpected or duplicate files.")
                limits = {
                    "DEPLOYMENT_PLAN.json": 32_768,
                    "README-DEPLOY.md": 32_768,
                    "site-package.zip": _MAX_PACKAGE_BYTES,
                    "environment/public-variable-names.json": 4_000,
                    "environment/secret-variable-names.json": 2_000,
                }
                if any(info.file_size < 0 or info.file_size > limits.get(info.filename, 0) for info in infos):
                    raise DeploymentError("Source deployment export contains an oversized file.")
                if archive.testzip() is not None:
                    raise DeploymentError("Source deployment export is corrupt.")
                plan = json.loads(archive.read("DEPLOYMENT_PLAN.json").decode("utf-8"))
                package = archive.read("site-package.zip")
        except (zipfile.BadZipFile, KeyError, UnicodeDecodeError, ValueError, TypeError) as exc:
            raise DeploymentError("Source deployment export is invalid.") from exc
        if (
            not isinstance(plan, dict)
            or plan.get("release_id") != release["id"]
            or plan.get("action") != release["action"]
            or plan.get("target") != release["target"]
            or plan.get("package_sha256") != release["artifact_sha256"]
            or plan.get("provider") != "manual_export"
            or plan.get("factory_job_id") != release["factory_job_id"]
            or plan.get("specification_revision_id") != release["specification_revision_id"]
            or plan.get("specification_revision_hash") != release["specification_revision_hash"]
            or plan.get("domain") != release["domain"]
            or plan.get("https_required") is not bool(release["https_required"])
            or not isinstance(package, bytes)
            or not hmac.compare_digest(hashlib.sha256(package).hexdigest(), release["artifact_sha256"])
        ):
            raise DeploymentError("Source deployment export does not match its release record.")
        names = plan.get("environment_variable_names")
        if (
            not isinstance(names, dict)
            or names.get("public") != release["public_env"]
            or names.get("secret") != release["secret_env_names"]
            or names.get("values_included") is not False
        ):
            raise DeploymentError("Source deployment export environment names do not match its release record.")
        return package

    @staticmethod
    def _public_release(item: dict[str, Any]) -> dict[str, Any]:
        result = dict(item)
        result.pop("_request_hash", None)
        export_ref = str(result.pop("export_ref", "") or "")
        result["export_available"] = bool(
            export_ref
            and result.get("status") in _EXPORT_READY
            and result.get("health_status") != "failed"
        )
        release_id = str(result["id"])
        result["download_url"] = (
            f"/api/v1/workspace/deployments/releases/{release_id}/download" if export_ref else ""
        )
        result["external_action_verified"] = result["verification"] == "provider_confirmed"
        result["provider_status"] = "unverified_manual_export"
        return result

    @staticmethod
    def _release_from_transaction(conn: Any, owner: str, release_id: str) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (release_id, owner)
        ).fetchone()
        if row is None:
            raise AccessDenied("Access denied.")
        result = DeploymentEngine._public_release(DeploymentEngine._parse_release(row))
        events = conn.execute(
            "SELECT event,status,details_json,created_at FROM deployment_events "
            "WHERE deployment_id=? AND owner_id=? ORDER BY created_at,id",
            (release_id, owner),
        ).fetchall()
        result["events"] = [
            {"event": item["event"], "status": item["status"],
             "details": json.loads(item["details_json"]), "created_at": item["created_at"]}
            for item in events
        ]
        return result

    def _existing(self, conn: Any, owner: str, key: str, request_hash: bytes) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT id,request_hash FROM deployment_releases WHERE owner_id=? AND operation_key=?",
            (owner, key),
        ).fetchone()
        if row is None:
            return None
        if not hmac.compare_digest(bytes(row["request_hash"]), request_hash):
            raise DeploymentError("Operation key was already used for a different deployment request.")
        record = conn.execute(
            "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (row["id"], owner)
        ).fetchone()
        return self._parse_release(record)

    def create_release(
        self,
        token: str,
        *,
        product_id: str,
        target: str,
        operation_key: str,
        domain: str = "",
        https_required: bool = True,
        public_env: list[str] | None = None,
        secret_env_names: list[str] | None = None,
        cost_estimate_minor: int | None = None,
        cost_currency: str = "INR",
        cost_period: str = "unknown",
        cost_basis: str = "",
    ) -> dict[str, Any]:
        if not isinstance(product_id, str) or re.fullmatch(r"[0-9a-f]{32}", product_id) is None:
            raise DeploymentError("product_id is required.")
        if not isinstance(target, str) or target not in {"preview", "staging", "production"}:
            raise DeploymentError("target must be preview, staging, or production.")
        key = self._request_key(operation_key)
        clean_domain = _domain(domain)
        if type(https_required) is not bool:
            raise DeploymentError("https_required must be a boolean.")
        if target != "preview" and not https_required:
            raise DeploymentError("HTTPS is mandatory for staging and production targets.")
        public_names = _env_names(public_env, "public_env")
        secret_names = _env_names(secret_env_names, "secret_env_names")
        if set(public_names) & set(secret_names):
            raise DeploymentError("An environment variable cannot be both public and secret.")
        if cost_estimate_minor is not None and (
            type(cost_estimate_minor) is not int or not 0 <= cost_estimate_minor <= 1_000_000_000_000
        ):
            raise DeploymentError("cost_estimate_minor must be a non-negative bounded integer.")
        currency = str(cost_currency or "INR").strip().upper()
        if _CURRENCY.fullmatch(currency) is None:
            raise DeploymentError("cost_currency must be a three-letter ISO code.")
        if not isinstance(cost_period, str) or cost_period not in _COST_PERIODS:
            raise DeploymentError("cost_period must be month, year, once, or unknown.")
        basis = str(cost_basis or "").strip()
        if len(basis) > 500 or any(ord(c) < 32 or ord(c) == 127 for c in basis):
            raise DeploymentError("Invalid cost estimate basis.")
        if cost_estimate_minor is None:
            basis = basis or "Provider pricing was not checked; no quote is available."
            cost_period = "unknown"
        else:
            basis = basis or "Owner-provided estimate; not independently verified."

        request = {
            "product_id": product_id,
            "target": target,
            "domain": clean_domain,
            "https_required": https_required,
            "public_env": public_names,
            "secret_env_names": secret_names,
            "cost_estimate_minor": cost_estimate_minor,
            "cost_currency": currency,
            "cost_period": cost_period,
            "cost_basis": basis,
        }
        request_hash = _hash(["deployment_release_create", request])
        existing_id = ""
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            existing = self._existing(conn, owner, key, request_hash)
            if existing is not None:
                existing_id = str(existing["id"])
        if existing_id:
            return self.get_release(token, existing_id)

        package = self._get_package(token, product_id)
        if not re.fullmatch(r"[0-9a-f]{32}", str(package.get("job_id") or "")):
            raise DeploymentError("The approved factory job identifier is invalid.")
        release_id = secrets.token_hex(16)
        is_preview = target == "preview"
        awaiting = target == "production"
        status = "local_preview_only" if is_preview else ("awaiting_approval" if awaiting else "manual_export_ready")
        verification = "local_only" if is_preview else ("unverified" if awaiting else "manual_export_ready")
        release = {
            "id": release_id,
            "action": "deploy",
            "target": target,
            "provider": "manual_export",
            "status": status,
            "verification": verification,
            "product_id": product_id,
            "factory_job_id": package["job_id"],
            "artifact_sha256": package["package_sha256"],
            "specification_revision_id": package["revision_id"],
            "specification_revision_hash": package["revision_hash"],
            "domain": clean_domain,
            "https_required": int(https_required),
            "public_env": public_names,
            "secret_env_names": secret_names,
            "cost_estimate_minor": cost_estimate_minor,
            "cost_currency": currency,
            "cost_period": cost_period,
            "cost_basis": basis,
            "deployment_url": "",
            "external_deployment_id": "",
            "external_transaction_id": "",
            "health_status": "not_checked",
            "rollback_of": None,
            "approval_id": None,
            "export_ref": "",
        }
        export_bytes = b""
        export_sha = ""
        if not awaiting:
            export_bytes, export_sha = self._build_export(package["package_bytes"], release)

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            self._require_schema(conn)
            existing = self._existing(conn, owner, key, request_hash)
            if existing is not None:
                return self._release_from_transaction(conn, owner, existing["id"])
            current = MarketplaceEngine._factory_qa_snapshot(conn, owner, product_id)
            if any(
                current.get(source) != package.get(target_key)
                for source, target_key in (
                    ("job_id", "job_id"),
                    ("package_sha256", "package_sha256"),
                    ("revision_id", "revision_id"),
                    ("revision_hash", "revision_hash"),
                )
            ):
                raise DeploymentError("Factory approval changed while the deployment package was prepared.")
            export_ref = ""
            if export_bytes:
                try:
                    export_ref = self._artifact_store.put_bytes(
                        owner, "deployment_exports", f"{release_id}.zip", export_bytes
                    )
                except ArtifactStoreError as exc:
                    raise DeploymentError("Deployment export could not be stored safely.") from exc
            conn.execute(
                "INSERT INTO deployment_releases(id,owner_id,product_id,factory_job_id,action,target,provider,status,verification,artifact_sha256,specification_revision_id,specification_revision_hash,domain,https_required,public_env_json,secret_env_json,cost_estimate_minor,cost_currency,cost_period,cost_basis,deployment_url,external_deployment_id,external_transaction_id,health_status,health_checked_at,rollback_of,approval_id,export_ref,operation_key,request_hash,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?)",
                (
                    release_id, owner, product_id, package["job_id"], "deploy", target, "manual_export",
                    status, verification, package["package_sha256"], package["revision_id"], package["revision_hash"],
                    clean_domain, int(https_required), json.dumps(public_names, ensure_ascii=True),
                    json.dumps(secret_names, ensure_ascii=True), cost_estimate_minor, currency, cost_period, basis,
                    "", "", "", "not_checked", None, None, export_ref, key, request_hash, now, now,
                ),
            )
            self._event(conn, now, owner, release_id, "release_created", status, {
                "target": target, "provider": "manual_export", "verification": verification,
                "package_sha256": package["package_sha256"], "domain": clean_domain,
                "https_required": bool(https_required), "environment_values_stored": False,
            })
            if awaiting:
                self._event(conn, now, owner, release_id, "owner_approval_required", status, {
                    "action": "deployment_publish", "note": "No export or external deployment until owner approval.",
                })
            else:
                self._event(conn, now, owner, release_id, "export_created", status, {
                    "export_sha256": export_sha, "provider_confirmed": False,
                    "note": "Manual export only; no infrastructure was provisioned.",
                })
            self._audit(conn, now, owner, "deployment_release_prepared", "deployment_release", release_id)
        return self.get_release(token, release_id)

    def create_rollback(self, token: str, release_id: str, *, operation_key: str) -> dict[str, Any]:
        if not isinstance(release_id, str) or re.fullmatch(r"[0-9a-f]{32}", release_id) is None:
            raise DeploymentError("Invalid release_id.")
        key = self._request_key(operation_key)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            source_row = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (release_id, owner)
            ).fetchone()
            if source_row is None:
                raise AccessDenied("Access denied.")
            source = self._parse_release(source_row)
            if source["target"] not in {"staging", "production"} or source["status"] not in _EXPORT_READY:
                raise DeploymentError("Rollback requires a previous staging/production manual export with a verified local package.")
            if not source["export_ref"]:
                raise DeploymentError("The selected release has no manual export to roll back to.")
            request_hash = _hash(["deployment_rollback", release_id, source["_request_hash"]])
            existing = self._existing(conn, owner, key, request_hash)
            if existing is not None:
                return self._release_from_transaction(conn, owner, existing["id"])
            export_ref = source["export_ref"]
            source_id = source["id"]
        try:
            source_export = self._artifact_store.get_bytes(owner, export_ref)
        except ArtifactStoreError as exc:
            raise DeploymentError("The selected source release export is unavailable.") from exc
        package_bytes = self._source_package(source_export, source)

        rollback_id = secrets.token_hex(16)
        target = source["target"]
        # Rollback always requires an explicit owner decision before even a
        # manual rollback bundle is prepared (staging and production alike).
        status = "awaiting_approval"
        verification = "unverified"
        rollback = {
            **source,
            "id": rollback_id,
            "action": "rollback",
            "target": target,
            "provider": "manual_export",
            "status": status,
            "verification": verification,
            "rollback_of": source_id,
            "approval_id": None,
            "export_ref": "",
        }
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            self._require_schema(conn)
            existing = self._existing(conn, owner, key, request_hash)
            if existing is not None:
                return self._release_from_transaction(conn, owner, existing["id"])
            current_source = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (source_id, owner)
            ).fetchone()
            if current_source is None or current_source["export_ref"] != export_ref:
                raise DeploymentError("The source release changed while rollback was being prepared.")
            new_export_ref = ""
            conn.execute(
                "INSERT INTO deployment_releases(id,owner_id,product_id,factory_job_id,action,target,provider,status,verification,artifact_sha256,specification_revision_id,specification_revision_hash,domain,https_required,public_env_json,secret_env_json,cost_estimate_minor,cost_currency,cost_period,cost_basis,deployment_url,external_deployment_id,external_transaction_id,health_status,health_checked_at,rollback_of,approval_id,export_ref,operation_key,request_hash,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?,?,?,?,?)",
                (
                    rollback_id, owner, source["product_id"], source["factory_job_id"], "rollback", target,
                    "manual_export", status, verification, source["artifact_sha256"],
                    source["specification_revision_id"], source["specification_revision_hash"], source["domain"],
                    source["https_required"], json.dumps(source["public_env"], ensure_ascii=True),
                    json.dumps(source["secret_env_names"], ensure_ascii=True), source["cost_estimate_minor"],
                    source["cost_currency"], source["cost_period"], source["cost_basis"], "", "", "",
                    "not_checked", source_id, None, new_export_ref, key, request_hash, now, now,
                ),
            )
            self._event(conn, now, owner, rollback_id, "rollback_prepared", status, {
                "rollback_of": source_id, "package_sha256": source["artifact_sha256"],
                "provider_confirmed": False,
            })
            self._event(conn, now, owner, rollback_id, "owner_approval_required", status, {
                "action": "deployment_rollback", "note": "No rollback is executed; approval only prepares a manual export.",
            })
            self._audit(conn, now, owner, "deployment_rollback_prepared", "deployment_release", rollback_id)
        return self.get_release(token, rollback_id)

    def approve_release(
        self,
        token: str,
        release_id: str,
        *,
        confirmed: bool,
        operation_key: str,
    ) -> dict[str, Any]:
        if confirmed is not True:
            raise DeploymentError("Explicit owner confirmation is required for production deployment or rollback preparation.")
        if not isinstance(release_id, str) or re.fullmatch(r"[0-9a-f]{32}", release_id) is None:
            raise DeploymentError("Invalid release_id.")
        key = self._request_key(operation_key)
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            row = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (release_id, owner)
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            release = self._parse_release(row)
            approval_action = "deployment_rollback" if release["action"] == "rollback" else "deployment_publish"
            approval_hash = _hash(["distribution_approval", approval_action, release_id, bytes(row["request_hash"]).hex()])
            prior = conn.execute(
                "SELECT id,request_hash,target_id,target_type,action,status,consumed_at FROM distribution_approvals WHERE owner_id=? AND operation_key=?",
                (owner, key),
            ).fetchone()
            if prior is not None:
                if (
                    not hmac.compare_digest(bytes(prior["request_hash"]), approval_hash)
                    or prior["target_id"] != release_id
                    or prior["target_type"] != "deployment_release"
                    or prior["action"] != approval_action
                    or prior["status"] != "consumed"
                    or prior["consumed_at"] is None
                ):
                    raise DeploymentError("Operation key was already used for a different distribution approval.")
                return self._release_from_transaction(conn, owner, release_id)
            approval_required = release["target"] == "production" or release["action"] == "rollback"
            if not approval_required or release["status"] != "awaiting_approval":
                raise DeploymentError("Only a production deployment or rollback awaiting approval can be approved.")
            source_release = None
            if release["action"] == "rollback":
                source_row = conn.execute(
                    "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?",
                    (release["rollback_of"], owner),
                ).fetchone()
                if source_row is None:
                    raise DeploymentError("Rollback source release is unavailable.")
                source_release = self._parse_release(source_row)
                if not source_release["export_ref"]:
                    raise DeploymentError("Rollback source export is unavailable.")
                source_export_ref = source_release["export_ref"]
            else:
                source_export_ref = ""

        if release["action"] == "deploy":
            package = self._get_package(token, release["product_id"])
            if any(
                package.get(key_name) != value
                for key_name, value in (
                    ("job_id", release["factory_job_id"]),
                    ("package_sha256", release["artifact_sha256"]),
                    ("revision_id", release["specification_revision_id"]),
                    ("revision_hash", release["specification_revision_hash"]),
                )
            ):
                raise DeploymentError("The approved factory package or specification changed; prepare a new production release.")
            package_bytes = package["package_bytes"]
        else:
            try:
                source_export = self._artifact_store.get_bytes(owner, source_export_ref)
            except ArtifactStoreError as exc:
                raise DeploymentError("Rollback source export is unavailable.") from exc
            assert source_release is not None
            package_bytes = self._source_package(source_export, source_release)
        export_bytes, export_sha = self._build_export(package_bytes, release)
        event_id = secrets.token_hex(16)
        approval_id = secrets.token_hex(16)

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            self._require_schema(conn)
            current = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (release_id, owner)
            ).fetchone()
            if current is None:
                raise AccessDenied("Access denied.")
            if current["status"] != "awaiting_approval" or current["approval_id"] is not None:
                raise DeploymentError("Production release changed while owner approval was being applied.")
            current_hash = _hash([
                "distribution_approval", approval_action, release_id, bytes(current["request_hash"]).hex()
            ])
            if not hmac.compare_digest(current_hash, approval_hash):
                raise DeploymentError("Production release changed while owner approval was being applied.")
            export_ref = self._artifact_store.put_bytes(
                owner, "deployment_exports", f"{release_id}.zip", export_bytes
            )
            conn.execute(
                "INSERT INTO distribution_approvals(id,owner_id,action,target_type,target_id,request_hash,operation_key,status,created_at,expires_at,decided_at,consumed_at) "
                "VALUES(?,?,?,?,?,?,?,'consumed',?,?,?,?)",
                (approval_id, owner, approval_action, "deployment_release", release_id, approval_hash, key,
                 now, min(now + 300, 4_102_444_800), now, now),
            )
            final_status = "manual_rollback_ready" if release["action"] == "rollback" else "manual_export_ready"
            conn.execute(
                "UPDATE deployment_releases SET status=?,verification='manual_export_ready',approval_id=?,export_ref=?,updated_at=? WHERE id=? AND owner_id=?",
                (final_status, approval_id, export_ref, now, release_id, owner),
            )
            self._event(conn, now, owner, release_id, "owner_approved_manual_export", final_status, {
                "approval_id": approval_id, "approval_action": approval_action,
                "export_sha256": export_sha, "provider_confirmed": False,
                "note": "Approval authorizes only preparation of this manual export, not production deployment.",
            })
            self._event(conn, now, owner, release_id, "export_created", final_status, {
                "export_sha256": export_sha, "provider_confirmed": False,
            })
            conn.execute(
                "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) VALUES(?,?,?,?,?)",
                (now, owner, "deployment_release_owner_approved", "deployment_release", release_id),
            )
            # The UUID event ID is generated in _event; keep this local variable
            # intentionally unused so accidental caller-controlled IDs cannot enter the history.
            _ = event_id
        return self.get_release(token, release_id)

    def health_check(self, token: str, release_id: str) -> dict[str, Any]:
        if not isinstance(release_id, str) or re.fullmatch(r"[0-9a-f]{32}", release_id) is None:
            raise DeploymentError("Invalid release_id.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            row = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?", (release_id, owner)
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            release = self._parse_release(row)
            if release["status"] not in _EXPORT_READY or not release["export_ref"]:
                raise DeploymentError("Health check requires a prepared local export.")
            creation = conn.execute(
                "SELECT details_json FROM deployment_events WHERE deployment_id=? AND owner_id=? "
                "AND event='export_created' ORDER BY created_at DESC,id DESC LIMIT 1",
                (release_id, owner),
            ).fetchone()
            expected_export_hash = ""
            if creation is not None:
                try:
                    details = json.loads(creation["details_json"])
                    expected_export_hash = str(details.get("export_sha256") or "") if isinstance(details, dict) else ""
                except (TypeError, ValueError, json.JSONDecodeError):
                    expected_export_hash = ""
        try:
            export_bytes = self._artifact_store.get_bytes(owner, release["export_ref"])
            actual_export_hash = hashlib.sha256(export_bytes).hexdigest()
            if not expected_export_hash or not hmac.compare_digest(actual_export_hash, expected_export_hash):
                raise DeploymentError("Local export checksum does not match deployment history.")
            self._source_package(export_bytes, release)
            passed = True
            detail = "Local export ZIP and QA-bound site package checksums passed. No provider or public URL was checked."
        except (ArtifactStoreError, DeploymentError) as exc:
            passed = False
            actual_export_hash = ""
            detail = str(exc)[:500]

        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, now):
            self._require_schema(conn)
            current = conn.execute(
                "SELECT status,export_ref FROM deployment_releases WHERE id=? AND owner_id=?",
                (release_id, owner),
            ).fetchone()
            if current is None:
                raise AccessDenied("Access denied.")
            if current["export_ref"] != release["export_ref"]:
                raise DeploymentError("Deployment export changed during the health check.")
            # A preview is permanently local-only; its health result is carried
            # by health_status without reclassifying it as a remote failure.
            final_status = (
                current["status"]
                if passed or release["target"] == "preview"
                else "health_check_failed"
            )
            conn.execute(
                "UPDATE deployment_releases SET status=?,health_status=?,health_checked_at=?,updated_at=? WHERE id=? AND owner_id=?",
                (final_status, "passed" if passed else "failed", now, now, release_id, owner),
            )
            self._event(conn, now, owner, release_id, "local_export_health_check", final_status, {
                "scope": "local_export_integrity_only", "passed": passed,
                "export_sha256": actual_export_hash, "provider_checked": False,
                "public_url_checked": False, "note": detail,
            })
        return self.get_release(token, release_id)

    def list_releases(
        self, token: str, *, product_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DeploymentError("Invalid limit.")
        if product_id is not None and re.fullmatch(r"[0-9a-f]{32}", product_id) is None:
            raise DeploymentError("Invalid product_id.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            if product_id:
                rows = conn.execute(
                    "SELECT * FROM deployment_releases WHERE owner_id=? AND product_id=? ORDER BY created_at DESC,id DESC LIMIT ?",
                    (owner, product_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM deployment_releases WHERE owner_id=? ORDER BY created_at DESC,id DESC LIMIT ?",
                    (owner, limit),
                ).fetchall()
            return [self._release_from_transaction(conn, owner, row["id"]) for row in rows]

    def get_release(self, token: str, release_id: str) -> dict[str, Any]:
        if not isinstance(release_id, str) or re.fullmatch(r"[0-9a-f]{32}", release_id) is None:
            raise DeploymentError("Invalid release_id.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            return self._release_from_transaction(conn, owner, release_id)

    def download_export(self, token: str, release_id: str) -> tuple[bytes, str]:
        if not isinstance(release_id, str) or re.fullmatch(r"[0-9a-f]{32}", release_id) is None:
            raise DeploymentError("Invalid release_id.")
        with _authorized_transaction(self._auth, self._state, token) as (conn, owner, _now):
            self._require_schema(conn)
            row = conn.execute(
                "SELECT * FROM deployment_releases WHERE id=? AND owner_id=?",
                (release_id, owner),
            ).fetchone()
            if row is None:
                raise AccessDenied("Access denied.")
            release = self._parse_release(row)
            if release["status"] not in _EXPORT_READY or release["health_status"] == "failed":
                raise DeploymentError("This release does not have an integrity-checked downloadable export.")
            export_ref = str(release["export_ref"] or "")
            event = conn.execute(
                "SELECT details_json FROM deployment_events WHERE deployment_id=? AND owner_id=? "
                "AND event='export_created' ORDER BY created_at DESC,id DESC LIMIT 1",
                (release_id, owner),
            ).fetchone()
            try:
                details = json.loads(event["details_json"]) if event else {}
                expected_export_hash = str(details.get("export_sha256") or "") if isinstance(details, dict) else ""
            except (TypeError, ValueError, json.JSONDecodeError):
                expected_export_hash = ""
        if not export_ref:
            raise DeploymentError("No deployment export is available for this release.")
        if re.fullmatch(r"[0-9a-f]{64}", expected_export_hash) is None:
            raise DeploymentError("Deployment export checksum is missing from release history.")
        try:
            data = self._artifact_store.get_bytes(owner, export_ref)
        except ArtifactStoreError as exc:
            raise DeploymentError("Deployment export is unavailable.") from exc
        if len(data) > _MAX_EXPORT_BYTES:
            raise DeploymentError("Deployment export exceeds the safe archive limit.")
        if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected_export_hash):
            raise DeploymentError("Deployment export checksum does not match release history.")
        self._source_package(data, release)
        return data, f"deployment-{release_id[:8]}.zip"
