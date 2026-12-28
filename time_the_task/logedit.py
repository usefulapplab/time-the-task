"""Time the Task - editing past time-log entries (no GTK imports, easy to test).

The day timeline editor reads time_log.csv into rows, changes one or more
rows, and writes the whole file back safely: the previous file is copied to
time_log.csv.bak, then the new content goes to a temp file that is renamed
over the log. Rows the app cannot parse are kept exactly as they were.
Optional trailing columns (hourly_rate, amount, QuickBooks) are preserved;
the amount is recomputed when a rated entry's duration changes.
"""
import csv
import io
import os
import shutil
from datetime import datetime, timedelta

from .core import CSV_HEADER, _clean_billable, _num_or_none, atomic_write, session_amount

SNAP_MINUTES = 5
MIN_SECONDS = 60  # a drag never shrinks a block below one minute


class LogChanged(Exception):
    """The log on disk no longer matches what the editor loaded."""


def _parse_row(r):
    """Return (start, end) datetimes for a CSV dict row, or None."""
    try:
        d = datetime.strptime(r["date"], "%Y-%m-%d")
        s = datetime.combine(d.date(), datetime.strptime(r["start_time"], "%H:%M:%S").time())
        e = datetime.combine(d.date(), datetime.strptime(r["end_time"], "%H:%M:%S").time())
        if e < s:
            e += timedelta(days=1)
    except Exception:
        return None
    if r.get("task") is None:
        return None
    return s, e


class Entry:
    """One log row. index is its position in Log.rows; parsed is False for
    rows that cannot be read as a session (they are preserved, not shown)."""

    def __init__(self, index, cells, header):
        self.index = index
        self.cells = list(cells)
        self.header = header
        d = {h: (cells[i] if i < len(cells) else "") for i, h in enumerate(header)}
        p = _parse_row(d)
        self.parsed = p is not None
        self.task = d.get("task") or ""
        self.start, self.end = p if p else (None, None)

    def get(self, col):
        if col not in self.header:
            return ""
        i = self.header.index(col)
        return self.cells[i] if i < len(self.cells) else ""

    def set(self, col, value):
        if col not in self.header:
            return
        i = self.header.index(col)
        while len(self.cells) <= i:
            self.cells.append("")
        self.cells[i] = value

    @property
    def seconds(self):
        return max(0.0, (self.end - self.start).total_seconds()) if self.parsed else 0.0


