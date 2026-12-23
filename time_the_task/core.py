"""Time the Task - core logic (no GTK imports, so it is easy to test).

Wall-clock timing: elapsed time is always computed from the saved start
timestamp, never from tick counters. The running timer is stopped and logged
when the computer shuts down, reboots, logs out, or goes to sleep / suspend
(including closing the lid), because the person is then not working on the
task. Sleep is detected without special permissions by comparing wall-clock
time with time.monotonic(), which pauses while the machine is asleep; the
session is logged as ending just before the sleep began. state.json holds the
running timer and is written on every click, plus a last_seen heartbeat while
a task runs. Time the Task never auto-resumes on startup: an unfinished
session left in state.json by an abrupt shutdown, power loss or crash is
logged up to its last_seen heartbeat (or its start if none was recorded) and
the timer starts idle.
"""
import csv
import fcntl
import json
import os
import re
import tempfile
from datetime import datetime, timedelta

APP_ID = "time-the-task"
APP_NAME = "Time the Task"
CSV_HEADER = ["date", "task", "start_time", "end_time", "duration_minutes", "duration_hours"]
TICK_SECONDS = 15
LABEL_MAX = 18

RANGES = [("today", "Today"), ("week", "This Week"), ("month", "This Month"), ("all", "All Time")]


# ---------------------------------------------------------------- paths
def data_dir(environ=None):
    """Per-user data folder. Inside a snap: $SNAP_USER_DATA; otherwise
    $XDG_DATA_HOME/time-the-task (default ~/.local/share/time-the-task)."""
    env = os.environ if environ is None else environ
    snap = env.get("SNAP_USER_DATA")
    if snap:
        return snap
    xdg = env.get("XDG_DATA_HOME")
    if not xdg or not os.path.isabs(xdg):
        xdg = os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(xdg, APP_ID)


def real_home(environ=None):
    """The user's real home folder (a snap may set HOME elsewhere)."""
    env = os.environ if environ is None else environ
    return env.get("SNAP_REAL_HOME") or os.path.expanduser("~")


def downloads_dir(environ=None, runner=None):
    """User's default Downloads folder: xdg-user-dir DOWNLOAD, else ~/Downloads."""
    import subprocess
    env = os.environ if environ is None else environ
    path = ""
    try:
        run = runner or subprocess.run
        out = run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5)
        path = (out.stdout or "").strip()
    except Exception:
        path = ""
    home = real_home(env)
    if not path or not os.path.isabs(path) or os.path.realpath(path) == os.path.realpath(home):
        path = os.path.join(home, "Downloads")
    return path


def autostart_file(environ=None):
    """Desktop file that starts the app at login. Inside a snap this is
    $SNAP_USER_DATA/.config/autostart, which snapd's autostart helper reads
    when meta/snap.yaml declares `autostart:`. A strict snap cannot write to
    the real ~/.config/autostart."""
    env = os.environ if environ is None else environ
    if env.get("SNAP"):
        base = env.get("SNAP_USER_DATA") or os.path.expanduser("~")
        cfg = os.path.join(base, ".config")
    else:
        cfg = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        if not os.path.isabs(cfg):
            cfg = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(cfg, "autostart", f"{APP_ID}.desktop")


def launch_command(environ=None):
    env = os.environ if environ is None else environ
    if env.get("SNAP"):
        return f"/snap/bin/{APP_ID}"
    for cand in (f"/usr/bin/{APP_ID}", f"/usr/local/bin/{APP_ID}"):
        if os.path.exists(cand):
            return cand
    launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", APP_ID)
    if os.path.exists(launcher):
        return launcher  # running from a source checkout
    return APP_ID


def icon_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    for cand in (
        os.environ.get("TIME_THE_TASK_ICON_DIR"),
        os.path.join(os.environ["SNAP"], "usr", "share", APP_ID, "icons") if os.environ.get("SNAP") else None,
        os.path.join(os.path.dirname(here), "icons"),
        f"/usr/share/{APP_ID}/icons",
        f"/usr/local/share/{APP_ID}/icons",
    ):
        if cand and os.path.isdir(cand):
            return cand
    return os.path.join(os.path.dirname(here), "icons")


# ---------------------------------------------------------------- helpers
def now():
    return datetime.now()


