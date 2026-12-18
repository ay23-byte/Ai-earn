"""Run `spec.md` §13 A1–A9 and report the result honestly (T065).

The distinction this module exists to preserve: a scenario that was **skipped**
because the host cannot isolate sandboxes is not a scenario that **passed**. A
reporting tool that collapsed the two would reproduce, in the tooling, exactly the
failure this feature was built to prevent.

Usage::

    python3 -m ai_earn.generation.accept            # human-readable
    python3 -m ai_earn.generation.accept --json     # machine-readable

Exit status is 0 only when every scenario actually ran and passed. A skip is a
non-zero exit with the reason printed, because "I could not check A8" is not
"everything is fine".
"""

from __future__ import annotations

import argparse
import io
import json
import unittest
from typing import Any

from .validators import ACCEPTANCE_SCENARIOS

__all__ = ["run_acceptance"]


def run_acceptance() -> dict[str, Any]:
    """Execute every §13 scenario and return per-scenario outcome data.

    Each scenario is run as its own ``unittest`` suite so one failure cannot hide
    the state of the others.
    """
    loader = unittest.TestLoader()
    results: list[dict[str, Any]] = []
    for scenario in ACCEPTANCE_SCENARIOS:
        suite = loader.loadTestsFromName(scenario["test"])
        stream = io.StringIO()
        outcome = unittest.TextTestRunner(stream=stream, verbosity=0).run(suite)

        skipped_reasons = [
            str(reason) for _case, reason in outcome.skipped
        ]
        if outcome.errors:
            status = "error"
            detail = "; ".join(
                f"{case}: {trace.strip().splitlines()[-1] if trace.strip() else 'error'}"
                for case, trace in outcome.errors
            )[:400]
        elif outcome.failures:
            status = "failed"
            detail = "; ".join(case.id() for case, _ in outcome.failures)[:400]
        elif skipped_reasons and len(skipped_reasons) == outcome.testsRun:
            status = "skipped"
            detail = "; ".join(skipped_reasons)[:400]
        elif skipped_reasons:
            # Partially skipped: the scenario is not fully evidenced, and saying
            # "passed" would overstate it.
            status = "partial"
            detail = "; ".join(skipped_reasons)[:400]
        else:
            status = "passed"
            detail = ""
        results.append(
            {
                "id": scenario["id"],
                "name": scenario["name"],
                "test": scenario["test"],
                "status": status,
                "tests_run": outcome.testsRun,
                "detail": detail,
            }
        )

    counts: dict[str, int] = {}
    for entry in results:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    # Green means every scenario ran and every one passed. Anything else is not
    # green, including a skip.
    green = counts.get("passed", 0) == len(results)
    return {"scenarios": results, "counts": counts, "all_green": green}


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    args = parser.parse_args(argv)
    report = run_acceptance()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for entry in report["scenarios"]:
            line = f"{entry['id']:>3}  {entry['status']:<8} {entry['name']}"
            if entry["detail"]:
                line += f"\n       {entry['detail']}"
            print(line)
        print()
        print("  ".join(f"{key}={value}" for key, value in sorted(report["counts"].items())))
        print("ALL GREEN" if report["all_green"] else "NOT GREEN (see statuses above)")
    return 0 if report["all_green"] else 1


if __name__ == "__main__":  # pragma: no cover - operator entry point
    raise SystemExit(_main())
