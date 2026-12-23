"""Tests for the optional QuickBooks export."""
import csv
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from time_the_task.core import (TimerEngine, DATA_FILES, QB_HEADER, task_rename,  # noqa: E402
                                switch_data_dir, qb_name)
from time_the_task import xlsx  # noqa: E402

T0 = datetime(2026, 12, 22, 10, 0, 0)


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, **kw):
        self.t += timedelta(**kw)


class QBBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ttt-qb-")
        self.clock = Clock()
        self.e = TimerEngine(self.tmp, clock=self.clock)
        self.e.write_tasks(["Alpha", "Beta"])
        self.dl = os.path.join(self.tmp, "Downloads")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def log_rows(self):
        with open(self.e.log_file, newline="", encoding="utf-8") as f:
            return list(csv.reader(f))

    def csv_rows(self, path):
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.reader(f))

    def work(self, task, **kw):
        self.e.select(task)
        self.clock.advance(**kw)
        self.e.stop()


class TestQuickBooks(QBBase):
    def test_all_blank_still_exports_blank_cells(self):
        self.work("Alpha", hours=1, minutes=30)
        self.work("Beta", minutes=15)
        path = self.e.export_quickbooks("all", directory=self.dl)
        rows = self.csv_rows(path)
        self.assertEqual(rows[0], ["Date", "Name", "Customer", "Service", "Hours", "Billable",
                                   "Hourly Rate", "Description"])
        self.assertEqual(rows[1], ["12/22/2026", "", "", "", "1.50", "", "", "Alpha"])
        self.assertEqual(rows[2], ["12/22/2026", "", "", "", "0.25", "", "", "Beta"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "quickbooks.json")))
        self.assertEqual(self.log_rows()[0], ["date", "task", "start_time", "end_time",
                                              "duration_minutes", "duration_hours"])

    def test_no_sessions_writes_header_only(self):
        path = self.e.export_quickbooks("today", directory=self.dl)
        self.assertEqual(self.csv_rows(path), [QB_HEADER])

    def test_filled_values_written(self):
        self.e.set_qb("Alpha", customer="Acme Co", service="Consulting", billable="yes")
        self.e.set_qb("Beta", billable="no")
        from time_the_task.core import save_qb_name
        save_qb_name(self.tmp, "Jane Doe")
        self.assertEqual(qb_name(self.tmp), "Jane Doe")
        self.e.set_rate("Alpha", "150")
        self.work("Alpha", hours=2)
        self.work("Beta", hours=1)
        rows = self.csv_rows(self.e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(rows[1], ["12/22/2026", "Jane Doe", "Acme Co", "Consulting", "2.00", "Yes", "150.00", "Alpha"])
        self.assertEqual(rows[2], ["12/22/2026", "Jane Doe", "", "", "1.00", "No", "", "Beta"])

    def test_rate_does_not_imply_billable(self):
        self.e.set_rate("Alpha", "100")
        self.work("Alpha", hours=1)
        rows = self.csv_rows(self.e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(rows[1][5], "")
        self.assertEqual(rows[1][6], "100.00")

    def test_later_edits_do_not_change_logged_sessions(self):
        self.e.set_qb("Alpha", customer="Acme", service="Audit", billable="yes")
        self.e.select("Alpha")
        self.e.set_qb("Alpha", customer="Other", billable="no")  # changed while running
        e2 = TimerEngine(self.tmp, clock=self.clock)  # restart keeps start details
        self.clock.advance(hours=1)
        e2.stop()
        self.e = e2
        self.e.set_qb("Alpha", customer="Third", service="", billable="")
        rows = self.csv_rows(self.e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(rows[1][2:4], ["Acme", "Audit"])
        self.assertEqual(rows[1][5], "Yes")

    def test_range_filters_sessions(self):
        self.work("Alpha", hours=1)
        self.clock.advance(days=2)
        self.work("Beta", hours=1)
        rows = self.csv_rows(self.e.export_quickbooks("today", directory=self.dl))
        self.assertEqual([r[7] for r in rows[1:]], ["Beta"])
        rows = self.csv_rows(self.e.export_quickbooks("all", directory=self.dl))
        self.assertEqual([r[7] for r in rows[1:]], ["Alpha", "Beta"])

    def test_running_session_not_exported(self):
        self.work("Alpha", hours=1)
        self.e.select("Beta")
        rows = self.csv_rows(self.e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(len(rows), 2)

    def test_rename_carries_details_and_remove_drops(self):
        self.e.set_qb("Alpha", customer="Acme", service="Tax")
        tasks, ok, _ = task_rename(self.e.tasks, "Alpha", "Alpha LLC")
        self.assertTrue(ok)
        self.e.rename_rate("Alpha", "Alpha LLC")
        self.e.write_tasks(tasks)
        self.e.read_tasks()
        self.e.prune_rates()
        self.assertEqual(self.e.qb_for("Alpha LLC")["customer"], "Acme")
        self.e.drop_rate("Alpha LLC")
        self.e.write_tasks(["Beta"])
        self.e.read_tasks()
        self.e.prune_rates()
        self.assertEqual(self.e.qb_for("Alpha LLC"), {"customer": "", "service": "", "billable": ""})

    def test_choose_data_folder_copies_details(self):
        self.assertIn("quickbooks.json", DATA_FILES)
        self.e.set_qb("Alpha", customer="Acme")
        new = os.path.join(self.tmp, "sync")
        ok, msg = switch_data_dir(self.e, self.tmp, new)
        self.assertTrue(ok, msg)
        with open(os.path.join(new, "quickbooks.json")) as f:
            self.assertEqual(json.load(f)["Alpha"]["customer"], "Acme")

    def test_old_data_still_loads(self):
        with open(self.e.log_file, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "task", "start_time", "end_time", "duration_minutes", "duration_hours"])
            w.writerow(["2026-12-22", "Alpha", "08:00:00", "09:00:00", "60.0", "1.00"])
        with open(self.e.state_file, "w") as f:
            json.dump({"task": "Beta", "start_iso": "2026-12-22T09:30:00"}, f)
        e = TimerEngine(self.tmp, clock=Clock(datetime(2026, 12, 22, 12, 0)))
        self.assertIsNone(e.active_task)  # leftover running session is logged, starts idle
        self.assertEqual(e.active_qb, {})
        self.assertEqual(self.log_rows()[-1][1], "Beta")
        rows = self.csv_rows(e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(rows[1], ["12/22/2026", "", "", "", "1.00", "", "", "Alpha"])
        # rate columns from 1.0.3 logs also load, and qb columns are appended after them
        e.stop()
        e.set_qb("Alpha", customer="Acme")
        e.set_rate("Alpha", "50")
        e.select("Alpha")
        e.clock.t += timedelta(hours=1)
        e.stop()
        hdr = self.log_rows()[0]
        self.assertEqual(hdr[6:], ["hourly_rate", "amount", "qb_customer", "qb_service", "qb_billable"])
        rows = self.csv_rows(e.export_quickbooks("all", directory=self.dl))
        self.assertEqual(rows[1][2], "")
        self.assertEqual(rows[-1][2], "Acme")
        self.assertEqual(rows[-1][6], "50.00")

    def test_xlsx_export_unchanged(self):
        self.e.set_qb("Alpha", customer="Acme", billable="yes")
        self.work("Alpha", hours=1)
        s = self.e.summary("all")
        path = xlsx.export_summary(s, "All Time", directory=self.dl, when=datetime(2026, 12, 22, 14, 0, 0))
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        with zipfile.ZipFile(path) as z:
            s1 = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
            hdr = ["".join(c.itertext()) for c in s1.findall(".//m:row", ns)[0]]
            self.assertEqual(hdr, ["Task", "Total Hours", "Total Minutes", "Formatted Time", "Sessions", "Share %"])
            s2 = ET.fromstring(z.read("xl/worksheets/sheet2.xml"))
            hdr2 = ["".join(c.itertext()) for c in s2.findall(".//m:row", ns)[0]]
            self.assertEqual(hdr2, ["Date", "Task", "Start", "End", "Duration Minutes", "Formatted Duration"])


if __name__ == "__main__":
    unittest.main()
