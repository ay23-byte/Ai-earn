"""Regression coverage for the separate SQLite CloudWorker companion store."""

from __future__ import annotations
import os
from pathlib import Path
import sqlite3
import stat
import unittest

from tests import private_temp_directory
from ai_earn.state_storage import StateStorage
from ai_earn.worker import (
    CloudWorker,
    WorkerBackupError,
    backup_worker_store,
    verify_worker_store,
    worker_store_path_for_state,
)


class SQLiteWorkerBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.state_path = self.root / "state.sqlite3"
        self.state = StateStorage(self.state_path, create=True, confirmed=True)
        self.state.migrate_to_v2(self.root / "before-v2.sqlite3", confirmed=True)
        self.worker = CloudWorker(self.state, clock=lambda: 1_800_000_000)
        self.worker.ensure_schema(apply_rls=False)
        self.owner_id = "a" * 32
        self.job_id = self.worker.enqueue_job(
            self.owner_id,
            "opportunity_sync",
            payload={"source": "disposable-backup-test"},
        )
        self.schedule_id = self.worker.create_schedule(
            self.owner_id,
            "opportunity_sync",
            interval_seconds=60,
            payload={"source": "disposable-schedule-test"},
        )
        self.worker_path = worker_store_path_for_state(self.state_path)

    def test_worker_store_uses_private_file_and_expected_companion_path(self) -> None:
        self.assertEqual(self.worker_path, self.root / "state.worker.sqlite3")
        self.assertTrue(self.worker_path.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.worker_path.stat().st_mode), 0o600)
        if os.name == "posix":
            os.chmod(self.worker_path, 0o644)
            self.worker.list_jobs(self.owner_id)
            self.assertEqual(stat.S_IMODE(self.worker_path.stat().st_mode), 0o600)
        report = verify_worker_store(self.worker_path)
        self.assertTrue(report["ok"])
        self.assertEqual(report["table_counts"], {"agent_schedules": 1, "worker_jobs": 1})

    def test_backup_and_restore_copy_preserve_queue_rows_and_never_overwrite(self) -> None:
        backup = self.root / "worker-backup.sqlite3"
        with self.assertRaises(WorkerBackupError):
            backup_worker_store(self.worker_path, backup, confirmed=False)
        self.assertFalse(backup.exists())

        report = backup_worker_store(self.worker_path, backup, confirmed=True)
        self.assertTrue(report["ok"])
        self.assertEqual(report["table_counts"]["worker_jobs"], 1)
        self.assertEqual(verify_worker_store(backup)["sha256"], report["sha256"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)

        restored = self.root / "worker-restored.sqlite3"
        restore_report = backup_worker_store(backup, restored, confirmed=True)
        self.assertEqual(restore_report["table_counts"], report["table_counts"])
        with sqlite3.connect(restored) as connection:
            job = connection.execute(
                "SELECT id, owner_id, status, payload_json FROM worker_jobs"
            ).fetchone()
            schedule = connection.execute("SELECT id, owner_id FROM agent_schedules").fetchone()
        self.assertEqual(job[0:3], (self.job_id, self.owner_id, "queued"))
        self.assertIn("disposable-backup-test", job[3])
        self.assertEqual(schedule, (self.schedule_id, self.owner_id))

        original_backup = backup.read_bytes()
        with self.assertRaises(WorkerBackupError):
            backup_worker_store(self.worker_path, backup, confirmed=True)
        self.assertEqual(backup.read_bytes(), original_backup)
        with self.assertRaises(WorkerBackupError):
            backup_worker_store(self.worker_path, self.worker_path, confirmed=True)

    def test_verify_rejects_uninitialized_or_corrupt_worker_database(self) -> None:
        invalid = self.root / "not-a-worker.sqlite3"
        descriptor = os.open(invalid, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(descriptor)
        with self.assertRaises(WorkerBackupError):
            verify_worker_store(invalid)

        destination = self.root / "must-not-create.sqlite3"
        with self.assertRaises(WorkerBackupError):
            backup_worker_store(invalid, destination, confirmed=True)
        self.assertFalse(destination.exists())

    def test_backup_requires_private_absolute_destination(self) -> None:
        with self.assertRaises(WorkerBackupError):
            backup_worker_store(self.worker_path, Path("relative-worker-backup.sqlite3"), confirmed=True)


if __name__ == "__main__":
    unittest.main()
