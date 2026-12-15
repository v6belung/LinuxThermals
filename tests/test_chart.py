import pytest

from linuxthermals import chart
from linuxthermals.sensors import FAN, TEMP

cairo = pytest.importorskip("cairo")


def test_nice_ticks():
    assert chart.nice_ticks(36.3, 46.1) == (36.0, 48.0, 2.0)
    lo, hi, step = chart.nice_ticks(0, 2900)
    assert lo == 0 and hi >= 2900 and step in (500, 1000)


def test_y_range_fans_start_at_zero():
    s = chart.Series("f", "#ffffff", [(800, 790, 810), None, (2764, 2760, 2770)])
    lo, hi, _ = chart.y_range([s], FAN, banded=False)
    assert lo == 0 and hi >= 2764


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
