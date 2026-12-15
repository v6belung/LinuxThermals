"""Window behaviour that needs a real GTK display (skipped headless; CI runs
it under xvfb-run)."""
import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check(None)[0]:
    pytest.skip("no display", allow_module_level=True)

from linuxthermals import window as W  # noqa: E402
from linuxthermals.sensors import FAN, TEMP, UTIL, Sensor  # noqa: E402
from test_app import app  # noqa: E402,F401  (fixture)


def pump():
    while Gtk.events_pending():
        Gtk.main_iteration()


@pytest.fixture
def win(app):  # noqa: F811
    app.sensors.insert(1, Sensor("cpu/util", "cpu", "CPU load", UTIL, lambda: 30.0, True))
    app.sample()
    w = W.MainWindow(app)
    app.window = w
    w.show_all()
    pump()
    yield w
    w.destroy()
    pump()


def row(w, key):
    return w.store[w._iters[key]]


def test_table_sections_and_values(win):
    assert [r[W.C_LABEL] for r in win.store] == ["Temperatures", "Utilization", "Fans"]
    assert row(win, "cpu")[W.C_NOW] == "45 °C"
    assert row(win, "cpu/util")[W.C_NOW] == "30 %"
    assert row(win, "f1")[W.C_VISIBLE] and not row(win, "f4")[W.C_VISIBLE]
    assert not win.infobar.get_visible()                 # fans were found


def test_checkbox_toggles_visibility_and_charts(win):
    chart_t, chart_u = win.charts[TEMP], win.charts[UTIL]
    assert chart_t.get_visible() and chart_u.get_visible()

    win._on_toggled(None, str(win.store.get_path(win._iters["cpu"])))
    assert win.app.cfg.visible["cpu"] is False
    assert not row(win, "cpu")[W.C_VISIBLE]
    assert not chart_t.get_visible() and chart_u.get_visible()

    win._on_toggled(None, "0")                           # category row: no-op
    assert set(win.app.cfg.visible) == {"cpu"}


def test_colours_unique_within_a_chart(win):
    win.app.set_visible("f4", True)
    fans = [win.colors[k] for k in ("f1", "f4")]
    assert len(set(fans)) == 2
    assert row(win, "f4")[W.C_COLOR] == win.colors["f4"]


def test_sensor_set_change_rebuilds_and_keeps_collapsed(win):
    fans = win.store.get_path(win._iters["f1"])
    fans.up()
    win.view.collapse_row(fans)
    win.app.sensors.append(Sensor("f9", "nct6687", "SYS_FAN9", FAN, lambda: 900.0, None))
    win.app.sample()
    win.refresh()
    assert "f9" in win._iters
    assert not win.view.row_expanded(fans)
    assert win.view.row_expanded(win.store.get_path(win.store.get_iter_first()))


def test_infobar_when_no_fans(win):
    win.app.sensors = [s for s in win.app.sensors if s.unit != FAN]
    win.refresh()
    assert win.infobar.get_visible()
    assert not win.charts[FAN].get_visible()


def test_close_hides_and_toggle_reopens(win):
    win._on_delete()
    assert not win.get_visible()
    win.toggle()
    assert win.get_visible()
