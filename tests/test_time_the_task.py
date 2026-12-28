"""Automated tests for Time the Task. Run: python3 -m unittest discover -s tests -v"""
import csv
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task import core  # noqa: E402
from time_the_task.core import (TimerEngine, SingleInstanceLock, task_add, task_remove, task_move,  # noqa: E402
                                task_reorder, task_rename, parse_tasks, load_tasks, save_tasks,
                                summarize, read_sessions, Session, range_bounds, data_dir, downloads_dir)
from time_the_task import xlsx  # noqa: E402

T0 = datetime(2026, 12, 22, 10, 0, 0)  # a Tuesday


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-test-")
        self.clock = Clock()
        self.e = TimerEngine(self.tmp, clock=self.clock)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def log_rows(self):
        with open(self.e.log_file, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))


class TestSyntaxImports(unittest.TestCase):
    def test_compile_all(self):
        for dp, _dn, fn in os.walk(ROOT):
            if "packages" in dp or "__pycache__" in dp:
                continue
            for f in fn:
                if f.endswith(".py"):
                    py_compile.compile(os.path.join(dp, f), doraise=True)
        py_compile.compile(os.path.join(ROOT, "bin", "time-the-task"), doraise=True)

    def test_core_imports_without_gtk(self):
        code = "import sys; import time_the_task.core, time_the_task.xlsx; assert 'gi' not in sys.modules; print('ok')"
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_gtk_available(self):
        r = subprocess.run([sys.executable, "-c",
                            "import gi; gi.require_version('Gtk','3.0'); gi.require_version('AyatanaAppIndicator3','0.1');"
                            "from gi.repository import Gtk, AyatanaAppIndicator3; import time_the_task.app; print('ok')"],
                           cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


class TestPaths(unittest.TestCase):
    def test_data_dir_snap(self):
        self.assertEqual(data_dir({"SNAP_USER_DATA": "/home/u/snap/time-the-task/current"}),
                         "/home/u/snap/time-the-task/current")

    def test_data_dir_xdg(self):
        self.assertEqual(data_dir({"XDG_DATA_HOME": "/x/data"}), "/x/data/time-the-task")
        self.assertEqual(data_dir({}), os.path.join(os.path.expanduser("~"), ".local", "share", "time-the-task"))
        self.assertEqual(data_dir({"XDG_DATA_HOME": "relative"}),
                         os.path.join(os.path.expanduser("~"), ".local", "share", "time-the-task"))

    def test_autostart_path(self):
        self.assertEqual(core.autostart_file({"XDG_CONFIG_HOME": "/c"}), "/c/autostart/time-the-task.desktop")
        self.assertEqual(core.autostart_file({"SNAP": "/snap/time-the-task/x", "SNAP_REAL_HOME": "/home/u",
                                              "SNAP_USER_DATA": "/home/u/snap/time-the-task/x"}),
                         "/home/u/snap/time-the-task/x/.config/autostart/time-the-task.desktop")
        self.assertEqual(core.launch_command({"SNAP": "/snap/x"}), "/snap/bin/time-the-task")

    def test_downloads_fallback(self):
        class R:
            stdout = ""
        d = downloads_dir({"SNAP_REAL_HOME": "/home/u"}, runner=lambda *a, **k: R())
        self.assertEqual(d, "/home/u/Downloads")

        class R2:
            stdout = "/home/u/MyDownloads\n"
        self.assertEqual(downloads_dir({"SNAP_REAL_HOME": "/home/u"}, runner=lambda *a, **k: R2()), "/home/u/MyDownloads")

        class R3:
            stdout = "/home/u\n"  # xdg-user-dir returns $HOME when Downloads is unset
        self.assertEqual(downloads_dir({"SNAP_REAL_HOME": "/home/u"}, runner=lambda *a, **k: R3()), "/home/u/Downloads")


class TestEngine(Base):
    def test_neutral_starter(self):
        self.assertTrue(os.path.exists(self.e.tasks_file))
        self.assertEqual(self.e.read_tasks(), [])
        self.assertEqual(self.log_rows(), [core.CSV_HEADER])
        self.assertEqual(core.CSV_HEADER, ["date", "task", "start_time", "end_time", "duration_minutes", "duration_hours"])
        for p in (self.e.tasks_file, self.e.log_file, self.e.state_file, self.e.lock_file):
            self.assertEqual(os.path.dirname(p), self.tmp)
        self.assertEqual(os.path.basename(self.e.lock_file), "time-the-task.lock")

    def test_wall_clock_and_logging(self):
        self.assertEqual(self.e.select("Alpha"), "started")
        self.clock.advance(hours=1, minutes=30)
        self.assertEqual(self.e.elapsed(), 5400)
        self.assertEqual(self.e.select("Alpha"), "noop")  # clicking running task does nothing
        self.assertEqual(self.e.elapsed(), 5400)
        self.e.stop()
        rows = self.log_rows()
        self.assertEqual(rows[1], ["2026-12-22", "Alpha", "10:00:00", "11:30:00", "90.0", "1.50"])
        self.assertIsNone(self.e.active_task)
        with open(self.e.state_file) as f:
            self.assertEqual(json.load(f), {"task": None, "start_iso": None})

    def test_switch_logs_previous(self):
        self.e.select("Alpha")
        self.clock.advance(minutes=20)
        self.e.select("Beta")
        self.clock.advance(minutes=10)
        self.e.select("Alpha")
        rows = self.log_rows()
        self.assertEqual([r[1] for r in rows[1:]], ["Alpha", "Beta"])
        self.assertEqual(rows[1][4], "20.0")
        self.assertEqual(rows[2][4], "10.0")
        self.assertEqual(self.e.active_task, "Alpha")

    def test_unfinished_state_is_logged_and_starts_idle(self):
        self.e.select("Alpha")
        # simulate a crash / kill -9: nothing cleaned up, time passes
        self.clock.advance(hours=3)
        e2 = TimerEngine(self.tmp, clock=self.clock)
        self.assertFalse(e2.resumed)
        self.assertIsNone(e2.active_task)  # never auto-resumes
        rows = self.log_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1], "Alpha")
        # no heartbeat recorded after start -> logged up to the start (0 minutes)
        self.assertEqual(rows[1][4], "0.0")

    def test_quit_stops_and_logs(self):
        self.e.select("Alpha")
        self.clock.advance(minutes=5)
        self.e.quit()
        self.assertEqual(self.log_rows()[1][1], "Alpha")
        self.assertIsNone(TimerEngine(self.tmp, clock=self.clock).active_task)

    def test_corrupt_state(self):
        with open(self.e.state_file, "w") as f:
            f.write("{not json")
        e2 = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e2.active_task)

    def test_today_total(self):
        # yesterday 23:00 -> today 01:00 counts 1h today; today 09:00-09:30 counts 30m; running since 09:45
        with open(self.e.log_file, "a", newline="") as f:
            w = csv.writer(f)
            w.writerow(["2026-12-21", "Night", "23:00:00", "01:00:00", "120.0", "2.00"])
            w.writerow(["2026-12-22", "Alpha", "09:00:00", "09:30:00", "30.0", "0.50"])
            w.writerow(["2026-12-20", "Old", "09:00:00", "10:00:00", "60.0", "1.00"])
        self.clock.t = datetime(2026, 12, 22, 9, 45)
        self.e.select("Beta")
        self.clock.t = datetime(2026, 12, 22, 10, 0)
        self.assertAlmostEqual(self.e.today(), 3600 + 1800 + 900)

    def test_lock(self):
        a = SingleInstanceLock(self.e.lock_file)
        self.assertTrue(a.acquire())
        code = ("import sys; sys.path.insert(0, %r); from time_the_task.core import SingleInstanceLock;"
                "print(SingleInstanceLock(%r).acquire())") % (ROOT, self.e.lock_file)
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "False")
        a.release()
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "True")


