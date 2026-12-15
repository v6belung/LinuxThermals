import math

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
    for text in ("not json", "[]", '{"version": 3}', '{"version":1,"res":60.0,"ts":5}'):
        p.write_text(text)
        h = History(2.0)
        h.load(str(p), 1000.0)
        assert h.minute.n == 0


def test_load_v1_drops_nvidia_fan_percent(tmp_path):
    # v1 stored NVIDIA fans as %; the same keys hold RPM now.
    p = tmp_path / "h.json"
    p.write_text('{"version":1,"res":60.0,"ts":[940.0],"series":{'
                 '"nvidia@GPU-abc/fan1":[[40],[40],[40]],'
                 '"nvidia@GPU-abc/temp":[[50],[50],[50]]}}')
    h = History(2.0)
    h.load(str(p), 1000.0)
    assert "nvidia@GPU-abc/fan1" not in h.minute.series
    assert "nvidia@GPU-abc/temp" in h.minute.series
