"""Time the Task - visual day timeline for editing past entries.

A calendar-style day view: each logged entry is a coloured block on a
vertical time axis. Drag a block's top or bottom edge to resize it (snaps to
5 minutes), click an empty spot to add a block there, click a block to change
its task, type exact times (optional), split it or delete it.
"""
from datetime import datetime, timedelta

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk, GLib  # noqa: E402

from . import theme
from .core import fmt_dur
from .logedit import Log, LogChanged, resize_edge, snap_time, new_block_span, gap_at

HOUR_PX = 56
GUTTER = 64
EDGE_PX = 7
TOP_PAD = 10


def _fmt_t(t):
    return t.strftime("%-I:%M %p").lower().replace(" am", " am").replace(" pm", " pm")


def parse_time_text(text, base_date):
    """Parse an optional typed time: 9, 9:30, 9:30 am, 14:05, 2:05 PM.
    Blank -> (None, True). Returns (datetime or None, ok)."""
    s = (text or "").strip().lower().replace(".", "")
    if not s:
        return None, True
    ampm = None
    if s.endswith("am") or s.endswith("pm"):
        ampm = s[-2:]
        s = s[:-2].strip()
    try:
        if ":" in s:
            parts = s.split(":")
            h, m = int(parts[0]), int(parts[1])
            sec = int(parts[2]) if len(parts) > 2 and parts[2] else 0
        else:
            h, m, sec = int(s), 0, 0
    except ValueError:
        return None, False
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if not (0 <= h <= 24 and 0 <= m < 60 and 0 <= sec < 60) or (h == 24 and (m or sec)):
        return None, False
    return datetime.combine(base_date, datetime.min.time()) + timedelta(hours=h, minutes=m, seconds=sec), True


def parse_date_text(text):
    s = (text or "").strip()
    if not s:
        return None, True
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d %Y", "%B %d %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date(), True
        except ValueError:
            pass
    return None, False


def parse_duration_text(text):
    """Optional duration: 90 (minutes), 1:30 (h:mm), 1.5h, 45m. Blank -> None."""
    s = (text or "").strip().lower()
    if not s:
        return None, True
    try:
        if s.endswith("h"):
            return float(s[:-1]) * 3600, True
        if s.endswith("m"):
            return float(s[:-1]) * 60, True
        if ":" in s:
            h, m = s.split(":", 1)
            return int(h or 0) * 3600 + int(m or 0) * 60, True
        return float(s) * 60, True
    except ValueError:
        return None, False


