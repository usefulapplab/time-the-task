import os, sys, time, tempfile
home = tempfile.mkdtemp(prefix="ttt-tb2-")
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

mode = sys.argv[1]
if mode == "snap":
    os.environ["SNAP"] = "/snap/time-the-task/x"
else:
    os.environ.pop("SNAP", None)
a = app.TimeTheTask(); a.open_window(0); w = a.window
w.resize(820, 760); pump(1.0)
tb = w.get_titlebar()
print(mode, "titlebar:", type(tb).__name__ if tb else None)
if tb:
    print("buttons:", {k: b.get_label() for k, b in w.win_buttons.items()})
root = Gdk.get_default_root_window()
img = Gdk.pixbuf_get_from_window(root, 0, 0, root.get_width(), root.get_height())
img.savev(f"/workspace/time-the-task/packages/screenshot-titlebar-snapmode-{mode}.png", "png", [], [])
if tb:
    w.win_buttons["maximize"].clicked(); pump(0.4); print("maximized:", w.is_maximized())
    w.win_buttons["maximize"].clicked(); pump(0.4); print("unmaximized:", not w.is_maximized())
    w.win_buttons["close"].clicked(); pump(0.4); print("hidden after close:", not w.get_visible())
    a.open_window(1); print("reshown:", w.get_visible())
