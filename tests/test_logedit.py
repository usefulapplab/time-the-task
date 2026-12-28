import csv, os, shutil, tempfile, unittest
from datetime import datetime, date, timedelta

from time_the_task import logedit
from time_the_task.logedit import Log, LogChanged, resize_edge, snap_time, new_block_span, gap_at

D = date(2026, 12, 28)


def dt(h, m=0, s=0, day=28):
    return datetime(2026, 12, day, h, m, s)


HEADER = "date,task,start_time,end_time,duration_minutes,duration_hours\n"
SAMPLE = HEADER + (
    "2026-12-27,Alpha,09:00:00,10:00:00,60.0,1.00\n"
    "2026-12-28,Alpha,09:00:10,10:30:00,89.8,1.50\n"
    "2026-12-28,Beta,10:30:00,12:00:00,90.0,1.50\n"
    "2026-12-28,Gamma,13:00:00,14:00:00,60.0,1.00\n"
    "not,a,valid,row\n"
)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "time_log.csv")
        with open(self.path, "w") as f:
            f.write(SAMPLE)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def rows(self):
        with open(self.path, newline="") as f:
            return list(csv.reader(f))


class TestLog(Base):
    def test_day_entries_and_unparsed_kept(self):
        log = Log(self.path)
        self.assertEqual([e.task for e in log.day_entries(D)], ["Alpha", "Beta", "Gamma"])
        self.assertEqual(len(log.rows), 5)

    def test_shrink_bottom_leaves_gap_and_neighbour_stays(self):
        log = Log(self.path)
        a = log.day_entries(D)[0]
        self.assertTrue(resize_edge(log, a.index, "end", dt(10, 0)))
        log.save()
        rows = self.rows()
        self.assertEqual(rows[2][3], "10:00:00")
        self.assertEqual(rows[3][2], "10:30:00")  # Beta unchanged
        self.assertEqual(rows[2][4], "59.8")
        self.assertTrue(os.path.exists(self.path + ".bak"))
        with open(self.path + ".bak") as f:
            self.assertEqual(f.read(), SAMPLE)
        self.assertIn(["not", "a", "valid", "row"], rows)

    def test_grow_bottom_pushes_touching_neighbour(self):
        log = Log(self.path)
        a = log.day_entries(D)[0]
        self.assertTrue(resize_edge(log, a.index, "end", dt(10, 45)))
        ents = {e.task: e for e in log.day_entries(D)}
        self.assertEqual(ents["Alpha"].end, dt(10, 45))
        self.assertEqual(ents["Beta"].start, dt(10, 45))

    def test_grow_cannot_swallow_neighbour(self):
        log = Log(self.path)
        a = log.day_entries(D)[0]
        resize_edge(log, a.index, "end", dt(11, 59, 50))
        ents = {e.task: e for e in log.day_entries(D)}
        self.assertEqual(ents["Beta"].end - ents["Beta"].start, timedelta(seconds=60))
        self.assertEqual(ents["Alpha"].end, ents["Beta"].start)

    def test_grow_top_pushes_previous(self):
        log = Log(self.path)
        b = log.day_entries(D)[1]
        resize_edge(log, b.index, "start", dt(10, 15))
        ents = {e.task: e for e in log.day_entries(D)}
        self.assertEqual(ents["Alpha"].end, dt(10, 15))
        self.assertEqual(ents["Beta"].start, dt(10, 15))

    def test_shrink_top_leaves_gap(self):
        log = Log(self.path)
        b = log.day_entries(D)[1]
        resize_edge(log, b.index, "start", dt(10, 45))
        ents = {e.task: e for e in log.day_entries(D)}
        self.assertEqual(ents["Alpha"].end, dt(10, 30))
        self.assertEqual(ents["Beta"].start, dt(10, 45))

    def test_cannot_invert(self):
        log = Log(self.path)
        g = log.day_entries(D)[2]
        resize_edge(log, g.index, "end", dt(12, 0))
        e = log.find(g.index)
        self.assertGreaterEqual((e.end - e.start).total_seconds(), 60)

    def test_snap(self):
        self.assertEqual(snap_time(dt(10, 7)), dt(10, 5))
        self.assertEqual(snap_time(dt(10, 8)), dt(10, 10))

    def test_add_in_gap_fills_between_blocks(self):
        log = Log(self.path)
        a = log.day_entries(D)[0]
        resize_edge(log, a.index, "end", dt(10, 0))
        span = new_block_span(log, D, dt(10, 12))
        self.assertEqual(span, (dt(10, 0), dt(10, 30)))
        log.add("Delta", *span)
        log.save()
        from time_the_task.core import read_sessions
        ss = [s for s in read_sessions(self.path) if s.start.date() == D]
        self.assertEqual(sorted(s.task for s in ss), ["Alpha", "Beta", "Delta", "Gamma"])

    def test_add_in_open_gap_default_length(self):
        log = Log(self.path)
        span = new_block_span(log, D, dt(15, 2))
        self.assertEqual(span, (dt(15, 0), dt(15, 30)))
        self.assertIsNone(gap_at(log, D, dt(9, 30)))

    def test_blank_task_allowed(self):
        log = Log(self.path)
        log.add("", dt(16), dt(16, 30))
        log.save()
        self.assertEqual(self.rows()[-1][1], "")
        from time_the_task.core import read_sessions
        self.assertEqual(len(read_sessions(self.path)), 5)

    def test_split_and_delete(self):
        log = Log(self.path)
        b = log.day_entries(D)[1]
        n = log.split(b.index, dt(11, 0))
        self.assertIsNotNone(n)
        log.save()
        log = Log(self.path)
        betas = [e for e in log.day_entries(D) if e.task == "Beta"]
        self.assertEqual([(e.start, e.end) for e in betas], [(dt(10, 30), dt(11, 0)), (dt(11, 0), dt(12, 0))])
        log.delete(betas[0].index)
        log.save()
        self.assertEqual(len([e for e in Log(self.path).day_entries(D) if e.task == "Beta"]), 1)

    def test_change_task_and_edit_times_updates_summary(self):
        from time_the_task.core import TimerEngine
        log = Log(self.path)
        g = log.day_entries(D)[2]
        log.set_task(g.index, "Alpha")
        log.set_times(g.index, dt(13), dt(15))
        log.save()
        eng = TimerEngine(self.dir, clock=lambda: dt(18), use_prefs=False)
        res = eng.summary("today")
        by = {r["task"]: r["seconds"] for r in res["rows"]}
        self.assertAlmostEqual(by["Alpha"], (89 + 50/60 + 120) * 60, delta=1)
        self.assertNotIn("Gamma", by)

    def test_refuses_to_overwrite_changed_file(self):
        log = Log(self.path)
        with open(self.path, "a") as f:
            f.write("2026-12-28,New,15:00:00,15:10:00,10.0,0.17\n")
        with self.assertRaises(LogChanged):
            log.save()
        self.assertIn("New", open(self.path).read())

    def test_rates_amount_recomputed(self):
        with open(self.path, "w") as f:
            f.write("date,task,start_time,end_time,duration_minutes,duration_hours,hourly_rate,amount\n"
                    "2026-12-28,Alpha,09:00:00,10:00:00,60.0,1.00,100.00,100.00\n")
        log = Log(self.path)
        log.set_times(0, dt(9), dt(9, 30))
        log.save()
        self.assertEqual(self.rows()[1][7], "50.00")

    def test_midnight_crossing_visible_both_days(self):
        with open(self.path, "w") as f:
            f.write(HEADER + "2026-12-27,Night,23:30:00,00:30:00,60.0,1.00\n")
        log = Log(self.path)
        self.assertEqual(len(log.day_entries(date(2026, 12, 27))), 1)
        self.assertEqual(len(log.day_entries(D)), 1)
        e = log.day_entries(D)[0]
        self.assertEqual(e.end, dt(0, 30))


if __name__ == "__main__":
    unittest.main()
