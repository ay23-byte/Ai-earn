"""Regression checks for schema-version-aware recovery guidance."""

from __future__ import annotations

import io
import unittest

from ai_earn.doctor_cli import run
from ai_earn.state_storage import LATEST_SCHEMA_VERSION


class DoctorCliGuidanceTests(unittest.TestCase):
    def test_plan_init_reports_current_migration_backup_chain(self) -> None:
        out = io.StringIO()
        err = io.StringIO()

        status = run(["--plan-init"], {}, out, err)

        self.assertEqual(status, 0)
        self.assertIn(f"{LATEST_SCHEMA_VERSION - 1} migration backups", out.getvalue())
        self.assertIn(f"before-v2 .. before-v{LATEST_SCHEMA_VERSION}", out.getvalue())
        self.assertNotIn("before-v14", out.getvalue())
        self.assertIn("doctor_plan_requested", err.getvalue())


if __name__ == "__main__":
    unittest.main()
