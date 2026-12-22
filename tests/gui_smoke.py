
import os, sys, json, time, signal, subprocess, tempfile
home = tempfile.mkdtemp(prefix="ttt-smoke-")
os.environ["HOME"] = home
os.environ["XDG_DATA_HOME"] = home + "/.local/share"
os.environ.pop("SNAP_USER_DATA", None)
sys.path.insert(0, "/workspace/time-the-task")
import gi; gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib
from time_the_task import app, core
dd = core.data_dir(); print("data dir:", dd)

def pump(sec=0.4):
    end = time.time() + sec
    while time.time() < end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(0.02)

a = app.TimeTheTask()
print("menu:", [c.get_label() if hasattr(c, "get_label") else "-" for c in a.menu.get_children()])
a.open_window(1); w = a.window
for n in ["Client A", "Project B", "Admin", "Email"]:
    w.entry.set_text(n); w.on_add()
# drag-and-drop simulation: move row 3 to top through the model like a DnD does
it = w.tstore.get_iter(3)
w.tstore.move_before(it, w.tstore.get_iter(0))
pump()
print("after dnd:", a.engine.tasks, open(a.engine.tasks_file).read().split())
# Delete key
w.ttree.get_selection().select_path(3)
ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS); ev.keyval = Gdk.KEY_Delete
w.on_tree_key(w.ttree, ev)
print("after delete:", a.engine.tasks)
# external edit live reload
with open(a.engine.tasks_file, "w") as f: f.write("Email\nClient A\nProject B\nExternal Task\n")
os.utime(a.engine.tasks_file, (time.time()+5, time.time()+5))
a.on_tick(); pump()
print("after external edit menu:", [c.get_label() for c in a.menu.get_children()][2:7])
print("manager list:", [r[0] for r in w.tstore])
# timing
a.on_task(None, "Client A")
a.engine.start_dt = a.engine.start_dt.replace()  # keep
import datetime
a.engine.start_dt -= datetime.timedelta(minutes=75)
a.engine.save_state()
a.on_task(None, "Client A")
a.refresh()
print("running menu:", [c.get_label() for c in a.menu.get_children()][:6])
print("indicator label:", a.ind.get_label(), "icon:", a.ind.get_icon())
a.on_task(None, "Project B")
a.refresh()
print("log:", open(a.engine.log_file).read())
print("today:", [c.get_label() for c in a.menu.get_children() if (c.get_label() or "").startswith("Today")])
# summary window
a.open_window(0); print("tab", w.nb.get_current_page())
for k in ["today", "week", "month", "all"]:
    w.set_range(k); print(k, [list(r)[:4] for r in w.store], w.total_label.get_text())
# render chart to png
w.show_all(); pump(0.6)
pb = w.chart.get_window()
from gi.repository import Gdk as G2
img = G2.pixbuf_get_from_window(w.get_window(), 0, 0, *w.get_size())
img.savev("/workspace/time-the-task/packages/screenshot-summary.png", "png", [], [])
w.nb.set_current_page(1); pump(0.5)
img = G2.pixbuf_get_from_window(w.get_window(), 0, 0, *w.get_size())
img.savev("/workspace/time-the-task/packages/screenshot-manage.png", "png", [], [])
w.nb.set_current_page(0)
p = w.on_export(); print("export:", p, "|", w.export_status.get_text())
# single instance via main in subprocess
env = dict(os.environ)
# autostart toggle
auto = [c for c in a.menu.get_children() if isinstance(c, Gtk.CheckMenuItem)][0]
auto.set_active(True)
af = core.autostart_file(); print("autostart exists:", os.path.exists(af)); print(open(af).read())
auto2 = [c for c in a.menu.get_children() if isinstance(c, Gtk.CheckMenuItem)][0]
print("check reflects:", auto2.get_active())
auto2.set_active(False); print("autostart removed:", not os.path.exists(af))
# close window hides, reopening focuses same instance
ev = Gdk.Event.new(Gdk.EventType.DELETE); w.emit("delete-event", ev); print("hidden after close:", not w.get_visible())
a.open_window(1); print("reshown same window:", w.get_visible(), w.nb.get_current_page())
print("state:", open(a.engine.state_file).read())