def fmt_dur(seconds):
    m = int(max(0, seconds) // 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def trunc(name, n=LABEL_MAX):
    name = name.strip()
    return name if len(name) <= n else name[: n - 1].rstrip() + "\u2026"


# ---------------------------------------------------------------- optional hourly rates (US dollars)
RATES_FILE = "rates.json"
RATE_COLUMNS = ["hourly_rate", "amount"]
_RATE_RE = re.compile(r"^\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?$|^\$\s*\.(\d{1,2})$|^\.(\d{1,2})$")


def parse_rate(text):
    """Parse an optional $/hour entry. Returns (rate, ok, message).

    Blank -> (None, True, "") meaning no rate. Accepts 150, 150.00, $150,
    $ 150, 1,250.50. Rejects negatives and anything else."""
    t = "" if text is None else str(text).strip()
    if not t:
        return None, True, ""
    m = _RATE_RE.match(t)
    if not m:
        if t.lstrip("$").strip().startswith("-"):
            return None, False, "The hourly rate cannot be negative."
        return None, False, "Enter the hourly rate as a number, e.g. 150 or 150.00, or leave it blank."
    whole = (m.group(1) or "0").replace(",", "")
    frac = m.group(2) or m.group(3) or m.group(4) or "0"
    value = round(int(whole) + int(frac.ljust(2, "0")) / 100.0, 2)
    if value > 1_000_000:
        return None, False, "That hourly rate is too large."
    return value, True, ""


def fmt_rate(rate):
    """Display a rate in the Manage Tasks column: blank when none."""
    return "" if rate is None else f"${rate:,.2f}"


def fmt_money(amount):
    return "" if amount is None else f"${amount:,.2f}"


def session_amount(seconds, rate):
    """Dollar amount for a session: hours * rate, rounded to cents."""
    if rate is None:
        return None
    return round(max(0.0, seconds) / 3600.0 * rate, 2)


def load_rates(path):
    """Current per-task rates {task: float}. Missing/corrupt file -> {}."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if isinstance(k, str) and v >= 0 and v == v:
            out[k] = round(v, 2)
    return out


def save_rates(path, rates):
    rates = {k: round(float(v), 2) for k, v in rates.items() if v is not None}
    if not rates and not os.path.exists(path):
        return  # never create rates.json for people who do not use rates
    atomic_write(path, json.dumps(rates, indent=2, sort_keys=True) + "\n")


def parse_iso(s):
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def atomic_write(path, text):
    d = os.path.dirname(path) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- tasks list
def clean_name(name):
    return " ".join((name or "").split())


def parse_tasks(text):
    seen, tasks = set(), []
    for line in text.splitlines():
        t = line.strip()
        if t and not t.startswith("#") and t not in seen:
            seen.add(t)
            tasks.append(t)
    return tasks


def load_tasks(path):
    try:
        with open(path, encoding="utf-8") as f:
            return parse_tasks(f.read())
    except FileNotFoundError:
        return []


def save_tasks(path, tasks):
    tasks = parse_tasks("\n".join(tasks))
    atomic_write(path, "".join(t + "\n" for t in tasks))
    return tasks


def _find(tasks, name):
    try:
        return list(tasks).index(name)
    except ValueError:
        return -1


def task_add(tasks, name):
    """Return (new_list, ok, message)."""
    name = clean_name(name)
    tasks = list(tasks)
    if not name:
        return tasks, False, "Type a task name first."
    if name.startswith("#"):
        return tasks, False, "Task names cannot start with '#'."
    if name in tasks:
        return tasks, False, f"'{name}' is already in your list."
    tasks.append(name)
    return tasks, True, f"Added '{name}'."


def task_remove(tasks, name):
    tasks = list(tasks)
    i = _find(tasks, name)
    if i < 0:
        return tasks, False, "Select a task to remove."
    del tasks[i]
    return tasks, True, f"Removed '{name}'."


def task_move(tasks, name, delta):
    tasks = list(tasks)
    i = _find(tasks, name)
    j = i + delta
    if i < 0 or j < 0 or j >= len(tasks):
        return tasks, False
    tasks[i], tasks[j] = tasks[j], tasks[i]
    return tasks, True


def task_reorder(tasks, name, new_index):
    """Move task to new_index (as used by drag-and-drop)."""
    tasks = list(tasks)
    i = _find(tasks, name)
    if i < 0:
        return tasks, False
    new_index = max(0, min(int(new_index), len(tasks) - 1))
    if new_index == i:
        return tasks, False
    tasks.pop(i)
    tasks.insert(new_index, name)
    return tasks, True


def task_rename(tasks, old, new):
    tasks = list(tasks)
    new = clean_name(new)
    i = _find(tasks, old)
    if i < 0:
        return tasks, False, "Select a task to rename."
    if not new:
        return tasks, False, "Task names cannot be blank."
    if new.startswith("#"):
        return tasks, False, "Task names cannot start with '#'."
    if new == old:
        return tasks, False, ""
    if new in tasks:
        return tasks, False, f"'{new}' is already in your list."
    tasks[i] = new
    return tasks, True, f"Renamed '{old}' to '{new}'."


# ---------------------------------------------------------------- optional QuickBooks details
QB_FILE = "quickbooks.json"
QB_COLUMNS = ["qb_customer", "qb_service", "qb_billable"]
QB_NAME_PREF = "quickbooks_name"
QB_HEADER = ["Date", "Name", "Customer", "Service", "Hours", "Billable", "Hourly Rate", "Description"]
QB_BILLABLE_CHOICES = (("", ""), ("yes", "Yes"), ("no", "No"))


def _clean_billable(v):
    v = "" if v is None else str(v).strip().lower()
    return v if v in ("yes", "no") else ""


def load_qb(path):
    """Optional per-task QuickBooks details {task: {customer, service, billable}}.
    Missing/corrupt file -> {}."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        d = {"customer": str(v.get("customer") or "").strip(),
             "service": str(v.get("service") or "").strip(),
             "billable": _clean_billable(v.get("billable"))}
        if any(d.values()):
            out[k] = d
    return out