class TimelineWindow(Gtk.Window):
    def __init__(self, app):
        super().__init__(title="Time the Task - Edit Past Entries")
        self.app = app
        self.engine = app.engine
        self.day = self.engine.clock().date()
        self.set_default_size(560, 760)
        try:
            import os
            from .core import icon_dir
            self.set_icon_from_file(os.path.join(icon_dir(), "time-the-task.svg"))
        except Exception:
            pass
        self.connect("delete-event", self._on_delete)
        self.log = Log(self.engine.log_file)
        self.drag = None
        self.message = ""

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        root.get_style_context().add_class("ttt-root")
        self.add(root)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin=10)
        self.prev_btn = Gtk.Button(label="\u25c0")
        self.prev_btn.set_tooltip_text("Previous day")
        self.prev_btn.connect("clicked", lambda _b: self.shift_day(-1))
        self.next_btn = Gtk.Button(label="\u25b6")
        self.next_btn.set_tooltip_text("Next day")
        self.next_btn.connect("clicked", lambda _b: self.shift_day(1))
        self.day_label = Gtk.Label()
        self.today_btn = Gtk.Button(label="Today")
        self.today_btn.connect("clicked", lambda _b: self.go_day(self.engine.clock().date()))
        nav.pack_start(self.prev_btn, False, False, 0)
        nav.pack_start(self.day_label, True, True, 0)
        nav.pack_start(self.today_btn, False, False, 0)
        nav.pack_start(self.next_btn, False, False, 0)
        root.pack_start(nav, False, False, 0)

        hint = Gtk.Label(label="Drag the top or bottom edge of a block to resize it.  "
                               "Click an empty spot to add a block.  Click a block to change or delete it.",
                         wrap=True, justify=Gtk.Justification.CENTER, margin_bottom=6)
        hint.get_style_context().add_class("muted")
        root.pack_start(hint, False, False, 0)

        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(400, TOP_PAD * 2 + 24 * HOUR_PX)
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                             | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.area.connect("draw", self.on_draw)
        self.area.connect("button-press-event", self.on_press)
        self.area.connect("button-release-event", self.on_release)
        self.area.connect("motion-notify-event", self.on_motion)
        self.scroll.add(self.area)
        root.pack_start(self.scroll, True, True, 0)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, margin=8)
        self.status = Gtk.Label(xalign=0)
        self.status.get_style_context().add_class("muted")
        self.total_label = Gtk.Label(xalign=1)
        bottom.pack_start(self.status, True, True, 4)
        bottom.pack_end(self.total_label, False, False, 4)
        root.pack_start(bottom, False, False, 0)
        self._scrolled_once = False

    def _on_delete(self, *_a):
        self.hide()
        return True

    # ------------------------------------------------ data
    def colors(self):
        w = self.app.window
        name = w.theme if w is not None else theme.load_theme(self.engine.base_dir)
        return theme.THEMES[name]

    def present_day(self, day=None):
        if day is not None:
            self.day = day
        self.reload()
        self.show_all()
        self.deiconify()
        self.present()
        if not self._scrolled_once:
            self._scrolled_once = True
            GLib.idle_add(self._scroll_to_first)

    def _scroll_to_first(self):
        ents = self.log.day_entries(self.day)
        hour = ents[0].start.hour if ents else 8
        if ents and ents[0].start.date() < self.day:
            hour = 0
        adj = self.scroll.get_vadjustment()
        adj.set_value(max(0, TOP_PAD + max(0, hour - 1) * HOUR_PX))
        return False

    def reload(self):
        self.log = Log(self.engine.log_file)
        self.day_label.set_markup(f"<b>{self.day.strftime('%A, %B %-d, %Y')}</b>")
        lo = datetime.combine(self.day, datetime.min.time())
        hi = lo + timedelta(days=1)
        total = 0.0
        for e in self.log.day_entries(self.day):
            a, b = max(e.start, lo), min(e.end, hi)
            total += max(0.0, (b - a).total_seconds())
        self.total_label.set_text(f"Day total: {fmt_dur(total)}")
        self.area.queue_draw()

    def shift_day(self, delta):
        self.go_day(self.day + timedelta(days=delta))

    def go_day(self, day):
        self.day = day
        self.status.set_text("")
        self.reload()

    def _changed(self, msg=""):
        self.app.refresh()
        if self.app.window is not None:
            self.app.window.refresh_summary()
        self.reload()
        self.status.set_text(msg)

    def save(self, msg):
        try:
            self.log.save()
        except LogChanged:
            self.reload()
            self.status.set_text("The time log changed while editing (a task was just logged). "
                                 "Showing the latest entries; please try again.")
            return False
        except OSError as e:
            self.reload()
            self.status.set_text(f"Could not save the time log: {e.strerror or e}")
            return False
        self._changed(msg)
        return True

    def task_color(self, name):
        order = list(self.engine.tasks)
        return theme.hex_rgb(theme.task_color(name, order))

    # ------------------------------------------------ geometry
    def day_lo(self):
        return datetime.combine(self.day, datetime.min.time())

    def y_of(self, t):
        lo = self.day_lo()
        return TOP_PAD + (t - lo).total_seconds() / 3600.0 * HOUR_PX

    def time_of(self, y):
        lo = self.day_lo()
        return lo + timedelta(seconds=(y - TOP_PAD) / HOUR_PX * 3600.0)

    def blocks(self):
        """(entry, visible_start, visible_end, clipped_top, clipped_bottom)."""
        lo, hi = self.day_lo(), self.day_lo() + timedelta(days=1)
        out = []
        for e in self.log.day_entries(self.day):
            vs, ve = max(e.start, lo), min(e.end, hi)
            out.append((e, vs, ve, e.start < lo, e.end > hi))
        return out

    def block_rect(self, vs, ve, width):
        y1, y2 = self.y_of(vs), self.y_of(ve)
        if y2 - y1 < 6:
            y2 = y1 + 6
        return GUTTER, y1, width - GUTTER - 16, y2 - y1

    def hit(self, x, y):
        """Return (kind, entry) where kind is 'top', 'bottom', 'body' or None."""
        width = self.area.get_allocated_width()
        for e, vs, ve, ct, cb in reversed(self.blocks()):
            bx, by, bw, bh = self.block_rect(vs, ve, width)
            if not (bx <= x <= bx + bw):
                continue
            # At a shared boundary the edge belongs to the block the pointer is
            # inside: above the line = upper block's bottom (drag up to shrink it
            # and leave a gap); below the line = lower block's top.
            if not (by <= y <= by + bh):
                continue
            if not ct and abs(y - by) <= EDGE_PX and bh > 2 * EDGE_PX:
                return "top", e
            if not cb and abs(y - (by + bh)) <= EDGE_PX and bh > 2 * EDGE_PX:
                return "bottom", e
            if not ct and y - by <= EDGE_PX:
                return "top", e
            if not cb and (by + bh) - y <= EDGE_PX:
                return "bottom", e
            return "body", e
        return None, None

    # ------------------------------------------------ drawing
    def on_draw(self, _w, cr):
        c = self.colors()
        width = self.area.get_allocated_width()
        height = self.area.get_allocated_height()
        cr.set_source_rgb(*theme.hex_rgb(c["bg"]))
        cr.paint()
        cr.select_font_face("Sans")
        # hour grid
        for h in range(25):
            y = TOP_PAD + h * HOUR_PX
            cr.set_source_rgb(*theme.hex_rgb(c["border"]))
            cr.set_line_width(1)
            cr.move_to(GUTTER - 6, y + 0.5)
            cr.line_to(width - 8, y + 0.5)
            cr.stroke()
            if h < 24:
                cr.set_source_rgb(*theme.hex_rgb(c["border"]))
                cr.set_dash([2, 4])
                cr.move_to(GUTTER - 6, y + HOUR_PX / 2 + 0.5)
                cr.line_to(width - 8, y + HOUR_PX / 2 + 0.5)
                cr.stroke()
                cr.set_dash([])
            if h < 24 or True:
                lab = datetime(2000, 1, 1, h % 24).strftime("%-I %p").lower() if h < 24 else "12 am"
                cr.set_source_rgb(*theme.hex_rgb(c["muted"]))
                cr.set_font_size(11)
                ext = cr.text_extents(lab)
                cr.move_to(GUTTER - 12 - ext.width, y + 4)
                cr.show_text(lab)
        blocks = self.blocks()
        preview = self.drag.get("preview") if self.drag else None
        for e, vs, ve, ct, cb in blocks:
            if preview and e.index in preview:
                s, en = preview[e.index]
                lo, hi = self.day_lo(), self.day_lo() + timedelta(days=1)
                vs, ve = max(s, lo), min(en, hi)
            bx, by, bw, bh = self.block_rect(vs, ve, width)
            r, g, b = self.task_color(e.task)
            cr.set_source_rgba(r, g, b, 0.85)
            self._round(cr, bx, by, bw, bh, 6)
            cr.fill()
            # edge handles
            cr.set_source_rgba(1, 1, 1, 0.55)
            cr.set_line_width(2)
            if not ct and bh > 14:
                cr.move_to(bx + bw / 2 - 14, by + 4)
                cr.line_to(bx + bw / 2 + 14, by + 4)
                cr.stroke()
            if not cb and bh > 14:
                cr.move_to(bx + bw / 2 - 14, by + bh - 4)
                cr.line_to(bx + bw / 2 + 14, by + bh - 4)
                cr.stroke()
            cr.set_source_rgb(1, 1, 1)
            name = e.task or "(no task)"
            cr.set_font_size(12)
            label = name
            times = f"{_fmt_t(vs)} \u2013 {_fmt_t(ve)}   {fmt_dur((ve - vs).total_seconds())}"
            if bh >= 34:
                cr.move_to(bx + 10, by + 17)
                cr.show_text(self._fit(cr, label, bw - 20))
                cr.set_font_size(10.5)
                cr.move_to(bx + 10, by + 31)
                cr.show_text(self._fit(cr, times, bw - 20))
            elif bh >= 14:
                cr.set_font_size(10.5)
                cr.move_to(bx + 10, by + bh / 2 + 4)
                cr.show_text(self._fit(cr, f"{label}   {times}", bw - 20))
        # running session (not editable here)
        eng = self.engine
        if eng.active_task and eng.start_dt:
            lo, hi = self.day_lo(), self.day_lo() + timedelta(days=1)
            nowt = eng.clock()
            if eng.start_dt < hi and nowt > lo:
                vs, ve = max(eng.start_dt, lo), min(nowt, hi)
                bx, by, bw, bh = self.block_rect(vs, ve, width)
                r, g, b = self.task_color(eng.active_task)
                cr.set_source_rgba(r, g, b, 0.35)
                self._round(cr, bx, by, bw, max(bh, 6), 6)
                cr.fill()
                cr.set_source_rgb(*theme.hex_rgb(c["text"]))
                cr.set_font_size(11)
                if bh >= 14:
                    cr.move_to(bx + 10, by + min(bh - 3, 16))
                    cr.show_text(self._fit(cr, f"{eng.active_task} (running now)", bw - 20))
        if not blocks and not (eng.active_task):
            cr.set_source_rgb(*theme.hex_rgb(c["muted"]))
            cr.set_font_size(13)
            msg = "No entries on this day. Click anywhere to add one."
            ext = cr.text_extents(msg)
            cr.move_to((width - ext.width) / 2, TOP_PAD + 7 * HOUR_PX)
            cr.show_text(msg)
        return False

    @staticmethod
    def _fit(cr, text, max_w):
        if cr.text_extents(text).width <= max_w:
            return text
        while text and cr.text_extents(text + "\u2026").width > max_w:
            text = text[:-1]
        return text + "\u2026"

    @staticmethod
    def _round(cr, x, y, w, h, r):
        import math
        r = max(0, min(r, w / 2, h / 2))
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    # ------------------------------------------------ mouse
    def _set_cursor(self, name):
        win = self.area.get_window()
        if win is None:
            return
        try:
            win.set_cursor(Gdk.Cursor.new_from_name(self.area.get_display(), name) if name else None)
        except Exception:
            pass

    def on_motion(self, _w, ev):
        if self.drag:
            self._drag_to(ev.y)
            return True
        kind, _e = self.hit(ev.x, ev.y)
        self._set_cursor("ns-resize" if kind in ("top", "bottom") else ("pointer" if kind == "body" else None))
        return False

    def on_press(self, _w, ev):
        if ev.button != 1:
            return False
        kind, e = self.hit(ev.x, ev.y)
        if kind in ("top", "bottom"):
            self.reload()  # fresh copy before editing
            e = self.log.find(e.index)
            self.drag = {"index": e.index, "edge": "start" if kind == "top" else "end",
                         "y0": ev.y, "moved": False, "preview": None, "entry": e}
            return True
        self.press_hit = (kind, e.index if e is not None else None, ev.x, ev.y)
        return True

    def _drag_to(self, y):
        d = self.drag
        if abs(y - d["y0"]) > 3:
            d["moved"] = True
        t = snap_time(self.time_of(y), self.day_lo())
        lo, hi = self.day_lo(), self.day_lo() + timedelta(days=1)
        t = max(lo - timedelta(days=1), min(hi + timedelta(days=1), t))
        # preview on a scratch copy
        scratch = Log(self.engine.log_file)
        e = scratch.find(d["index"])
        if e is None or not e.parsed:
            return
        before = {o.index: (o.start, o.end) for o in scratch.parsed()}
        resize_edge(scratch, d["index"], d["edge"], t)
        d["preview"] = {o.index: (o.start, o.end) for o in scratch.parsed()
                        if before.get(o.index) != (o.start, o.end)}
        d["target"] = t
        self.area.queue_draw()

    def on_release(self, _w, ev):
        if ev.button != 1:
            return False
        if self.drag:
            d = self.drag
            self.drag = None
            if d["moved"] and "target" in d:
                self.reload()
                if resize_edge(self.log, d["index"], d["edge"], d["target"]):
                    self.save("Saved.")
                else:
                    self.area.queue_draw()
            else:
                # a click on the edge opens the block, same as clicking it
                self.area.queue_draw()
                e = self.log.find(d["index"])
                if e is not None:
                    self.open_block_dialog(e)
            return True
        ph = getattr(self, "press_hit", None)
        self.press_hit = None
        if not ph:
            return False
        kind, index, x, y = ph
        if abs(x - ev.x) > 4 or abs(y - ev.y) > 4:
            return False
        self.reload()
        if kind == "body" and index is not None:
            e = self.log.find(index)
            if e is not None:
                self.open_block_dialog(e)
        elif kind is None:
            self.add_at(self.time_of(ev.y))
        return True

    # ------------------------------------------------ dialogs
    def _task_combo(self, current):
        combo = Gtk.ComboBoxText.new_with_entry()
        tasks = list(self.engine.read_tasks())
        if current and current not in tasks:
            tasks.append(current)
        for t in tasks:
            combo.append_text(t)
        combo.get_child().set_text(current or "")
        combo.get_child().set_placeholder_text("Task (optional)")
        return combo

    def add_at(self, t):
        span = new_block_span(self.log, self.day, t)
        if span is None:
            return
        s, e = span
        dlg = Gtk.Dialog(title="Add a time block", transient_for=self, modal=True)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Add", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        box.add(Gtk.Label(label=f"{_fmt_t(s)} \u2013 {_fmt_t(e)}", xalign=0))
        combo = self._task_combo("")
        combo.get_child().connect("activate", lambda _e: dlg.response(Gtk.ResponseType.OK))
        box.add(combo)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        start_e = Gtk.Entry(text=_fmt_t(s))
        end_e = Gtk.Entry(text=_fmt_t(e))
        grid.attach(Gtk.Label(label="Start", xalign=0), 0, 0, 1, 1)
        grid.attach(start_e, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label="End", xalign=0), 0, 1, 1, 1)
        grid.attach(end_e, 1, 1, 1, 1)
        exp = Gtk.Expander(label="Type exact times (optional)")
        exp.add(grid)
        box.add(exp)
        note = Gtk.Label(xalign=0)
        box.add(note)
        dlg.show_all()
        combo.get_child().grab_focus()
        resp = dlg.run()
        task = combo.get_child().get_text()
        st, ok1 = parse_time_text(start_e.get_text(), self.day)
        en, ok2 = parse_time_text(end_e.get_text(), self.day)
        dlg.destroy()
        if resp != Gtk.ResponseType.OK:
            return
        if ok1 and st is not None:
            s = st
        if ok2 and en is not None:
            e = en
            if e < s:
                e += timedelta(days=1)
        if e < s:
            e = s
        self.engine.read_tasks()
        task_clean = " ".join(task.split())
        self.log.add(task_clean, s, e, rate=self.engine.rate_for(task_clean) if task_clean else None,
                     qb=self.engine.qb_for(task_clean) if task_clean else None)
        self.save("Added a block.")

    def open_block_dialog(self, entry):
        idx = entry.index
        dlg = Gtk.Dialog(title="Edit time block", transient_for=self, modal=True)
        dlg.add_button("Delete", Gtk.ResponseType.REJECT)
        dlg.add_button("Split in two", 10)
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Save", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        combo = self._task_combo(entry.task)
        box.add(Gtk.Label(label="Task", xalign=0))
        box.add(combo)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        date_e = Gtk.Entry(text=entry.start.strftime("%Y-%m-%d"))
        start_e = Gtk.Entry(text=entry.start.strftime("%-I:%M:%S %p").lower())
        end_e = Gtk.Entry(text=entry.end.strftime("%-I:%M:%S %p").lower()
                          + (" (next day)" if entry.end.date() > entry.start.date() else ""))
        dur_e = Gtk.Entry(placeholder_text="optional, e.g. 45 or 1:30")
        for i, (lab, wdg) in enumerate([("Date", date_e), ("Start", start_e), ("End", end_e),
                                        ("Duration (minutes)", dur_e)]):
            grid.attach(Gtk.Label(label=lab, xalign=0), 0, i, 1, 1)
            grid.attach(wdg, 1, i, 1, 1)
        exp = Gtk.Expander(label="Type exact times (optional)")
        exp.add(grid)
        box.add(exp)
        box.add(Gtk.Label(label=f"{_fmt_t(entry.start)} \u2013 {_fmt_t(entry.end)}   "
                                f"{fmt_dur(entry.seconds)}", xalign=0))
        dlg.show_all()
        resp = dlg.run()
        task = combo.get_child().get_text()
        dtxt, stxt, etxt, durtxt = date_e.get_text(), start_e.get_text(), end_e.get_text(), dur_e.get_text()
        dlg.destroy()
        if resp == Gtk.ResponseType.CANCEL or resp == Gtk.ResponseType.DELETE_EVENT:
            return
        self.reload()
        e = self.log.find(idx)
        if e is None:
            return
        if resp == Gtk.ResponseType.REJECT:
            self.log.delete(idx)
            self.save("Deleted.")
            return
        if resp == 10:
            mid = e.start + (e.end - e.start) / 2
            mid = snap_time(mid, self.day_lo())
            if not (e.start < mid < e.end):
                mid = e.start + (e.end - e.start) / 2
            mid = mid.replace(microsecond=0)
            new_idx = self.log.split(idx, mid)
            if new_idx is None:
                self.status.set_text("This block is too short to split.")
                return
            self.save("Split into two blocks. Click the new block to change its task.")
            return
        # Save: blank fields keep the current value
        day, okd = parse_date_text(dtxt)
        if not okd or day is None:
            day = e.start.date()
        st, oks = parse_time_text(stxt, day)
        et_clean = etxt.replace("(next day)", "").strip()
        en, oke = parse_time_text(et_clean, day)
        dur, okdur = parse_duration_text(durtxt)
        start = st if (oks and st is not None) else datetime.combine(day, e.start.time())
        if oke and en is not None:
            end = en
            if "(next day)" in etxt and end < start + timedelta(days=1) and end.date() == start.date():
                if end <= start or e.end.date() > e.start.date():
                    end += timedelta(days=1)
            elif end < start:
                end += timedelta(days=1)
        else:
            end = datetime.combine(day, e.end.time())
            if e.end.date() > e.start.date():
                end += timedelta(days=1)
            if end < start:
                end += timedelta(days=1)
        if okdur and dur is not None:
            end = start + timedelta(seconds=dur)
        if end < start:
            end = start
        self.log.set_times(idx, start, end)
        task_clean = " ".join(task.split())
        if task_clean != e.task:
            self.engine.read_tasks()
            self.log.set_task(idx, task_clean,
                              rate=self.engine.rate_for(task_clean) if task_clean else None,
                              qb=self.engine.qb_for(task_clean) if task_clean else {})
        self.save("Saved.")
