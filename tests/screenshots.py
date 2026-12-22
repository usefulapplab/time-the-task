
import os, sys, csv, time, tempfile, datetime
home = tempfile.mkdtemp(prefix="ttt-shot-")
os.environ["HOME"] = home
os.environ["XDG_DATA_HOME"] = home + "/.local/share"
os.environ.pop("SNAP_USER_DATA", None)
sys.path.insert(0, "/workspace/time-the-task")
import gi; gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk
from time_the_task import app, core

def pump(sec=0.5):
    end = time.time() + sec
    while time.time() < end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(0.02)

a = app.TimeTheTask()
e = a.engine
tasks = ["Client A", "Website Redesign", "Prospect Calls", "Email & Admin", "Research"]
e.write_tasks(tasks)
today = datetime.date.today()
def row(task, start, mins):
    s = datetime.datetime.combine(today, datetime.time(*start))
    en = s + datetime.timedelta(minutes=mins)
    return [today.isoformat(), task, s.strftime("%H:%M:%S"), en.strftime("%H:%M:%S"), f"{mins:.1f}", f"{mins/60:.2f}"]
with open(e.log_file, "a", newline="") as f:
    w = csv.writer(f)
    w.writerow(row("Client A", (8, 0), 80))
    w.writerow(row("Website Redesign", (9, 30), 65))
    w.writerow(row("Client A", (10, 45), 55))
    w.writerow(row("Prospect Calls", (11, 50), 42))
    w.writerow(row("Email & Admin", (12, 40), 18))
    w.writerow(row("Research", (13, 5), 25))
e.read_tasks()
a.on_task(None, "Website Redesign")
# pretend it has been running for 0 minutes to keep tidy numbers
a.engine.start_dt -= datetime.timedelta(minutes=12, seconds=34)
a.rebuild_menu()

a.open_window(0); w = a.window
w.set_range("today")
w.set_default_size(820, 880); w.resize(820, 880)
pump(1.0)
def snap(path):
    win = w.get_window()
    img = Gdk.pixbuf_get_from_window(win, 0, 0, *w.get_size())
    img.savev(path, "png", [], [])
    print("saved", path, w.get_size())
snap("/workspace/time-the-task/packages/screenshot-summary.png")
a.open_window(1); w.ttree.get_selection().select_path(Gtk.TreePath(1)); pump(0.6)
snap("/workspace/time-the-task/packages/screenshot-manage.png")
w.on_theme_toggle(); a.open_window(0); pump(0.8)
snap("/workspace/time-the-task/packages/screenshot-summary-light.png")
print("prefs:", open(os.path.join(e.dir, "prefs.json")).read())
w.on_theme_toggle()
print("kpis:", {k: (v.get_text(), s.get_text()) for k, (v, s) in w.kpi.items()})
print("header:", w.status_name.get_text(), w.status_time.get_text())
w.header_stop.clicked(); pump(0.3)
print("after header stop active:", e.active_task, "header:", w.status_name.get_text())
