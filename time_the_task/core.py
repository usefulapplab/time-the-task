"""Time the Task - core logic (no GTK imports, so it is easy to test).

Wall-clock timing: elapsed time is always computed from the saved start
timestamp, never from tick counters, so closing the lid, suspend or sleep
never loses time. state.json holds the running timer and is written on every
click; it is only cleared by Stop, switching tasks, or Quit.
"""
import csv
import fcntl
import json
import os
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
    env = os.environ if environ is None else environ
    if env.get("SNAP"):
        cfg = os.path.join(real_home(env), ".config")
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


# ---------------------------------------------------------------- log
class Session:
    __slots__ = ("task", "start", "end", "live")

    def __init__(self, task, start, end, live=False):
        self.task, self.start, self.end, self.live = task, start, end, live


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
                out.append(Session(name, s, e))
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


def summarize(sessions, key, t, active_task=None, active_start=None, task_order=None):
    """Aggregate time per task for a range.

    Returns dict: rows=[{task, seconds, sessions, share}], total_seconds, sessions(list clipped).
    The running session (if any) is included up to time t.
    """
    lo, hi = range_bounds(key, t)
    all_s = list(sessions)
    if active_task and active_start:
        all_s.append(Session(active_task, active_start, max(t, active_start), live=True))
    agg, order, clipped = {}, [], []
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
        clipped.append(Session(s.task, a, b, s.live))
    total = sum(v["seconds"] for v in agg.values())
    rank = {n: i for i, n in enumerate(task_order or [])}
    rows = sorted(agg.values(), key=lambda v: (-v["seconds"], rank.get(v["task"], 10**6), order.index(v["task"])))
    for v in rows:
        v["share"] = (v["seconds"] / total * 100.0) if total > 0 else 0.0
    clipped.sort(key=lambda s: s.start)
    return {"rows": rows, "total_seconds": total, "sessions": clipped, "range": key}


def today_seconds(log_path, t, active_task=None, active_start=None):
    res = summarize(read_sessions(log_path), "today", t, active_task, active_start)
    return res["total_seconds"]


# ---------------------------------------------------------------- data folder choice
PREFS_FILE = "prefs.json"
DATA_FILES = ("tasks.txt", "time_log.csv", "state.json")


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
        self.active_task = None
        self.start_dt = None
        self.tasks = []
        self.tasks_mtime = None
        self.resumed = False
        os.makedirs(self.dir, exist_ok=True)
        self.ensure_files()
        self.load_state()

    def repoint(self, directory):
        """Use a different data folder from now on and reload tasks/state."""
        self.dir = directory
        self.tasks_file = os.path.join(self.dir, "tasks.txt")
        self.log_file = os.path.join(self.dir, "time_log.csv")
        self.state_file = os.path.join(self.dir, "state.json")
        os.makedirs(self.dir, exist_ok=True)
        self.ensure_files()
        self.active_task, self.start_dt = None, None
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
        return self.tasks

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

    def load_state(self):
        try:
            with open(self.state_file, encoding="utf-8") as f:
                st = json.load(f)
            task = (st or {}).get("task")
            start = parse_iso((st or {}).get("start_iso") or "")
            if task and start:
                self.active_task, self.start_dt = task, start
                self.resumed = True
        except FileNotFoundError:
            pass
        except Exception:
            pass

    def save_state(self):
        if self.active_task:
            st = {"task": self.active_task, "start_iso": self.start_dt.isoformat(timespec="seconds")}
        else:
            st = {"task": None, "start_iso": None}
        atomic_write(self.state_file, json.dumps(st))

    def append_log(self, task, start, end):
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
            row = self.append_log(self.active_task, self.start_dt, at)
        self.active_task, self.start_dt = None, None
        return row

    def stop(self):
        row = None
        if self.active_task:
            row = self.stop_current(self.clock())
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
        self.save_state()
        return "started"

    def quit(self):
        """Quit from the menu: stop and log the running task."""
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
                         self.active_task, self.start_dt, task_order or self.tasks)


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
