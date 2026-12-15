"""App core: sampling loop, visibility/label prefs, tray icon.

One GLib timer fires every ``interval_s`` (default 2 s) and hands the reads
to a single worker thread: sysfs reads are usually microseconds, but NVMe
temperature reads are device commands taking ~20 ms each, which would stall
the UI. Results come back via ``GLib.idle_add``; recording, the tray tooltip
and the window redraw all happen on the main loop. A tick is skipped while
the previous read is still running.
"""
from __future__ import annotations

import logging
import os
import signal
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Optional

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("XApp", "1.0")
from gi.repository import GLib, Gtk, XApp  # noqa: E402

from . import config as cfgmod  # noqa: E402
from . import sensors as sens  # noqa: E402
from .history import History, history_path  # noqa: E402
from .sensors import UNIT_ORDER, Sensor, fmt  # noqa: E402

log = logging.getLogger(__name__)

REDISCOVER_S = 60          # pick up drivers loaded after start (modprobe nct6683)
SAVE_HISTORY_S = 15 * 60


def icon_name() -> str:
    """Themed name when installed, else the SVG shipped in the package."""
    if Gtk.IconTheme.get_default().has_icon("linuxthermals"):
        return "linuxthermals"
    return os.path.join(os.path.dirname(__file__), "data", "linuxthermals.svg")


def tooltip_text(app: "App") -> str:
    lines = []
    for unit in UNIT_ORDER:
        for s in app.visible_sensors(unit):
            lines.append(f"{app.label(s)}: {fmt(app.history.latest.get(s.key), s.unit)}")
    return "\n".join(lines) or "LinuxThermals: no sensors shown"