class Log:
    def __init__(self, path):
        self.path = path
        self.reload()

    def reload(self):
        try:
            with open(self.path, "rb") as f:
                self.raw = f.read()
        except FileNotFoundError:
            self.raw = None
        text = (self.raw or b"").decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text, newline="")))
        if rows and rows[0][:len(CSV_HEADER)] == CSV_HEADER:
            self.header = rows[0]
            self.rows = rows[1:]
        elif rows and not any(rows[0]):
            self.header, self.rows = list(CSV_HEADER), rows[1:]
        elif rows:
            # No header line: keep every line as data.
            self.header, self.rows = list(CSV_HEADER), rows
        else:
            self.header, self.rows = list(CSV_HEADER), []
        self.entries = [Entry(i, r, self.header) for i, r in enumerate(self.rows)]

    # ------------------------------------------------------------ queries
    def parsed(self):
        return [e for e in self.entries if e.parsed]

    def day_entries(self, day):
        """Parsed entries overlapping the calendar day, sorted by start."""
        lo = datetime.combine(day, datetime.min.time())
        hi = lo + timedelta(days=1)
        out = [e for e in self.parsed()
               if (e.start < hi and e.end > lo) or (e.start == e.end and lo <= e.start < hi)]
        out.sort(key=lambda e: (e.start, e.end))
        return out

    def find(self, index):
        return self.entries[index] if 0 <= index < len(self.entries) else None

    # ------------------------------------------------------------ changes (in memory)
    def _ensure_col(self, col):
        if col not in self.header:
            self.header = self.header + [col]
            for r in self.rows:
                r.append("")
            for e in self.entries:
                e.header = self.header
                e.cells = self.rows[e.index]

    def _write_times(self, e, start, end):
        secs = max(0.0, (end - start).total_seconds())
        e.set("date", start.strftime("%Y-%m-%d"))
        e.set("start_time", start.strftime("%H:%M:%S"))
        e.set("end_time", end.strftime("%H:%M:%S"))
        e.set("duration_minutes", f"{secs / 60:.1f}")
        e.set("duration_hours", f"{secs / 3600:.2f}")
        rate = _num_or_none(e.get("hourly_rate")) if "hourly_rate" in self.header else None
        if rate is not None:
            e.set("amount", f"{session_amount(secs, rate):.2f}")
        e.start, e.end = start, end
        self.rows[e.index] = e.cells

    def set_times(self, index, start=None, end=None):
        e = self.find(index)
        if e is None or not e.parsed:
            return False
        start = e.start if start is None else start.replace(microsecond=0)
        end = e.end if end is None else end.replace(microsecond=0)
        if end < start:
            return False
        self._write_times(e, start, end)
        return True

    def set_task(self, index, task, rate=None, qb=None):
        """Change an entry's task. rate/qb are the new task's current optional
        hourly rate and QuickBooks details (None = leave those columns)."""
        e = self.find(index)
        if e is None:
            return False
        task = " ".join((task or "").split())
        e.set("task", task)
        e.task = task
        if rate is not None or "hourly_rate" in self.header:
            if rate is not None:
                self._ensure_col("hourly_rate")
                self._ensure_col("amount")
            if "hourly_rate" in self.header:
                e.set("hourly_rate", "" if rate is None else f"{rate:.2f}")
                e.set("amount", "" if rate is None else f"{session_amount(e.seconds, rate):.2f}")
        if qb is not None and any((qb.get(k) or "").strip() for k in ("customer", "service", "billable")):
            for c in ("qb_customer", "qb_service", "qb_billable"):
                self._ensure_col(c)
        if qb is not None and "qb_customer" in self.header:
            e.set("qb_customer", (qb.get("customer") or "").strip())
            e.set("qb_service", (qb.get("service") or "").strip())
            e.set("qb_billable", _clean_billable(qb.get("billable")))
        self.rows[e.index] = e.cells
        return True

    def add(self, task, start, end, rate=None, qb=None):
        start, end = start.replace(microsecond=0), end.replace(microsecond=0)
        if end < start:
            return None
        cells = [""] * len(self.header)
        self.rows.append(cells)
        e = Entry(len(self.rows) - 1, cells, self.header)
        e.parsed = True
        self.entries.append(e)
        self._write_times(e, start, end)
        self.set_task(e.index, task, rate=rate, qb=qb if qb is not None else {})
        return e.index

    def delete(self, index):
        if not (0 <= index < len(self.rows)):
            return False
        del self.rows[index]
        self.entries = [Entry(i, r, self.header) for i, r in enumerate(self.rows)]
        return True

    def split(self, index, at):
        """Split an entry into two back-to-back entries at time 'at'.
        Returns the index of the new (second) entry, or None."""
        e = self.find(index)
        if e is None or not e.parsed or not (e.start < at < e.end):
            return None
        end = e.end
        rate = _num_or_none(e.get("hourly_rate")) if "hourly_rate" in self.header else None
        qb = {"customer": e.get("qb_customer"), "service": e.get("qb_service"),
              "billable": e.get("qb_billable")}
        task = e.task
        self._write_times(e, e.start, at)
        return self.add(task, at, end, rate=rate, qb=qb)

    # ------------------------------------------------------------ saving
    def save(self):
        """Write the log back safely. Returns True, or raises LogChanged if the
        file on disk changed since it was loaded (e.g. a task was just logged)."""
        try:
            with open(self.path, "rb") as f:
                cur = f.read()
        except FileNotFoundError:
            cur = None
        if cur != self.raw:
            raise LogChanged()
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(self.header)
        w.writerows(self.rows)
        if cur is not None:
            shutil.copy2(self.path, self.path + ".bak")
        atomic_write(self.path, buf.getvalue())
        self.reload()
        return True


# ---------------------------------------------------------------- drag rules
def snap_time(t, day_lo=None, minutes=SNAP_MINUTES):
    """Nearest multiple of 'minutes' (relative to midnight of day_lo)."""
    base = day_lo or t.replace(hour=0, minute=0, second=0, microsecond=0)
    step = minutes * 60
    secs = (t - base).total_seconds()
    return base + timedelta(seconds=round(secs / step) * step)


