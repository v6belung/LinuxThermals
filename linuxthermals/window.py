"""Main window: range selector, one chart per unit, sensor table.

Charts follow "now" unless scrolled back (wheel, drag or the scrollbar under
them) through the stored 24 h; all charts and the table's min/max share the
viewed window. "Now" or reopening the window returns to live.
Closing the window only hides it; the tray keeps sampling.
"""
from __future__ import annotations

import time
from typing import TYPE_CHECKING, Optional

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402
import cairo  # noqa: E402

from . import chart  # noqa: E402
from .config import RANGES  # noqa: E402
from .sensors import FAN, UNIT_ORDER, UNIT_TITLES, fmt  # noqa: E402

if TYPE_CHECKING:
    from .app import App

RANGE_LABELS = {300: "5 min", 900: "15 min", 3600: "1 h", 6 * 3600: "6 h", 24 * 3600: "24 h"}

DRAG_THRESHOLD_PX = 4    # a click on a chart is not a pan

# Tree store columns. Category rows have an empty key and no checkbox.
C_KEY, C_TOGGLE_VIS, C_VISIBLE, C_COLOR, C_LABEL, C_NOW, C_MIN, C_MAX, C_WEIGHT = range(9)


class LineSwatch(Gtk.CellRenderer):
    """Table legend: the series' line sample (colour + dash), as in the chart."""
    WIDTH = 30

    def __init__(self):
        super().__init__()
        self.style: Optional[tuple] = None      # (colour, dash), set per row
        self.set_fixed_size(self.WIDTH, -1)

    def do_render(self, cr: cairo.Context, _widget, _bg, area, _flags) -> None:
        if self.style:
            pad = 4
            chart.draw_swatch(cr, area.x + pad, area.y + area.height / 2,
                              area.width - 2 * pad, *self.style, width=3.0)