class TestTasks(Base):
    def test_parse(self):
        self.assertEqual(parse_tasks("A\n\n  B  \n# comment\nA\nC\r\n"), ["A", "B", "C"])

    def test_add_remove_move_reorder_rename(self):
        t = []
        t, ok, _ = task_add(t, "  Alpha  "); self.assertTrue(ok)
        t, ok, _ = task_add(t, ""); self.assertFalse(ok)
        t, ok, _ = task_add(t, "   "); self.assertFalse(ok)
        t, ok, _ = task_add(t, "Alpha"); self.assertFalse(ok)
        t, ok, _ = task_add(t, "#x"); self.assertFalse(ok)
        t, _, _ = task_add(t, "Beta")
        t, _, _ = task_add(t, "Gamma")
        self.assertEqual(t, ["Alpha", "Beta", "Gamma"])
        t, ok = task_move(t, "Gamma", -1); self.assertTrue(ok); self.assertEqual(t, ["Alpha", "Gamma", "Beta"])
        t, ok = task_move(t, "Alpha", -1); self.assertFalse(ok)
        t, ok = task_move(t, "Beta", 1); self.assertFalse(ok)
        t, ok = task_reorder(t, "Beta", 0); self.assertEqual(t, ["Beta", "Alpha", "Gamma"])
        t, ok, _ = task_rename(t, "Alpha", "  Alpha 2 "); self.assertTrue(ok); self.assertEqual(t, ["Beta", "Alpha 2", "Gamma"])
        t, ok, _ = task_rename(t, "Alpha 2", "Beta"); self.assertFalse(ok)
        t, ok, _ = task_rename(t, "Alpha 2", " "); self.assertFalse(ok)
        t, ok, _ = task_remove(t, "Beta"); self.assertTrue(ok); self.assertEqual(t, ["Alpha 2", "Gamma"])
        t, ok, _ = task_remove(t, "nope"); self.assertFalse(ok)

    def test_save_load_atomic(self):
        self.e.write_tasks(["B", "A", "B", ""])
        self.assertEqual(load_tasks(self.e.tasks_file), ["B", "A"])
        self.assertFalse([f for f in os.listdir(self.tmp) if f.endswith(".tmp")])
        self.e.write_tasks([])
        self.assertEqual(self.e.read_tasks(), [])

    def test_external_edit_detected(self):
        self.e.read_tasks()
        self.assertFalse(self.e.tasks_changed())
        save_tasks(self.e.tasks_file, ["External"])
        os.utime(self.e.tasks_file, (1, 1)) if self.e.tasks_mtime == os.path.getmtime(self.e.tasks_file) else None
        self.assertTrue(self.e.tasks_changed())
        self.assertEqual(self.e.read_tasks(), ["External"])

    def test_rename_running_task_keeps_timing(self):
        self.e.write_tasks(["Alpha", "Beta"])
        self.e.select("Alpha")
        self.clock.advance(minutes=15)
        self.assertTrue(self.e.rename_active("Alpha", "Alpha Renamed"))
        self.assertEqual(self.e.active_task, "Alpha Renamed")
        self.assertEqual(self.e.elapsed(), 900)
        e2 = TimerEngine(self.tmp, clock=self.clock)
        self.assertIsNone(e2.active_task)  # startup never resumes
        self.assertEqual(self.log_rows()[-1][1], "Alpha Renamed")


