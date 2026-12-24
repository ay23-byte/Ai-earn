"""Owner-operated live-provider acceptance for one approved specification revision.

This module adds no authorization, consent, queue or evidence system. It sequences
the existing ones and then checks what they recorded:

* the generation route builds the disclosure and validates the owner's consent;
* ``CloudWorker`` runs the one authorized job under its lease, emergency-stop gate
  and the durable per-generation call ledger;
* the authenticated preview route serves the persisted artifact to real Chromium.

A provider label is never accepted as proof of authorship. A report passes only
when each stored candidate is linked to a recorded provider response and the
digest Chromium was served equals the digest of the snapshot that passed its build.

Limits: a provider's own identity claims are recorded but not attested, and local
SQLite evidence is append-only by convention, not tamper-proof against the operator.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Mapping

from ..ai_assistant import OllamaProvider, OpenAICompatibleProvider
from .artifacts import GeneratedArtifacts, GeneratedAttemptArtifacts
from .build import BuildOutcome, build_project
from .jobs import FAILURE_MESSAGES, recorded_failure_code
from .preview import isolation_available
from .provider_events import (
    MAX_PROVIDER_CALLS_PER_GENERATION,
    candidate_authoring_call,
    list_provider_events,
)
from .provider_factory import MODEL_ENV, OUTPUT_TOKENS_ENV, TIMEOUT_ENV, generation_provider_from_env
from .transactions import owner_transaction

REPORT_SCHEMA = "feature-012-live-acceptance/1"
AUTHORIZED_EVENT = "product_generation_live_authorized"
REPORT_EVENT = "product_generation_live_report"
REVIEW_EVENTS = {
    "ACCEPT": "product_generation_live_review_accepted",
    "REJECT": "product_generation_live_review_rejected",
}
#: One initial build plus at most two evidence-based repairs: four provider calls.
MAX_BUILD_ATTEMPTS = 3

_ROOT = Path(__file__).resolve().parents[2]
_SCENARIO_DIR = Path(__file__).resolve().parent / "acceptance"
_BROWSER_DIR = _ROOT / "tools" / "browser_qa"
_BROWSER_DRIVER = _BROWSER_DIR / "generation_acceptance_chromium.mjs"
_BROWSER_MARKER = "FEATURE_012_ACCEPTANCE_CHROMIUM_RESULT="
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_HOST_PROBE = {
    "app.py": b"def application(environ, start_response):\n    return []\n",
    "tests/test_generated_application.py": (
        b"import unittest\nfrom app import application\n\n\nclass ProbeTests(unittest.TestCase):\n"
        b"    def test_probe(self):\n        self.assertEqual(application({}, None), [])\n"
    ),
}

_FAILURE_STAGE = {
    "provider_output_invalid": "generation_validation",
    "specification_missing": "generation",
    "specification_too_large": "generation",
    "revision_stale": "generation",
    "fit_acknowledgment_missing": "generation",
    "approval_stale": "generation",
    "generation_failed": "generation",
    "artifact_integrity": "artifact",
    "test_failure": "build",
    "compile_error": "build",
    "repair_refused": "repair",
}

# Deterministic screens for facts the owner never supplied. They catch concrete
# patterns only; owner review remains the check for everything else.
_INVENTED_FACTS = (
    ("price", re.compile(r"(?:[$€£₹]|\b(?:usd|inr|eur|gbp|rs\.?)\s?)\s?\d[\d,.]*", re.I)),
    ("email address", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("phone number", re.compile(r"\+?\d[\d\s().-]{7,}\d")),
    (
        "performance or client claim",
        re.compile(r"\b\d[\d,]*\+?\s*%?\s+(?:happy |satisfied )?(?:clients?|customers?|projects?|years?|awards?)\b", re.I),
    ),
    ("credential or award claim", re.compile(r"\b(?:award[- ]winning|certified|accredited|trusted by)\b", re.I)),
)


class LiveAcceptanceError(RuntimeError):
    """The run was refused or could not continue. The message is safe to show."""


# -- scenario ---------------------------------------------------------------


def load_scenario(name: str = "digital-services-website") -> dict[str, Any]:
    path = _SCENARIO_DIR / (name.replace("-", "_") + ".json")
    if not re.fullmatch(r"[a-z][a-z-]{0,60}", name) or not path.is_file():
        raise LiveAcceptanceError("Unknown acceptance scenario.")
    return json.loads(path.read_text(encoding="utf-8"))


def prepare_scenario(api: Any, token: str, scenario: Mapping[str, Any]) -> dict[str, Any]:
    """Create an unapproved draft. Approval and fit acknowledgment stay with the owner."""
    run = secrets.token_hex(8)
    product_id = api.products.create(
        token,
        scenario["product"]["title"],
        scenario["product"]["description"],
        "1.0.0",
        0,
        operation_key=f"acceptance-product-{run}",
    )
    engine = api.product_specifications
    # New drafts normally ask the writing assistant saved in the dashboard, which can
    # be a real and billable provider. The scenario is a fixed file, so nothing is asked.
    assistant = engine._draft_generator
    engine.set_draft_generator(None)
    try:
        draft = engine.create(
            token,
            idea=scenario["idea"],
            product_type=scenario["product_type"],
            product_id=product_id,
            operation_key=f"acceptance-spec-{run}",
        )
    finally:
        engine.set_draft_generator(assistant)
    return engine.patch(
        token,
        draft["id"],
        patch=dict(scenario["specification"]),
        operation_key=f"acceptance-edit-{run}",
        expected_revision_id=draft["revision_id"],
        expected_hash=draft["content_hash"],
    )


# -- preflight --------------------------------------------------------------


def clean_code_sha(root: Path = _ROOT) -> str:
    """The commit this code runs from. Uncommitted changes cannot be identified later."""

    def git(*args: str) -> str:
        try:
            done = subprocess.run(
                ["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LiveAcceptanceError("Git is required to bind evidence to an exact commit.") from exc
        if done.returncode != 0:
            raise LiveAcceptanceError("This is not a Git checkout, so evidence cannot be bound to a commit.")
        return done.stdout.strip()

    sha = git("rev-parse", "HEAD")
    if git("status", "--porcelain", "--", "ai_earn", "tools"):
        raise LiveAcceptanceError("ai_earn/ or tools/ has uncommitted changes. Commit or remove them first.")
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise LiveAcceptanceError("The current commit could not be identified.")
    return sha


def require_live_provider(environ: Mapping[str, str]) -> Any:
    """Build the configured provider without contacting it; refuse implicit choices."""
    for name in (MODEL_ENV, OUTPUT_TOKENS_ENV, TIMEOUT_ENV):
        if not environ.get(name, "").strip():
            raise LiveAcceptanceError(f"{name} must be set explicitly. No model or limit is chosen for you.")
    provider = generation_provider_from_env()
    if type(provider) not in {OllamaProvider, OpenAICompatibleProvider}:
        raise LiveAcceptanceError("Live acceptance needs a configured ollama or openai provider, not a stub.")
    return provider


def require_execution_host() -> None:
    """Check the build and browser hosts before anything billable can happen."""
    # Installed tools prove nothing: some hosts have ``unshare`` but refuse the
    # namespaces at run time. Build a trivial project so that this shows up here,
    # not after the owner has paid for a response.
    if build_project(_HOST_PROBE).outcome is not BuildOutcome.PASSED:
        raise LiveAcceptanceError("This host refused an isolated test build. No provider was contacted.")
    isolated, reason = isolation_available()
    if not isolated:
        raise LiveAcceptanceError(f"Isolated previews are unavailable on this host ({reason}).")
    if shutil.which("node") is None or not (_BROWSER_DIR / "node_modules" / "@sparticuz" / "chromium").is_dir():
        raise LiveAcceptanceError("Pinned Chromium is missing. Run: npm ci --prefix tools/browser_qa")


# -- browser ----------------------------------------------------------------


def run_chromium(config: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    """Run the pinned driver. The session is passed in a private file, never in argv."""
    config_path = output_dir / "config.json"
    descriptor = os.open(config_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({**config, "output_dir": str(output_dir)}, handle)
    try:
        done = subprocess.run(
            [shutil.which("node") or "node", str(_BROWSER_DRIVER), str(config_path)],
            cwd=_ROOT,
            env={
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": str(output_dir),
                "TMPDIR": str(output_dir),
                "LANG": "C.UTF-8",
            },
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"result": "not_executed", "failures": ["Chromium did not finish."]}
    finally:
        config_path.unlink(missing_ok=True)
    lines = [line for line in done.stdout.splitlines() if line.startswith(_BROWSER_MARKER)]
    if done.returncode != 0 or len(lines) != 1:
        return {"result": "not_executed", "failures": ["Chromium could not run."]}
    return json.loads(lines[0][len(_BROWSER_MARKER):])


def invented_facts(page_text: str, specification_text: str) -> list[str]:
    known = specification_text.casefold()
    found = []
    for label, pattern in _INVENTED_FACTS:
        for match in pattern.finditer(page_text):
            if match.group(0).strip().casefold() not in known:
                found.append(f"page shows a {label} that is not in the approved specification")
                break
    return found


# -- runner -----------------------------------------------------------------


class LiveAcceptance:
    """One authenticated owner's acceptance run over an in-process loopback server."""

    def __init__(
        self,
        *,
        server: Any,
        token: str,
        code_sha: str,
        scenario: Mapping[str, Any],
        browser: Callable[[Mapping[str, Any], Path], dict[str, Any]] = run_chromium,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._server = server
        self._api = server.workspace_api
        self._auth = server.auth_service
        self._state = server.state_storage
        self._token = token
        self._owner = str(self._auth.profile(token)["id"])
        self._code_sha = code_sha
        self._scenario = scenario
        self._browser = browser
        self._clock = clock
        self._store = self._api.artifact_store

    @property
    def call_timeout_seconds(self) -> int:
        return int(self._server.generation_provider.config.timeout_seconds)

    def use_token(self, token: str) -> None:
        """Continue after a new login. A different owner can never take over a run."""
        if str(self._auth.profile(token)["id"]) != self._owner:
            raise LiveAcceptanceError("The new session belongs to a different owner.")
        self._token = token

    # -- small persistence helpers --

    def _audit(self, event: str, resource_type: str, resource_id: str) -> None:
        with owner_transaction(self._state, self._owner) as conn:
            conn.execute(
                "INSERT INTO state_audit(occurred_at,actor_id,event,resource_type,resource_id) VALUES(?,?,?,?,?)",
                (int(self._clock()), self._owner, event, resource_type, resource_id),
            )

    def _generation(self, generation_id: str) -> dict[str, Any]:
        if not isinstance(generation_id, str) or not _HEX32.fullmatch(generation_id):
            raise LiveAcceptanceError("Generation not found.")
        with owner_transaction(self._state, self._owner) as conn:
            row = conn.execute(
                "SELECT id,specification_id,revision_id,revision_hash,status,verified,provider,model,"
                "generation_mode,job_id,max_repair_attempts FROM product_generations WHERE id=? AND owner_id=?",
                (generation_id, self._owner),
            ).fetchone()
        if row is None:
            raise LiveAcceptanceError("Generation not found.")
        return dict(row)

    def _consent(self, generation_id: str) -> dict[str, Any] | None:
        with owner_transaction(self._state, self._owner) as conn:
            row = conn.execute(
                "SELECT revision_id,revision_hash,provider,model,mode,provider_config_sha256,disclosure_version,"
                "disclosure_text,disclosure_sha256,consented_at,revoked_at "
                "FROM product_generation_provider_consents WHERE owner_id=? AND generation_id=?",
                (self._owner, generation_id),
            ).fetchone()
        return dict(row) if row is not None else None

    def _specification_text(self, generation: Mapping[str, Any]) -> str:
        revision = self._api.product_specifications.get_revision(
            self._token, str(generation["specification_id"]), str(generation["revision_id"])
        )
        return json.dumps(revision["content"], ensure_ascii=False)

    def history(self, generation_id: str) -> list[dict[str, Any]]:
        """Every audited event for this generation, oldest first."""
        self._generation(generation_id)
        with owner_transaction(self._state, self._owner) as conn:
            rows = conn.execute(
                "SELECT occurred_at,event,resource_id FROM state_audit "
                "WHERE actor_id=? AND (resource_id=? OR resource_id LIKE ?) ORDER BY id",
                (self._owner, generation_id, generation_id + ":%"),
            ).fetchall()
        return [
            {"occurred_at": int(row[0]), "event": str(row[1]), "binding": str(row[2])[33:]} for row in rows
        ]

    # -- authorization --

    def disclose(self, specification_id: str) -> dict[str, Any]:
        """The existing no-network readiness disclosure, checked against the scenario."""
        status, body = self._api.dispatch("GET", self._route(specification_id), self._token)
        if status != 200:
            raise LiveAcceptanceError(self._error(body, "The specification is not ready for generation."))
        data = body["data"]
        if data.get("requires_explicit_consent") is not True:
            raise LiveAcceptanceError("The configured provider is simulated and cannot be accepted as live.")
        revision = self._api.product_specifications.get_revision(
            self._token, specification_id, data["revision_id"]
        )
        content = revision["content"]
        for key, expected in self._scenario["specification"].items():
            actual = content.get(key)
            if isinstance(expected, dict) and isinstance(actual, dict):
                actual = {name: actual.get(name) for name in expected}
            if actual != expected:
                raise LiveAcceptanceError(
                    f"The approved revision differs from the acceptance scenario in '{key}'. "
                    "Prepare the scenario again or review that change."
                )
        return data

    def authorize(self, specification_id: str, disclosed: Mapping[str, Any]) -> str:
        """Submit the owner's confirmation of exactly ``disclosed`` and queue one job."""
        grant = disclosed["disclosure"]
        status, body = self._api.dispatch(
            "POST",
            self._route(specification_id),
            self._token,
            {
                "mode": "ai",
                "operation_key": "live-acceptance-" + secrets.token_hex(12),
                "max_repair_attempts": MAX_BUILD_ATTEMPTS,
                "expected_revision_id": disclosed["revision_id"],
                "expected_hash": disclosed["revision_hash"],
                "provider_consent": {
                    "confirmed": True,
                    "provider": disclosed["provider"],
                    "model": disclosed["model"],
                    "mode": disclosed["mode"],
                    "revision_id": disclosed["revision_id"],
                    "revision_hash": disclosed["revision_hash"],
                    "provider_config_sha256": grant["provider_config_sha256"],
                    "disclosure_version": grant["version"],
                    "disclosure_sha256": grant["sha256"],
                },
            },
        )
        if status != 202:
            raise LiveAcceptanceError(self._error(body, "The generation was not accepted."))
        generation_id = str(body["data"]["generation_id"])
        self._audit(AUTHORIZED_EVENT, "product_generation_live", f"{generation_id}:{self._code_sha}")
        return generation_id

    @staticmethod
    def _route(specification_id: str) -> str:
        if not isinstance(specification_id, str) or not _HEX32.fullmatch(specification_id):
            raise LiveAcceptanceError("The specification ID is invalid.")
        return f"/api/v1/workspace/product-specifications/{specification_id}/generation"

    @staticmethod
    def _error(body: Any, fallback: str) -> str:
        error = body.get("error") if isinstance(body, Mapping) else None
        return str(error.get("message") or fallback)[:400] if isinstance(error, Mapping) else fallback

    # -- execution --

    def execute(self, generation_id: str) -> None:
        """Run only this generation's job. Anything else in the queue is left alone."""
        self._run_job(generation_id, self._server.generation_provider)

    def _run_job(self, generation_id: str, provider: Any) -> None:
        from ..worker.cloud_worker import CloudWorker

        generation = self._generation(generation_id)
        worker = CloudWorker(self._state, artifact_store=self._store, generation_provider=provider)
        claimed = worker.claim_next_job(owner_id=self._owner, job_id=str(generation["job_id"]))
        if claimed is None:
            raise LiveAcceptanceError(
                "The authorized job is not available to this process. Another worker may still hold its lease. "
                "Wait two minutes, then run: generation live-verify"
            )
        outcome = worker.execute_claimed_job(claimed)
        if outcome.get("status") != "completed":
            reason = str(outcome.get("reason") or outcome.get("status") or "unknown")[:200]
            raise LiveAcceptanceError(f"The authorized job did not complete: {reason}")

    # -- evidence --

    def _provenance(self, generation: Mapping[str, Any], consent: Mapping[str, Any] | None) -> tuple[dict, list[str]]:
        generation_id = str(generation["id"])
        events = list_provider_events(self._state, owner_id=self._owner, generation_id=generation_id)
        started = {str(e["provider_call_id"]) for e in events if e["event_kind"] == "started"}
        terminal = {str(e["provider_call_id"]): e for e in events if e["event_kind"] != "started"}
        unknown = [c for c in started if c not in terminal or terminal[c]["event_kind"] == "outcome_unknown"]
        problems = []
        if consent is None:
            problems.append("no provider consent is recorded")
        elif (
            any(str(consent[key]) != str(generation[key]) for key in ("revision_id", "revision_hash", "provider", "model"))
            or consent["mode"] != generation["generation_mode"]
            or hashlib.sha256(str(consent["disclosure_text"]).encode()).hexdigest() != consent["disclosure_sha256"]
        ):
            problems.append("the recorded consent does not match this generation")
        if len(started) > MAX_PROVIDER_CALLS_PER_GENERATION:
            problems.append("the provider call ceiling was exceeded")
        for event in events:
            if (event["provider"], event["model"], event["mode"]) != (
                generation["provider"], generation["model"], generation["generation_mode"],
            ):
                problems.append("a provider call used a different provider, model or mode")
                break
        with owner_transaction(self._state, self._owner) as conn:
            authorized = [
                str(row[0]).partition(":")[2]
                for row in conn.execute(
                    "SELECT resource_id FROM state_audit WHERE actor_id=? AND event=? AND resource_id LIKE ? ORDER BY id",
                    (self._owner, AUTHORIZED_EVENT, generation_id + ":%"),
                ).fetchall()
            ]
        if authorized != [self._code_sha]:
            problems.append("this generation was not authorized by the acceptance command at this exact commit")
        return {
            "call_ceiling": MAX_PROVIDER_CALLS_PER_GENERATION,
            "calls_started": len(started),
            "calls_outcome_unknown": len(unknown),
            "authorized_code_sha": authorized,
            "identity_attested": False,
            # A loopback OpenAI-compatible endpoint can be any local program, including
            # a test double, so the owner has to know what is listening there.
            "destination_is_loopback": bool(
                consent is not None
                and re.search(r"https?://(?:localhost|127\.\d+\.\d+\.\d+|\[::1\])[:/\s,]", str(consent["disclosure_text"]))
            ),
            "events": [
                {
                    key: event[key]
                    for key in (
                        "provider_call_id", "stage", "event_kind", "request_sha256", "response_sha256",
                        "usage", "error_code", "occurred_at",
                    )
                }
                for event in events
            ],
        }, problems

    def _artifact(self, generation: Mapping[str, Any]) -> tuple[dict, list[str]]:
        generation_id = str(generation["id"])
        with owner_transaction(self._state, self._owner) as conn:
            rows = conn.execute(
                "SELECT attempt_number,kind,outcome,error_class,duration_ms,detail FROM product_generation_attempts "
                "WHERE generation_id=? AND owner_id=? ORDER BY attempt_number",
                (generation_id, self._owner),
            ).fetchall()
        attempts, problems = [], []
        snapshots = GeneratedAttemptArtifacts(self._store)
        for row in rows:
            number = int(row["attempt_number"])
            digest, author = "", None
            try:
                _files, digest = snapshots.read_attempt(
                    owner_id=self._owner, generation_id=generation_id, attempt_number=number
                )
                author = candidate_authoring_call(
                    self._state, owner_id=self._owner, generation_id=generation_id, candidate_sha256=digest
                )
            except Exception:
                problems.append(f"attempt {number} has no verifiable snapshot")
            else:
                if not str(row["detail"]).startswith(f"candidate_sha256={digest};"):
                    problems.append(f"attempt {number} is not bound to its snapshot")
                if author is None:
                    problems.append(f"attempt {number} was not authored by a recorded provider response")
            refused = str(row["detail"]).partition("; repair_refused: ")[2]
            attempts.append(
                {
                    "attempt_number": number,
                    "kind": str(row["kind"]),
                    "outcome": str(row["outcome"]),
                    "error_class": str(row["error_class"] or ""),
                    "duration_ms": int(row["duration_ms"]),
                    "candidate_sha256": digest,
                    "authoring_provider_call_id": author,
                    "repair_refused": refused,
                }
            )
        body: dict[str, Any] = {"attempts": attempts, "artifact_sha256": "", "files": []}
        if generation["status"] == "ready":
            digest, files = self._current_artifact(generation_id)
            body.update(artifact_sha256=digest, files=files)
            if not attempts or attempts[-1]["outcome"] != "passed":
                problems.append("the final attempt did not pass its isolated build")
            elif not hmac.compare_digest(digest, str(attempts[-1]["candidate_sha256"])):
                problems.append("the stored artifact differs from the candidate that passed its build")
        return body, problems

    def _current_artifact(self, generation_id: str) -> tuple[str, list[dict[str, Any]]]:
        artifacts = GeneratedArtifacts(self._store)
        try:
            manifest = artifacts.manifest(owner_id=self._owner, generation_id=generation_id)
            contents = {
                record.path: artifacts.read_file(
                    owner_id=self._owner, generation_id=generation_id, path=record.path
                )[0]
                for record in manifest.records
            }
        except Exception as exc:
            raise LiveAcceptanceError("The stored artifact failed its integrity check.") from exc
        files = [{"path": r.path, "size": r.size, "sha256": r.sha256} for r in manifest.records]
        return GeneratedAttemptArtifacts.digest(self._owner, generation_id, contents), files

    def _browse(self, generation: Mapping[str, Any], artifact_sha256: str) -> tuple[dict, list[str]]:
        generation_id = str(generation["id"])
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory(prefix="ai-earn-acceptance-") as name:
                output = Path(name)
                output.chmod(0o700)
                seen = self._browser(
                    {
                        "preview_url": (
                            f"http://127.0.0.1:{self._server.server_address[1]}"
                            f"/api/v1/workspace/generation/{generation_id}/preview"
                        ),
                        "session": self._token,
                        "artifact_sha256": artifact_sha256,
                        "required_sections": self._scenario["required_sections"],
                        "required_placeholders": self._scenario["required_placeholders"],
                    },
                    output,
                )
                for view in seen.get("views", []):
                    image = (output / f"{view['name']}.png").read_bytes()
                    if hashlib.sha256(image).hexdigest() != view["screenshot_sha256"]:
                        raise LiveAcceptanceError("A browser screenshot failed its integrity check.")
                    self._store.put_bytes_if_absent(
                        self._owner, self._namespace(generation_id), view["screenshot_sha256"] + ".png", image
                    )
        finally:
            supervisor = getattr(self._api, "preview_supervisor", None)
            if supervisor is not None:
                supervisor.stop(self._owner, reason="acceptance finished")
            self._server.shutdown()
            thread.join(timeout=10)
        text = str(seen.pop("text", ""))
        problems = [str(item)[:200] for item in seen.get("failures", [])]
        if seen.get("result") == "not_executed":
            return seen, problems
        problems += invented_facts(text, self._specification_text(generation))
        if not hmac.compare_digest(str(seen.get("served_artifact_sha256") or ""), artifact_sha256):
            problems.append("Chromium was not served the persisted artifact")
        if len(seen.get("views", [])) != 2:
            problems.append("desktop and mobile views were not both checked")
        seen["rendered_text_sha256"] = hashlib.sha256(text.encode()).hexdigest()
        seen["failures"] = problems
        seen["result"] = "failed" if problems else "passed"
        return seen, problems

    # -- report --

    @staticmethod
    def _namespace(generation_id: str) -> str:
        return f"generations/{generation_id}/live-acceptance"

    def verify(self, generation_id: str) -> dict[str, Any]:
        """Judge recorded evidence, run Chromium and append a report. Makes no provider call."""
        generation = self._generation(generation_id)
        if generation["status"] == "generating":
            # The process that ran this job stopped. Settling it without a provider
            # records any unanswered request as unknown and can never resend it.
            self._run_job(generation_id, None)
            generation = self._generation(generation_id)
        status = str(generation["status"])
        if status in {"queued", "generating", "cancelling"}:
            raise LiveAcceptanceError(f"The generation is still '{status}', so there is nothing to verify yet.")
        consent = self._consent(generation_id)
        calls, call_problems = self._provenance(generation, consent)
        artifact, artifact_problems = self._artifact(generation)
        with owner_transaction(self._state, self._owner) as conn:
            code = recorded_failure_code(conn, self._owner, generation_id)
        browser: dict[str, Any] = {"result": "not_executed", "failures": []}
        problems: list[str] = []
        if calls["calls_outcome_unknown"]:
            result, stage, code = "outcome_unknown", "provider", code or "provider_outcome_unknown"
        elif status == "cancelled":
            result, stage, code = "cancelled", "owner", "cancelled"
        elif status == "not_executed":
            result, stage, code = "blocked", "build", "sandbox_unavailable"
        elif status != "ready":
            result, stage, code = "failed", _FAILURE_STAGE.get(code, "provider"), code or "generation_failed"
        elif call_problems:
            result, stage, code, problems = "failed", "provenance", "provenance_unproven", call_problems
        elif artifact_problems:
            result, stage, code, problems = "failed", "artifact", "artifact_lineage_unproven", artifact_problems
        else:
            browser, problems = self._browse(generation, artifact["artifact_sha256"])
            code = {"passed": "", "failed": "browser_checks_failed"}.get(browser["result"], "browser_unavailable")
            result = "blocked" if code == "browser_unavailable" else browser["result"]
            stage = "browser" if code else ""
        report = {
            "schema": REPORT_SCHEMA,
            "result": result,
            "failed_stage": stage,
            "failure_code": code,
            "failure_message": FAILURE_MESSAGES.get(code, ""),
            "problems": problems,
            "created_at": int(self._clock()),
            "code_sha": self._code_sha,
            "scenario": {"id": self._scenario["id"], "version": self._scenario["version"]},
            "owner_id": self._owner,
            "generation_id": generation_id,
            "specification_id": str(generation["specification_id"]),
            "revision_id": str(generation["revision_id"]),
            "revision_hash": str(generation["revision_hash"]),
            "provider": str(generation["provider"]),
            "model": str(generation["model"] or ""),
            "mode": str(generation["generation_mode"]),
            "consent": consent,
            "provider_calls": calls,
            **artifact,
            "browser": browser,
        }
        payload = json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2).encode("ascii")
        digest = hashlib.sha256(payload).hexdigest()
        namespace, filename = self._namespace(generation_id), digest + ".json"
        self._store.put_bytes_if_absent(self._owner, namespace, filename, payload)
        # Written last: a report without this row is incomplete and is never listed.
        self._audit(f"{REPORT_EVENT}:{result}", "product_generation_live_report", f"{generation_id}:{digest}")
        return {"report_sha256": digest, "report": self.read_report(generation_id, digest)}

    def _read(self, generation_id: str, filename: str) -> bytes:
        ref = self._store.ref_for(self._owner, self._namespace(generation_id), filename)
        try:
            payload = self._store.get_bytes(self._owner, ref)
        except Exception as exc:
            raise LiveAcceptanceError("Recorded acceptance evidence is missing.") from exc
        if not hmac.compare_digest(hashlib.sha256(payload).hexdigest(), filename.partition(".")[0]):
            raise LiveAcceptanceError("Recorded acceptance evidence was changed after it was written.")
        return payload

    def read_report(self, generation_id: str, report_sha256: str) -> dict[str, Any]:
        self._generation(generation_id)
        if not _HEX64.fullmatch(report_sha256):
            raise LiveAcceptanceError("Acceptance report not found.")
        report = json.loads(self._read(generation_id, report_sha256 + ".json"))
        if (report["owner_id"], report["generation_id"]) != (self._owner, generation_id):
            raise LiveAcceptanceError("The acceptance report belongs to another run.")
        return report

    def latest_report(self, generation_id: str) -> tuple[str, dict[str, Any]]:
        reports = [item for item in self.history(generation_id) if item["event"].startswith(REPORT_EVENT + ":")]
        if not reports:
            raise LiveAcceptanceError("No acceptance report exists for this generation.")
        digest = str(reports[-1]["binding"])
        return digest, self.read_report(generation_id, digest)

    def export(self, generation_id: str, target: Path) -> list[Path]:
        """Copy the latest report, its screenshots and the exact source for owner review."""
        digest, report = self.latest_report(generation_id)
        target.mkdir(mode=0o700, parents=True, exist_ok=False)
        written = {"report.json": self._read(generation_id, digest + ".json")}
        for view in report["browser"].get("views", []):
            written[f"{view['name']}.png"] = self._read(generation_id, view["screenshot_sha256"] + ".png")
        if report["artifact_sha256"]:
            self._require_same_artifact(generation_id, report)
            artifacts = GeneratedArtifacts(self._store)
            for item in report["files"]:
                written["source/" + item["path"]] = artifacts.read_file(
                    owner_id=self._owner, generation_id=generation_id, path=item["path"]
                )[0]
        paths = []
        for name, payload in written.items():
            path = target / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.write_bytes(payload)
            path.chmod(0o600)
            paths.append(path)
        return paths

    def _require_same_artifact(self, generation_id: str, report: Mapping[str, Any]) -> None:
        current, _files = self._current_artifact(generation_id)
        if not hmac.compare_digest(current, str(report["artifact_sha256"])):
            raise LiveAcceptanceError("The stored artifact no longer matches the acceptance report.")

    def review(self, generation_id: str, report_sha256: str, decision: str) -> None:
        """Record the owner's decision on one exact report. This approves no release."""
        if decision not in REVIEW_EVENTS:
            raise LiveAcceptanceError("The review decision must be ACCEPT or REJECT.")
        latest, report = self.latest_report(generation_id)
        if not hmac.compare_digest(latest, report_sha256):
            raise LiveAcceptanceError("A newer report exists. Review that one instead.")
        if decision == "ACCEPT":
            if report["result"] != "passed":
                raise LiveAcceptanceError("Only a passed report can be accepted.")
            self._require_same_artifact(generation_id, report)
        self._audit(REVIEW_EVENTS[decision], "product_generation_live_report", f"{generation_id}:{report_sha256}")
