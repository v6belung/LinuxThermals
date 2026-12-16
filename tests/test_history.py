import math

import pytest

from linuxthermals.history import History, Tier


def test_ring_wraps_oldest_first():
    t = Tier(1.0, 3, banded=False)
    for i in range(5):
        t.push(float(i), {"a": (i * 10.0,) * 3})
    assert [t.ts[i] for i in t.indices()] == [2.0, 3.0, 4.0]


def test_new_series_midway_is_nan_before():
    t = Tier(1.0, 4, banded=False)
    t.push(0.0, {"a": (1.0,) * 3})
    t.push(1.0, {"a": (1.0,) * 3, "b": (5.0,) * 3})
    b = t.series["b"][0]
    vals = [b[i] for i in t.indices()]
    assert math.isnan(vals[0]) and vals[1] == 5.0


def test_buckets_mean_min_max():
    t = Tier(1.0, 10, banded=False)
    for i, v in enumerate([10, 20, 30, 40]):
        t.push(float(i), {"a": (float(v),) * 3})
    cols = t.columns(0.0, 4.0, 2)
    b = t.buckets("a", cols, 2)
    assert b[0] == (15.0, 10.0, 20.0)
    assert b[1] == (35.0, 30.0, 40.0)
    assert t.buckets("missing", cols, 2) == [None, None]


def test_minute_tier_aggregates():
    h = History(2.0)
    for i in range(30):                    # 60 s in minute 0
        h.add(i * 2.0, {"a": float(i), "b": None})
    h.add(60.0, {"a": 100.0})              # crosses into minute 1 → flush
    idx = list(h.minute.indices())
    assert len(idx) == 1
    mean, lo, hi = (arr[idx[0]] for arr in h.minute.series["a"])
    assert (mean, lo, hi) == (14.5, 0.0, 29.0)
    assert "b" not in h.minute.series
    assert h.latest == {"a": 100.0, "b": None}


def test_extremes_follow_range():
    h = History(2.0)
    for i in range(30):                    # minute 0: 0..29
        h.add(i * 2.0, {"a": float(i)})
    h.add(60.0, {"a": 100.0})              # minute 1 (unflushed)
    h.add(62.0, {"a": 50.0, "b": 7.0})
    assert h.extremes(3, 62.0) == {"a": (50.0, 100.0), "b": (7.0, 7.0)}
    assert h.extremes(300, 62.0)["a"] == (0.0, 100.0)
    # minute tier: flushed minute 0 plus the in-progress minute 1
    assert h.extremes(6 * 3600, 62.0) == {"a": (0.0, 100.0), "b": (7.0, 7.0)}


def test_tier_for():
    h = History(2.0)
    assert h.tier_for(3600) is h.raw
    assert h.tier_for(6 * 3600) is h.minute


def test_save_load_roundtrip_and_cutoff(tmp_path):
    h = History(2.0)
    now = 100_000.0
    h.minute.push(now - 90_000, {"a": (1.0, 1.0, 1.0)})      # older than 24 h
    h.minute.push(now - 120, {"a": (40.0, 39.0, 41.0)})
    path = str(tmp_path / "h.json")
    h.save(path)
    h2 = History(2.0)
    h2.load(path, now)
    idx = list(h2.minute.indices())
    assert len(idx) == 1
    assert [arr[idx[0]] for arr in h2.minute.series["a"]] == [40.0, 39.0, 41.0]


def test_load_ignores_garbage(tmp_path):
    p = tmp_path / "h.json"
    for text in ("not json", "[]", '{"version": 3}', '{"version":2,"res":60.0,"ts":5}',
                 '{"version":1,"res":60.0,"ts":[940.0],"series":{"a":[[1],[1],[1]]}}'):
        p.write_text(text)
        h = History(2.0)
        h.load(str(p), 1000.0)
        assert h.minute.n == 0