def sample_sessions():
    d = datetime
    return [
        Session("Alpha", d(2026, 12, 22, 9, 0), d(2026, 12, 22, 10, 0)),     # today 1h
        Session("Beta", d(2026, 12, 22, 10, 0), d(2026, 12, 22, 10, 30)),    # today 30m
        Session("Alpha", d(2026, 12, 21, 8, 0), d(2026, 12, 21, 9, 0)),      # Monday this week 1h
        Session("Gamma", d(2026, 12, 20, 8, 0), d(2026, 12, 20, 10, 0)),     # Sunday last week, this month
        Session("Gamma", d(2026, 11, 30, 8, 0), d(2026, 11, 30, 9, 0)),      # last month
        Session("Night", d(2026, 12, 21, 23, 30), d(2026, 12, 22, 0, 30)),   # crosses midnight
    ]


class TestSummary(unittest.TestCase):
    now = datetime(2026, 12, 22, 12, 0)

    def by(self, s):
        return {r["task"]: r for r in s["rows"]}

    def test_ranges(self):
        self.assertEqual(range_bounds("today", self.now), (datetime(2026, 12, 22), datetime(2026, 12, 23)))
        self.assertEqual(range_bounds("week", self.now)[0], datetime(2026, 12, 21))
        self.assertEqual(range_bounds("month", self.now), (datetime(2026, 12, 1), datetime(2027, 1, 1)))

    def test_today(self):
        s = summarize(sample_sessions(), "today", self.now)
        b = self.by(s)
        self.assertEqual(b["Alpha"]["seconds"], 3600)
        self.assertEqual(b["Beta"]["seconds"], 1800)
        self.assertEqual(b["Night"]["seconds"], 1800)  # only the part after midnight
        self.assertNotIn("Gamma", b)
        self.assertEqual(s["total_seconds"], 7200)
        self.assertAlmostEqual(b["Alpha"]["share"], 50.0)
        self.assertEqual(s["rows"][0]["task"], "Alpha")

    def test_week_month_all(self):
        w = self.by(summarize(sample_sessions(), "week", self.now))
        self.assertEqual(w["Alpha"]["seconds"], 7200)
        self.assertEqual(w["Alpha"]["sessions"], 2)
        self.assertNotIn("Gamma", w)
        m = self.by(summarize(sample_sessions(), "month", self.now))
        self.assertEqual(m["Gamma"]["seconds"], 7200)
        a = summarize(sample_sessions(), "all", self.now)
        self.assertEqual(self.by(a)["Gamma"]["seconds"], 3 * 3600)
        self.assertEqual(a["total_seconds"], 3600 + 1800 + 3600 + 7200 + 3600 + 3600)

    def test_live_session_included(self):
        s = summarize(sample_sessions(), "today", self.now, "Beta", datetime(2026, 12, 22, 11, 0))
        b = self.by(s)
        self.assertEqual(b["Beta"]["seconds"], 1800 + 3600)
        self.assertEqual(b["Beta"]["sessions"], 2)
        self.assertTrue(any(x.live for x in s["sessions"]))
        # live session started yesterday: only today's part counts
        s = summarize([], "today", self.now, "Late", datetime(2026, 12, 21, 22, 0))
        self.assertEqual(s["total_seconds"], 12 * 3600)

    def test_empty(self):
        s = summarize([], "today", self.now)
        self.assertEqual(s["rows"], [])
        self.assertEqual(s["total_seconds"], 0)


