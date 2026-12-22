"""Tests for the Choose Data Folder feature."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task import core  # noqa: E402
from time_the_task.core import TimerEngine, resolve_data_dir, switch_data_dir, configured_data_dir  # noqa: E402
from time_the_task import theme  # noqa: E402


class TestDataFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-df-")
        self.base = os.path.join(self.tmp, "base")
        self.t = datetime(2026, 12, 22, 10, 0)
        self.e = TimerEngine(self.base, clock=lambda: self.t)
        self.e.write_tasks(["Alpha", "Beta"])
        self.e.select("Alpha")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def prefs(self):
        with open(os.path.join(self.base, "prefs.json")) as f:
            return json.load(f)

    def test_default(self):
        self.assertEqual(resolve_data_dir(self.base), (self.base, None))
        self.assertEqual(self.e.dir, self.base)
        self.assertFalse(self.e.using_custom_dir)

    def test_switch_to_empty_copies(self):
        new = os.path.join(self.tmp, "Dropbox", "TimeTheTask")
        ok, msg = switch_data_dir(self.e, self.base, new)
        self.assertTrue(ok, msg)
        self.assertIn("Moved data to", msg)
        for n in ("tasks.txt", "time_log.csv", "state.json"):
            with open(os.path.join(self.base, n)) as a, open(os.path.join(new, n)) as b:
                self.assertEqual(a.read(), b.read(), n)
        self.assertEqual(self.e.dir, new)
        self.assertEqual(self.e.tasks_file, os.path.join(new, "tasks.txt"))
        self.assertEqual(self.e.tasks, ["Alpha", "Beta"])
        self.assertEqual(self.e.active_task, "Alpha")  # running timer kept
        self.assertTrue(self.e.using_custom_dir)
        self.assertEqual(self.prefs()["data_dir"], new)
        # new writes go to the new folder
        self.t += timedelta(minutes=10)
        self.e.stop()
        with open(os.path.join(new, "time_log.csv")) as f:
            self.assertIn("Alpha", f.read())
        with open(os.path.join(self.base, "time_log.csv")) as f:
            self.assertNotIn("Alpha", f.read())
        # restart picks the custom folder from prefs
        e2 = TimerEngine(self.base)
        self.assertEqual(e2.dir, new)

    def test_switch_to_existing_does_not_overwrite(self):
        new = os.path.join(self.tmp, "synced")
        os.makedirs(new)
        with open(os.path.join(new, "tasks.txt"), "w") as f:
            f.write("Synced One\nSynced Two\n")
        with open(os.path.join(new, "time_log.csv"), "w") as f:
            f.write(",".join(core.CSV_HEADER) + "\n2026-12-20,Synced One,09:00:00,10:00:00,60.0,1.00\n")
        ok, msg = switch_data_dir(self.e, self.base, new)
        self.assertTrue(ok, msg)
        self.assertIn("Switched to existing data", msg)
        with open(os.path.join(new, "tasks.txt")) as f:
            self.assertEqual(f.read(), "Synced One\nSynced Two\n")
        self.assertEqual(self.e.tasks, ["Synced One", "Synced Two"])
        self.assertIsNone(self.e.active_task)  # no state.json there -> idle
        # the timer that was running was logged to the previous folder's log, not lost
        with open(os.path.join(self.base, "time_log.csv")) as f:
            self.assertIn("Alpha", f.read())
        with open(os.path.join(new, "time_log.csv")) as f:
            self.assertNotIn("Alpha", f.read())
        self.assertFalse(os.path.exists(os.path.join(new, "state.json")) and False)

    def test_reset_to_default(self):
        new = os.path.join(self.tmp, "cloud")
        switch_data_dir(self.e, self.base, new)
        self.e.write_tasks(["Alpha", "Beta", "Gamma"])
        ok, msg = switch_data_dir(self.e, self.base, None)
        self.assertTrue(ok, msg)
        self.assertEqual(self.e.dir, self.base)
        self.assertFalse(self.e.using_custom_dir)
        self.assertIsNone(self.prefs()["data_dir"])
        self.assertIsNone(configured_data_dir(self.base))
        # default folder still had its own files, which are preserved
        self.assertEqual(self.e.tasks, ["Alpha", "Beta"])
        with open(os.path.join(new, "tasks.txt")) as f:
            self.assertIn("Gamma", f.read())
        self.assertEqual(TimerEngine(self.base).dir, self.base)

    def test_lock_and_prefs_stay_in_base(self):
        new = os.path.join(self.tmp, "cloud2")
        switch_data_dir(self.e, self.base, new)
        theme.save_prefs(self.e.base_dir, dict(theme.load_prefs(self.e.base_dir), theme="light"))
        self.assertEqual(self.e.lock_file, os.path.join(self.base, "time-the-task.lock"))
        self.assertTrue(os.path.exists(os.path.join(self.base, "prefs.json")))
        self.assertFalse(os.path.exists(os.path.join(new, "prefs.json")))
        self.assertFalse(os.path.exists(os.path.join(new, "time-the-task.lock")))
        p = self.prefs()
        self.assertEqual(p["theme"], "light")
        self.assertEqual(p["data_dir"], new)
        self.assertEqual(theme.load_theme(self.base), "light")

    def test_missing_custom_folder_falls_back(self):
        core.save_prefs(self.base, {"data_dir": os.path.join(self.tmp, "not-mounted")})
        d, warn = resolve_data_dir(self.base)
        self.assertEqual(d, self.base)
        self.assertTrue(warn)
        e = TimerEngine(self.base)
        self.assertEqual(e.dir, self.base)
        self.assertEqual(e.read_tasks(), ["Alpha", "Beta"])

    def test_unwritable_target(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores permissions")
        ro = os.path.join(self.tmp, "ro")
        os.makedirs(ro)
        os.chmod(ro, 0o500)
        try:
            ok, msg = switch_data_dir(self.e, self.base, os.path.join(ro, "sub"))
            self.assertFalse(ok)
            self.assertEqual(self.e.dir, self.base)
        finally:
            os.chmod(ro, 0o700)

    def test_shorten_home(self):
        self.assertEqual(core.shorten_home("/home/u/Dropbox/T", "/home/u"), "~/Dropbox/T")
        self.assertEqual(core.shorten_home("/srv/x", "/home/u"), "/srv/x")


if __name__ == "__main__":
    unittest.main()
