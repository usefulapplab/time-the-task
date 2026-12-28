"""Time the Task - Ubuntu top-bar timer for your tasks, clients or projects."""
import math
import os
import signal
import subprocess
import sys

from . import core
from .core import (APP_ID, APP_NAME, RANGES, TimerEngine, SingleInstanceLock, fmt_dur, trunc,
                   task_add, task_remove, task_move, task_rename, autostart_file, launch_command,
                   fmt_rate, fmt_money,
                   icon_dir, now)
from .xlsx import export_summary
from . import theme

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import Gtk, GLib, Gdk, GdkPixbuf, GObject, AyatanaAppIndicator3 as AppIndicator  # noqa: E402

import cairo  # noqa: E402,F401  (via gi; used by DrawingArea)

RANGE_LABELS = dict(RANGES)
SLEEP_CHECK_SECONDS = 5


def open_path(path):
    try:
        subprocess.Popen(["xdg-open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        print(f"xdg-open failed: {e}", flush=True)


class ShareBarRenderer(Gtk.CellRenderer):
    """Rounded share bar tinted with the task's colour."""

    __gtype_name__ = "ShareBarRenderer"
    value = GObject.Property(type=float, default=0.0)
    text = GObject.Property(type=str, default="")
    color = GObject.Property(type=str, default="#10b981")

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.set_property("xpad", 4)
        self.set_property("ypad", 4)

    def do_get_preferred_width(self, _w):
        return 150, 170

    def do_get_preferred_height(self, _w):
        return 26, 30

    def do_render(self, cr, _widget, _bg, cell_area, *_rest):
        c = self.window.colors()
        x = cell_area.x + 4
        h = cell_area.height
        bar_h = 10
        y = cell_area.y + (h - bar_h) / 2
        label_w = 44
        bar_w = max(20, cell_area.width - label_w - 12)
        cr.set_source_rgb(*theme.hex_rgb(c["track"]))
        _rounded_rect(cr, x, y, bar_w, bar_h, bar_h / 2)
        cr.fill()
        v = max(0.0, min(100.0, self.value))
        if v > 0.5:
            cr.set_source_rgb(*theme.hex_rgb(self.color or "#10b981"))
            _rounded_rect(cr, x, y, max(bar_h, bar_w * v / 100.0), bar_h, bar_h / 2)
            cr.fill()
        cr.set_source_rgb(*theme.hex_rgb(c["muted"]))
        cr.select_font_face("Sans")
        cr.set_font_size(11)
        txt = self.text or ""
        ext = cr.text_extents(txt)
        cr.move_to(cell_area.x + cell_area.width - 6 - ext.width, cell_area.y + h / 2 + ext.height / 2)
        cr.show_text(txt)


class Pages(Gtk.Stack):
    """Gtk.Stack with the small Notebook-style page API used before."""

    def get_current_page(self):
        return 1 if self.get_visible_child_name() == "manage" else 0

    def set_current_page(self, index):
        self.set_visible_child_name("manage" if index == 1 else "summary")
        top = self.get_toplevel()
        if hasattr(top, "_sync_tabs"):
            top._sync_tabs(index)


# ================================================================ main window
def fmt_clock(seconds):
    """Live ticking elapsed time, e.g. '1h 15m 07s' / '15m 07s' / '07s'."""
    s = int(max(0, seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {sec:02d}s"
    if m:
        return f"{m}m {sec:02d}s"
    return f"{sec:02d}s"


def _rounded_rect(cr, x, y, w, h, r):
    r = max(0, min(r, w / 2, h / 2))
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _cls(widget, *names):
    ctx = widget.get_style_context()
    for n in names:
        ctx.add_class(n)
    return widget


def _card(*children, spacing=8, pad=12):
    card = _cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing), "ttt-card")
    card.set_border_width(pad)
    for c, expand in children:
        card.pack_start(c, expand, expand, 0)
    return card


class MainWindow(Gtk.Window):
    """One window with two tabs: Time Summary and Manage Tasks."""

    def __init__(self, app):
        super().__init__(title=APP_NAME)
        self.app = app
        self.engine = app.engine
        self.range_key = "today"
        self.theme = theme.load_theme(self.engine.base_dir)
        self.set_default_size(760, 700)
        self.set_icon_from_file_safe()
        self.connect("delete-event", self._on_delete)

        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._apply_css()

        root = _cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL), "ttt-root")
        self.add(root)
        root.pack_start(self._build_header(), False, False, 0)
        self._install_titlebar(root)

        # pill tab switcher + stack (self.nb kept as an alias for the stack)
        tabs_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, margin_top=12, margin_bottom=4)
        tabs_row.set_halign(Gtk.Align.CENTER)
        tabs = _cls(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2), "ttt-tabs")
        self.tab_buttons = []
        for i, label in enumerate(["Time Summary", "Manage Tasks"]):
            b = Gtk.ToggleButton(label=label)
            b.connect("toggled", self._on_tab_toggled, i)
            tabs.pack_start(b, False, False, 0)
            self.tab_buttons.append(b)
        tabs_row.pack_start(tabs, False, False, 0)
        root.pack_start(tabs_row, False, False, 0)

        self.stack = Pages()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        self.nb = self.stack  # backwards-compatible name
        self.stack.add_named(self._build_summary(), "summary")
        self.stack.add_named(self._build_manage(), "manage")
        root.pack_start(self.stack, True, True, 0)
        self._sync_tabs(0)

        self.show_all()
        self.refresh_tasks()
        self.refresh_summary()
        self.refresh_header()
        GLib.timeout_add_seconds(1, self._on_live_tick)

    # ------------------------------------------------ window controls
    def _install_titlebar(self, root):
        """Inside a snap, draw our own title bar with minimize / maximize / close.

        Snaps built with the GNOME extension can end up without the desktop's
        window buttons (theme/icon lookup differs inside confinement), so the
        snap gets a client-side header bar whose buttons are drawn with text
        glyphs and never depend on icon themes. Outside a snap nothing changes:
        the desktop keeps drawing its normal title bar.
        """
        self.titlebar = None
        force = os.environ.get("TIME_THE_TASK_CLIENT_TITLEBAR")
        if not (os.environ.get("SNAP") or force == "1") or force == "0":
            return
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(False)
        hb.set_title(APP_NAME)
        _cls(hb, "ttt-titlebar")
        try:
            hb.set_decoration_layout(":")
        except Exception:
            pass
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        _cls(controls, "ttt-winbtns")
        self.win_buttons = {}
        for key, glyph, tip, cb in (
            ("minimize", "\u2013", "Minimize", lambda _b: self.iconify()),
            ("maximize", "\u25a1", "Maximize", self._toggle_maximize),
            ("close", "\u2715", "Close", lambda _b: self.close()),
        ):
            b = Gtk.Button(label=glyph)
            b.set_tooltip_text(tip)
            b.set_can_focus(False)
            _cls(b, "winbtn", "winbtn-" + key)
            b.connect("clicked", cb)
            controls.pack_start(b, False, False, 0)
            self.win_buttons[key] = b
        hb.pack_end(controls)
        self.set_titlebar(hb)
        self.titlebar = hb
        hb.show_all()

    def _toggle_maximize(self, _b=None):
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    # ------------------------------------------------ theme
    def _apply_css(self):
        self.css.load_from_data(theme.css_for(self.theme))
        # Let the native titlebar / window controls follow our theme (dark or light).
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", self.theme == "dark")
        self.theme_btn.set_label("\u2600  Light" if self.theme == "dark" else "\u263e  Dark") if hasattr(self, "theme_btn") else None

    def set_theme(self, name):
        if name not in theme.THEMES:
            return
        self.theme = name
        self._apply_css()
        prefs = theme.load_prefs(self.engine.base_dir)
        prefs["theme"] = name
        theme.save_prefs(self.engine.base_dir, prefs)
        self.chart.queue_draw()
        self.tree.queue_draw()

    def on_theme_toggle(self, _b=None):
        self.set_theme("light" if self.theme == "dark" else "dark")

    def colors(self):
        return theme.THEMES[self.theme]

    def set_icon_from_file_safe(self):
        try:
            self.set_icon_from_file(os.path.join(icon_dir(), "time-the-task.svg"))
        except Exception:
            pass

    def _on_delete(self, *_a):
        self.hide()
        return True  # keep the object; tray keeps running

    def show_tab(self, index):
        self.stack.set_visible_child_name("manage" if index == 1 else "summary")
        self._sync_tabs(index)
        self.refresh_tasks()
        self.refresh_summary()
        self.refresh_header()
        self.show_all()
        self.deiconify()
        self.present()

    def _sync_tabs(self, index):
        self._tab_syncing = True
        for i, b in enumerate(self.tab_buttons):
            b.set_active(i == index)
        self._tab_syncing = False

    def _on_tab_toggled(self, btn, index):
        if getattr(self, "_tab_syncing", False):
            return
        if btn.get_active():
            self.stack.set_visible_child_name("manage" if index == 1 else "summary")
            self._sync_tabs(index)
        elif self.stack.get_visible_child_name() == ("manage" if index == 1 else "summary"):
            self._sync_tabs(index)  # clicking the active tab keeps it active

    # ------------------------------------------------ header
    def _build_header(self):
        header = _cls(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12), "ttt-header")

        try:
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(os.path.join(icon_dir(), "time-the-task.svg"), 36, 36, True)
            logo = Gtk.Image.new_from_pixbuf(pix)
        except Exception:
            logo = Gtk.Image()
        header.pack_start(logo, False, False, 0)

        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        t = _cls(Gtk.Label(label=APP_NAME, xalign=0), "ttt-title")
        st = _cls(Gtk.Label(label="Top-bar time tracking", xalign=0), "ttt-subtitle")
        titles.pack_start(t, False, False, 0)
        titles.pack_start(st, False, False, 0)
        titles.set_valign(Gtk.Align.CENTER)
        header.pack_start(titles, False, False, 0)

        self.status_pill = _cls(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8), "ttt-status")
        self.status_pill.set_valign(Gtk.Align.CENTER)
        self.status_pill.set_halign(Gtk.Align.CENTER)
        self.status_dot = Gtk.Label()
        self.status_name = Gtk.Label()
        self.status_name.set_ellipsize(3)
        self.status_name.set_max_width_chars(32)
        self.status_time = _cls(Gtk.Label(), "mono")
        self.status_pill.pack_start(self.status_dot, False, False, 0)
        self.status_pill.pack_start(self.status_name, False, False, 0)
        self.status_pill.pack_start(self.status_time, False, False, 0)
        header.pack_start(self.status_pill, True, True, 0)

        self.header_stop = _cls(Gtk.Button(label="\u25a0  Stop"), "danger")
        self.header_stop.set_valign(Gtk.Align.CENTER)
        self.header_stop.set_tooltip_text("Stop and log the running task")
        self.header_stop.connect("clicked", lambda _b: self.app.on_stop())
        header.pack_end(self.header_stop, False, False, 0)

        self.theme_btn = _cls(Gtk.Button(), "theme-toggle")
        self.theme_btn.set_valign(Gtk.Align.CENTER)
        self.theme_btn.set_tooltip_text("Switch between dark and light theme")
        self.theme_btn.connect("clicked", self.on_theme_toggle)
        header.pack_end(self.theme_btn, False, False, 0)
        self.theme_btn.set_label("\u2600  Light" if self.theme == "dark" else "\u263e  Dark")
        return header

    def refresh_header(self):
        e = self.engine
        ctx = self.status_pill.get_style_context()
        if e.active_task:
            ctx.add_class("running")
            self.status_dot.set_markup('<span foreground="#10b981" size="large">\u25cf</span>')
            self.status_name.set_markup(f"<b>{GLib.markup_escape_text(e.active_task)}</b>  \u00b7")
            self.status_time.set_text(fmt_clock(e.elapsed()))
            self.status_time.show()
            self.header_stop.set_sensitive(True)
        else:
            ctx.remove_class("running")
            self.status_dot.set_markup('<span foreground="#64748b">\u25cf</span>')
            self.status_name.set_markup('<span foreground="#94a3b8">Ready \u2014 pick from top bar</span>')
            self.status_time.set_text("")
            self.status_time.hide()
            self.header_stop.set_sensitive(False)

    def _on_live_tick(self):
        if self.get_visible() and self.engine.active_task:
            self.status_time.set_text(fmt_clock(self.engine.elapsed()))
        return True

    # ------------------------------------------------ Time Summary tab
    def _build_summary(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        seg = _cls(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2), "ttt-seg")
        self.range_buttons = {}
        group_btn = None
        for key, label in RANGES:
            b = Gtk.RadioButton.new_with_label_from_widget(group_btn, label)
            b.set_mode(False)  # look like toggle buttons
            if group_btn is None:
                group_btn = b
            b.connect("toggled", self._on_range, key)
            self.range_buttons[key] = b
            seg.pack_start(b, False, False, 0)
        bar.pack_start(seg, False, False, 0)
        self.total_label = _cls(Gtk.Label(xalign=1), "range-total")
        bar.pack_end(self.total_label, False, False, 0)
        box.pack_start(bar, False, False, 0)

        # KPI cards
        kpis = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        kpis.set_homogeneous(True)
        self.kpi = {}
        for key, label, accent in (("total", "TOTAL TIME", True), ("sessions", "SESSIONS", False), ("top", "TOP TASK", False)):
            card = _cls(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2), "ttt-kpi")
            if accent:
                _cls(card, "accent")
            l = _cls(Gtk.Label(label=label, xalign=0), "kpi-label")
            v = _cls(Gtk.Label(label="\u2014", xalign=0), "kpi-value")
            v.set_ellipsize(3)
            sub = _cls(Gtk.Label(label="", xalign=0), "kpi-sub")
            sub.set_ellipsize(3)
            card.pack_start(l, False, False, 0)
            card.pack_start(v, False, False, 0)
            card.pack_start(sub, False, False, 0)
            self.kpi[key] = (v, sub)
            kpis.pack_start(card, True, True, 0)
        box.pack_start(kpis, False, False, 0)

        # chart card
        self.chart = Gtk.DrawingArea()
        self.chart.set_size_request(-1, 210)
        self.chart.connect("draw", self._draw_chart)
        chart_title = _cls(Gtk.Label(label="TIME PER TASK", xalign=0), "ttt-card-title")
        box.pack_start(_card((chart_title, False), (self.chart, True), pad=12), False, False, 0)

        # table: Task, Total Time, Sessions, Share
        self.store = Gtk.ListStore(str, str, int, str, float, str, str, int)
        self.tree = Gtk.TreeView(model=self.store)
        self.tree.set_headers_visible(True)

        dot_col = Gtk.TreeViewColumn("")
        dot = Gtk.CellRendererText()
        dot_col.pack_start(dot, False)
        dot_col.set_cell_data_func(dot, self._draw_dot)
        dot_col.set_fixed_width(26)
        self.tree.append_column(dot_col)

        name_r = Gtk.CellRendererText()
        name_r.set_property("ypad", 7)
        name_col = Gtk.TreeViewColumn("Task", name_r, text=0)
        name_col.set_expand(True)
        self.tree.append_column(name_col)
        for i, title in ((1, "Total Time"), (2, "Sessions")):
            r = Gtk.CellRendererText()
            r.set_property("xalign", 1.0)
            r.set_property("ypad", 7)
            col = Gtk.TreeViewColumn(title, r, text=i)
            col.set_alignment(1.0)
            col.set_min_width(90)
            self.tree.append_column(col)
        share_col = Gtk.TreeViewColumn("Share")
        pb = ShareBarRenderer(self)
        share_col.pack_start(pb, True)
        share_col.add_attribute(pb, "value", 4)
        share_col.add_attribute(pb, "text", 3)
        share_col.add_attribute(pb, "color", 5)
        share_col.set_min_width(170)
        self.tree.append_column(share_col)
        # Optional Amount column: only shown when a session in the range has an hourly rate
        amt_r = Gtk.CellRendererText()
        amt_r.set_property("xalign", 1.0)
        amt_r.set_property("ypad", 7)
        self.amount_col = Gtk.TreeViewColumn("Amount", amt_r, text=6)
        self.amount_col.add_attribute(amt_r, "weight", 7)
        self.amount_col.set_alignment(1.0)
        self.amount_col.set_min_width(100)
        self.amount_col.set_visible(False)
        self.tree.append_column(self.amount_col)

        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sw.set_min_content_height(150)
        sw.add(self.tree)
        table_title = _cls(Gtk.Label(label="BREAKDOWN", xalign=0), "ttt-card-title")
        box.pack_start(_card((table_title, False), (sw, True), pad=8), True, True, 0)

        exp = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.export_btn = _cls(Gtk.Button(label="\u2b07  Export Spreadsheet (.xlsx)"), "primary")
        self.export_btn.set_tooltip_text("Save an .xlsx spreadsheet of this range to your Downloads folder")
        self.export_btn.connect("clicked", self.on_export)
        exp.pack_start(self.export_btn, False, False, 0)
        self.qb_export_btn = Gtk.Button(label="Export for QuickBooks (CSV)")
        self.qb_export_btn.set_tooltip_text(
            "Optional: save a CSV of this range's logged sessions for QuickBooks to your Downloads folder. "
            "Every field is optional; blanks are fine.")
        self.qb_export_btn.connect("clicked", self.on_export_quickbooks)
        exp.pack_start(self.qb_export_btn, False, False, 0)
        self.export_status = _cls(Gtk.Label(xalign=0), "status-ok")
        self.export_status.set_ellipsize(3)  # PANGO_ELLIPSIZE_END
        exp.pack_start(self.export_status, True, True, 0)
        self.open_export_btn = Gtk.Button(label="Open")
        self.open_export_btn.connect("clicked", lambda _b: self.last_export and open_path(self.last_export))
        self.open_export_btn.set_no_show_all(True)
        exp.pack_end(self.open_export_btn, False, False, 0)
        self.last_export = None
        box.pack_start(exp, False, False, 0)
        return box

    def _draw_dot(self, _col, cell, model, it, _data=None):
        color = model[it][5]
        if color.startswith("rgba"):
            cell.set_property("markup", "")
            return
        cell.set_property("markup", f'<span foreground="{color}" size="large">\u25cf</span>')

    def _on_range(self, btn, key):
        if btn.get_active():
            self.range_key = key
            self.refresh_summary()

    def set_range(self, key):
        self.range_buttons[key].set_active(True)
        self.range_key = key

    def current_summary(self):
        return self.engine.summary(self.range_key)

    def _color_order(self):
        order = list(self.engine.tasks)
        if self.engine.active_task and self.engine.active_task not in order:
            order.append(self.engine.active_task)
        return order

    def refresh_summary(self):
        s = self.current_summary()
        self._summary = s
        order = self._color_order()
        self.store.clear()
        show_money = bool(s.get("has_rates"))
        self.amount_col.set_visible(show_money)
        for r in s["rows"]:
            amount = fmt_money(r.get("amount")) if (show_money and r.get("rated")) else ""
            self.store.append([r["task"], fmt_dur(r["seconds"]), int(r["sessions"]),
                               f"{r['share']:.0f}%", float(r["share"]), theme.task_color(r["task"], order),
                               amount, 400])
        if show_money and s["rows"]:
            sessions = sum(int(r["sessions"]) for r in s["rows"])
            self.store.append(["Total", fmt_dur(s["total_seconds"]), sessions, "", 0.0,
                               "rgba(0,0,0,0)", fmt_money(s.get("total_amount")), 700])
        label = RANGE_LABELS[self.range_key]
        if s["rows"]:
            self.total_label.set_text(f"{label} \u00b7 {len(s['rows'])} task{'s' if len(s['rows']) != 1 else ''}")
            if show_money:
                self.total_label.set_text(self.total_label.get_text() + f" \u00b7 {fmt_money(s.get('total_amount'))}")
        else:
            self.total_label.set_text(f"{label}: no time logged")

        # KPI cards
        sessions = sum(int(r["sessions"]) for r in s["rows"])
        v, sub = self.kpi["total"]
        v.set_text(fmt_dur(s["total_seconds"]))
        sub.set_text(label)
        v, sub = self.kpi["sessions"]
        v.set_text(str(sessions))
        sub.set_text(f"across {len(s['rows'])} task{'s' if len(s['rows']) != 1 else ''}" if sessions else "none yet")
        v, sub = self.kpi["top"]
        if s["rows"] and s["rows"][0]["seconds"] > 0:
            top = s["rows"][0]
            v.set_text(top["task"])
            sub.set_text(f"{fmt_dur(top['seconds'])} \u00b7 {top['share']:.0f}% of time")
        else:
            v.set_text("\u2014")
            sub.set_text("no time logged")

        # size chart to the number of rows
        n = max(1, min(len(s["rows"]), 8))
        self.chart.set_size_request(-1, 24 + n * 34 if s["rows"] else 90)
        self.chart.queue_draw()
        self.refresh_header()

    def _draw_chart(self, widget, cr):
        alloc = widget.get_allocation()
        w, h = alloc.width, alloc.height
        c = self.colors()
        s = getattr(self, "_summary", None)
        rows = (s or {}).get("rows", [])
        cr.set_source_rgb(*theme.hex_rgb(c["card"]))
        cr.paint()
        if not rows:
            cr.set_source_rgb(*theme.hex_rgb(c["muted"]))
            cr.select_font_face("Sans")
            cr.set_font_size(13)
            msg = "No time logged for this range yet. Pick a task from the top bar to start."
            ext = cr.text_extents(msg)
            cr.move_to((w - ext.width) / 2, h / 2)
            cr.show_text(msg)
            return False
        rows = rows[:8]
        order = self._color_order()
        pad, gap = 6, 10
        label_w = min(220, max(100, int(w * 0.26)))
        value_w = 120
        bar_w = max(20, w - label_w - value_w - 2 * pad)
        row_h = max(16, min(26, (h - 2 * pad - gap * (len(rows) - 1)) / len(rows)))
        mx = max(r["seconds"] for r in rows) or 1
        cr.select_font_face("Sans")
        cr.set_font_size(min(13, row_h * 0.62))
        y = pad
        for r in rows:
            cy = y + row_h / 2
            col = theme.hex_rgb(theme.task_color(r["task"], order))
            # colour dot
            cr.set_source_rgb(*col)
            cr.arc(pad + 5, cy, 4.5, 0, 2 * math.pi)
            cr.fill()
            # track
            cr.set_source_rgb(*theme.hex_rgb(c["track"]))
            _rounded_rect(cr, label_w + pad, y, bar_w, row_h, row_h / 2)
            cr.fill()
            # bar with rounded pill ends
            frac = r["seconds"] / mx if mx else 0
            bw = bar_w * frac
            if r["seconds"] > 0:
                bw = max(bw, row_h)
                cr.set_source_rgb(*col)
                _rounded_rect(cr, label_w + pad, y, bw, row_h, row_h / 2)
                cr.fill()
            # name
            cr.set_source_rgb(*theme.hex_rgb(c["text"]))
            name = r["task"]
            while name and cr.text_extents(name).width > label_w - 26:
                name = name[:-2].rstrip() + "\u2026" if len(name) > 2 else ""
            ext = cr.text_extents(name)
            cr.move_to(label_w + pad - 10 - ext.width, cy + ext.height / 2)
            cr.show_text(name)
            # value
            txt = f"{fmt_dur(r['seconds'])}  ({r['share']:.0f}%)"
            cr.set_source_rgb(*theme.hex_rgb(c["muted"]))
            ext = cr.text_extents(txt)
            cr.move_to(w - pad - ext.width, cy + ext.height / 2)
            cr.show_text(txt)
            y += row_h + gap
        return False

    def on_export(self, _b=None):
        try:
            path = export_summary(self.current_summary(), RANGE_LABELS[self.range_key])
        except Exception as e:
            self.export_status.set_text(f"Export failed: {e}")
            return None
        self.last_export = path
        self.export_status.set_text(f"\u2713 Saved {os.path.basename(path)} to {os.path.dirname(path)}")
        self.open_export_btn.show()
        print(f"[{now().isoformat(timespec='seconds')}] exported {path}", flush=True)
        return path

    def on_export_quickbooks(self, _b=None):
        try:
            path = self.engine.export_quickbooks(self.range_key)
        except Exception as e:
            self.export_status.set_text(f"QuickBooks export failed: {e}")
            return None
        self.last_export = path
        self.export_status.set_text(f"\u2713 Saved {os.path.basename(path)} to {os.path.dirname(path)}")
        self.open_export_btn.show()
        print(f"[{now().isoformat(timespec='seconds')}] exported {path}", flush=True)
        return path

    # ------------------------------------------------ Manage Tasks tab
    def _build_manage(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=16)

        add = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.entry = Gtk.Entry()
        self.entry.set_placeholder_text("Add a new task\u2026")
        self.entry.connect("activate", self.on_add)
        add.pack_start(self.entry, True, True, 0)
        b = _cls(Gtk.Button(label="+ Add"), "primary")
        b.connect("clicked", self.on_add)
        add.pack_start(b, False, False, 0)
        box.pack_start(add, False, False, 0)

        mid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.tstore = Gtk.ListStore(str, str)
        self.ttree = Gtk.TreeView(model=self.tstore)
        self.ttree.set_reorderable(True)
        self.ttree.set_headers_visible(True)
        self.renderer = Gtk.CellRendererText()
        self.renderer.set_property("editable", True)
        self.renderer.set_property("ypad", 9)
        self.renderer.set_property("xpad", 6)
        self.renderer.connect("edited", self.on_cell_edited)
        self.renderer.connect("editing-started", lambda *_a: setattr(self, "_editing", True))
        self.renderer.connect("editing-canceled", lambda *_a: setattr(self, "_editing", False))
        self._editing = False
        col = Gtk.TreeViewColumn("Tasks (shown in this order in the top-bar menu)", self.renderer, text=0)
        col.set_expand(True)
        self.ttree.append_column(col)
        self.rate_renderer = Gtk.CellRendererText()
        self.rate_renderer.set_property("editable", True)
        self.rate_renderer.set_property("ypad", 9)
        self.rate_renderer.set_property("xpad", 6)
        self.rate_renderer.connect("edited", self.on_rate_edited)
        self.rate_renderer.connect("editing-started", lambda *_a: setattr(self, "_editing", True))
        self.rate_renderer.connect("editing-canceled", lambda *_a: setattr(self, "_editing", False))
        rate_col = Gtk.TreeViewColumn("Optional $/hour", self.rate_renderer, text=1)
        rate_col.set_min_width(130)
        self.ttree.append_column(rate_col)
        self.ttree.connect("key-press-event", self.on_tree_key)
        self.tstore.connect("row-deleted", self._on_rows_changed)
        self.tstore.connect("rows-reordered", self._on_rows_changed)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sw.add(self.ttree)
        list_card = _card((sw, True), pad=6)
        mid.pack_start(list_card, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        side.set_size_request(130, -1)
        for label, cb, klass in (("\u270e  Rename", self.on_rename, "side"),
                                 ("\u2191  Move Up", lambda _b: self.on_move(-1), "side"),
                                 ("\u2193  Move Down", lambda _b: self.on_move(1), "side"),
                                 ("\u2715  Remove", self.on_remove, "danger")):
            btn = _cls(Gtk.Button(label=label), klass)
            btn.connect("clicked", cb)
            side.pack_start(btn, False, False, 0)
        hint = _cls(Gtk.Label(xalign=0), "ttt-hint")
        hint.set_markup("Double-click to rename.\nDrag rows to reorder.\nPress Delete to remove.\n\n"
                        "Optional: click the $/hour\ncell to set an hourly rate.")
        hint.set_line_wrap(True)
        side.pack_end(hint, False, False, 4)
        mid.pack_start(side, False, False, 0)
        box.pack_start(mid, True, True, 0)

        self.manage_status = _cls(Gtk.Label(xalign=0), "muted")
        box.pack_start(self.manage_status, False, False, 0)

        # Optional QuickBooks details (collapsed by default, everything optional)
        self.qb_expander = Gtk.Expander(label="Optional QuickBooks details")
        qb_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8)
        name_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        name_row.pack_start(_cls(Gtk.Label(label="Your name", xalign=0), "muted"), False, False, 0)
        self.qb_name_entry = Gtk.Entry()
        self.qb_name_entry.set_placeholder_text("Optional \u2014 leave blank if you like")
        self.qb_name_entry.set_text(core.qb_name(self.engine.base_dir))
        self.qb_name_entry.connect("changed", self.on_qb_name_changed)
        name_row.pack_start(self.qb_name_entry, True, True, 0)
        qb_box.pack_start(name_row, False, False, 0)

        self.qstore = Gtk.ListStore(str, str, str, str)
        self.qtree = Gtk.TreeView(model=self.qstore)
        qt = Gtk.CellRendererText()
        qt.set_property("ypad", 6)
        qcol = Gtk.TreeViewColumn("Task", qt, text=0)
        qcol.set_expand(True)
        self.qtree.append_column(qcol)
        for idx, title in ((1, "Customer Name"), (2, "Service Type")):
            r = Gtk.CellRendererText()
            r.set_property("editable", True)
            r.set_property("ypad", 6)
            r.connect("edited", self.on_qb_cell_edited, idx)
            c = Gtk.TreeViewColumn(title, r, text=idx)
            c.set_min_width(150)
            self.qtree.append_column(c)
        br = Gtk.CellRendererCombo()
        self.qb_bill_model = Gtk.ListStore(str, str)
        for _k, label in core.QB_BILLABLE_CHOICES:
            self.qb_bill_model.append([label, _k])
        br.set_property("model", self.qb_bill_model)
        br.set_property("text-column", 0)
        br.set_property("editable", True)
        br.set_property("has-entry", False)
        br.set_property("ypad", 6)
        br.connect("edited", self.on_qb_billable_edited)
        bc = Gtk.TreeViewColumn("Billable (yes/no)", br, text=3)
        bc.set_min_width(130)
        self.qtree.append_column(bc)
        qsw = Gtk.ScrolledWindow()
        qsw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        qsw.set_min_content_height(120)
        qsw.set_max_content_height(180)
        qsw.set_propagate_natural_height(True)
        qsw.add(self.qtree)
        qb_box.pack_start(qsw, False, False, 0)
        qb_box.pack_start(_cls(Gtk.Label(
            label="Used only by Export for QuickBooks. Leave any or all blank. "
                  "Changes apply to sessions started from now on.", xalign=0), "ttt-hint"),
            False, False, 0)
        self.qb_expander.add(qb_box)
        box.pack_start(self.qb_expander, False, False, 0)

        # DATA FOLDER card
        df = _cls(Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10), "ttt-card")
        df.set_border_width(10)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        texts.pack_start(_cls(Gtk.Label(label="DATA FOLDER", xalign=0), "ttt-card-title"), False, False, 0)
        self.data_dir_label = Gtk.Label(xalign=0)
        self.data_dir_label.set_ellipsize(1)  # PANGO_ELLIPSIZE_START: keep the folder name visible
        texts.pack_start(self.data_dir_label, False, False, 0)
        texts.pack_start(_cls(Gtk.Label(
            label="Point to a synced folder (Dropbox, OneDrive, Nextcloud) for automatic backup.", xalign=0),
            "ttt-hint"), False, False, 0)
        df.pack_start(texts, True, True, 0)
        self.change_dir_btn = Gtk.Button(label="Change Folder…")
        self.change_dir_btn.set_valign(Gtk.Align.CENTER)
        self.change_dir_btn.connect("clicked", self.on_change_data_folder)
        df.pack_start(self.change_dir_btn, False, False, 0)
        self.reset_dir_btn = Gtk.Button(label="Reset")
        self.reset_dir_btn.set_valign(Gtk.Align.CENTER)
        self.reset_dir_btn.set_tooltip_text("Use the default data folder again")
        self.reset_dir_btn.connect("clicked", self.on_reset_data_folder)
        df.pack_start(self.reset_dir_btn, False, False, 0)
        box.pack_start(df, False, False, 0)
        self.refresh_data_folder()
        self._loading = False
        return box

    # ------------------------------------------------ optional QuickBooks details
    def refresh_qb(self):
        if not hasattr(self, "qstore"):
            return
        labels = dict((k, l) for k, l in core.QB_BILLABLE_CHOICES)
        self._qb_loading = True
        self.qstore.clear()
        for t in self.engine.tasks:
            d = self.engine.qb.get(t) or {}
            self.qstore.append([t, d.get("customer", ""), d.get("service", ""),
                                labels.get(d.get("billable", ""), "")])
        self._qb_loading = False

    def on_qb_name_changed(self, entry):
        try:
            core.save_qb_name(self.engine.base_dir, entry.get_text())
        except OSError as e:
            self.manage_status.set_text(f"Could not save the name: {e.strerror or e}")

    def _qb_task_at(self, path_str):
        i = int(path_str)
        tasks = self.engine.tasks
        return tasks[i] if 0 <= i < len(tasks) else None

    def on_qb_cell_edited(self, _r, path_str, new_text, idx):
        task = self._qb_task_at(path_str)
        if task is None:
            return
        field = "customer" if idx == 1 else "service"
        ok, msg = self.engine.set_qb(task, **{field: new_text})
        self.engine.read_tasks()
        self.refresh_qb()
        if msg:
            self.manage_status.set_text(msg)

    def on_qb_billable_edited(self, _r, path_str, new_text):
        task = self._qb_task_at(path_str)
        if task is None:
            return
        key = {l.lower(): k for k, l in core.QB_BILLABLE_CHOICES}.get((new_text or "").strip().lower(), "")
        ok, msg = self.engine.set_qb(task, billable=key)
        self.engine.read_tasks()
        self.refresh_qb()
        if msg:
            self.manage_status.set_text(msg)

    # ------------------------------------------------ data folder
    def refresh_data_folder(self):
        e = self.engine
        self.data_dir_label.set_text(core.shorten_home(e.dir, core.real_home()))
        self.data_dir_label.set_tooltip_text(e.dir)
        self.reset_dir_btn.set_sensitive(e.using_custom_dir)

    def _apply_data_folder(self, new_dir):
        ok, msg = core.switch_data_dir(self.engine, self.engine.base_dir, new_dir)
        if ok:
            self.engine.data_dir_warning = None
            print(f"[{now().isoformat(timespec='seconds')}] {msg}", flush=True)
        self.refresh_data_folder()
        self.refresh_tasks()
        self.app.refresh()
        self.refresh_summary()
        self.refresh_header()
        self.manage_status.set_text(("✓ " if ok else "") + msg)
        return ok, msg

    def on_change_data_folder(self, _b=None):
        dlg = Gtk.FileChooserDialog(title="Choose Data Folder", transient_for=self,
                                    action=Gtk.FileChooserAction.SELECT_FOLDER)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Use This Folder", Gtk.ResponseType.ACCEPT)
        dlg.set_current_folder(self.engine.dir)
        try:
            if dlg.run() == Gtk.ResponseType.ACCEPT:
                chosen = dlg.get_filename()
                if chosen:
                    self._apply_data_folder(chosen)
        finally:
            dlg.destroy()

    def on_reset_data_folder(self, _b=None):
        if self.engine.using_custom_dir:
            self._apply_data_folder(None)

    def refresh_tasks(self, select=None):
        if self._editing:
            return
        if select is None:
            select = self.selected_task()
        self._loading = True
        self.tstore.clear()
        rates = self.engine.rates
        for t in self.engine.tasks:
            self.tstore.append([t, fmt_rate(rates.get(t))])
        self.refresh_qb()
        self._loading = False
        if select in self.engine.tasks:
            i = self.engine.tasks.index(select)
            self.ttree.get_selection().select_path(Gtk.TreePath(i))

    def selected_task(self):
        model, it = self.ttree.get_selection().get_selected()
        return model[it][0] if it else None

    def _save(self, tasks, select=None, message=""):
        self.engine.write_tasks(tasks)
        self.engine.read_tasks()
        self.engine.prune_rates()
        self.refresh_tasks(select)
        self.app.on_tasks_updated()
        self.manage_status.set_text(message)

    def on_add(self, _w=None):
        tasks, ok, msg = task_add(self.engine.tasks, self.entry.get_text())
        if ok:
            name = tasks[-1]
            self.entry.set_text("")
            self._save(tasks, name, msg)
        else:
            self.manage_status.set_text(msg)
        self.entry.grab_focus()

    def on_remove(self, _w=None):
        sel = self.selected_task()
        if sel is None:
            self.manage_status.set_text("Select a task to remove.")
            return
        idx = self.engine.tasks.index(sel)
        tasks, ok, msg = task_remove(self.engine.tasks, sel)
        if ok:
            nxt = tasks[min(idx, len(tasks) - 1)] if tasks else None
            self.engine.drop_rate(sel)
            if self.engine.active_task == sel:
                msg += " (it is still being timed; it stays in the menu until you stop it)"
            self._save(tasks, nxt, msg)

    def on_move(self, delta):
        sel = self.selected_task()
        if sel is None:
            self.manage_status.set_text("Select a task to move.")
            return
        tasks, ok = task_move(self.engine.tasks, sel, delta)
        if ok:
            self._save(tasks, sel, "")

    def on_rename(self, _w=None):
        sel = self.selected_task()
        if sel is None:
            self.manage_status.set_text("Select a task to rename.")
            return
        path = Gtk.TreePath(self.engine.tasks.index(sel))
        self.ttree.set_cursor(path, self.ttree.get_column(0), True)

    def on_cell_edited(self, _r, path_str, new_text):
        self._editing = False
        i = int(path_str)
        if i >= len(self.engine.tasks):
            return
        old = self.engine.tasks[i]
        tasks, ok, msg = task_rename(self.engine.tasks, old, new_text)
        if ok:
            self.engine.rename_active(old, tasks[i])
            self.engine.rename_rate(old, tasks[i])
            self._save(tasks, tasks[i], msg)
        else:
            self.refresh_tasks(old)
            self.manage_status.set_text(msg)

    def on_rate_edited(self, _r, path_str, new_text):
        self._editing = False
        i = int(path_str)
        if i >= len(self.engine.tasks):
            return
        task = self.engine.tasks[i]
        ok, msg = self.engine.set_rate(task, new_text)
        self.refresh_tasks(task)
        if msg:
            self.manage_status.set_text(msg)
        if ok:
            self.refresh_summary()

    def on_tree_key(self, _w, event):
        if event.keyval == Gdk.KEY_Delete:
            self.on_remove()
            return True
        if event.keyval == Gdk.KEY_F2:
            self.on_rename()
            return True
        return False

    def _on_rows_changed(self, model, *_a):
        # Drag-and-drop reordering inside the TreeView.
        if self._loading:
            return
        order = [row[0] for row in model]
        if order != self.engine.tasks and sorted(order) == sorted(self.engine.tasks):
            sel = self.selected_task()
            GLib.idle_add(self._save, order, sel, "Reordered.")


