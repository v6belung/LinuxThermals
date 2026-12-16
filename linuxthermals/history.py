"""Sample history in two fixed-size tiers.

* raw: every sample (default 2 s) for the last 24 hours;
* minute: per-minute mean/min/max for the last 24 hours.

Ranges up to 2 h read the raw tier, longer ones the minute tier, so a redraw
touches at most a few thousand points per series; the chart window is found
by binary search, so scrolling back costs the same as the live view. Values
live in ``array`` ring buffers (4 bytes a value), not lists of Python
floats: ~40 sensors × (43200 + 3 × 1440) points ≈ 7.5 MB.

The minute tier is saved to disk (``save``/``load``) so the 24 h trend
survives logout and reboot.
"""
from __future__ import annotations

import json
import math
import os
import time
from array import array
from typing import Iterable, Optional

from .config import atomic_write

NAN = float("nan")
Bucket = Optional[tuple]          # (mean, lo, hi) or None


class Tier:
    def __init__(self, res: float, cap: int, banded: bool):
        self.res = res
        self._off = 0.0               # grid phase, see _phase()
        self.cap = cap
        self.banded = banded      # False: lo/hi are the mean array itself
        self.ts = array("d", [NAN]) * cap
        self.series: dict[str, tuple[array, array, array]] = {}
        self.head = 0             # next write slot
        self.n = 0

    def _arrays(self, key: str):
        arrs = self.series.get(key)
        if arrs is None:
            mean = array("f", [NAN]) * self.cap
            if self.banded:
                arrs = (mean, array("f", [NAN]) * self.cap, array("f", [NAN]) * self.cap)
            else:
                arrs = (mean, mean, mean)
            self.series[key] = arrs
        return arrs

    def push(self, t: float, values: dict[str, Optional[tuple]]) -> None:
        i = self.head
        self.ts[i] = t
        for key in values:
            self._arrays(key)
        for key, (mean, lo, hi) in self.series.items():
            v = values.get(key)
            if v is None:
                mean[i] = NAN
                if self.banded:
                    lo[i] = hi[i] = NAN
            else:
                mean[i] = v[0]
                if self.banded:
                    lo[i], hi[i] = v[1], v[2]
        self.head = (i + 1) % self.cap
        self.n = min(self.n + 1, self.cap)

    def _slot(self, k: int) -> int:
        """Slot of the k-th oldest sample."""
        return (self.head - self.n + k) % self.cap

    def _bisect(self, t: float) -> int:
        """Number of samples older than ``t`` (timestamps ascend)."""
        lo, hi = 0, self.n
        while lo < hi:
            mid = (lo + hi) // 2
            if self.ts[self._slot(mid)] < t:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def window(self, t0: float, t1: float) -> list[int]:
        """Slots with t0 <= t < t1, oldest first."""
        return [self._slot(k) for k in range(self._bisect(t0), self._bisect(t1))]

    def oldest(self) -> Optional[float]:
        return self.ts[self._slot(0)] if self.n else None

    def newest(self) -> Optional[float]:
        return self.ts[self._slot(self.n - 1)] if self.n else None

    def indices(self) -> Iterable[int]:
        """Slot indices, oldest first."""
        start = (self.head - self.n) % self.cap
        for k in range(self.n):
            yield (start + k) % self.cap

    def grid(self, range_s: float, now: float, max_cols: int) -> tuple[float, float, int]:
        """(t0, t1, ncols) for a chart of the last ``range_s`` seconds with at
        most ``max_cols`` columns. Columns are a whole number of samples wide
        and aligned to absolute time, so a sample stays in the same column
        from one redraw to the next (no wobble); the chart advances one
        column at a time and only the newest column changes.

        Boundaries are offset to fall half a sample period from where the
        samples land (the timer's sub-second phase plus read time): aligned
        to whole seconds instead, a timer firing near a boundary put
        samples alternately in neighbouring columns and the chart stepped
        0 or 2 columns per tick."""
        w = self.res * max(1, math.ceil(range_s / self.res / max(1, max_cols)))
        ncols = max(2, round(range_s / w))
        off = self._phase()
        t1 = (math.floor((now - off) / w) + 1) * w + off
        return t1 - ncols * w, t1, ncols

    def _phase(self) -> float:
        """Grid offset in [0, res). Sticky: re-centred on the newest sample
        only once samples come within a quarter period of a boundary, so
        read-time jitter doesn't nudge the whole chart every tick."""
        if self.n:
            t = self.newest()
            if not self.res / 4 <= (t - self._off) % self.res <= self.res * 3 / 4:
                self._off = (t - self.res / 2) % self.res
        return self._off

    def columns(self, t0: float, t1: float, ncols: int) -> list[tuple[int, int]]:
        """(slot, column) for every sample in [t0, t1), ncols columns."""
        w = (t1 - t0) / ncols
        ts = self.ts
        return [(i, min(int((ts[i] - t0) // w), ncols - 1)) for i in self.window(t0, t1)]

    def buckets(self, key: str, cols: list[tuple[int, int]], ncols: int) -> list[Bucket]:
        arrs = self.series.get(key)
        if arrs is None:
            return [None] * ncols
        mean, lo, hi = arrs
        sums = [0.0] * ncols
        cnt = [0] * ncols
        mins = [math.inf] * ncols
        maxs = [-math.inf] * ncols
        for i, c in cols:
            v = mean[i]
            if v != v:                # NaN
                continue
            sums[c] += v
            cnt[c] += 1
            a, b = lo[i], hi[i]
            if a < mins[c]:
                mins[c] = a
            if b > maxs[c]:
                maxs[c] = b
        return [(sums[c] / cnt[c], mins[c], maxs[c]) if cnt[c] else None
                for c in range(ncols)]


class History:
    RAW_SECONDS = 24 * 3600       # kept in memory only, not persisted
    RAW_RANGE = 2 * 3600          # longest chart range drawn from the raw tier
    MINUTE_SECONDS = 24 * 3600

    def __init__(self, interval_s: float = 2.0):
        self.raw = Tier(interval_s, int(self.RAW_SECONDS / interval_s), banded=False)
        self.minute = Tier(60.0, self.MINUTE_SECONDS // 60, banded=True)
        self._acc_minute: Optional[int] = None
        self._acc: dict[str, list] = {}   # key -> [sum, n, lo, hi]
        self.latest: dict[str, Optional[float]] = {}

    def add(self, t: float, readings: dict[str, Optional[float]]) -> None:
        self.latest.update(readings)      # sensors not read this tick keep their value
        self.raw.push(t, {k: (v, v, v) for k, v in readings.items() if v is not None})

        m = int(t // 60)
        if self._acc_minute is not None and m != self._acc_minute:
            self._flush_minute()
        self._acc_minute = m
        for k, v in readings.items():
            if v is None:
                continue
            a = self._acc.get(k)
            if a is None:
                self._acc[k] = [v, 1, v, v]
            else:
                a[0] += v
                a[1] += 1
                a[2] = min(a[2], v)
                a[3] = max(a[3], v)

    def _flush_minute(self) -> None:
        if self._acc_minute is None or not self._acc:
            return
        self.minute.push(self._acc_minute * 60 + 30,
                         {k: (s / n, lo, hi) for k, (s, n, lo, hi) in self._acc.items()})
        self._acc = {}

    def tier_for(self, range_s: float, end: Optional[float] = None) -> Tier:
        """Tier for a chart of ``range_s`` seconds ending at ``end`` (None =
        live). Raw only holds samples since the app started, so a view
        entirely before that falls back to the persisted minute tier."""
        if range_s > self.RAW_RANGE:
            return self.minute
        if end is None:
            return self.raw
        first = self.raw.oldest()
        return self.raw if first is not None and first < end else self.minute

    def live_end(self) -> float:
        """End of the live view: the newest sample, not the clock. Charts
        are then a function of the data alone and move only when a sample
        arrives; with the clock, any redraw between samples (resize, hover)
        that crossed a column boundary shifted the chart early, leaving the
        newest column empty until the sample came."""
        t = self.raw.newest()
        return t if t is not None else time.time()

    def oldest(self) -> Optional[float]:
        ts = [t for t in (self.raw.oldest(), self.minute.oldest()) if t is not None]
        return min(ts) if ts else None

    def extremes(self, range_s: float, end: float, live: bool = True) -> dict[str, tuple[float, float]]:
        """key -> (min, max) over the ``range_s`` seconds up to ``end``, from
        the tier the chart uses (a live minute-tier view also counts the
        unflushed minute)."""
        tier = self.tier_for(range_s, None if live else end)
        idx = tier.window(end - range_s, end + 1e-6)
        out: dict[str, tuple[float, float]] = {}
        for key, (_mean, lo, hi) in tier.series.items():
            los = [v for v in (lo[i] for i in idx) if v == v]
            if los:
                out[key] = (min(los), max(v for v in (hi[i] for i in idx) if v == v))
        if tier is self.minute and live:
            for key, (_s, _n, a, b) in self._acc.items():
                if key in out:
                    a, b = min(a, out[key][0]), max(b, out[key][1])
                out[key] = (a, b)
        return out

    # ------------------------------------------------------------ persistence

    def save(self, path: str) -> None:
        tier = self.minute
        idx = list(tier.indices())
        series = {}
        for key, (mean, lo, hi) in tier.series.items():
            cols = [[_num(a[i]) for i in idx] for a in (mean, lo, hi)]
            if any(v is not None for v in cols[0]):
                series[key] = cols
        data = {"version": 2, "res": tier.res, "ts": [tier.ts[i] for i in idx], "series": series}
        atomic_write(path, json.dumps(data, separators=(",", ":")))

    def load(self, path: str, now: float) -> None:
        try:
            with open(path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict) or data.get("version") != 2 or data.get("res") != 60.0:
            return
        ts, series = data.get("ts"), data.get("series")
        if not isinstance(ts, list) or not isinstance(series, dict):
            return
        cutoff = now - self.MINUTE_SECONDS
        for j, t in enumerate(ts):
            if not isinstance(t, (int, float)) or t < cutoff or t > now:
                continue
            values = {}
            for key, cols in series.items():
                try:
                    m, lo, hi = cols[0][j], cols[1][j], cols[2][j]
                except (TypeError, IndexError, KeyError):
                    continue
                if all(isinstance(v, (int, float)) for v in (m, lo, hi)):
                    values[key] = (m, lo, hi)
            self.minute.push(float(t), values)


def _num(v: float):
    return None if v != v else round(v, 1)


def history_path() -> str:
    from .config import data_dir
    return os.path.join(data_dir(), "history.json")