def save_qb(path, details):
    clean = {}
    for k, v in details.items():
        d = {f: str(v.get(f) or "").strip() for f in ("customer", "service")}
        d["billable"] = _clean_billable(v.get("billable"))
        if any(d.values()):
            clean[k] = d
    if not clean and not os.path.exists(path):
        return  # never create the file for people who do not use it
    atomic_write(path, json.dumps(clean, indent=2, sort_keys=True) + "\n")


def qb_name(base_dir):
    """Optional person name for the QuickBooks export ('' if blank)."""
    v = load_prefs(base_dir).get(QB_NAME_PREF)
    return v.strip() if isinstance(v, str) else ""


def save_qb_name(base_dir, name):
    prefs = load_prefs(base_dir)
    name = (name or "").strip()
    if name:
        prefs[QB_NAME_PREF] = name
    else:
        prefs.pop(QB_NAME_PREF, None)
    save_prefs(base_dir, prefs)


def quickbooks_rows(sessions, name=""):
    """Rows for the QuickBooks CSV: header + one row per logged session.

    Every field is optional; blank values are written as blank cells."""
    rows = [list(QB_HEADER)]
    for s in sessions:
        if s.live:
            continue
        secs = max(0.0, (s.end - s.start).total_seconds())
        bill = _clean_billable(getattr(s, "qb_billable", ""))
        rows.append([
            s.start.strftime("%m/%d/%Y"),
            name or "",
            getattr(s, "qb_customer", "") or "",
            getattr(s, "qb_service", "") or "",
            f"{secs / 3600:.2f}",
            {"yes": "Yes", "no": "No"}.get(bill, ""),
            "" if s.rate is None else f"{s.rate:.2f}",
            getattr(s, "qb_description", "") or s.task or "",
        ])
    return rows


def export_quickbooks(sessions, name="", directory=None, when=None):
    """Write the QuickBooks CSV to Downloads. Never refuses because a field is blank."""
    directory = directory or downloads_dir()
    os.makedirs(directory, exist_ok=True)
    when = when or datetime.now()
    base = f"{APP_ID}-quickbooks-{when.strftime('%Y-%m-%d-%H%M%S')}"
    path = os.path.join(directory, base + ".csv")
    i = 2
    while os.path.exists(path):
        path = os.path.join(directory, f"{base}-{i}.csv")
        i += 1
    import io
    buf = io.StringIO()
    csv.writer(buf).writerows(quickbooks_rows(sessions, name))
    atomic_write(path, "\ufeff" + buf.getvalue())  # BOM so Excel opens UTF-8 names correctly
    return path


# ---------------------------------------------------------------- log
class Session:
    __slots__ = ("task", "start", "end", "live", "rate", "amount",
                 "qb_customer", "qb_service", "qb_billable", "qb_description")

    def __init__(self, task, start, end, live=False, rate=None, amount=None,
                 qb_customer="", qb_service="", qb_billable="", qb_description=""):
        self.task, self.start, self.end, self.live = task, start, end, live
        self.rate, self.amount = rate, amount
        self.qb_customer, self.qb_service = qb_customer or "", qb_service or ""
        self.qb_billable, self.qb_description = qb_billable or "", qb_description or ""

    def copy_qb(self, other):
        self.qb_customer, self.qb_service = other.qb_customer, other.qb_service
        self.qb_billable, self.qb_description = other.qb_billable, other.qb_description
        return self


def _num_or_none(v):
    if v is None:
        return None
    v = str(v).strip().replace("$", "").replace(",", "")
    if not v:
        return None
    try:
        x = float(v)
    except ValueError:
        return None
    return x if x == x and x >= 0 else None