class ChartArea(Gtk.DrawingArea):
    def __init__(self, win: "MainWindow", unit: str):
        super().__init__()
        self.win = win
        self.unit = unit
        self.set_size_request(-1, 150)
        self.set_vexpand(True)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
                        | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK
                        | Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
        self._drag: Optional[list] = None       # [x, view end at press, moving]
        self.connect("draw", self._on_draw)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("scroll-event", self._on_scroll)
        self.connect("button-press-event", self._on_press)
        self.connect("button-release-event", self._on_release)
        self.connect("leave-notify-event", lambda *_: win.set_hover(None))

    def _font(self) -> tuple[str, float]:
        """(family, pixel size) of the widget's GTK font, as the table uses."""
        desc = self.get_style_context().get_property("font", Gtk.StateFlags.NORMAL)
        size = desc.get_size() / Pango.SCALE
        if not desc.get_size_is_absolute():                  # points → pixels
            dpi = self.get_screen().get_resolution()
            size *= (dpi if dpi > 0 else 96.0) / 72.0
        return desc.get_family() or chart.DEFAULT_FONT[0], size or chart.DEFAULT_FONT[1]

    def _layout(self) -> tuple[float, float]:
        return chart.h_layout(self.get_allocated_width(), self._font()[1])

    def _on_motion(self, _w, ev) -> None:
        px, pw = self._layout()
        if self._drag is not None and pw > 0:
            x0, end0, moving = self._drag
            if moving or abs(ev.x - x0) >= DRAG_THRESHOLD_PX:
                self._drag[2] = True
                self.win.pan_to(end0 - (ev.x - x0) / pw * self.win.app.cfg.range_s)
        frac = (ev.x - px) / pw if pw > 0 else -1
        self.win.set_hover(frac if 0 <= frac <= 1 else None)

    def _on_scroll(self, _w, ev) -> bool:
        """Wheel up/left = back in time, a tenth of the range per notch."""
        d = {Gdk.ScrollDirection.UP: -1, Gdk.ScrollDirection.LEFT: -1,
             Gdk.ScrollDirection.DOWN: 1, Gdk.ScrollDirection.RIGHT: 1}.get(ev.direction)
        if d is None:                                       # smooth scrolling
            ok, dx, dy = ev.get_scroll_deltas()
            d = (dx + dy) if ok else 0
        if d:
            self.win.pan_by(d * self.win.app.cfg.range_s / 10)
        return True

    def _on_press(self, _w, ev) -> bool:
        if ev.button == 1 and ev.type == Gdk.EventType.BUTTON_PRESS:
            self._drag = [ev.x, self.win.view_end_or_now(), False]
        return False

    def _on_release(self, _w, ev) -> bool:
        if ev.button == 1:
            self._drag = None
        return False

    def _style(self, key: str, buckets) -> tuple:
        color, dash = self.win.styles.get(key, ("#888888", ()))
        return color, buckets, dash

    def _on_draw(self, _w, cr) -> bool:
        app = self.win.app
        w, h = self.get_allocated_width(), self.get_allocated_height()
        range_s = app.cfg.range_s
        end = self.win.view_end
        tier = app.history.tier_for(range_s, end)
        t0, t1, ncols = tier.grid(range_s, self.win.view_end_or_now(),
                                  int(self._layout()[1]) // 2)
        cols = tier.columns(t0, t1, ncols)
        series = [chart.Series(s.label, *self._style(s.key, tier.buckets(s.key, cols, ncols)),
                               now=app.history.latest.get(s.key))
                  for s in app.visible_sensors(self.unit)]
        fg = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        hover = self.win.hover_frac
        chart.draw(cr, w, h, title=UNIT_TITLES[self.unit], unit=self.unit, series=series,
                   t0=t0, t1=t1, fg=(fg.red, fg.green, fg.blue), banded=True,
                   hover_col=None if hover is None else min(int(hover * ncols), ncols - 1),
                   font=self._font())
        return False


# Thick timeline scrollbar: themes draw a thin (often hover-only) slider,
# too small a target for dragging through 24 h.
TIMELINE_CSS = b"""
scrollbar.lt-timeline, scrollbar.lt-timeline trough {
    min-height: 22px;
}
scrollbar.lt-timeline trough {
    background-color: alpha(currentColor, 0.10);
    border-radius: 6px;
}
scrollbar.lt-timeline slider {
    min-height: 22px;
    min-width: 80px;
    margin: 0;
    border: none;
    border-radius: 6px;
}
"""


def _install_css() -> None:
    provider = Gtk.CssProvider()
    provider.load_from_data(TIMELINE_CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class MainWindow(Gtk.Window):
    def __init__(self, app: "App"):
        super().__init__(title="LinuxThermals")
        _install_css()
        self.app = app
        self.hover_frac: Optional[float] = None
        self.view_end: Optional[float] = None    # None = live, else end of viewed window
        self.styles: dict[str, tuple[str, tuple]] = {}    # key → (colour, dash)
        self._iters: dict[str, Gtk.TreeIter] = {}
        self._sensor_keys: tuple = ()

        self.set_default_size(*app.cfg.window_size)
        self.set_icon_name("linuxthermals")
        self.set_wmclass("linuxthermals", "LinuxThermals")
        self.connect("delete-event", self._on_delete)
        self._focus_out_at = 0.0
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("style-updated", self._on_style_updated)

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
        self.header = header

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

        self.adj = Gtk.Adjustment()
        self._adj_handler = self.adj.connect("value-changed", self._on_adj)
        scroll = Gtk.Scrollbar(orientation=Gtk.Orientation.HORIZONTAL, adjustment=self.adj)
        scroll.get_style_context().add_class("lt-timeline")
        scroll.set_valign(Gtk.Align.CENTER)
        self.now_button = Gtk.Button(label="Now", tooltip_text="Back to the live view",
                                     image=Gtk.Image.new_from_icon_name(
                                         "go-last-symbolic", Gtk.IconSize.BUTTON),
                                     always_show_image=True,
                                     image_position=Gtk.PositionType.RIGHT)
        self.now_button.connect("clicked", lambda *_: self.pan_to(None))
        timeline = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        timeline.set_margin_start(8)
        timeline.set_margin_end(8)
        timeline.set_margin_bottom(8)
        timeline.pack_start(scroll, True, True, 0)
        timeline.pack_start(self.now_button, False, False, 0)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        right.pack_start(self.charts_box, True, True, 0)
        right.pack_start(timeline, False, False, 0)

        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        sw.set_size_request(470, -1)
        self.store = Gtk.TreeStore(str, bool, bool, str, str, str, str, str, int)
        self.view = Gtk.TreeView(model=self.store)
        self._build_columns()
        sw.add(self.view)
        # Table on the left, charts on the right (reads better, and the table's
        # scrollbar doesn't cover the values at the window edge).
        paned.pack1(sw, resize=False, shrink=False)
        paned.pack2(right, resize=True, shrink=False)

        self.rebuild()

    # ------------------------------------------------------------ table

    def _build_columns(self) -> None:
        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self._on_toggled)
        self.view.append_column(
            Gtk.TreeViewColumn("", toggle, active=C_VISIBLE, visible=C_TOGGLE_VIS))

        swatch = LineSwatch()
        col = Gtk.TreeViewColumn("", swatch)
        col.set_cell_data_func(swatch, self._swatch_data)
        self.view.append_column(col)

        name = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn("Sensor", name, text=C_LABEL, weight=C_WEIGHT)
        col.set_expand(True)
        col.set_min_width(180)
        self.view.append_column(col)

        for title, idx in (("Now", C_NOW), ("Min", C_MIN), ("Max", C_MAX)):
            r = Gtk.CellRendererText(xalign=1.0)
            self.view.append_column(Gtk.TreeViewColumn(title, r, text=idx))

    def _swatch_data(self, _col, cell, model, it, _data) -> None:
        cell.style = self.styles.get(model[it][C_KEY]) if model[it][C_COLOR] else None

    def rebuild(self) -> None:
        """Repopulate the table (sensor set or visibility changed)."""
        app = self.app
        self._recolor()
        expanded = {r[C_LABEL] for r in self.store if self.view.row_expanded(r.path)}
        first = not self._iters
        self.store.clear()
        self._iters = {}
        for unit in UNIT_ORDER:
            sens = [s for s in app.sensors if s.unit == unit]
            if not sens:
                continue
            parent = self.store.append(None, ["", False, False, None, UNIT_TITLES[unit],
                                              "", "", "", Pango.Weight.BOLD])
            for s in sens:
                self._iters[s.key] = self.store.append(parent, [
                    s.key, True, app.is_visible(s), self.styles.get(s.key, ("",))[0], s.label,
                    "", "", "", Pango.Weight.NORMAL])
            if first or UNIT_TITLES[unit] in expanded:
                self.view.expand_row(self.store.get_path(parent), False)
        self._sensor_keys = tuple(s.key for s in app.sensors)
        has_fans = any(s.unit == FAN for s in app.sensors)
        self.infobar.set_visible(not has_fans)
        if not has_fans:
            self.infobar.show_all()
        self.refresh()

    def _dark_theme(self) -> bool:
        fg = self.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        return fg.red + fg.green + fg.blue > 1.5         # light text = dark theme

    def _recolor(self) -> None:
        """Colour by component family, line style by rank within the family
        in each chart (see chart.styles)."""
        dark = self._dark_theme()
        self.styles = {}
        for unit in UNIT_ORDER:
            self.styles.update(chart.styles(self.app.visible_sensors(unit), dark))

    def _on_style_updated(self, _w) -> None:
        if self._sensor_keys:                            # theme switched at runtime
            self.rebuild()

    def refresh(self) -> None:
        """New sample: update numbers and redraw charts."""
        app = self.app
        if tuple(s.key for s in app.sensors) != self._sensor_keys:
            self.rebuild()                # calls back here
            return
        self._update_rows()
        self._update_scroll()
        for unit, c in self.charts.items():
            c.set_visible(bool(app.visible_sensors(unit)))
            c.queue_draw()

    def _update_rows(self) -> None:
        h = self.app.history
        live = self.view_end is None
        ext = h.extremes(self.app.cfg.range_s, self.view_end_or_now(), live)
        for s in self.app.sensors:
            it = self._iters.get(s.key)
            if it is None:
                continue
            lo, hi = ext.get(s.key, (None, None))
            self.store.set(it, C_NOW, fmt(h.latest.get(s.key), s.unit),
                           C_MIN, fmt(lo, s.unit), C_MAX, fmt(hi, s.unit))

    def _on_toggled(self, _r, path: str) -> None:
        key = self.store[path][C_KEY]
        if key:
            self.app.set_visible(key, not self.store[path][C_VISIBLE])

    # ------------------------------------------------------------ panning

    def view_end_or_now(self) -> float:
        return self.view_end if self.view_end is not None else self.app.history.live_end()

    def pan_by(self, dt: float) -> None:
        self.pan_to(self.view_end_or_now() + dt)

    def pan_to(self, end: Optional[float]) -> None:
        """Show the window ending at ``end``; None, or now or later, = live.
        Clamped so the view never starts before the oldest stored sample."""
        if end is not None:
            now = self.app.history.live_end()
            rng = self.app.cfg.range_s
            first = self.app.history.oldest()
            if first is not None:
                end = max(end, first + rng)
            if first is None or end >= now:
                end = None
        if end != self.view_end:
            self.view_end = end
            self.refresh()

    def _update_scroll(self) -> None:
        """Scrollbar spans the stored history; the thumb is the viewed range."""
        now = self.app.history.live_end()
        rng = self.app.cfg.range_s
        first = self.app.history.oldest()
        lower = min(first if first is not None else now, now - rng)
        end = self.view_end_or_now()
        self.adj.handler_block(self._adj_handler)
        self.adj.configure(end - rng, lower, now, rng / 10, rng, rng)
        self.adj.handler_unblock(self._adj_handler)
        live = self.view_end is None
        self.now_button.set_sensitive(not live)
        ctx = self.now_button.get_style_context()
        (ctx.remove_class if live else ctx.add_class)("suggested-action")
        if live:
            self.header.set_subtitle(None)
        else:
            fmt_t = lambda t: time.strftime("%H:%M", time.localtime(t))  # noqa: E731
            self.header.set_subtitle(f"{fmt_t(end - rng)} – {fmt_t(end)}")

    def _on_adj(self, adj: Gtk.Adjustment) -> None:
        end = adj.get_value() + adj.get_page_size()
        # upper is "now" as of the last tick: pulled to the right end = live
        self.pan_to(None if end >= adj.get_upper() - 0.5 else end)

    # ------------------------------------------------------------ misc

    def set_hover(self, frac: Optional[float]) -> None:
        if frac != self.hover_frac:
            self.hover_frac = frac
            for c in self.charts.values():
                c.queue_draw()

    def _on_range(self, button: Gtk.RadioButton, r: int) -> None:
        if button.get_active():
            self.app.set_range(r)
            end, self.view_end = self.view_end, None
            self.pan_to(end)              # re-clamp for the new range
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
        self.view_end = None              # reopening always shows "now"
        self.show_all()
        self.refresh()
        self.present_with_time(Gtk.get_current_event_time() or Gdk.CURRENT_TIME)