class App:
    def __init__(self, cfg: Optional[cfgmod.Config] = None):
        self.cfg = cfg or cfgmod.load()
        self.history = History(self.cfg.interval_s)
        self.history.load(history_path(), time.time())
        self._auto_visible: dict[str, bool] = {}
        self.sensors: list[Sensor] = []
        self._nvidia: list[Sensor] = sens.discover_nvidia()
        self._last_discovery = 0.0
        self._discover()
        self.window = None
        self.tray: Optional[XApp.StatusIcon] = None
        self._slow_last = -1e18
        self._busy = False
        self._tooltip = ""
        self._executor: Optional[ThreadPoolExecutor] = None

    # ------------------------------------------------------------ sensors / prefs

    def _discover(self) -> None:
        if not self._nvidia and self.sensors:      # retry NVML only if it failed
            self._nvidia = sens.discover_nvidia()
        found = sens.order(sens.discover_hwmon() + self._nvidia)
        if [s.key for s in found] != [s.key for s in self.sensors]:
            if self.sensors:
                log.info("sensor set changed: %d → %d sensors", len(self.sensors), len(found))
            self.sensors = found
        self._last_discovery = time.monotonic()

    def label(self, s: Sensor) -> str:
        p = self.cfg.sensors.get(s.key)
        return p.label if p and p.label else s.label

    def is_visible(self, s: Sensor) -> bool:
        p = self.cfg.sensors.get(s.key)
        if p and p.visible is not None:
            return p.visible
        if s.default_visible is not None:
            return s.default_visible
        return self._auto_visible.get(s.key, False)

    def visible_sensors(self, unit: str) -> list[Sensor]:
        return [s for s in self.sensors if s.unit == unit and self.is_visible(s)]

    def _to_read(self) -> list[Sensor]:
        """Sensors to read this tick (see SLOW_IF_HIDDEN / NEVER_IF_HIDDEN)."""
        now = time.monotonic()
        slow_due = now - self._slow_last >= sens.SLOW_HIDDEN_S
        out = []
        for s in self.sensors:
            if self.is_visible(s):
                out.append(s)
            elif s.chip in sens.NEVER_IF_HIDDEN:
                continue
            elif s.chip in sens.SLOW_IF_HIDDEN:
                if slow_due:
                    out.append(s)
            else:
                out.append(s)
        if slow_due:
            self._slow_last = now
        return out

    def set_visible(self, key: str, visible: bool) -> None:
        self.cfg.prefs(key).visible = visible
        self._prefs_changed()

    def set_label(self, key: str, text: str) -> None:
        self.cfg.prefs(key).label = text.strip() or None
        self._prefs_changed()

    def set_range(self, range_s: int) -> None:
        self.cfg.range_s = range_s
        self._save_config()

    def set_window_size(self, w: int, h: int) -> None:
        if (w, h) != self.cfg.window_size:
            self.cfg.window_size = (w, h)
            self._save_config()

    def _prefs_changed(self) -> None:
        self._save_config()
        if self.window:
            self.window.rebuild()
        self._update_tray()

    def _save_config(self) -> None:
        try:
            cfgmod.save(self.cfg)
        except OSError:
            log.exception("saving config")

    # ------------------------------------------------------------ sampling

    def sample(self) -> None:
        """Synchronous read + record (startup and tests)."""
        if time.monotonic() - self._last_discovery > REDISCOVER_S:
            self._discover()
        self._record(sens.read_all(self._to_read()))

    def _record(self, readings: dict) -> None:
        for s in self.sensors:
            # Fans with no visibility pref: shown iff spinning when first seen.
            if s.default_visible is None and s.key not in self._auto_visible:
                v = readings.get(s.key)
                if v is not None:
                    self._auto_visible[s.key] = v > 0
        self.history.add(time.time(), readings)

    def _tick(self) -> bool:
        if self._busy:
            return True
        if time.monotonic() - self._last_discovery > REDISCOVER_S:
            self._discover()
        self._busy = True
        fut = self._executor.submit(sens.read_all, self._to_read())
        fut.add_done_callback(lambda f: GLib.idle_add(self._on_read_done, f))
        return True

    def _on_read_done(self, fut: Future) -> bool:
        self._busy = False
        try:
            readings = fut.result()
        except Exception:
            log.exception("sensor read")
            return GLib.SOURCE_REMOVE
        self._record(readings)
        self._update_tray()
        if self.window is not None and self.window.get_visible():
            self.window.refresh()
        return GLib.SOURCE_REMOVE

    def _save_history(self) -> bool:
        try:
            self.history.save(history_path())
        except OSError:
            log.exception("saving history")
        return True

    # ------------------------------------------------------------ UI

    def _update_tray(self) -> None:
        if self.tray is not None:
            text = tooltip_text(self)
            if text != self._tooltip:          # each set is a D-Bus round trip
                self._tooltip = text
                self.tray.set_tooltip_text(text)

    def show_window(self) -> None:
        if self.window is None:
            from .window import MainWindow
            self.window = MainWindow(self)
        self.window.present_window()

    def _on_tray_activate(self, _icon, button: int, _time: int) -> None:
        if button != 1:
            return
        if self.window is None:
            self.show_window()
        else:
            self.window.toggle()

    def _build_tray(self) -> None:
        icon = XApp.StatusIcon()
        icon.set_name("linuxthermals")
        icon.set_icon_name(icon_name())
        menu = Gtk.Menu()
        item = Gtk.MenuItem(label="Open LinuxThermals")
        item.connect("activate", lambda _i: self.show_window())
        menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())
        item = Gtk.MenuItem(label="Quit")
        item.connect("activate", lambda _i: self.quit())
        menu.append(item)
        menu.show_all()
        icon.set_secondary_menu(menu)
        icon.connect("activate", self._on_tray_activate)
        icon.set_visible(True)
        self.tray = icon
        self._update_tray()

    def quit(self) -> None:
        if self.window is not None:
            self.window.remember_size()
        self._save_history()
        if self._executor is not None:
            self._executor.shutdown(wait=False)
        Gtk.main_quit()

    def run(self, show: bool) -> None:
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sensors")
        self.sample()
        self._build_tray()
        GLib.timeout_add_seconds(self.cfg.interval_s, self._tick)
        GLib.timeout_add_seconds(SAVE_HISTORY_S, self._save_history)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self._on_quit_signal)
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self._on_show_signal)
        if show:
            self.show_window()
        Gtk.main()

    def _on_quit_signal(self) -> bool:
        self.quit()
        return GLib.SOURCE_REMOVE

    def _on_show_signal(self) -> bool:
        self.show_window()
        return GLib.SOURCE_CONTINUE
