"""Tests: shutdown/reboot/logout signals stop and log the running task."""
import csv
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _display_available():
    return bool(os.environ.get("DISPLAY")) or shutil.which("xvfb-run") is not None


@unittest.skipUnless(_display_available(), "needs a display or xvfb-run")
class TestShutdownSignal(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="ttt-signal-")
        self.data = os.path.join(self.home, ".local", "share", "time-the-task")
        os.makedirs(self.data)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def start_app(self, running=True):
        with open(os.path.join(self.data, "tasks.txt"), "w") as f:
            f.write("Alpha\nBeta\n")
        if running:
            start = datetime.now() - timedelta(minutes=30)
            with open(os.path.join(self.data, "state.json"), "w") as f:
                json.dump({"task": "Alpha", "start_iso": start.isoformat(timespec="seconds")}, f)
        env = dict(os.environ, HOME=self.home, XDG_DATA_HOME=os.path.join(self.home, ".local", "share"))
        env.pop("SNAP_USER_DATA", None)
        env.pop("SNAP", None)
        cmd = [sys.executable, os.path.join(ROOT, "bin", "time-the-task")]
        if not os.environ.get("DISPLAY"):
            cmd = ["xvfb-run", "-a"] + cmd
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             start_new_session=True)
        # wait until the app is up (lock file written / resumed message)
        deadline = time.time() + 20
        while time.time() < deadline:
            if os.path.exists(os.path.join(self.data, "time-the-task.lock")) and p.poll() is None:
                time.sleep(1.5)
                break
            time.sleep(0.2)
        self.assertIsNone(p.poll(), "app exited early")
        return p

    def app_pid(self, p):
        # xvfb-run wraps the app; signal the python process itself
        out = subprocess.run(["pgrep", "-f", os.path.join(ROOT, "bin", "time-the-task")],
                             capture_output=True, text=True).stdout.split()
        pids = [int(x) for x in out]
        return pids

    def send(self, p, sig):
        pids = self.app_pid(p)
        self.assertTrue(pids)
        for pid in pids:
            os.kill(pid, sig)
        out, _ = p.communicate(timeout=20)
        return out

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
        self.assertAlmostEqual(float(rows[1][4]), 30.0, delta=1.0)
        st = self.state()
        self.assertIsNone(st["task"])
        self.assertIsNone(st["start_iso"])

    def test_sigterm_stops_and_logs(self):
        out = self.send(self.start_app(), signal.SIGTERM)
        self.check_logged(out)

    def test_sighup_stops_and_logs(self):
        out = self.send(self.start_app(), signal.SIGHUP)
        self.check_logged(out)

    def test_sigint_stops_and_logs(self):
        out = self.send(self.start_app(), signal.SIGINT)
        self.check_logged(out)

    def test_signal_with_nothing_running(self):
        out = self.send(self.start_app(running=False), signal.SIGTERM)
        self.assertIn("no task was running", out)
        self.assertLessEqual(len(self.log_rows()), 1)


if __name__ == "__main__":
    unittest.main()
