"""Tests: shutdown/reboot/logout signals stop and log the running task."""
import csv
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _display_available():
    return bool(os.environ.get("DISPLAY")) or shutil.which("xvfb-run") is not None


MAINQUIT = textwrap.dedent('''
    import sys
    sys.path.insert(0, {root!r})
    import gi; gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
    from time_the_task import app
    orig = app.TimeTheTask
    def make():
        a = orig()
        a.on_task(None, "Alpha")
        GLib.timeout_add(800, Gtk.main_quit)  # display connection lost
        return a
    app.TimeTheTask = make
    sys.exit(app.main())
''')

CHILD = textwrap.dedent('''
    import os, sys, signal
    sys.path.insert(0, {root!r})
    import gi; gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib
    from time_the_task import app
    a = app.TimeTheTask()
    mode = sys.argv[1]
    if mode != "idle":
        a.on_task(None, "Alpha")
    sig = {{"idle": signal.SIGTERM, "term": signal.SIGTERM, "hup": signal.SIGHUP, "int": signal.SIGINT}}[mode]
    GLib.timeout_add(800, lambda: os.kill(os.getpid(), sig) and False)
    Gtk.main()
''')


@unittest.skipUnless(_display_available(), "needs a display or xvfb-run")
class TestShutdownSignal(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ttt-signal-")
        self.data = os.path.join(self.home, ".local", "share", "time-the-task")
        os.makedirs(self.data)
        with open(os.path.join(self.data, "tasks.txt"), "w") as f:
            f.write("Alpha\nBeta\n")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def run_child(self, mode):
        env = dict(os.environ, HOME=self.home, XDG_DATA_HOME=os.path.join(self.home, ".local", "share"))
        env.pop("SNAP_USER_DATA", None)
        env.pop("SNAP", None)
        if mode == "mainquit":
            cmd = [sys.executable, "-c", MAINQUIT.format(root=ROOT)]
        else:
            cmd = [sys.executable, "-c", CHILD.format(root=ROOT), mode]
        if not os.environ.get("DISPLAY"):
            cmd = ["xvfb-run", "-a"] + cmd
        p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=40)
        return p.stdout + p.stderr

    def state(self):
        with open(os.path.join(self.data, "state.json")) as f:
            return json.load(f)

    def log_rows(self):
        path = os.path.join(self.data, "time_log.csv")
        if not os.path.exists(path):
            return []
        with open(path, newline="") as f:
            return list(csv.reader(f))

    def check_logged(self, out):
        self.assertIn("stopped and logged", out)
        rows = self.log_rows()
        self.assertEqual(len(rows), 2, rows)
        self.assertEqual(rows[1][1], "Alpha")
        st = self.state()
        self.assertIsNone(st["task"])
        self.assertIsNone(st["start_iso"])

    def test_sigterm_stops_and_logs(self):
        self.check_logged(self.run_child("term"))

    def test_sighup_stops_and_logs(self):
        self.check_logged(self.run_child("hup"))

    def test_sigint_stops_and_logs(self):
        self.check_logged(self.run_child("int"))

    def test_signal_with_nothing_running(self):
        out = self.run_child("idle")
        self.assertIn("no task was running", out)
        self.assertLessEqual(len(self.log_rows()), 1)

    def test_main_loop_exit_logs_running_task(self):
        out = self.run_child("mainquit")
        self.assertIn("exiting; stopped and logged", out)
        rows = self.log_rows()
        self.assertEqual(len(rows), 2, rows)
        self.assertIsNone(self.state()["task"])


if __name__ == "__main__":
    unittest.main()
