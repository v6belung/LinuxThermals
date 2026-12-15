"""Main window: range selector, one chart per unit, sensor table.

Closing the window only hides it; the tray keeps sampling.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from . import chart  # noqa: E402
from .config import RANGES  # noqa: E402
from .sensors import FAN, UNIT_ORDER, UNIT_TITLES, fmt  # noqa: E402

if TYPE_CHECKING:
    from .app import App

RANGE_LABELS = {300: "5 min", 900: "15 min", 3600: "1 h", 6 * 3600: "6 h", 24 * 3600: "24 h"}

(C_KEY, C_TOGGLE_VIS, C_VISIBLE, C_COLOR, C_LABEL, C_NOW, C_MIN, C_MAX,
 C_EDITABLE, C_WEIGHT) = range(10)


class ChartArea(Gtk.DrawingArea):
    def __init__(self, win: "MainWindow", unit: str):
        super().__init__()
        self.win = win
        self.unit = unit
        self.set_size_request(-1, 150)
        self.set_vexpand(True)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._on_draw)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("leave-notify-event", lambda *_: win.set_hover(None))

    def _font(self) -> tuple[str, float]:
        """(family, pixel size) of the widget's GTK font, as the table uses."""
        desc = self.get_style_context().get_property("font", Gtk.StateFlags.NORMAL)
        size = desc.get_size() / Pango.SCALE
        if not desc.get_size_is_absolute():                  # points → pixels
            dpi = self.get_screen().get_resolution()
            size *= (dpi if dpi > 0 else 96.0) / 72.0
        return desc.get_family() or chart.DEFAULT_FONT[0], size or chart.DEFAULT_FONT[1]

    def _plot_width(self) -> int:
        return self.get_allocated_width() - chart.margin_l(self._font()[1]) - chart.MARGIN_R

    def _on_motion(self, _w, ev) -> None:
        pw = self._plot_width()
        frac = (ev.x - chart.margin_l(self._font()[1])) / pw if pw > 0 else -1
        self.win.set_hover(frac if 0 <= frac <= 1 else None)

    def _on_draw(self, _w, cr) -> bool:
        app = self.win.app
        w, h = self.get_allocated_width(), self.get_allocated_height()
        range_s = app.cfg.range_s
        tier = app.history.tier_for(range_s)
        ncols = max(2, min(self._plot_width() // 2, int(range_s / tier.res)))
        t1 = time.time()
        t0 = t1 - range_s
        cols = tier.columns(t0, t1, ncols)
        series = [chart.Series(app.label(s), self.win.colors.get(s.key, "#888888"),
                               tier.buckets(s.key, cols, ncols))
                  for s in app.visible_sensors(self.unit)]
        fg = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        hover = self.win.hover_frac
        chart.draw(cr, w, h, title=UNIT_TITLES[self.unit], unit=self.unit, series=series,
                   t0=t0, t1=t1, fg=(fg.red, fg.green, fg.blue), banded=tier.banded,
                   hover_col=None if hover is None else min(int(hover * ncols), ncols - 1),
                   font=self._font())
        return False


class MainWindow(Gtk.Window):
    def __init__(self, app: "App"):
        super().__init__(title="LinuxThermals")
        self.app = app
        self.hover_frac: Optional[float] = None
        self.colors: dict[str, str] = {}
        self._iters: dict[str, Gtk.TreeIter] = {}
        self._sensor_keys: tuple = ()
        # Any write to the edited row cancels a rename in progress, so table
        # updates pause while editing and a rebuild waits until it ends.
        self._editing = False
        self._rebuild_pending = False

        self.set_default_size(*app.cfg.window_size)
        self.set_icon_name("linuxthermals")
        self.set_wmclass("linuxthermals", "LinuxThermals")
        self.connect("delete-event", self._on_delete)
        self._focus_out_at = 0.0
        self.connect("focus-out-event", self._on_focus_out)

        header = Gtk.HeaderBar(title="LinuxThermals", show_close_button=True)
        self.set_titlebar(header)
        rbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        rbox.get_style_context().add_class("linked")
        group = None
        for r in RANGES:
            b = Gtk.RadioButton.new_with_label_from_widget(group, RANGE_LABELS[r])
            b.set_mode(False)
            group = group or b
            b.set_active(r == app.cfg.range_s)
            b.connect("toggled", self._on_range, r)
            rbox.pack_start(b, False, False, 0)
        header.pack_start(rbox)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(outer)

        self.infobar = Gtk.InfoBar(message_type=Gtk.MessageType.INFO)
        msg = Gtk.Label(xalign=0, wrap=True)
        msg.set_markup(
            "<b>No fan sensors found.</b> The motherboard's fan controller driver is "
            "probably not loaded. Check <tt>sensors-detect</tt>; common ones are "
            "<tt>nct6683</tt> (MSI), <tt>nct6775</tt> (ASUS/ASRock), <tt>it87</tt> "
            "(Gigabyte). Sensors that appear later are picked up automatically.")
        self.infobar.get_content_area().add(msg)
        self.infobar.set_no_show_all(True)
        outer.pack_start(self.infobar, False, False, 0)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        outer.pack_start(paned, True, True, 0)

        self.charts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.charts_box.set_border_width(8)
        self.charts = {u: ChartArea(self, u) for u in UNIT_ORDER}
        for c in self.charts.values():
            c.set_no_show_all(True)
            self.charts_box.pack_start(c, True, True, 0)

        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_size_request(470, -1)
        self.store = Gtk.TreeStore(str, bool, bool, str, str, str, str, str, bool, int)
        self.view = Gtk.TreeView(model=self.store)
        self._build_columns()
        sw.add(self.view)
        side.pack_start(sw, True, True, 0)
        hint = Gtk.Label(xalign=0, wrap=True)
        hint.set_markup("<small>Double-click a name to rename it; Enter saves, "
                        "Esc cancels, clear it to reset.</small>")
        hint.set_margin_start(6)
        hint.set_margin_end(6)
        hint.set_margin_top(4)
        hint.set_margin_bottom(6)
        side.pack_start(hint, False, False, 0)
        # Table on the left, charts on the right (reads better, and the table's
        # scrollbar no longer covers the values at the window edge).
        paned.pack1(side, resize=False, shrink=False)
        paned.pack2(self.charts_box, resize=True, shrink=False)

        self.rebuild()

    # ------------------------------------------------------------ table

    def _build_columns(self) -> None:
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        self.toggle_col = Gtk.TreeViewColumn("", toggle, active=C_VISIBLE, visible=C_TOGGLE_VIS)
        self.view.append_column(self.toggle_col)
        self.view.set_has_tooltip(True)
        self.view.connect("query-tooltip", self._on_query_tooltip)

        swatch = Gtk.CellRendererText(text="   ")
        col = Gtk.TreeViewColumn("", swatch)
        col.set_cell_data_func(swatch, self._swatch_data)
        self.view.append_column(col)

        # Not editable by default: GTK would then start a rename on a single
        # click of an already-selected row. Double-click (row-activated) makes
        # it editable just long enough to start the edit.
        self.name_cell = name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        name.connect("editing-started", self._on_editing_started)
        name.connect("editing-canceled", lambda _r: self._editing_done())
        name.connect("edited", self._on_edited)
        self.view.connect("row-activated", self._on_row_activated)
        col = self.name_col = Gtk.TreeViewColumn("Sensor", name, text=C_LABEL, weight=C_WEIGHT)
        col.set_expand(True)
        col.set_min_width(180)
        self.view.append_column(col)

        for title, idx in (("Now", C_NOW), ("Min", C_MIN), ("Max", C_MAX)):
            r = Gtk.CellRendererText(xalign=1.0)
            self.view.append_column(Gtk.TreeViewColumn(title, r, text=idx))

    def _swatch_data(self, _col, cell, model, it, _data) -> None:
        color = model[it][C_COLOR]
        cell.set_property("background-set", bool(color))
        if color:
            cell.set_property("background", color)

    def rebuild(self) -> None:
        """Repopulate the table (sensor set or visibility changed)."""
        if self._editing:
            self._rebuild_pending = True
            return
        self._rebuild_pending = False
        app = self.app
        self._recolor()
        expanded = {self.store[p][C_LABEL] for p in self._expanded_paths()}
        first = not self._iters
        self.store.clear()
        self._iters = {}
        for unit in UNIT_ORDER:
            sens = [s for s in app.sensors if s.unit == unit]
            if not sens:
                continue
            parent = self.store.append(None, ["", False, False, None, UNIT_TITLES[unit],
                                              "", "", "", False, Pango.Weight.BOLD])
            for s in sens:
                self._iters[s.key] = self.store.append(parent, [
                    s.key, True, app.is_visible(s), self.colors.get(s.key), app.label(s),
                    "", "", "", True, Pango.Weight.NORMAL])
            path = self.store.get_path(parent)
            if first or UNIT_TITLES[unit] in expanded:
                self.view.expand_row(path, False)
        self._sensor_keys = tuple(s.key for s in app.sensors)
        has_fans = any(s.unit == FAN for s in app.sensors)
        self.infobar.set_visible(not has_fans)
        if not has_fans:
            self.infobar.show_all()
        self.refresh()

    def _expanded_paths(self):
        out = []
        it = self.store.get_iter_first()
        while it:
            p = self.store.get_path(it)
            if self.view.row_expanded(p):
                out.append(p)
            it = self.store.iter_next(it)
        return out

    def _recolor(self) -> None:
        self.colors = {}
        for unit in UNIT_ORDER:
            for i, s in enumerate(self.app.visible_sensors(unit)):
                self.colors[s.key] = chart.PALETTE[i % len(chart.PALETTE)]

    def refresh(self) -> None:
        """New sample: update numbers and redraw charts."""
        app = self.app
        if tuple(s.key for s in app.sensors) != self._sensor_keys:
            self.rebuild()                # deferred while editing
            if not self._editing:
                return
        if not self._editing:
            self._update_rows()
        for unit, c in self.charts.items():
            c.set_visible(bool(app.visible_sensors(unit)))
            c.queue_draw()

    def _update_rows(self) -> None:
        h = self.app.history
        ext = h.extremes(self.app.cfg.range_s, time.time())
        for s in self.app.sensors:
            it = self._iters.get(s.key)
            if it is None:
                continue
            lo, hi = ext.get(s.key, (None, None))
            self.store.set(it, C_NOW, fmt(h.latest.get(s.key), s.unit),
                           C_MIN, fmt(lo, s.unit), C_MAX, fmt(hi, s.unit))

    def _key_at(self, path: str) -> Optional[str]:
        key = self.store[path][C_KEY]
        return key or None

    def _on_toggled(self, _r, path: str) -> None:
        key = self._key_at(path)
        if key:
            self.app.set_visible(key, not self.store[path][C_VISIBLE])

    def _on_row_activated(self, _view, path: Gtk.TreePath, column) -> None:
        if column is self.name_col:
            self.start_rename(path)

    def start_rename(self, path: Gtk.TreePath) -> None:
        if not self.store[path][C_EDITABLE]:          # category row
            return
        self.name_cell.set_property("editable", True)
        self.view.set_cursor(path, self.name_col, True)
        self.name_cell.set_property("editable", False)

    def tooltip_at(self, x: int, y: int) -> Optional[tuple[Gtk.TreePath, str]]:
        """Checkbox tooltip for widget coordinates (x, y), if over one."""
        ok, x, y, _model, path, _it = self.view.get_tooltip_context(x, y, False)
        if not ok:
            return None
        hit = self.view.get_path_at_pos(x, y)
        if not hit or hit[1] is not self.toggle_col or not self.store[path][C_TOGGLE_VIS]:
            return None
        return path, "Show on the chart and in the tray tooltip"

    def _on_query_tooltip(self, view, x, y, keyboard, tooltip) -> bool:
        if keyboard:
            return False
        hit = self.tooltip_at(x, y)
        if hit is None:
            return False
        tooltip.set_text(hit[1])
        view.set_tooltip_cell(tooltip, hit[0], self.toggle_col, None)
        return True

    def _on_editing_started(self, _r, _editable, _path) -> None:
        self._editing = True

    def _editing_done(self) -> None:
        self._editing = False
        if self._rebuild_pending:
            self.rebuild()

    def _on_edited(self, _r, path: str, text: str) -> None:
        self._editing = False
        key = self._key_at(path)
        if key:
            self.app.set_label(key, text)       # rebuilds the table
        self._editing_done()

    # ------------------------------------------------------------ misc

    def set_hover(self, frac: Optional[float]) -> None:
        if frac != self.hover_frac:
            self.hover_frac = frac
            for c in self.charts.values():
                c.queue_draw()

    def _on_range(self, button: Gtk.RadioButton, r: int) -> None:
        if button.get_active():
            self.app.set_range(r)
            self.refresh()

    def _on_delete(self, *_a) -> bool:
        self.remember_size()
        self.hide()
        return True

    def remember_size(self) -> None:
        if self.get_visible():
            w, h = self.get_size()
            self.app.set_window_size(w, h)

    def _on_focus_out(self, *_a) -> bool:
        self._focus_out_at = time.monotonic()
        return False

    def toggle(self) -> None:
        # A panel click may take focus first, so "was focused a moment ago"
        # also counts as focused: the click then hides instead of re-raising.
        recently = time.monotonic() - self._focus_out_at < 0.4
        if self.get_visible() and (self.is_active() or recently):
            self._on_delete()
        else:
            self.present_window()

    def present_window(self) -> None:
        self.show_all()
        self.refresh()
        self.present_with_time(Gtk.get_current_event_time() or Gdk.CURRENT_TIME)