class TestXlsx(Base):
    NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    def test_export(self):
        with open(self.e.log_file, "a", newline="") as f:
            w = csv.writer(f)
            w.writerow(["2026-12-22", "Alpha & <Co>", "09:00:00", "10:00:00", "60.0", "1.00"])
            w.writerow(["2026-12-22", "Beta", "10:00:00", "10:30:00", "30.0", "0.50"])
        self.clock.t = datetime(2026, 12, 22, 11, 0)
        self.e.select("Beta")
        self.clock.advance(minutes=30)
        s = self.e.summary("today")
        dl = os.path.join(self.tmp, "Downloads")  # does not exist yet -> created
        path = xlsx.export_summary(s, "Today", directory=dl, when=datetime(2026, 12, 22, 14, 5, 6))
        self.assertEqual(os.path.basename(path), "time-the-task-2026-12-22-140506.xlsx")
        path2 = xlsx.export_summary(s, "Today", directory=dl, when=datetime(2026, 12, 22, 14, 5, 6))
        self.assertNotEqual(path, path2)  # never overwrites

        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            names = set(z.namelist())
            for need in ("[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                         "xl/_rels/workbook.xml.rels", "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml"):
                self.assertIn(need, names)
            for n in names:
                ET.fromstring(z.read(n))  # well-formed XML
            wb = ET.fromstring(z.read("xl/workbook.xml"))
            sheets = [x.get("name") for x in wb.find("m:sheets", self.NS)]
            self.assertEqual(sheets, ["Summary", "Log"])
            s1 = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            rows1 = s1.findall(".//m:row", self.NS)
            self.assertEqual(len(rows1), 1 + 2 + 1)  # header + 2 tasks + total
            hdr = ["".join(c.itertext()) for c in rows1[0]]
            self.assertEqual(hdr, ["Task", "Total Hours", "Total Minutes", "Formatted Time", "Sessions", "Share %"])
            first = ["".join(c.itertext()) for c in rows1[1]]
            self.assertIn(first[0], ("Beta", "Alpha & <Co>"))  # tie at 60m
            tasks = [[ "".join(c.itertext()) for c in r] for r in rows1[1:]]
            beta = [t for t in tasks if t[0] == "Beta"][0]
            self.assertEqual(float(beta[2]), 60.0)
            self.assertEqual(beta[3], "1h 00m")
            self.assertEqual(beta[4], "2")
            alpha = [t for t in tasks if t[0] == "Alpha & <Co>"][0]
            self.assertEqual(float(alpha[1]), 1.0)
            self.assertIn("Alpha &amp; &lt;Co&gt;", z.read("xl/worksheets/sheet1.xml").decode())
            s2 = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
            rows2 = s2.findall(".//m:row", self.NS)
            self.assertEqual(["".join(c.itertext()) for c in rows2[0]],
                             ["Date", "Task", "Start", "End", "Duration Minutes", "Formatted Duration"])
            self.assertEqual(len(rows2), 4)
            last = ["".join(c.itertext()) for c in rows2[-1]]
            self.assertEqual(last[1], "Beta (running)")


class TestPrivacy(unittest.TestCase):
    def test_no_personal_strings(self):
        banned = ["patrick", "register", "deal", "listing", "prospecting", "investing", "thinkpad", "/home/user"]
        hits = []
        for dp, dn, fn in os.walk(ROOT):
            dn[:] = [d for d in dn if d not in ("__pycache__", ".git")]
            # Android-only sources and build output never ship in the Linux snap/.deb.
            # (They contain ordinary API names such as registerForActivityResult and
            # encodeAll, which merely contain banned substrings.)
            rel_dir = os.path.relpath(dp, ROOT)
            if rel_dir == ".":
                dn[:] = [d for d in dn if d not in ("android", "play-store-assets")]
            for f in fn:
                p = os.path.join(dp, f)
                if os.path.relpath(p, ROOT).startswith("tests") or f == "LICENSE":
                    continue
                if f.endswith((".png", ".deb")):
                    continue
                try:
                    with open(p, encoding="utf-8") as fh:
                        text = fh.read().lower()
                except Exception:
                    continue
                for b in banned:
                    if b in text:
                        hits.append((os.path.relpath(p, ROOT), b))
                for b in banned:
                    if b in f.lower():
                        hits.append((f, b))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
