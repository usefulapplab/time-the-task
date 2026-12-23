"""Tests for the optional hourly rate feature."""
import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task.core import TimerEngine, parse_rate, fmt_rate, switch_data_dir, DATA_FILES  # noqa: E402
from time_the_task import xlsx  # noqa: E402

T0 = datetime(2026, 12, 22, 10, 0, 0)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class RateBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-rate-")
        self.clock = Clock()
        self.e = TimerEngine(self.tmp, clock=self.clock)
        self.e.write_tasks(["Alpha", "Beta"])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def rows(self):
        with open(self.e.log_file, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))

    def rates_path(self):
        return os.path.join(self.tmp, "rates.json")


class TestParseRate(unittest.TestCase):
    def test_accepts(self):
        for text, want in (("150", 150.0), ("150.00", 150.0), ("$150", 150.0), ("$ 150", 150.0),
                           ("99.5", 99.5), ("1,250", 1250.0), ("0", 0.0), (".50", 0.5)):
            self.assertEqual(parse_rate(text), (want, True, ""), text)

    def test_blank(self):
        for text in ("", "   ", None):
            self.assertEqual(parse_rate(text), (None, True, ""))

    def test_rejects(self):
        for text in ("-5", "$-5", "abc", "150/hr", "12.345", "1.2.3", "$", "1e3", "nan"):
            rate, ok, msg = parse_rate(text)
            self.assertFalse(ok, text)
            self.assertIsNone(rate)
            self.assertTrue(msg)