def read_sessions(log_path):
    out = []
    try:
        with open(log_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    name = r.get("task")
                    d = datetime.strptime(r["date"], "%Y-%m-%d")
                    s = datetime.combine(d.date(), datetime.strptime(r["start_time"], "%H:%M:%S").time())
                    e = datetime.combine(d.date(), datetime.strptime(r["end_time"], "%H:%M:%S").time())
                    if e < s:
                        e += timedelta(days=1)  # session crossed midnight
                except Exception:
                    continue
                if name is None:
                    continue
                rate = _num_or_none(r.get("hourly_rate"))
                amount = _num_or_none(r.get("amount"))
                if rate is not None and amount is None:
                    amount = session_amount((e - s).total_seconds(), rate)
                out.append(Session(name, s, e, rate=rate, amount=amount,
                                   qb_customer=(r.get("qb_customer") or "").strip(),
                                   qb_service=(r.get("qb_service") or "").strip(),
                                   qb_billable=_clean_billable(r.get("qb_billable")),
                                   qb_description=(r.get("qb_description") or "").strip()))
    except FileNotFoundError:
        pass
    return out


def range_bounds(key, t):
    """Return (start, end) datetimes for a range key, or (None, None) for all."""
    day0 = t.replace(hour=0, minute=0, second=0, microsecond=0)
    if key == "today":
        return day0, day0 + timedelta(days=1)
    if key == "week":
        start = day0 - timedelta(days=day0.weekday())  # weeks start Monday
        return start, start + timedelta(days=7)
    if key == "month":
        start = day0.replace(day=1)
        end = start.replace(year=start.year + 1, month=1) if start.month == 12 else start.replace(month=start.month + 1)
        return start, end
    return None, None


def _clip(s, lo, hi):
    a = s.start if lo is None else max(s.start, lo)
    b = s.end if hi is None else min(s.end, hi)
    return a, b


def summarize(sessions, key, t, active_task=None, active_start=None, task_order=None, active_rate=None,
              active_qb=None):
    """Aggregate time per task for a range.

    Returns dict: rows=[{task, seconds, sessions, share}], total_seconds, sessions(list clipped).
    The running session (if any) is included up to time t.
    """
    lo, hi = range_bounds(key, t)
    all_s = list(sessions)
    if active_task and active_start:
        live_end = max(t, active_start)
        live = Session(active_task, active_start, live_end, live=True, rate=active_rate,
                       amount=session_amount((live_end - active_start).total_seconds(), active_rate))
        if active_qb:
            live.qb_customer = active_qb.get("customer", "")
            live.qb_service = active_qb.get("service", "")
            live.qb_billable = active_qb.get("billable", "")
        all_s.append(live)
    agg, order, clipped = {}, [], []
    rated_any = False
    for s in all_s:
        a, b = _clip(s, lo, hi)
        # count a session if it overlaps the range (zero-length sessions count if inside)
        if lo is not None and (b < a or s.end < lo or s.start >= hi):
            continue
        if lo is None and b < a:
            continue
        secs = max(0.0, (b - a).total_seconds())
        if s.task not in agg:
            agg[s.task] = {"task": s.task, "seconds": 0.0, "sessions": 0}
            order.append(s.task)
        agg[s.task]["seconds"] += secs
        agg[s.task]["sessions"] += 1
        cs = Session(s.task, a, b, s.live, rate=s.rate).copy_qb(s)
        if s.rate is not None:
            full = (s.end - s.start).total_seconds()
            if s.amount is not None and full > 0:
                cs.amount = round(s.amount * secs / full, 2)  # prorate sessions cut by the range
            else:
                cs.amount = session_amount(secs, s.rate)
            agg[s.task]["amount"] = agg[s.task].get("amount", 0.0) + cs.amount
            agg[s.task]["rated"] = True
            rated_any = True
        clipped.append(cs)
    total = sum(v["seconds"] for v in agg.values())
    rank = {n: i for i, n in enumerate(task_order or [])}
    rows = sorted(agg.values(), key=lambda v: (-v["seconds"], rank.get(v["task"], 10**6), order.index(v["task"])))
    for v in rows:
        v["share"] = (v["seconds"] / total * 100.0) if total > 0 else 0.0
        v.setdefault("amount", None)
        v.setdefault("rated", False)
    clipped.sort(key=lambda s: s.start)
    total_amount = round(sum(v["amount"] or 0.0 for v in rows), 2) if rated_any else None
    return {"rows": rows, "total_seconds": total, "sessions": clipped, "range": key,
            "has_rates": rated_any, "total_amount": total_amount}


def today_seconds(log_path, t, active_task=None, active_start=None):
    res = summarize(read_sessions(log_path), "today", t, active_task, active_start)
    return res["total_seconds"]


# ---------------------------------------------------------------- data folder choice
PREFS_FILE = "prefs.json"
DATA_FILES = ("tasks.txt", "time_log.csv", "state.json", RATES_FILE, QB_FILE)


def load_prefs(directory):
    try:
        with open(os.path.join(directory, PREFS_FILE), encoding="utf-8") as f:
            p = json.load(f)
        return p if isinstance(p, dict) else {}
    except Exception:
        return {}


def save_prefs(directory, prefs):
    atomic_write(os.path.join(directory, PREFS_FILE), json.dumps(prefs, indent=2))


def _writable_dir(path):
    return os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK)


