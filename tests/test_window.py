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


def test_styles_by_family_and_stable(win):
    cpu_temp = win.styles["cpu"]
    win.app.set_visible("f4", True)
    assert win.styles["cpu"] == cpu_temp                 # ticking a fan changes no other colour
    assert win.styles["f1"][0] == cpu_temp[0]            # CPU_FAN1 belongs to the CPU
    assert win.styles["f4"][0] != cpu_temp[0]            # SYS_FAN2 does not
    assert row(win, "f4")[W.C_COLOR] == win.styles["f4"][0]
    assert row(win, "hdd")[W.C_COLOR] == ""              # hidden: no swatch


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


def test_pan_back_and_return_to_live(win, monkeypatch):
    h = win.app.history
    now = W.time.time()
    h.__init__(2.0)                          # 20 min of samples, oldest first
    for i in range(600):
        h.add(now - 1198 + i * 2, {"cpu": 40.0 + i % 3, "f1": 1000.0 + i})
    win.app.cfg.range_s = 300

    win.pan_by(-600)
    assert win.view_end == pytest.approx(now - 600, abs=5)
    assert win.now_button.get_sensitive() and win.header.get_subtitle()
    # table min/max follow the viewed window: samples 150..300 there
    lo = float(row(win, "f1")[W.C_MIN].split()[0])
    hi = float(row(win, "f1")[W.C_MAX].split()[0])
    assert 1140 < lo < 1160 and 1290 < hi < 1310

    win.pan_by(-10_000)                      # clamped to the oldest sample
    assert win.view_end == pytest.approx(h.oldest() + 300)
    win.pan_by(1)                            # tiny forward pan stays panned
    assert win.view_end is not None

    win.charts[TEMP].queue_draw()
    pump()                                   # draws a panned chart without errors

    win.pan_to(now + 5)                      # at/after now → live
    assert win.view_end is None and not win.now_button.get_sensitive()
    assert not win.header.get_subtitle()


def test_reopen_returns_to_live(win):
    win.view_end = W.time.time() - 60
    win._on_delete()
    win.toggle()
    assert win.view_end is None


def _smooth_scroll(dx=0.0, dy=0.0):
    from gi.repository import Gdk
    ev = Gdk.Event.new(Gdk.EventType.SCROLL)
    ev.scroll.direction = Gdk.ScrollDirection.SMOOTH
    ev.scroll.delta_x, ev.scroll.delta_y = dx, dy
    return ev


def test_small_smooth_scroll_steps_pan_from_live(win):
    """Touchpads send many tiny deltas; each must move the view, not snap
    back to live."""
    h = win.app.history
    now = W.time.time()
    h.__init__(2.0)
    for i in range(600):
        h.add(now - 1198 + i * 2, {"cpu": 40.0})
    win.app.cfg.range_s = 300
    chart_t = win.charts[TEMP]
    for _ in range(5):                       # hi-res wheel: 1/120 of a notch
        chart_t._on_scroll(None, _smooth_scroll(dy=-1 / 120))
    assert win.view_end is not None
    assert win.view_end == pytest.approx(now - 5 / 120 * 30, abs=0.5)
    chart_t._on_scroll(None, _smooth_scroll(dx=-1))          # tilt wheel
    assert win.view_end == pytest.approx(now - 5 / 120 * 30 - 30, abs=0.5)
    for _ in range(20):                      # scrolling forward past now → live
        chart_t._on_scroll(None, _smooth_scroll(dx=0.1))
    assert win.view_end is None


class _Btn:
    def __init__(self, x, kind=None):
        from gi.repository import Gdk
        self.x, self.button = x, 1
        self.type = kind or Gdk.EventType.BUTTON_PRESS


def test_click_is_not_a_pan_but_drag_is(win):
    h = win.app.history
    now = W.time.time()
    h.__init__(2.0)
    for i in range(600):
        h.add(now - 1198 + i * 2, {"cpu": 40.0})
    win.app.cfg.range_s = 300
    c = win.charts[TEMP]
    c._on_press(None, _Btn(200))
    W.time.sleep(0.01)
    c._on_motion(None, _Btn(202))            # jitter under the threshold
    c._on_release(None, _Btn(202))
    assert win.view_end is None
    px, pw = c._layout()
    c._on_press(None, _Btn(200))
    c._on_motion(None, _Btn(200 + pw / 2))   # half the plot → 150 s back
    assert win.view_end == pytest.approx(now - 150, abs=2)
    c._on_motion(None, _Btn(201))            # back near the start: still dragging
    assert win.view_end is not None and win.view_end < W.time.time()
    c._on_release(None, _Btn(201))