def test_grid_columns_stable_between_redraws():
    """A sample's column (and so its bucket) must not shift as time moves on,
    or spiky series wobble on aggregated ranges."""
    t = Tier(2.0, 2000, banded=False)
    for i in range(1800):
        t.push(1000.0 + i * 2.0 + 0.013, {"a": (float(i % 7 * 100),) * 3})
    seen = {}
    for now in (4598.1, 4600.2, 4602.3, 4604.0):
        t0, t1, n = t.grid(3600, now, 400)
        assert t1 - t0 == 3600 and now < t1 <= now + 10 and (t1 - t0) / n == 10.0
        for c, b in enumerate(t.buckets("a", t.columns(t0, t1, n), n)):
            start = t0 + c * (t1 - t0) / n
            if b is not None and start + 10 <= 4598.0:      # complete columns
                assert seen.setdefault(start, b) == b


def test_grid_whole_samples_per_column():
    m = Tier(60.0, 1440, banded=True)
    t0, t1, n = m.grid(24 * 3600, 100_000.0, 400)
    assert (t1 - t0) / n == 240.0 and t0 % 240 == 0 and n == 360
    assert m.grid(300, 100_000.0, 400)[2] == 5


def test_window_bisects_wrapped_ring():
    t = Tier(1.0, 5, banded=False)
    for i in range(8):                     # wraps: holds 3..7
        t.push(float(i), {"a": (float(i),) * 3})
    assert [t.ts[i] for i in t.window(4.0, 6.5)] == [4.0, 5.0, 6.0]
    assert t.window(0.0, 3.0) == [] and t.oldest() == 3.0
    assert [t.ts[i] for i in t.window(-1, 100)] == [3.0, 4.0, 5.0, 6.0, 7.0]


def test_raw_tier_holds_24h():
    assert History(2.0).raw.cap == 24 * 3600 // 2


def test_tier_for_panned_before_start_uses_minute():
    h = History(2.0)
    h.minute.push(1030.0, {"a": (1.0, 1.0, 1.0)})      # persisted, before start
    h.add(5000.0, {"a": 2.0})                          # app started at 5000
    assert h.tier_for(900) is h.raw                    # live
    assert h.tier_for(900, end=6000.0) is h.raw        # view includes raw data
    assert h.tier_for(900, end=2000.0) is h.minute     # before the app started
    assert h.tier_for(6 * 3600, end=6000.0) is h.minute
    assert h.oldest() == 1030.0


def test_extremes_of_panned_window():
    h = History(2.0)
    for i in range(100):
        h.add(1000.0 + i * 2, {"a": float(i)})
    # 20 s ending at t=1100: samples 1080..1100 → values 40..50
    assert h.extremes(20, 1100.0, live=False)["a"] == (40.0, 50.0)


def test_grid_steps_one_column_per_sample_whatever_the_timer_phase():
    """Timer firing just before a whole-second boundary, read time jittering
    across it: every new sample must still move the chart exactly one
    column (aligned to whole seconds it stepped 0 or 2)."""
    t = Tier(2.0, 2000, banded=False)
    jitter = (0.05, 0.15, 0.08, 0.20, 0.11, 0.06, 0.17)
    prev = None
    for i in range(300):
        ts = 1000.0 + i * 2.0 + 1.88 + jitter[i % len(jitter)]
        t.push(ts, {"a": (1.0,) * 3})
        t0, t1, n = t.grid(300, ts + 0.001, 400)
        assert n == 150 and t0 <= ts < t1
        cols = t.columns(t0, t1, n)
        assert cols[-1][1] == n - 1                       # newest in last column
        assert len({c for _, c in cols}) == len(cols)     # one sample per column
        if prev is not None:
            assert t1 - prev == pytest.approx(2.0)
        prev = t1


def test_live_end_is_the_newest_sample_not_the_clock():
    """Redraws between samples (resize, hover) must not move the live chart."""
    h = History(2.0)
    h.add(1000.9, {"a": 1.0})
    h.add(1002.9, {"a": 2.0})
    assert h.live_end() == 1002.9
    t0, t1, n = h.raw.grid(300, h.live_end(), 400)
    cols = h.raw.columns(t0, t1, n)
    assert cols[-1][1] == n - 1                   # newest sample in the last column