# ================================================================ tray app
class TimeTheTask:
    def __init__(self):
        self.engine = TimerEngine()
        if self.engine.data_dir_warning:
            print(f"[{now().isoformat(timespec='seconds')}] {self.engine.data_dir_warning}", flush=True)
        self.window = None
        if self.engine.recovered:
            task, row = self.engine.recovered
            print(f"[{now().isoformat(timespec='seconds')}] previous session of {task} was left unfinished; "
                  f"logged {row}; starting idle", flush=True)

        self.ind = AppIndicator.Indicator.new(
            APP_ID, "timer-idle", AppIndicator.IndicatorCategory.APPLICATION_STATUS
        )
        self.ind.set_icon_theme_path(icon_dir())
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.ind.set_title(APP_NAME)
        self.menu = Gtk.Menu()
        self.ind.set_menu(self.menu)
        self.menu.connect("show", self.on_menu_show)
        self.engine.read_tasks()
        self.rebuild_menu()
        self.update_indicator()
        GLib.timeout_add_seconds(core.TICK_SECONDS, self.on_tick)
        # Check for sleep/wake every few seconds so the top bar goes idle promptly.
        GLib.timeout_add_seconds(SLEEP_CHECK_SECONDS, self._check_sleep_tick)
        # Shutdown, reboot, logout (and Ctrl+C / closing a terminal) send
        # SIGTERM/SIGHUP/SIGINT: stop and log the running task before exiting.
        self.sleep_detector = core.SleepDetector()
        self._watch_prepare_for_sleep()
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.on_signal)

    # ---------- window ----------
    def open_window(self, tab):
        if self.window is None:
            self.window = MainWindow(self)
        self.window.show_tab(tab)

    def on_tasks_updated(self):
        self.rebuild_menu()
        if self.window is not None:
            self.window.refresh_summary()

    # ---------- autostart ----------
    def autostart_enabled(self):
        return os.path.exists(autostart_file())

    def on_autostart(self, item):
        path = autostart_file()
        try:
            if item.get_active():
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("[Desktop Entry]\nType=Application\n"
                            f"Name={APP_NAME}\nComment=Track time spent on tasks from the top bar\n"
                            f"Exec={launch_command()}\nIcon={APP_ID}\nTerminal=false\n"
                            "X-GNOME-Autostart-enabled=true\n")
            elif os.path.exists(path):
                os.remove(path)
        except OSError as e:
            print(f"autostart change failed: {e}", flush=True)
            item.handler_block_by_func(self.on_autostart)
            item.set_active(self.autostart_enabled())
            item.handler_unblock_by_func(self.on_autostart)

    # ---------- sleep / suspend / lid close ----------
    def _watch_prepare_for_sleep(self):
        """Best effort: listen for logind PrepareForSleep on the system bus.
        A strictly confined snap may not be allowed to; the monotonic-vs-wall
        fallback in check_sleep() covers that case, so failures are ignored."""
        self._sleep_bus = None
        try:
            from gi.repository import Gio
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            bus.signal_subscribe("org.freedesktop.login1", "org.freedesktop.login1.Manager",
                                 "PrepareForSleep", "/org/freedesktop/login1", None,
                                 Gio.DBusSignalFlags.NONE, self._on_prepare_for_sleep)
            self._sleep_bus = bus
        except Exception as e:
            print(f"[{now().isoformat(timespec='seconds')}] sleep signal not available ({e}); "
                  "using clock-based sleep detection", flush=True)

    def _on_prepare_for_sleep(self, _conn, _sender, _path, _iface, _signal, params, *_data):
        try:
            going_to_sleep = bool(params.unpack()[0])
        except Exception:
            return
        self.on_prepare_for_sleep(going_to_sleep)

    def on_prepare_for_sleep(self, going_to_sleep):
        if going_to_sleep and self.engine.active_task:
            row = self.engine.stop()
            print(f"[{now().isoformat(timespec='seconds')}] computer going to sleep; stopped and logged {row}",
                  flush=True)
            self.refresh()
        self.sleep_detector.reset()

    def _check_sleep_tick(self):
        if self.check_sleep() is not None:
            self.refresh()
        return True

    def check_sleep(self):
        """Fallback sleep detection. If the computer slept while a task was
        running, stop and log it as ending just before the sleep began."""
        before = self.sleep_detector.check()
        if before is None:
            return None
        e = self.engine
        if not e.active_task or before < e.start_dt:
            return None  # nothing running, or the sleep began before this session started
        end = before
        if end >= e.clock():
            return None
        row = e.stop(end_time=end)
        print(f"[{now().isoformat(timespec='seconds')}] computer was asleep; stopped and logged {row}", flush=True)
        self.refresh()
        return row

    # ---------- timer actions ----------
    def on_stop(self, _w=None):
        self.check_sleep()
        row = self.engine.stop()
        if row:
            print(f"[{now().isoformat(timespec='seconds')}] logged {row}", flush=True)
        self.refresh()

    def on_task(self, _w, task):
        self.check_sleep()
        if self.engine.select(task) == "noop":
            return  # misclick on the running task: keep running
        print(f"[{now().isoformat(timespec='seconds')}] started {task}", flush=True)
        self.refresh()

    def on_quit(self, _w=None):
        self.engine.quit()
        Gtk.main_quit()

    def on_signal(self):
        """Termination signal (shutdown, reboot, logout): stop and log the running task."""
        stamp = now().isoformat(timespec="seconds")
        try:
            row = self.engine.quit()  # runs on the main loop: safe and synchronous
            if row:
                print(f"[{stamp}] termination signal received; stopped and logged {row}", flush=True)
            else:
                print(f"[{stamp}] termination signal received; no task was running", flush=True)
        except Exception as e:  # never hang the shutdown
            print(f"[{stamp}] termination signal received; could not log the running task: {e}", flush=True)
        Gtk.main_quit()
        return GLib.SOURCE_REMOVE

    def open_timeline(self, _w=None):
        if getattr(self, "timeline", None) is None:
            from .timeline import TimelineWindow
            self.timeline = TimelineWindow(self)
        self.timeline.present_day()

    def on_export_menu(self, _w=None):
        self.open_window(0)
        self.window.on_export()

    # ---------- display ----------
    def update_indicator(self):
        e = self.engine
        if e.active_task:
            self.ind.set_icon_full("timer-active", f"Timing {e.active_task}")
            self.ind.set_label(f"{trunc(e.active_task)} \u00b7 {fmt_dur(e.elapsed())}", "XXXXXXXXXXXXXXXXXX \u00b7 00h 00m")
        else:
            self.ind.set_icon_full("timer-idle", f"{APP_NAME} (idle)")
            self.ind.set_label("", "XXXXXXXXXXXXXXXXXX \u00b7 00h 00m")

    def rebuild_menu(self):
        e = self.engine
        e.read_tasks()
        for c in self.menu.get_children():
            self.menu.remove(c)

        if e.active_task:
            stop = Gtk.MenuItem(label=f"\u23f9 Stop: {e.active_task} ({fmt_dur(e.elapsed())})")
            stop.connect("activate", self.on_stop)
        else:
            stop = Gtk.MenuItem(label="\u23f9 Stop Timer")
            stop.set_sensitive(False)
        self.menu.append(stop)
        self.menu.append(Gtk.SeparatorMenuItem())

        if not e.tasks:
            it = Gtk.MenuItem(label="Add your first task\u2026")
            it.connect("activate", lambda _w: self.open_window(1))
            self.menu.append(it)
        for t in e.tasks:
            it = Gtk.MenuItem(label=("\u25cf " + t) if t == e.active_task else "    " + t)
            it.connect("activate", self.on_task, t)
            self.menu.append(it)
        if e.active_task and e.active_task not in e.tasks:
            it = Gtk.MenuItem(label="\u25cf " + e.active_task + "  (not in tasks.txt)")
            it.connect("activate", self.on_task, e.active_task)
            self.menu.append(it)
        self.menu.append(Gtk.SeparatorMenuItem())

        today = Gtk.MenuItem(label=f"Today: {fmt_dur(e.today())}")
        today.set_sensitive(False)
        self.menu.append(today)

        m = Gtk.MenuItem(label="Time Summary\u2026")
        m.connect("activate", lambda _w: self.open_window(0))
        self.menu.append(m)
        m = Gtk.MenuItem(label="Manage Tasks\u2026")
        m.connect("activate", lambda _w: self.open_window(1))
        self.menu.append(m)
        m = Gtk.MenuItem(label="Edit Past Entries\u2026")
        m.connect("activate", self.open_timeline)
        self.menu.append(m)
        m = Gtk.MenuItem(label="Export Spreadsheet\u2026")
        m.connect("activate", self.on_export_menu)
        self.menu.append(m)
        self.menu.append(Gtk.SeparatorMenuItem())

        m = Gtk.MenuItem(label="Open Time Log (CSV)")
        m.connect("activate", lambda _w: open_path(e.log_file))
        self.menu.append(m)
        m = Gtk.MenuItem(label="Open Tasks File")
        m.connect("activate", lambda _w: open_path(e.tasks_file))
        self.menu.append(m)
        auto = Gtk.CheckMenuItem(label="Start at Login")
        auto.set_active(self.autostart_enabled())
        auto.connect("toggled", self.on_autostart)
        self.menu.append(auto)
        self.menu.append(Gtk.SeparatorMenuItem())
        q = Gtk.MenuItem(label="Quit")
        q.connect("activate", self.on_quit)
        self.menu.append(q)
        self.menu.show_all()

    def refresh(self):
        self.update_indicator()
        self.rebuild_menu()
        if self.window is not None and self.window.get_visible():
            self.window.refresh_summary()

    def on_menu_show(self, _m):
        self.check_sleep()
        self.refresh()

    def on_tick(self):
        self.check_sleep()
        self.engine.heartbeat()  # last_seen in state.json, every 15 s while running
        self.update_indicator()
        if self.engine.tasks_changed():
            self.rebuild_menu()
            if self.window is not None:
                self.window.refresh_tasks()
        if self.window is not None and self.window.get_visible():
            self.window.refresh_summary()
        return True


def main():
    d = core.data_dir()
    lock = SingleInstanceLock(os.path.join(d, f"{APP_ID}.lock"))
    if not lock.acquire():
        print(f"{APP_NAME} is already running; exiting.", flush=True)
        return 0
    app = TimeTheTask()
    Gtk.main()
    # Gtk.main() can also end if the display connection is lost (logout / shutdown).
    if app.engine.active_task:
        try:
            row = app.engine.quit()
            print(f"[{now().isoformat(timespec='seconds')}] exiting; stopped and logged {row}", flush=True)
        except Exception as e:
            print(f"[{now().isoformat(timespec='seconds')}] exiting; could not log the running task: {e}",
                  flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
