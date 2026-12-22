import os, sys, time, tempfile
home = tempfile.mkdtemp(prefix="ttt-dfgui-")
os.environ["HOME"] = home
os.environ["XDG_DATA_HOME"] = home + "/.local/share"
os.environ.pop("SNAP_USER_DATA", None)
sys.path.insert(0, "/workspace/time-the-task")
import gi; gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk
from time_the_task import app, core

def pump(sec=0.6):
    end = time.time() + sec
    while time.time() < end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(0.02)

a = app.TimeTheTask(); e = a.engine
a.open_window(1); w = a.window
for n in ["Client A", "Website Redesign", "Prospect Calls"]:
    w.entry.set_text(n); w.on_add()
a.on_task(None, "Client A")
print("default label:", w.data_dir_label.get_text(), "reset sensitive:", w.reset_dir_btn.get_sensitive())
cloud = os.path.join(home, "Dropbox", "Time the Task")
print(w._apply_data_folder(cloud), "|", w.manage_status.get_text())
print("label:", w.data_dir_label.get_text(), "reset sensitive:", w.reset_dir_btn.get_sensitive())
print("cloud files:", sorted(os.listdir(cloud)), "base files:", sorted(os.listdir(e.base_dir)))
print("menu:", [c.get_label() for c in a.menu.get_children()][:6], "header:", w.status_name.get_text())
w.entry.set_text("Research"); w.on_add()
print("tasks in cloud:", open(os.path.join(cloud, "tasks.txt")).read().splitlines())
# a folder that already has synced data
other = os.path.join(home, "Nextcloud"); os.makedirs(other)
open(os.path.join(other, "tasks.txt"), "w").write("Synced Task\n")
print(w._apply_data_folder(other), "| list:", [r[0] for r in w.tstore])
print("menu:", [c.get_label() for c in a.menu.get_children()][2:5])
pump(0.5)
img = Gdk.pixbuf_get_from_window(w.get_window(), 0, 0, *w.get_size())
img.savev("/workspace/time-the-task/packages/screenshot-data-folder.png", "png", [], [])
w.on_reset_data_folder(); print("reset:", w.manage_status.get_text(), "|", w.data_dir_label.get_text(), [r[0] for r in w.tstore])
print("base files after:", sorted(os.listdir(e.base_dir)))
