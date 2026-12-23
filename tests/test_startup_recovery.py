"""Tests: startup never auto-resumes; unfinished sessions are logged up to last_seen."""
import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task.core import TimerEngine, SleepDetector, SLEEP_GAP_SECONDS, switch_data_dir  # noqa: E402

T0 = datetime(2026, 12, 23, 10, 0, 0)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-resume-")
        self.clock = Clock()
        self.e = TimerEngine(self.tmp, clock=self.clock)
        self.e.write_tasks(["Alpha", "Beta"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rows(self):
        with open(self.e.log_file, newline="") as f:
            return list(csv.reader(f))

    def state(self):
        with open(self.e.state_file) as f:
            return json.load(f)

    def write_state(self, st):
        with open(self.e.state_file, "w") as f:
            json.dump(st, f)


class TestStartupRecovery(Base):
    def test_leftover_with_last_seen(self):
        self.write_state({"task": "Alpha", "start_iso": "2026-12-23T09:00:00",
                          "last_seen": "2026-12-23T09:45:00", "hourly_rate": 120.0})
        self.clock.t = datetime(2026, 12, 24, 8, 0)  # next day after reboot
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e.active_task)
        self.assertIsNone(e.start_dt)
        self.assertFalse(e.resumed)
        rows = self.rows()
        self.assertEqual(rows[-1][1:4], ["Alpha", "09:00:00", "09:45:00"])
        self.assertEqual(rows[-1][4], "45.0")
        self.assertEqual(rows[-1][6:], ["120.00", "90.00"])
        st = self.state()
        self.assertIsNone(st["task"])

    def test_leftover_without_last_seen(self):
        self.write_state({"task": "Beta", "start_iso": "2026-12-23T09:00:00"})
        self.clock.t = datetime(2026, 12, 24, 8, 0)
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e.active_task)
        rows = self.rows()
        self.assertEqual(rows[-1][1:4], ["Beta", "09:00:00", "09:00:00"])
        self.assertEqual(rows[-1][4], "0.0")
        self.assertIsNone(self.state()["task"])

    def test_invalid_last_seen_falls_back_to_start(self):
        self.write_state({"task": "Beta", "start_iso": "2026-12-23T09:00:00", "last_seen": "garbage"})
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e.active_task)
        self.assertEqual(self.rows()[-1][3], "09:00:00")
        self.write_state({"task": "Beta", "start_iso": "2026-12-23T09:00:00",
                          "last_seen": "2026-12-23T08:00:00"})  # before start
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertEqual(self.rows()[-1][3], "09:00:00")

    def test_idle_state_unchanged(self):
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e.active_task)
        self.assertEqual(len(self.rows()), 1)

    def test_heartbeat_updates_last_seen_only_while_active(self):
        self.e.heartbeat()
        self.assertFalse(os.path.exists(self.e.state_file) and "last_seen" in self.state())
        self.e.select("Alpha")
        self.assertEqual(self.state()["last_seen"], "2026-12-23T10:00:00")
        self.clock.t += timedelta(seconds=15)
        self.e.heartbeat()
        self.assertEqual(self.state()["last_seen"], "2026-12-23T10:00:15")
        self.clock.t += timedelta(minutes=5)
        self.e.stop()
        before = self.state()
        self.e.heartbeat()
        self.assertEqual(self.state(), before)
        self.assertNotIn("last_seen", self.state())

    def test_heartbeat_then_abrupt_shutdown(self):
        self.e.select("Alpha")
        self.clock.t += timedelta(minutes=10)
        self.e.heartbeat()
        self.clock.t += timedelta(hours=12)  # computer was off
        e = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e.active_task)
        self.assertEqual(self.rows()[-1][4], "10.0")

    def test_data_folder_switch_keeps_running_timer(self):
        self.e.select("Alpha")
        new = os.path.join(self.tmp, "sync")
        ok, msg = switch_data_dir(self.e, self.tmp, new)
        self.assertTrue(ok, msg)
        self.assertEqual(self.e.active_task, "Alpha")


class TestThreshold(unittest.TestCase):
    def test_threshold_is_20s(self):
        self.assertEqual(SLEEP_GAP_SECONDS, 20)

    def test_25s_suspend_detected_10s_not(self):
        wall = [T0]
        mono = [100.0]
        d = SleepDetector(lambda: wall[0], lambda: mono[0])
        wall[0] += timedelta(seconds=15); mono[0] += 15
        self.assertIsNone(d.check())
        before = wall[0]
        wall[0] += timedelta(seconds=25)  # asleep 25 s: monotonic paused
        self.assertEqual(d.check(), before)
        wall[0] += timedelta(seconds=10); mono[0] += 0
        # 10 s gap is below threshold
        self.assertIsNone(d.check())


if __name__ == "__main__":
    unittest.main()
