import pytest

from linuxthermals import chart
from linuxthermals.sensors import FAN, PCT, TEMP, UTIL, Sensor

cairo = pytest.importorskip("cairo")


def test_nice_ticks():
    assert chart.nice_ticks(36.3, 46.1) == (36.0, 48.0, 2.0)
    lo, hi, step = chart.nice_ticks(0, 2900)
    assert lo == 0 and hi >= 2900 and step in (500, 1000)


def test_y_range_fans_start_at_zero():
    s = chart.Series("f", "#ffffff", [(800, 790, 810), None, (2764, 2760, 2770)])
    lo, hi, _ = chart.y_range([s], FAN, banded=False)
    assert lo == 0 and hi >= 2764
    assert chart.y_range([s], FAN, banded=True)[1] >= 2770     # band top fits
    idle = chart.Series("f", "#ffffff", [(0, 0, 0)])
    assert chart.y_range([idle], FAN, banded=False)[1] >= 500   # stopped fans


def test_value_at_bridges_small_gaps():
    b = [None, (5.0, 5.0, 5.0), None, None, None, None]
    assert chart.value_at(b, 2) == 5.0
    assert chart.value_at(b, 5) is None


def test_time_ticks_inside_range():
    ticks = chart.time_ticks(1_000_000.0, 1_000_900.0)
    assert ticks and all(1_000_000.0 <= t <= 1_000_900.0 for t in ticks)


@pytest.mark.parametrize("banded", [False, True])
def test_draw_smoke(banded):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 200)
    cr = cairo.Context(surf)
    buckets = [None if i % 7 == 3 else (40 + i % 5, 39 + i % 5, 41 + i % 5) for i in range(100)]
    series = [chart.Series("CPU", "#E69F00", buckets),
              chart.Series("CPU 2", "#E69F00", buckets, chart.DASHES[1]),
              chart.Series("GPU", "#56B4E9", [None] * 100)]
    for hover in (None, 0, 50, 99, 150):
        chart.draw(cr, 600, 200, title="Temperatures", unit=TEMP, series=series,
                   t0=0.0, t1=900.0, fg=(1, 1, 1), banded=banded, hover_col=hover)
    chart.draw(cr, 600, 200, title="Fans", unit=FAN, series=[], t0=0, t1=1, fg=(0, 0, 0))
    chart.draw(cr, 30, 20, title="tiny", unit=FAN, series=series, t0=0, t1=1, fg=(0, 0, 0))


def test_legend_shows_current_value():
    """The legend text after each swatch is "label (value unit)"."""
    shown = []

    class Spy(cairo.Context):
        def show_text(self, text):
            shown.append(text)
            super().show_text(text)

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 200)
    series = [chart.Series("CPU", "#E69F00", [(40.0, 39.0, 41.0)] * 10, now=41.6),
              chart.Series("GPU", "#56B4E9", [None] * 10)]
    chart.draw(Spy(surf), 600, 200, title="Temperatures", unit=TEMP, series=series,
               t0=0.0, t1=900.0, fg=(1, 1, 1))
    assert "CPU (42 °C)" in shown and "GPU" in shown


def test_layout_and_format():
    px, pw = chart.h_layout(600, 16)
    assert px > 0 and px + pw == 600 - chart.MARGIN_R


def test_utilization_draws_against_0_100():
    """A 100 % load line sits at the top of the plot, whatever its range."""
    w, h = 400, 200
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surf)
    full = chart.Series("load", "#00ff00", [(100.0, 100.0, 100.0)] * 50)
    chart.draw(cr, w, h, title="U", unit=UTIL, series=[full], t0=0, t1=100, fg=(0, 0, 0))
    surf.flush()
    data, stride = surf.get_data(), surf.get_stride()
    rows = set()
    for x in range(w // 3, 2 * w // 3):
        for y in range(h):
            b, g, r, a = data[y * stride + x * 4: y * stride + x * 4 + 4]
            if g > 150 and r < 80 and a > 0:
                rows.add(y)
    assert rows and max(rows) < h * 0.45          # near the top, not mid-chart


def test_temperature_and_load_axes_are_fixed_0_100():
    cool = chart.Series("t", "#ff0000", [(35.0, 34.0, 36.0)] * 10)
    hot = chart.Series("t", "#ff0000", [(35.0, 30.0, 97.0)] * 10)
    for s in (cool, hot):
        for banded in (False, True):
            assert chart.y_range([s], TEMP, banded) == (0.0, 100.0, 20.0)
            assert chart.y_range([s], UTIL, banded) == (0.0, 100.0, 20.0)
            assert chart.y_range([s], PCT, banded) == (0.0, 100.0, 20.0)
    assert chart.y_range([], TEMP, False) is None


def _s(key, chip, label, unit=TEMP):
    return Sensor(key, chip, label, unit, lambda: None)


def test_styles_colour_by_family_dash_by_rank():
    cpu, gpu = chart.FAMILY_COLORS["cpu"][1], chart.FAMILY_COLORS["gpu"][1]
    fans = [_s("g1", "nvidia", "GPU fan 1", FAN), _s("g2", "nvidia", "GPU fan 2", FAN),
            _s("c", "nct6687", "CPU_FAN1", FAN), _s("p", "nct6687", "PUMP_FAN1", FAN),
            _s("s", "nct6687", "SYS_FAN1", FAN)]
    st = chart.styles(fans, dark=True)
    assert st["g1"] == (gpu, chart.DASHES[0]) and st["g2"] == (gpu, chart.DASHES[1])
    assert st["c"] == (cpu, chart.DASHES[0]) and st["p"] == (cpu, chart.DASHES[1])
    assert st["s"] == (chart.FAMILY_COLORS["other"][1], chart.DASHES[0])
    # the same component keeps its colour in another chart
    temps = chart.styles([_s("t", "nvme", "NVMe"), _s("gt", "nvidia", "GPU"),
                          _s("ct", "k10temp", "CPU Tctl")], dark=True)
    assert temps["gt"][0] == gpu and temps["ct"][0] == cpu
    assert chart.styles(fans, dark=False)["g1"][0] == chart.FAMILY_COLORS["gpu"][0]


def test_dashed_series_draw_and_reset():
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 150)
    cr = cairo.Context(surf)
    s = chart.Series("x", "#A64DEB", [(50.0, 49.0, 51.0)] * 40, chart.DASHES[3])
    chart.draw(cr, 300, 150, title="T", unit=TEMP, series=[s], t0=0, t1=100,
               fg=(0, 0, 0), banded=True, hover_col=10)
    assert cr.get_dash_count() == 0                # no dash leaks into later drawing
