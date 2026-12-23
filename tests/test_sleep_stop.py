"""Tests for stopping the running task when the computer sleeps / suspends / lid closes."""
import csv
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task.core import TimerEngine, SleepDetector  # noqa: E402

T0 = datetime(2026, 12, 23, 10, 0, 0)


class FakeClocks:
    def __init__(self):
        self.wall = T0
        self.mono = 1000.0

    def w(self):
        return self.wall

    def m(self):
        return self.mono

    def awake(self, seconds):
        self.wall += timedelta(seconds=seconds)
        self.mono += seconds

    def asleep(self, seconds):
        self.wall += timedelta(seconds=seconds)  # monotonic pauses during suspend


class TestSleepDetector(unittest.TestCase):
    def test_awake_ticks_do_not_trigger(self):
        c = FakeClocks()
        d = SleepDetector(c.w, c.m)
        for _ in range(10):
            c.awake(15)
            self.assertIsNone(d.check())
        c.awake(20)  # small drift below threshold
        c.mono -= 0  # no-op
        self.assertIsNone(d.check())

    def test_sleep_returns_time_before_sleep(self):
        c = FakeClocks()
        d = SleepDetector(c.w, c.m)
        c.awake(15)
        self.assertIsNone(d.check())
        before = c.wall
        c.awake(5)
        c.asleep(3600)
        c.awake(2)
        self.assertEqual(d.check(), before + timedelta(seconds=0))
        # next check is normal again
        c.awake(15)
        self.assertIsNone(d.check())


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-sleep-")
        self.c = FakeClocks()
        self.e = TimerEngine(self.tmp, clock=self.c.w)
        self.e.write_tasks(["Alpha", "Beta"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rows(self):
        with open(self.e.log_file, newline="") as f:
            return list(csv.reader(f))

    def state(self):
        with open(self.e.state_file) as f:
            return json.load(f)


class TestStopEndTime(Base):
    def test_stop_at_given_time(self):
        self.e.select("Alpha")
        start = self.c.wall
        self.c.awake(600)
        self.c.asleep(7200)
        row = self.e.stop(end_time=start + timedelta(minutes=10))
        self.assertEqual(row[3], (start + timedelta(minutes=10)).strftime("%H:%M:%S"))
        self.assertEqual(row[4], "10.0")
        self.assertIsNone(self.state()["task"])

    def test_stop_clamped_to_start(self):
        self.e.select("Alpha")
        start = self.c.wall
        self.c.awake(60)
        row = self.e.stop(end_time=start - timedelta(hours=1))
        self.assertEqual(row[4], "0.0")


def _display():
    return bool(os.environ.get("DISPLAY")) or shutil.which("xvfb-run") is not None


@unittest.skipUnless(_display(), "needs a display")
class TestAppSleep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="ttt-sleep-gui-")
        os.environ["HOME"] = cls.home
        os.environ["XDG_DATA_HOME"] = os.path.join(cls.home, ".local", "share")
        os.environ.pop("SNAP_USER_DATA", None)
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gtk
        from time_the_task import app
        cls.Gtk = Gtk
        cls.appmod = app
        cls.a = app.TimeTheTask()

    @classmethod
    def tearDownClass(cls):
        cls.Gtk.main_quit()

    def setUp(self):
        self.a = self.__class__.a
        self.e = self.a.engine
        if self.e.active_task:
            self.e.stop()
        self.e.write_tasks(["Alpha", "Beta"])
        self.c = FakeClocks()
        self.e.clock = self.c.w
        self.a.sleep_detector = SleepDetector(self.c.w, self.c.m)

    def rows(self):
        with open(self.e.log_file, newline="") as f:
            return list(csv.reader(f))

    def test_fallback_stops_at_time_before_sleep(self):
        self.e.select("Alpha")
        start = self.c.wall
        self.a.on_tick()
        c = self.c
        c.awake(15); self.a.on_tick()
        c.awake(15); self.a.on_tick()
        before = c.wall
        c.awake(4)
        c.asleep(2 * 3600)  # lid closed for 2 hours
        n = len(self.rows())
        self.a.on_tick()  # first tick after waking
        rows = self.rows()
        self.assertEqual(len(rows), n + 1)
        self.assertEqual(rows[-1][1], "Alpha")
        self.assertEqual(rows[-1][2], start.strftime("%H:%M:%S"))
        self.assertEqual(rows[-1][3], before.strftime("%H:%M:%S"))
        self.assertAlmostEqual(float(rows[-1][4]), (before - start).total_seconds() / 60, places=1)
        self.assertIsNone(self.e.active_task)
        with open(self.e.state_file) as f:
            self.assertIsNone(json.load(f)["task"])

    def test_click_after_wake_checks_sleep_first(self):
        self.e.select("Alpha")
        self.a.on_tick()
        self.c.awake(20)
        self.a.on_tick()
        before = self.c.wall
        self.c.asleep(3600)
        self.a.on_task(None, "Beta")  # user clicks another task right after waking
        rows = self.rows()
        self.assertEqual(rows[-1][1], "Alpha")
        self.assertEqual(rows[-1][3], before.strftime("%H:%M:%S"))
        self.assertEqual(rows[-1][4], "0.3")
        self.assertEqual(self.e.active_task, "Beta")

    def test_sleep_while_idle_does_not_stop_later_session(self):
        self.a.on_tick()
        self.c.asleep(3600)  # slept while nothing was running
        self.e.select("Alpha")
        self.c.awake(15)
        self.a.on_tick()
        self.assertEqual(self.e.active_task, "Alpha")

    def test_prepare_for_sleep_signal_stops_now(self):
        self.e.select("Alpha")
        self.c.awake(120)
        n = len(self.rows())
        self.a.on_prepare_for_sleep(False)  # waking up: no effect
        self.assertEqual(self.e.active_task, "Alpha")
        self.a.on_prepare_for_sleep(True)
        rows = self.rows()
        self.assertEqual(len(rows), n + 1)
        self.assertEqual(rows[-1][4], "2.0")
        self.assertIsNone(self.e.active_task)

    def test_dbus_subscription_failure_is_harmless(self):
        self.a._watch_prepare_for_sleep()  # may or may not connect here; must not raise


if __name__ == "__main__":
    unittest.main()
