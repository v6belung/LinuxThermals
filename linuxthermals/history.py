"""Sample history in two fixed-size tiers.

* raw: every sample (default 2 s) for the last 2 hours;
* minute: per-minute mean/min/max for the last 24 hours.

Short chart ranges read the raw tier, long ones the minute tier, so a redraw
touches at most a few thousand points per series. Values live in ``array``
ring buffers (4 bytes a value), not lists of Python floats: ~40 sensors ×
(3600 + 3 × 1440) points ≈ 1.3 MB.

The minute tier is saved to disk (``save``/``load``) so the 24 h trend
survives logout and reboot.
"""
from __future__ import annotations

import json
import math
import os
import re
from array import array
from typing import Iterable, Optional

from .config import atomic_write

NAN = float("nan")
Bucket = Optional[tuple]          # (mean, lo, hi) or None


class Tier:
    def __init__(self, res: float, cap: int, banded: bool):
        self.res = res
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

    def indices(self) -> Iterable[int]:
        """Slot indices, oldest first."""
        start = (self.head - self.n) % self.cap
        for k in range(self.n):
            yield (start + k) % self.cap

    def columns(self, t0: float, t1: float, ncols: int) -> list[tuple[int, int]]:
        """(slot, column) for every sample in [t0, t1], ncols columns."""
        span = t1 - t0
        out = []
        for i in self.indices():
            t = self.ts[i]
            if t < t0 or t > t1:
                continue
            c = int((t - t0) / span * ncols)
            out.append((i, min(c, ncols - 1)))
        return out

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
    RAW_SECONDS = 2 * 3600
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

    def tier_for(self, range_s: float) -> Tier:
        return self.raw if range_s <= self.RAW_SECONDS else self.minute

    def extremes(self, range_s: float, now: float) -> dict[str, tuple[float, float]]:
        """key -> (min, max) over the last ``range_s`` seconds, from the tier
        the chart uses (the minute tier also counts the unflushed minute)."""
        tier = self.tier_for(range_s)
        t0 = now - range_s
        idx = [i for i in tier.indices() if tier.ts[i] >= t0]
        out: dict[str, tuple[float, float]] = {}
        for key, (_mean, lo, hi) in tier.series.items():
            los = [v for v in (lo[i] for i in idx) if v == v]
            if los:
                out[key] = (min(los), max(v for v in (hi[i] for i in idx) if v == v))
        if tier is self.minute:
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
        if not isinstance(data, dict) or data.get("version") not in (1, 2) \
                or data.get("res") != 60.0:
            return
        ts, series = data.get("ts"), data.get("series")
        if not isinstance(ts, list) or not isinstance(series, dict):
            return
        if data["version"] == 1:
            # v1 stored NVIDIA fans in %; they are RPM now under the same keys.
            series = {k: v for k, v in series.items()
                      if not re.match(r"nvidia@[^/]*/fan\d+$", k)}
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
