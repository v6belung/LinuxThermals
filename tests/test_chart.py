import pytest

from linuxthermals import chart
from linuxthermals.sensors import FAN, PCT, TEMP, UTIL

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
    series = [chart.Series("CPU", chart.PALETTE[0], buckets),
              chart.Series("GPU", chart.PALETTE[1], [None] * 100)]
    for hover in (None, 0, 50, 99, 150):
        chart.draw(cr, 600, 200, title="Temperatures", unit=TEMP, series=series,
                   t0=0.0, t1=900.0, fg=(1, 1, 1), banded=banded, hover_col=hover)
    chart.draw(cr, 600, 200, title="Fans", unit=FAN, series=[], t0=0, t1=1, fg=(0, 0, 0))
    chart.draw(cr, 30, 20, title="tiny", unit=FAN, series=series, t0=0, t1=1, fg=(0, 0, 0))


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