class TestRates(RateBase):
    def test_blank_rate_stays_blank(self):
        self.assertIsNone(self.e.rate_for("Alpha"))
        self.assertFalse(os.path.exists(self.rates_path()))
        self.e.select("Alpha")
        self.clock.advance(hours=1)
        self.e.stop()
        rows = self.rows()
        self.assertEqual(rows[0], ["date", "task", "start_time", "end_time", "duration_minutes", "duration_hours"])
        self.assertEqual(len(rows[1]), 6)
        self.assertFalse(os.path.exists(self.rates_path()))
        with open(self.e.state_file) as f:
            self.assertNotIn("hourly_rate", json.load(f))
        # clearing a rate that was never set does nothing
        self.assertEqual(self.e.set_rate("Alpha", ""), (True, ""))
        self.assertFalse(os.path.exists(self.rates_path()))
        s = self.e.summary("all")
        self.assertFalse(s["has_rates"])
        self.assertIsNone(s["total_amount"])
        sheets = xlsx.build_sheets(s, "All Time")
        self.assertEqual(sheets[0][1][0], ["Task", "Total Hours", "Total Minutes", "Formatted Time", "Sessions", "Share %"])
        self.assertEqual(sheets[1][1][0], ["Date", "Task", "Start", "End", "Duration Minutes", "Formatted Duration"])
        with open(self.e.tasks_file) as f:
            self.assertEqual(f.read(), "Alpha\nBeta\n")

    def test_setting_and_clearing(self):
        ok, msg = self.e.set_rate("Alpha", "$150")
        self.assertTrue(ok)
        self.assertIn("$150.00/hour", msg)
        self.assertEqual(self.e.rate_for("Alpha"), 150.0)
        self.assertIsNone(self.e.rate_for("Beta"))
        with open(self.rates_path()) as f:
            self.assertEqual(json.load(f), {"Alpha": 150.0})
        self.assertEqual(fmt_rate(self.e.rate_for("Alpha")), "$150.00")
        ok, msg = self.e.set_rate("Alpha", "-3")
        self.assertFalse(ok)
        self.assertEqual(self.e.rate_for("Alpha"), 150.0)
        ok, msg = self.e.set_rate("Beta", "lots")
        self.assertFalse(ok)
        self.assertIsNone(self.e.rate_for("Beta"))
        ok, msg = self.e.set_rate("Alpha", "")
        self.assertTrue(ok)
        self.assertIsNone(self.e.rate_for("Alpha"))
        self.assertEqual(fmt_rate(None), "")

    def test_logged_entry_keeps_rate_and_amount(self):
        self.e.set_rate("Alpha", "150")
        self.e.select("Alpha")
        self.clock.advance(hours=1, minutes=30)
        self.e.select("Beta")  # logs Alpha, starts unrated Beta
        self.clock.advance(hours=1)
        self.e.stop()
        rows = self.rows()
        self.assertEqual(rows[0], ["date", "task", "start_time", "end_time", "duration_minutes",
                                   "duration_hours", "hourly_rate", "amount"])
        self.assertEqual(rows[1][1], "Alpha")
        self.assertEqual(rows[1][6:], ["150.00", "225.00"])
        self.assertEqual(rows[2][1], "Beta")
        self.assertEqual(rows[2][6:], ["", ""])
        s = self.e.summary("all")
        self.assertTrue(s["has_rates"])
        by = {r["task"]: r for r in s["rows"]}
        self.assertEqual(by["Alpha"]["amount"], 225.0)
        self.assertIsNone(by["Beta"]["amount"])
        self.assertEqual(s["total_amount"], 225.0)
        sheets = xlsx.build_sheets(s, "All Time")
        self.assertEqual(sheets[0][1][0][-1], "Amount ($)")
        self.assertEqual(sheets[0][1][-1][-1], 225.0)
        self.assertEqual(sheets[1][1][0][-2:], ["Hourly Rate ($)", "Amount ($)"])
        log = {r[1]: r for r in sheets[1][1][1:]}
        self.assertEqual(log["Alpha"][-2:], [150.0, 225.0])
        self.assertEqual(log["Beta"][-2:], ["", ""])

    def test_earlier_unrated_rows_stay_blank_when_columns_added(self):
        self.e.select("Alpha")
        self.clock.advance(hours=1)
        self.e.stop()
        before = self.rows()
        self.assertEqual(len(before[0]), 6)
        self.e.set_rate("Alpha", "100")
        self.assertEqual(self.rows(), before)  # setting a rate does not touch the log
        self.e.select("Alpha")
        self.clock.advance(minutes=30)
        self.e.stop()
        rows = self.rows()
        self.assertEqual(rows[1], before[1] + ["", ""])
        self.assertEqual(rows[2][6:], ["100.00", "50.00"])

    def test_changing_rate_later_does_not_alter_log(self):
        self.e.set_rate("Alpha", "150")
        self.e.select("Alpha")
        self.clock.advance(hours=2)
        self.e.stop()
        logged = self.rows()
        self.e.set_rate("Alpha", "200")
        self.assertEqual(self.rows(), logged)
        self.e.set_rate("Alpha", "")
        self.assertEqual(self.rows(), logged)
        s = self.e.summary("all")
        self.assertEqual(s["rows"][0]["amount"], 300.0)
        # a new session uses the new (cleared) rate
        self.e.select("Alpha")
        self.clock.advance(hours=1)
        self.e.stop()
        self.assertEqual(self.rows()[2][6:], ["", ""])
        self.assertEqual(self.rows()[1], logged[1])

    def test_running_session_keeps_start_rate_across_restart(self):
        self.e.set_rate("Alpha", "150")
        self.e.select("Alpha")
        with open(self.e.state_file) as f:
            self.assertEqual(json.load(f)["hourly_rate"], 150.0)
        self.e.set_rate("Alpha", "300")
        self.clock.advance(hours=1)
        e2 = TimerEngine(self.tmp, clock=self.clock)  # restart
        self.assertEqual(e2.active_task, "Alpha")
        self.assertEqual(e2.active_rate, 150.0)
        s = e2.summary("all")
        self.assertEqual(s["rows"][0]["amount"], 150.0)
        e2.stop()
        self.assertEqual(self.rows()[1][6:], ["150.00", "150.00"])
        # next session uses the new rate
        e2.select("Alpha")
        self.clock.advance(hours=1)
        e2.stop()
        self.assertEqual(self.rows()[2][6:], ["300.00", "300.00"])

    def test_unrated_running_session_stays_unrated(self):
        self.e.select("Alpha")
        self.e.set_rate("Alpha", "120")
        self.clock.advance(hours=1)
        e2 = TimerEngine(self.tmp, clock=self.clock)
        e2.stop()
        self.assertEqual(len(self.rows()[0]), 6)

    def test_old_six_column_log_loads(self):
        with open(self.e.log_file, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "task", "start_time", "end_time", "duration_minutes", "duration_hours"])
            w.writerow(["2026-12-22", "Alpha", "08:00:00", "09:00:00", "60.0", "1.00"])
            w.writerow(["2026-12-22", "Beta", "09:00:00", "09:30:00", "30.0", "0.50"])
        self.clock.t = datetime(2026, 12, 22, 12, 0)
        s = self.e.summary("today")
        self.assertEqual(len(s["rows"]), 2)
        self.assertFalse(s["has_rates"])
        self.e.set_rate("Beta", "80")
        s = self.e.summary("today")
        self.assertFalse(s["has_rates"])  # old sessions are not backfilled
        self.assertEqual(sum(r["seconds"] for r in s["rows"]), 5400.0)

    def test_rename_keeps_rate(self):
        from time_the_task.core import task_rename
        self.e.set_rate("Alpha", "175")
        tasks, ok, _ = task_rename(self.e.tasks, "Alpha", "Alpha Co")
        self.assertTrue(ok)
        self.e.rename_rate("Alpha", "Alpha Co")
        self.e.write_tasks(tasks)
        self.e.read_tasks()
        self.e.prune_rates()
        self.assertEqual(self.e.rate_for("Alpha Co"), 175.0)
        self.assertIsNone(self.e.rate_for("Alpha"))

    def test_remove_drops_current_rate_but_log_keeps_it(self):
        self.e.set_rate("Alpha", "150")
        self.e.select("Alpha")
        self.clock.advance(hours=1)
        self.e.stop()
        self.e.drop_rate("Alpha")
        self.e.write_tasks(["Beta"])
        self.assertIsNone(self.e.rate_for("Alpha"))
        self.assertEqual(self.rows()[1][6:], ["150.00", "150.00"])

    def test_choose_data_folder_copies_rates(self):
        self.assertIn("rates.json", DATA_FILES)
        self.e.set_rate("Alpha", "150")
        base = self.tmp
        new = os.path.join(self.tmp, "sync", "ttt")
        ok, msg = switch_data_dir(self.e, base, new)
        self.assertTrue(ok, msg)
        with open(os.path.join(new, "rates.json")) as f:
            self.assertEqual(json.load(f), {"Alpha": 150.0})
        self.assertEqual(self.e.rate_for("Alpha"), 150.0)


if __name__ == "__main__":
    unittest.main()
