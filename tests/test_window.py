"""Window behaviour that needs a real GTK display (skipped headless; CI runs
it under xvfb-run). Renaming: the 2 s refresh must not cancel an edit."""
import time

import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

if not Gtk.init_check(None)[0]:
    pytest.skip("no display", allow_module_level=True)

from linuxthermals import window as W  # noqa: E402
from test_app import app  # noqa: E402,F401  (fixture)


def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()


@pytest.fixture
def win(app):  # noqa: F811
    Gtk.Settings.get_default().props.gtk_double_click_time = DOUBLE_CLICK_MS
    app.sample()
    w = W.MainWindow(app)
    app.window = w
    w.show_all()
    pump()
    yield w
    w.destroy()
    pump()


def cell_xy(w, key, column):
    """Centre of a cell, in bin-window coordinates."""
    r = w.view.get_cell_area(w.store.get_path(w._iters[key]), column)
    return r.x + r.width / 2, r.y + r.height / 2


DOUBLE_CLICK_MS = 100


def wait(ms):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        pump()
        time.sleep(0.005)


def click(w, x, y, double=False):
    """Real button events on the tree's bin window, as a mouse sends them.
    GTK's click gesture counts presses with a wall-clock timeout of
    gtk-double-click-time (set short in the fixture), so a separate click
    first waits that out; a double-click's presses come back to back."""
    seat = Gdk.Display.get_default().get_default_seat()
    wait(DOUBLE_CLICK_MS * 2)
    for _ in range(2 if double else 1):
        for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            ev = Gdk.Event.new(kind)
            ev.button.window = w.view.get_bin_window()
            ev.button.x, ev.button.y = x, y
            ev.button.button = 1
            ev.button.time = Gtk.get_current_event_time()
            ev.set_device(seat.get_pointer())
            w.view.event(ev)
            pump()


def start_rename(w, key):
    click(w, *cell_xy(w, key, w.name_col), double=True)
    entry = w.get_focus()
    assert isinstance(entry, Gtk.Entry), "rename did not start"
    return entry


def editing(w):
    return isinstance(w.get_focus(), Gtk.Entry)


def test_refresh_does_not_cancel_rename(win):
    entry = start_rename(win, "cpu")
    entry.set_text("Proc")
    for _ in range(3):                      # several sample ticks
        win.app.sample()
        win.refresh()
        pump()
    assert editing(win) and entry.get_text() == "Proc"


def test_enter_saves_label_and_table_resumes(win):
    entry = start_rename(win, "cpu")
    entry.set_text("Proc")
    entry.activate()
    pump()
    assert not editing(win)
    assert win.app.label(win.app.sensors[0]) == "Proc"
    it = win._iters["cpu"]
    assert win.store[it][W.C_LABEL] == "Proc"
    win.store.set(it, W.C_NOW, "stale")
    win.refresh()
    assert win.store[it][W.C_NOW] != "stale"


def test_rebuild_waits_for_rename_to_end(win):
    entry = start_rename(win, "cpu")
    win.app.set_visible("f4", True)         # prefs change → rebuild
    pump()
    assert editing(win) and win._rebuild_pending
    entry.set_text("Proc")
    entry.activate()
    pump()
    assert not win._rebuild_pending
    assert win.store[win._iters["f4"]][W.C_VISIBLE]
    assert win.store[win._iters["cpu"]][W.C_LABEL] == "Proc"


def test_escape_cancels_rename(win):
    entry = start_rename(win, "cpu")
    entry.set_text("Proc")
    win.app.set_visible("f4", True)
    pump()
    entry.props.editing_canceled = True     # what Esc does: canceled, no "edited"
    entry.emit("editing-done")
    pump()
    assert not win._editing and not win._rebuild_pending
    assert win.app.label(win.app.sensors[0]) == "CPU Tctl"
    assert win.store[win._iters["f4"]][W.C_VISIBLE]


def test_click_on_selected_row_does_not_rename(win):
    xy = cell_xy(win, "cpu", win.name_col)
    click(win, *xy)                          # select
    assert win.view.get_selection().path_is_selected(
        win.store.get_path(win._iters["cpu"]))
    click(win, *xy)                          # click the selected row again
    assert not editing(win)


def test_double_click_on_category_row_does_not_rename(win):
    parent = win.store.get_iter_first()
    r = win.view.get_cell_area(win.store.get_path(parent), win.name_col)
    click(win, r.x + r.width / 2, r.y + r.height / 2, double=True)
    assert not editing(win)


def test_checkbox_tooltip(win):
    def widget_xy(key, col):
        return win.view.convert_bin_window_to_widget_coords(*map(int, cell_xy(win, key, col)))

    hit = win.tooltip_at(*widget_xy("cpu", win.toggle_col))
    assert hit and "chart" in hit[1]
    assert win.tooltip_at(*widget_xy("cpu", win.name_col)) is None
    parent = win.store.get_iter_first()     # category row: no checkbox
    r = win.view.get_cell_area(win.store.get_path(parent), win.toggle_col)
    xy = win.view.convert_bin_window_to_widget_coords(r.x + r.width // 2, r.y + r.height // 2)
    assert win.tooltip_at(*xy) is None
