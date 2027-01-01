"""Regression checks for scheduler startup gating in Tauri robot mode.

Only imports the scheduler helpers (stdlib + scheduler.py), so it can run with a
plain Python interpreter without the desktop backend dependencies installed.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rpa_backend import scheduler as sched_mod  # noqa: E402


class SchedulerRuntimeMode(unittest.TestCase):
    def _scheduler(self, root: Path):
        return sched_mod.Scheduler(
            store_path=str(root / "schedules.json"),
            logs_root=str(root / "schedule-logs"),
            notify_enabled=False,
        )

    def test_scheduler_enabled_defaults_to_editor(self):
        self.assertTrue(sched_mod.scheduler_enabled({}))
        self.assertTrue(sched_mod.scheduler_enabled({"DICTASCRIPT_RUNTIME_MODE": "editor"}))
        self.assertFalse(sched_mod.scheduler_enabled({"DICTASCRIPT_RUNTIME_MODE": "robot"}))
        self.assertFalse(sched_mod.scheduler_enabled({"DICTASCRIPT_RUNTIME_MODE": "  ROBOT  "}))
        self.assertFalse(sched_mod.scheduler_enabled({"DICTASCRIPT_RUNTIME_MODE": "cli"}))
        self.assertFalse(sched_mod.scheduler_enabled({"DICTASCRIPT_RUNTIME_MODE": " CLI "}))

    def test_robot_mode_does_not_start_scheduler_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = self._scheduler(root)
            try:
                with mock.patch.dict(os.environ, {"DICTASCRIPT_RUNTIME_MODE": "robot"}):
                    s.start()
                self.assertIsNone(s._thread)
                self.assertFalse((root / "schedules.json").exists())
                self.assertEqual(s.status()["running"], [])
            finally:
                s.stop()

    def test_cli_mode_does_not_start_scheduler_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = self._scheduler(root)
            try:
                with mock.patch.dict(os.environ, {"DICTASCRIPT_RUNTIME_MODE": "cli"}):
                    s.start()
                self.assertIsNone(s._thread)
                self.assertFalse((root / "schedules.json").exists())
            finally:
                s.stop()

    def test_editor_mode_still_starts_scheduler_thread(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = self._scheduler(root)
            try:
                with mock.patch.dict(os.environ, {"DICTASCRIPT_RUNTIME_MODE": "editor"}):
                    s.start()
                self.assertIsNotNone(s._thread)
                self.assertTrue(s._thread.is_alive())
            finally:
                s.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
