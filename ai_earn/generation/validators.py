"""Executable capability matrix for feature 004 (T061, T062, T063).

The matrix lives in code rather than in prose so it cannot quietly disagree with
the tests. ``docs/FEATURE_MATRIX.md`` is generated *from* this module, and
``tests/test_generation_acceptance.py`` asserts that every requirement carries a
status and evidence.

Three statuses are allowed, and the third is the honest one:

``tested``          a named test exercises the requirement and passes on this branch
``NOT_IMPLEMENTED`` the requirement describes something this feature does not do;
                    saying so is the only accurate report
``DEFERRED_M2``     deliberately out of scope for M1 and recorded in ``spec.md``

Nothing here claims a behaviour because a file exists. A requirement whose
evidence names a test that has been deleted fails the acceptance suite.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "ACCEPTANCE_SCENARIOS",
    "CAPABILITY_MATRIX",
    "MODES",
    "acceptance_findings",
    "matrix_markdown",
]

#: The three generation modes the engine distinguishes, and what each means to an
#: owner reading their own artifacts. ``UNVERIFIED LIVE`` is not a mode: it is the
#: status of any external path that has never been exercised against a real
#: provider in this repository, and it exists so no one mistakes "the code exists"
#: for "this was run".
MODES = (
    {
        "mode": "simulated",
        "meaning": "A stub provider produced output. It is a demonstration of the pipeline, "
        "NOT AI generation of the owner's product.",
        "evidence": "tests/test_generation_plan_and_provider.py",
    },
    {
        "mode": "local",
        "meaning": "A local model (e.g. Ollama) produced output on this machine. Real "
        "generation, but the model is unverified and the output remains unverified code.",
        "evidence": "tests/test_generation_plan_and_provider.py",
    },
    {
        "mode": "external",
        "meaning": "A hosted provider produced output. UNVERIFIED LIVE: this repository has "
        "no recorded run against a live paid provider, and none is claimed.",
        "evidence": "tests/test_generation_plan_and_provider.py",
    },
)

ACCEPTANCE_SCENARIOS = (
    {
        "id": "A1",
        "name": "Authoring",
        "test": "tests.test_generation_acceptance.A1AuthoringTests",
    },
    {
        "id": "A2",
        "name": "Execution truth",
        "test": "tests.test_generation_acceptance.A2ExecutionTruthTests",
    },
    {
        "id": "A3",
        "name": "Durable acceptance",
        "test": "tests.test_generation_acceptance.A3DurableAcceptanceTests",
    },
    {
        "id": "A4",
        "name": "Idempotency",
        "test": "tests.test_generation_acceptance.A4IdempotencyTests",
    },
    {
        "id": "A5",
        "name": "Cancellation",
        "test": "tests.test_generation_acceptance.A5CancellationTests",
    },
    {
        "id": "A6",
        "name": "Bounded repair",
        "test": "tests.test_generation_attempt_cap.SqliteCapTests",
    },
    {
        "id": "A7",
        "name": "Inspection and isolation",
        "test": "tests.test_generation_acceptance.A7InspectionTests",
    },
    {
        "id": "A8",
        "name": "Preview",
        "test": "tests.test_generation_acceptance.A8PreviewTests",
    },
    {
        "id": "A9",
        "name": "No regression",
        "test": "tests.test_generation_acceptance.A9NoRegressionTests",
    },
)

_T = "tested"
_N = "NOT_IMPLEMENTED"
_D = "DEFERRED_M2"


def _r(requirement_id: str, status: str, evidence: str, note: str = "") -> dict[str, str]:
    return {"id": requirement_id, "status": status, "evidence": evidence, "note": note}


#: FR-001..FR-039 plus the sub-numbered requirements the spec introduces.
#: Evidence names the test module that would fail if the behaviour regressed.
CAPABILITY_MATRIX: tuple[dict[str, str], ...] = (
    _r("FR-001", _T, "tests/test_generation_plan_and_provider.py", "Adapter over ProviderBase; no provider-name branch in the engine."),
    _r("FR-002", _T, "tests/test_generation_plan_and_provider.py", "Structured plan produced and validated before any source."),
    _r("FR-003", _T, "tests/test_generation_plan_and_provider.py", "Strict schema: bounded counts, sizes, roles."),
    _r("FR-004", _T, "tests/test_generation_plan_and_provider.py", "simulated/local/external derived from the provider instance."),
    _r("FR-005", _T, "tests/test_generation_routes.py", "No provider => 409 generation_provider_unavailable, never a silent default."),
    _r("FR-006", _T, "tests/test_generation_acceptance.py", "Template path unchanged; AI path added alongside."),
    _r("FR-007", _T, "tests/test_generation_validation.py", "Paths normalised and confined; traversal refused."),
    _r("FR-008", _T, "tests/test_generation_validation.py", "Stdlib-only import gate, with its limitation stated."),
    _r("FR-009", _T, "tests/test_generation_validation.py", "Secret scan before any store or execution."),
    _r("FR-010", _T, "tests/test_generation_build.py", "Execution only inside the namespace sandbox; fails closed."),
    _r("FR-011", _T, "tests/test_generation_build.py", "No credential or private file is passed into the sandbox."),
    _r("FR-012", _T, "tests/test_generation_build.py", "Compile, import graph, secret and placeholder scans pre-execution."),
    _r("FR-013", _T, "tests/test_generation_build.py", "passed/failed/not_executed recorded with raw output."),
    _r("FR-014", _T, "tests/test_generation_durability.py", "A non-executed build is never reported as passed."),
    _r("FR-015", _T, "tests/test_generation_repair.py", "Repair bounded, each attempt recorded with a diff."),
    _r("FR-016", _T, "tests/test_generation_repair.py", "Repair cannot install deps or widen permissions."),
    _r("FR-017", _T, "tests/test_generation_build.py", "Wall-clock timeout; cancellation leaves no orphan."),
    _r("FR-018", _T, "tests/test_generation_artifacts.py", "Files listed with real size/sha256 and read as real content."),
    _r("FR-019", _T, "tests/test_generation_preview.py", "Preview boots in the sandbox on loopback with a hard lifetime."),
    _r("FR-019a", _T, "tests/test_generation_preview.py", "One live preview per owner; second is 429 preview_limit."),
    _r("FR-019b", _T, "tests/test_generation_preview.py", "Terminated and port released on expiry, cancel and death."),
    _r("FR-019c", _T, "tests/test_generation_preview.py", "A retired port is never reissued to a different generation."),
    _r("FR-019d", _T, "tests/test_generation_preview.py", "No session survives a restart; a fresh isolated one is created."),
    _r("FR-020", _T, "tests/test_generation_preview.py", "Explicit 503 preview_unavailable with no listener; never a host fallback."),
    _r("FR-021", _T, "tests/test_generation_artifacts.py", "Hash-based diff with bounded unified text for modified files only."),
    _r("FR-022", _T, "tests/test_generation_routes.py", "History reports when, provider/mode and QA outcome."),
    _r("FR-023", _T, "tests/test_generation_routes.py", "No route publishes, deploys, subscribes, spends or sends externally."),
    _r("FR-024", _T, "tests/test_generation_artifacts.py", "AI output stays unverified until sandbox execution passes."),
    _r("FR-025", _T, "tests/test_generation_routes.py", "Approval bound to the exact revision hash."),
    _r("FR-026", _T, "tests/test_generation_routes.py", "Reuses the Feature 003 approval and fit gate."),
    _r("FR-027", _T, "tests/test_generation_routes.py", "Unacknowledged blocking fit refuses generation."),
    _r("FR-028", _T, "tests/test_generation_routes.py", "Owner isolation on every new read and write path, server-side."),
    _r("FR-029", _T, "tests/test_generation_acceptance.py", "Deterministic template output byte-identical."),
    _r("FR-030", _T, "tests/test_generation_validation.py", "No new runtime dependency; local mode stays stdlib-only."),
    _r("FR-031", _D, "specs/004-ai-product-creation-engine/spec.md", "Lifecycle state machine deferred to M2; M1 does not claim it."),
    _r("FR-032", _T, "tests/test_generation_routes.py", "202 only after generation and job both commit."),
    _r("FR-033", _T, "tests/test_generation_routes.py", "Stable generation_id; status readable immediately after 202."),
    _r("FR-034", _T, "tests/test_generation_acceptance.py", "Identical replay => one generation, one job, 200."),
    _r("FR-035", _T, "tests/test_generation_routes.py", "Status read back from the persisted row, never a literal."),
    _r("FR-036", _T, "tests/test_generation_routes.py", "Cancellable from every non-terminal state."),
    _r("FR-037", _T, "tests/test_generation_routes.py", "Owner-scoped, idempotent, never deletes artifacts."),
    _r("FR-037a", _T, "tests/test_generation_durability.py", "ready derived from persisted evidence; forged readiness refused."),
    _r("FR-038", _T, "tests/test_generation_routes.py", "No worker_jobs schema change."),
    _r("FR-039", _D, "tests/test_generation_acceptance.py",
       "M1 completeness is a post-merge judgement; this suite supplies the evidence, the "
       "report does not self-certify."),
    # Explicitly absent capabilities. Listed so their absence is a decision on
    # record rather than an oversight a reader has to discover.
    _r("M2-LIFECYCLE", _T, "tests/test_product_lifecycle.py",
       "Unified lifecycle is implemented and locally accepted; see Feature 004 tasks for exact counts and the explicit live-PostgreSQL skip."),
    _r("MARKETPLACE-PUBLISH", _N, "docs/FEATURE_MATRIX.md",
       "Publishing a generated product to a marketplace is out of scope and NOT_IMPLEMENTED."),
    _r("LIVE-PROVIDER-RUN", _N, "docs/FEATURE_MATRIX.md",
       "No run against a live paid external provider is recorded, so external mode is "
       "UNVERIFIED LIVE rather than verified."),
)


def acceptance_findings() -> dict[str, Any]:
    """The capability matrix and the acceptance scenarios, as data.

    Scenario status is ``skipped`` unless a caller supplies results: this function
    reports what the matrix *says*, and the test suite is what proves it. Marking
    every scenario ``passed`` here would make the report self-certifying, which is
    the exact failure mode FR-039 exists to prevent.
    """
    scenarios = [
        {
            "id": scenario["id"],
            "name": scenario["name"],
            "test": scenario["test"],
            "status": "skipped",
            "reason": "reported by the test suite that owns this scenario, not by the matrix",
        }
        for scenario in ACCEPTANCE_SCENARIOS
    ]
    return {
        "total": len(ACCEPTANCE_SCENARIOS),
        "scenarios": scenarios,
        "requirements": [dict(entry) for entry in CAPABILITY_MATRIX],
        "modes": [dict(entry) for entry in MODES],
    }


def matrix_markdown() -> str:
    """The feature-matrix section for feature 004, generated from this module."""
    lines = [
        "### Feature 004 (GEN-004) capability matrix — generated, not hand-maintained",
        "",
        "Produced by `python3 -m ai_earn.generation.validators` from",
        "`ai_earn/generation/validators.py`. Every row names the test that would fail",
        "if the behaviour regressed; a row whose test is deleted fails the acceptance",
        "suite rather than lingering here as a claim.",
        "",
        "| Requirement | Status | Evidence | Note |",
        "|---|---|---|---|",
    ]
    for entry in CAPABILITY_MATRIX:
        note = entry["note"].replace("|", "\\|")
        lines.append(
            f"| {entry['id']} | {entry['status']} | `{entry['evidence']}` | {note} |"
        )
    lines += [
        "",
        "**Generation modes.** The mode is derived from the provider instance, never",
        "from request text, and never inferred from what the output claims about itself.",
        "",
        "| Mode | What an owner should understand | Evidence |",
        "|---|---|---|",
    ]
    for mode in MODES:
        lines.append(f"| `{mode['mode']}` | {mode['meaning']} | `{mode['evidence']}` |")
    lines += [
        "",
        "**Truthfulness notes (T063).**",
        "",
        "- `build.outcome: passed` means the generated tests executed and passed inside",
        "  the namespace sandbox. It does **not** mean the product is viable, correct for",
        "  the owner's market, or worth selling. Execution is evidence that the code runs,",
        "  and nothing more.",
        "- `mode: simulated` means a stub provider produced the output. It is a",
        "  demonstration of the pipeline and is **not** AI generation of the owner's",
        "  product. A simulated run must never be presented as an AI result.",
        "- `verified` is `false` on every surface of this feature, by construction: no",
        "  code path sets it true. An owner's review is the only thing that approves",
        "  artifacts.",
        "- `not_executed` is a successful generation that was not executed. It returns",
        "  `200` with an explicit `failure` body, because reporting an unavailable",
        "  sandbox as an outage would misdescribe it.",
        "",
        "Run them with `python3 -m ai_earn.generation.accept` (exit status is non-zero "
        "unless every scenario actually ran and passed; a skip is not a pass).",
        "",
        "**Acceptance scenarios (spec §13).**",
        "",
        "| ID | Scenario | Test |",
        "|---|---|---|",
    ]
    for scenario in ACCEPTANCE_SCENARIOS:
        lines.append(f"| {scenario['id']} | {scenario['name']} | `{scenario['test']}` |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":  # pragma: no cover - operator convenience
    print(matrix_markdown())