def configured_data_dir(base_dir):
    """The custom data folder saved in prefs.json, or None for the default."""
    d = load_prefs(base_dir).get("data_dir")
    if isinstance(d, str) and d.strip():
        d = os.path.abspath(os.path.expanduser(d.strip()))
        if d != os.path.abspath(base_dir):
            return d
    return None


def resolve_data_dir(base_dir):
    """Return (data_dir, warning). Falls back to base_dir if the configured
    folder is missing or not writable (e.g. a sync folder not mounted yet)."""
    custom = configured_data_dir(base_dir)
    if custom is None:
        return base_dir, None
    if _writable_dir(custom):
        return custom, None
    return base_dir, f"Data folder {custom} is missing or not writable; using the default folder for now."


def _has_data(directory):
    return any(os.path.exists(os.path.join(directory, n)) for n in ("tasks.txt", "time_log.csv"))


def switch_data_dir(engine, base_dir, new_dir):
    """Point the engine at new_dir (None = default folder).

    Returns (ok, message). Existing tasks.txt/time_log.csv in the target are
    never overwritten; otherwise the current data files are copied over.
    prefs.json and the lock file always stay in base_dir.
    """
    import shutil
    reset = new_dir is None
    target = os.path.abspath(base_dir) if reset else os.path.abspath(os.path.expanduser(str(new_dir)))
    try:
        os.makedirs(target, exist_ok=True)
    except OSError as e:
        return False, f"Could not create {target}: {e.strerror or e}"
    if not _writable_dir(target):
        return False, f"{target} is not writable."

    current = os.path.abspath(engine.dir)
    if target == current:
        # already using it; just record the preference
        prefs = load_prefs(base_dir)
        prefs["data_dir"] = None if reset or target == os.path.abspath(base_dir) else target
        save_prefs(base_dir, prefs)
        return True, f"Already using {target}."

    if _has_data(target):
        action = "existing"
        # The target brings its own state; log a timer still running here so no time is lost.
        if engine.active_task:
            engine.stop()
    else:
        action = "copied"
        for name in DATA_FILES:
            src = os.path.join(current, name)
            if os.path.exists(src):
                try:
                    shutil.copy2(src, os.path.join(target, name))
                except OSError as e:
                    return False, f"Could not copy {name} to {target}: {e.strerror or e}"

    prefs = load_prefs(base_dir)
    prefs["data_dir"] = None if (reset or target == os.path.abspath(base_dir)) else target
    try:
        save_prefs(base_dir, prefs)
    except OSError as e:
        return False, f"Could not save preferences: {e}"

    engine.repoint(target)
    if reset or target == os.path.abspath(base_dir):
        msg = f"Back to the default data folder {target}."
        if action == "existing":
            msg = f"Back to the default data folder (existing data in {target})."
    elif action == "existing":
        msg = f"Switched to existing data in {target}."
    else:
        msg = f"Moved data to {target}."
    return True, msg


def shorten_home(path, home=None):
    home = home or os.path.expanduser("~")
    path = os.path.abspath(path)
    if path == home:
        return "~"
    if path.startswith(home.rstrip("/") + "/"):
        return "~" + path[len(home.rstrip("/")):]
    return path


