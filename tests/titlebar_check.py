
import os, sys, time, tempfile
home = tempfile.mkdtemp(prefix="ttt-tb-")
os.environ["HOME"] = home
os.environ["XDG_DATA_HOME"] = home + "/.local/share"
os.environ.pop("SNAP_USER_DATA", None)
sys.path.insert(0, "/workspace/time-the-task")
import gi; gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk
from time_the_task import app

def pump(sec=0.6):
    end = time.time() + sec
    while time.time() < end:
        while Gtk.events_pending(): Gtk.main_iteration_do(False)
        time.sleep(0.02)

a = app.TimeTheTask()
a.open_window(1); w = a.window
for n in ["Test Task 1", "Test Task 2"]:
    w.entry.set_text(n); w.on_add()
w.resize(700, 640)
pump(1.5)
print("prefer-dark:", Gtk.Settings.get_default().get_property("gtk-application-prefer-dark-theme"))
print("idle text:", w.status_name.get_text(), "layout truncated:", w.status_name.get_layout().is_ellipsized())
root = Gdk.get_default_root_window()
def snap(name):
    img = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
    img.savev("/workspace/time-the-task/packages/" + name, "png", [], [])
snap("screenshot-titlebar-dark.png")
w.on_theme_toggle(); pump(1.5)
print("prefer-dark after toggle:", Gtk.Settings.get_default().get_property("gtk-application-prefer-dark-theme"))
snap("screenshot-titlebar-light.png")