def resize_edge(log, index, edge, new_time, day=None):
    """Drag the top ('start') or bottom ('end') edge of an entry to new_time.

    - Shrinking (edge moves into its own block) leaves a gap: the neighbour
      stays where it is, so a new block can be inserted in the freed space.
    - Growing into a gap just extends the block.
    - Growing into a neighbouring block pushes that neighbour's touching edge
      along, so no overlap is created.
    - A block (or a pushed neighbour) never shrinks below MIN_SECONDS.
    Returns True if anything changed."""
    e = log.find(index)
    if e is None or not e.parsed:
        return False
    new_time = new_time.replace(microsecond=0)
    others = [o for o in log.parsed() if o.index != index]
    changed = False
    if edge == "end":
        old = e.end
        if new_time == old:
            return False
        lo_limit = e.start + timedelta(seconds=min(MIN_SECONDS, max(0, (old - e.start).total_seconds())))
        if new_time < lo_limit:
            new_time = lo_limit
        if new_time > old:
            # neighbours that begin at/after the old end and are reached by the new end
            nxt = [o for o in others if o.start >= old and o.start < new_time and o.end > o.start]
            for o in sorted(nxt, key=lambda o: o.start):
                limit = o.end - timedelta(seconds=MIN_SECONDS)
                if new_time > limit:
                    new_time = limit
            if new_time <= old:
                return False
            for o in nxt:
                if o.start < new_time:
                    log.set_times(o.index, start=new_time)
                    changed = True
        if new_time != old:
            log.set_times(index, end=new_time)
            changed = True
    elif edge == "start":
        old = e.start
        if new_time == old:
            return False
        hi_limit = e.end - timedelta(seconds=min(MIN_SECONDS, max(0, (e.end - old).total_seconds())))
        if new_time > hi_limit:
            new_time = hi_limit
        if new_time < old:
            prv = [o for o in others if o.end <= old and o.end > new_time and o.end > o.start]
            for o in sorted(prv, key=lambda o: o.end, reverse=True):
                limit = o.start + timedelta(seconds=MIN_SECONDS)
                if new_time < limit:
                    new_time = limit
            if new_time >= old:
                return False
            for o in prv:
                if o.end > new_time:
                    log.set_times(o.index, end=new_time)
                    changed = True
        if new_time != old:
            log.set_times(index, start=new_time)
            changed = True
    return changed


def gap_at(log, day, t):
    """The free gap containing time t on the given day, as (start, end), or
    None if t falls inside an entry. Gaps are bounded by the neighbouring
    entries, or by midnight / the end of the day."""
    lo = datetime.combine(day, datetime.min.time())
    hi = lo + timedelta(days=1)
    ents = log.day_entries(day)
    for e in ents:
        if e.start <= t < e.end:
            return None
    start = lo
    end = hi
    for e in ents:
        if e.end <= t and e.end > start:
            start = e.end
        if e.start > t and e.start < end:
            end = e.start
    if end <= start:
        return None
    return start, end


def new_block_span(log, day, t, default_minutes=30):
    """Where a new block goes when the user clicks at time t in a gap.
    Between two entries (gap bounded by entries on both sides) it fills the
    gap; otherwise it is a default_minutes block starting at the click
    (snapped), kept inside the gap."""
    gap = gap_at(log, day, t)
    if gap is None:
        return None
    gs, ge = gap
    lo = datetime.combine(day, datetime.min.time())
    hi = lo + timedelta(days=1)
    bounded_before = any(e.end == gs for e in log.day_entries(day))
    bounded_after = any(e.start == ge for e in log.day_entries(day))
    if bounded_before and bounded_after:
        return gs, ge
    s = snap_time(t, lo)
    if s < gs:
        s = gs
    e = s + timedelta(minutes=default_minutes)
    if e > ge:
        e = ge
        if e - s < timedelta(minutes=SNAP_MINUTES):
            s = max(gs, e - timedelta(minutes=default_minutes))
    if e <= s:
        return None
    return s, e