# ---------------------------------------------------------------- engine
class TimerEngine:
    """Timer state + files, independent of the GUI."""

    def __init__(self, directory=None, clock=now, use_prefs=True):
        """directory is the base/local folder (prefs.json + lock live there).
        The data files live in the folder chosen in prefs.json, or in the base
        folder when none is chosen."""
        self.base_dir = directory or data_dir()
        self.clock = clock
        self.lock_file = os.path.join(self.base_dir, f"{APP_ID}.lock")
        os.makedirs(self.base_dir, exist_ok=True)
        if use_prefs:
            self.dir, self.data_dir_warning = resolve_data_dir(self.base_dir)
        else:
            self.dir, self.data_dir_warning = self.base_dir, None
        self.tasks_file = os.path.join(self.dir, "tasks.txt")
        self.log_file = os.path.join(self.dir, "time_log.csv")
        self.state_file = os.path.join(self.dir, "state.json")
        self.rates_file = os.path.join(self.dir, RATES_FILE)
        self.qb_file = os.path.join(self.dir, QB_FILE)
        self.active_task = None
        self.start_dt = None
        self.active_rate = None  # rate in effect when the running session started
        self.active_qb = {}  # QuickBooks details in effect when the running session started
        self.rates = {}
        self.qb = {}
        self.tasks = []
        self.tasks_mtime = None
        self.resumed = False
        self.recovered = None  # unfinished session logged at startup, if any
        os.makedirs(self.dir, exist_ok=True)
        self.ensure_files()
        self.load_state()
        self.close_unfinished()

    def repoint(self, directory):
        """Use a different data folder from now on and reload tasks/state."""
        self.dir = directory
        self.tasks_file = os.path.join(self.dir, "tasks.txt")
        self.log_file = os.path.join(self.dir, "time_log.csv")
        self.state_file = os.path.join(self.dir, "state.json")
        self.rates_file = os.path.join(self.dir, RATES_FILE)
        self.qb_file = os.path.join(self.dir, QB_FILE)
        os.makedirs(self.dir, exist_ok=True)
        self.ensure_files()
        self.active_task, self.start_dt, self.active_rate, self.active_qb = None, None, None, {}
        self.load_state()
        self.read_tasks()

    @property
    def using_custom_dir(self):
        return os.path.abspath(self.dir) != os.path.abspath(self.base_dir)

    def ensure_files(self):
        if not os.path.exists(self.tasks_file):
            atomic_write(self.tasks_file, "")  # neutral empty starter state
        if not os.path.exists(self.log_file) or os.path.getsize(self.log_file) == 0:
            import io
            buf = io.StringIO()
            csv.writer(buf).writerow(CSV_HEADER)
            atomic_write(self.log_file, buf.getvalue())

    def read_tasks(self):
        try:
            self.tasks_mtime = os.path.getmtime(self.tasks_file)
        except OSError:
            self.tasks_mtime = None
        self.tasks = load_tasks(self.tasks_file)
        self.rates = load_rates(self.rates_file)
        self.qb = load_qb(self.qb_file)
        return self.tasks

    # ------------------------------------------------------------ optional QuickBooks details
    def qb_for(self, task):
        d = load_qb(self.qb_file).get(task) or {}
        return {"customer": d.get("customer", ""), "service": d.get("service", ""),
                "billable": d.get("billable", "")}

    def set_qb(self, task, customer=None, service=None, billable=None):
        """Change optional QuickBooks details for a task (None = leave as is).
        Blank values are always fine. Does not touch the running session."""
        details = load_qb(self.qb_file)
        d = dict(details.get(task) or {"customer": "", "service": "", "billable": ""})
        if customer is not None:
            d["customer"] = str(customer).strip()
        if service is not None:
            d["service"] = str(service).strip()
        if billable is not None:
            d["billable"] = _clean_billable(billable)
        if any(d.values()):
            details[task] = d
        else:
            details.pop(task, None)
        self.qb = details
        try:
            save_qb(self.qb_file, details)
        except OSError as e:
            return False, f"Could not save the QuickBooks details: {e.strerror or e}"
        return True, ""

    def _qb_rename_drop_prune(self, action, old=None, new=None):
        details = load_qb(self.qb_file)
        before = dict(details)
        if action == "rename" and old in details:
            details[new] = details.pop(old)
        elif action == "drop" and old in details and old != self.active_task:
            del details[old]
        elif action == "prune":
            keep = set(self.tasks) | ({self.active_task} if self.active_task else set())
            details = {k: v for k, v in details.items() if k in keep}
        if details != before:
            save_qb(self.qb_file, details)
        self.qb = details

    # ------------------------------------------------------------ optional rates
    def rate_for(self, task):
        """Current optional $/hour for a task, or None."""
        self.rates = load_rates(self.rates_file)
        return self.rates.get(task)

    def set_rate(self, task, text):
        """Set or clear (blank text) a task's optional $/hour.
        Returns (ok, message). Does not touch the running session's rate."""
        rate, ok, msg = parse_rate(text)
        if not ok:
            return False, msg
        rates = load_rates(self.rates_file)
        before = rates.get(task)
        if rate is None:
            rates.pop(task, None)
        else:
            rates[task] = rate
        self.rates = rates
        if before == rate and (rate is not None or not os.path.exists(self.rates_file)):
            return True, ""
        try:
            save_rates(self.rates_file, rates)
        except OSError as e:
            return False, f"Could not save the hourly rate: {e.strerror or e}"
        if rate is None:
            return True, f"Cleared the hourly rate for '{task}'." if before is not None else ""
        return True, f"'{task}' is now {fmt_rate(rate)}/hour."

    def rename_rate(self, old, new):
        rates = load_rates(self.rates_file)
        if old in rates:
            rates[new] = rates.pop(old)
            self.rates = rates
            save_rates(self.rates_file, rates)
        self._qb_rename_drop_prune("rename", old, new)

    def drop_rate(self, task):
        """Forget a removed task's current rate (logged sessions keep theirs)."""
        rates = load_rates(self.rates_file)
        if task in rates and task != self.active_task:
            del rates[task]
            self.rates = rates
            save_rates(self.rates_file, rates)
        self._qb_rename_drop_prune("drop", task)

    def prune_rates(self):
        """Drop rates of tasks no longer in the list (kept while still being timed)."""
        rates = load_rates(self.rates_file)
        keep = set(self.tasks) | ({self.active_task} if self.active_task else set())
        pruned = {k: v for k, v in rates.items() if k in keep}
        if pruned != rates:
            save_rates(self.rates_file, pruned)
        self.rates = pruned
        self._qb_rename_drop_prune("prune")

    def tasks_changed(self):
        try:
            return os.path.getmtime(self.tasks_file) != self.tasks_mtime
        except OSError:
            return self.tasks_mtime is not None

    def write_tasks(self, tasks):
        self.tasks = save_tasks(self.tasks_file, tasks)
        try:
            self.tasks_mtime = os.path.getmtime(self.tasks_file)
        except OSError:
            pass
        return self.tasks

    def close_unfinished(self):
        """Startup only: never auto-resume. If the previous instance left a
        running session in state.json (abrupt shutdown, reboot, power loss or
        crash), log it ending at its last_seen heartbeat (or its start if no
        valid heartbeat was recorded), clear state.json and stay idle."""
        if not self.active_task:
            return None
        end = self.loaded_last_seen
        if end is None or end < self.start_dt:
            end = self.start_dt
        task = self.active_task
        row = self.stop_current(end)
        self.save_state()
        self.resumed = False
        self.recovered = (task, row)
        return row

    def heartbeat(self):
        """Record last_seen = now in state.json while a task is running."""
        if self.active_task:
            self.save_state()

    def load_state(self):
        self.loaded_last_seen = None
        try:
            with open(self.state_file, encoding="utf-8") as f:
                st = json.load(f)
            task = (st or {}).get("task")
            start = parse_iso((st or {}).get("start_iso") or "")
            if task and start:
                self.active_task, self.start_dt = task, start
                self.resumed = True
                if "hourly_rate" in st:
                    self.active_rate = _num_or_none(st.get("hourly_rate"))
                else:
                    # state written by an older version: use the task's current rate
                    self.active_rate = load_rates(self.rates_file).get(task)
                self.loaded_last_seen = parse_iso(str((st or {}).get("last_seen") or ""))
                qb = st.get("quickbooks")
                self.active_qb = {k: str(qb.get(k) or "") for k in ("customer", "service", "billable")} \
                    if isinstance(qb, dict) else {}
        except FileNotFoundError:
            pass
        except Exception:
            pass

    def save_state(self):
        if self.active_task:
            st = {"task": self.active_task, "start_iso": self.start_dt.isoformat(timespec="seconds")}
            # Always record the rate this session started with (null = none), so a
            # restart or a later rate change cannot give it a different rate.
            st["hourly_rate"] = self.active_rate
            st["last_seen"] = self.clock().isoformat(timespec="seconds")
            if self.active_qb and any(self.active_qb.values()):
                st["quickbooks"] = dict(self.active_qb)
        else:
            st = {"task": None, "start_iso": None}
        atomic_write(self.state_file, json.dumps(st))

    def _log_has_rate_columns(self):
        try:
            with open(self.log_file, newline="", encoding="utf-8") as f:
                header = next(csv.reader(f), [])
        except FileNotFoundError:
            return False
        return "hourly_rate" in header

    def _add_rate_columns(self):
        """Add trailing hourly_rate, amount columns; existing rows stay blank."""
        with open(self.log_file, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if not rows:
            rows = [list(CSV_HEADER)]
        header = rows[0]
        if "hourly_rate" in header:
            return
        width = len(header)
        header = header + [c for c in RATE_COLUMNS if c not in header]
        out = [header]
        for r in rows[1:]:
            r = list(r) + [""] * (width - len(r))
            out.append(r + [""] * (len(header) - len(r)))
        import io
        buf = io.StringIO()
        csv.writer(buf).writerows(out)
        atomic_write(self.log_file, buf.getvalue())

    def _log_header(self):
        try:
            with open(self.log_file, newline="", encoding="utf-8") as f:
                return next(csv.reader(f), [])
        except FileNotFoundError:
            return []

    def _add_columns(self, columns):
        """Append trailing columns to the log; existing rows stay blank there."""
        with open(self.log_file, newline="", encoding="utf-8") as f:
            rows = list(csv.reader(f))
        if not rows:
            rows = [list(CSV_HEADER)]
        header = rows[0]
        missing = [c for c in columns if c not in header]
        if not missing:
            return
        width = len(header)
        header = header + missing
        out = [header]
        for r in rows[1:]:
            r = list(r) + [""] * (width - len(r))
            out.append(r + [""] * (len(header) - len(r)))
        import io
        buf = io.StringIO()
        csv.writer(buf).writerows(out)
        atomic_write(self.log_file, buf.getvalue())

    def append_log(self, task, start, end, rate=None, qb=None):
        self.ensure_files()
        secs = max(0.0, (end - start).total_seconds())
        row = [
            start.strftime("%Y-%m-%d"),
            task,
            start.strftime("%H:%M:%S"),
            end.strftime("%H:%M:%S"),
            f"{secs / 60:.1f}",
            f"{secs / 3600:.2f}",
        ]
        qb = qb or {}
        qb_vals = [(qb.get("customer") or "").strip(), (qb.get("service") or "").strip(),
                   _clean_billable(qb.get("billable"))]
        header = self._log_header()
        if rate is not None and "hourly_rate" not in header:
            self._add_rate_columns()
        if any(qb_vals) and "qb_customer" not in header:
            self._add_columns(QB_COLUMNS)
        header = self._log_header()
        tail = {"hourly_rate": "" if rate is None else f"{rate:.2f}",
                "amount": "" if rate is None else f"{session_amount(secs, rate):.2f}",
                "qb_customer": qb_vals[0], "qb_service": qb_vals[1], "qb_billable": qb_vals[2]}
        base_width = len(CSV_HEADER)
        extra = header[base_width:] if header[:base_width] == CSV_HEADER else \
            [c for c in header if c not in CSV_HEADER]
        row += [tail.get(c, "") for c in extra]
        with open(self.log_file, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow(row)
            f.flush()
            os.fsync(f.fileno())
        return row

    def elapsed(self, t=None):
        if not self.active_task:
            return 0
        return ((t or self.clock()) - self.start_dt).total_seconds()

    def stop_current(self, at):
        row = None
        if self.active_task:
            row = self.append_log(self.active_task, self.start_dt, at, self.active_rate, self.active_qb)
        self.active_task, self.start_dt, self.active_rate, self.active_qb = None, None, None, {}
        return row

    def stop(self, end_time=None):
        """Stop and log the running task at end_time (default: now), never
        earlier than its start."""
        row = None
        if self.active_task:
            at = end_time or self.clock()
            if at < self.start_dt:
                at = self.start_dt
            row = self.stop_current(at)
            self.save_state()
        return row

    def select(self, task):
        """Click a task. Returns 'noop' if it is already running, else 'started'."""
        if self.active_task == task:
            return "noop"
        t = self.clock()
        if self.active_task:
            self.stop_current(t)
        self.active_task, self.start_dt = task, t
        self.active_rate = self.rate_for(task)
        self.active_qb = self.qb_for(task)
        self.save_state()
        return "started"

    def quit(self):
        """Quit from the menu, or shutdown/reboot/logout: stop and log the running task."""
        return self.stop()

    def rename_active(self, old, new):
        """Keep timing when the running task is renamed in Manage Tasks."""
        if self.active_task == old:
            self.active_task = new
            self.save_state()
            return True
        return False

    def today(self):
        return today_seconds(self.log_file, self.clock(), self.active_task, self.start_dt)

    def summary(self, key, task_order=None):
        return summarize(read_sessions(self.log_file), key, self.clock(),
                         self.active_task, self.start_dt, task_order or self.tasks,
                         active_rate=self.active_rate, active_qb=self.active_qb)

    def quickbooks_sessions(self, key):
        """Logged sessions in a range (the running one is not logged yet)."""
        lo, hi = range_bounds(key, self.clock())
        out = []
        for s in read_sessions(self.log_file):
            if lo is not None and (s.end < lo or s.start >= hi):
                continue
            out.append(s)
        out.sort(key=lambda s: s.start)
        return out

    def export_quickbooks(self, key, directory=None, when=None):
        return export_quickbooks(self.quickbooks_sessions(key), qb_name(self.base_dir), directory, when)


# ---------------------------------------------------------------- sleep detection
SLEEP_GAP_SECONDS = 20


class SleepDetector:
    """Detect suspend/sleep/lid-close without any special permissions.

    On Linux time.monotonic() (CLOCK_MONOTONIC) pauses while the machine is
    asleep, while wall-clock time keeps advancing. If wall time advanced much
    more than monotonic time between two checks, the machine was asleep.
    """

    def __init__(self, wall=None, mono=None, threshold=SLEEP_GAP_SECONDS):
        import time
        self.wall = wall or now
        self.mono = mono or time.monotonic
        self.threshold = threshold
        self.reset()

    def reset(self):
        self.last_wall = self.wall()
        self.last_mono = self.mono()

    def check(self):
        """Call regularly. Returns the wall time of the last check before a
        detected sleep (when the sleep began), else None."""
        w, m = self.wall(), self.mono()
        gap = (w - self.last_wall).total_seconds() - (m - self.last_mono)
        before = self.last_wall
        self.last_wall, self.last_mono = w, m
        return before if gap >= self.threshold else None


class SingleInstanceLock:
    def __init__(self, path):
        self.path = path
        self.fh = None

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fh = open(self.path, "a+")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        fh.seek(0)
        fh.truncate()
        fh.write(str(os.getpid()))
        fh.flush()
        self.fh = fh
        return True

    def release(self):
        if self.fh:
            try:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
            finally:
                self.fh.close()
                self.fh = None
