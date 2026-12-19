"""Line chart drawn straight onto a cairo context (no plotting library).

Pure drawing code: takes pre-bucketed series, so it can be unit-tested on an
ImageSurface without a display.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Optional, Sequence

from .sensors import CPU, GPU, OTHER, PCT, STORAGE, TEMP, UNIT_SYMBOL, UTIL, Sensor, family, fmt

# One colour per component family, (light theme, dark theme). Chosen to stay
# apart under red-green colour blindness: CPU vs GPU is orange vs blue, the
# safest pair; storage is violet; everything else neutral. No red, no green.
FAMILY_COLORS = {
    CPU: ("#E69F00", "#E69F00"),
    GPU: ("#0072B2", "#56B4E9"),
    STORAGE: ("#A64DEB", "#A64DEB"),
    OTHER: ("#555555", "#D8D8D8"),
}
# Within a family (in one chart), series differ by line style, not shade.
DASHES: tuple[tuple[float, ...], ...] = (
    (), (6.0, 4.0), (1.5, 3.0), (9.0, 3.0, 1.5, 3.0), (14.0, 4.0),
)

MARGIN_R = 14
DEFAULT_FONT = ("Sans", 11.0)   # (family, pixel size); the window passes the GTK font
# Fixed 0–100 scales (°C and %), so these charts don't rescale as values
# move; only fan RPM scales to the data.
FIXED_RANGE = {u: (0.0, 100.0, 20.0) for u in (TEMP, UTIL, PCT)}


def h_layout(width: float, font_px: float) -> tuple[float, float]:
    """(x, width) of the plot area, leaving room for the y labels. The
    window uses this to map the pointer."""
    px = round(font_px * 5)
    return px, width - px - MARGIN_R


MAX_GAP = 2          # bridge up to this many empty columns (timer jitter)


def hex_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


@dataclass
class Series:
    label: str
    color: str
    buckets: Sequence[Optional[tuple]]     # per column: (mean, lo, hi) or None
    dash: Sequence[float] = ()             # cairo dash pattern; () = solid
    now: Optional[float] = None            # current reading, shown after the label


def styles(visible: Sequence[Sensor], dark: bool) -> dict[str, tuple[str, tuple[float, ...]]]:
    """key → (colour, dash) for the sensors shown in one chart. The colour
    depends only on the sensor's family, so it never changes; the dash is its
    rank among the shown sensors of that family."""
    out: dict[str, tuple[str, tuple[float, ...]]] = {}
    rank: dict[str, int] = {}
    for s in visible:
        f = family(s)
        i = rank.get(f, 0)
        rank[f] = i + 1
        out[s.key] = (FAMILY_COLORS[f][dark], DASHES[i % len(DASHES)])
    return out


def draw_swatch(cr, x: float, y: float, w: float, color: str,
                dash: Sequence[float], width: float = 2.5) -> None:
    """A short line sample centred on y: the legend for a series."""
    cr.save()
    cr.set_source_rgb(*hex_rgb(color))
    cr.set_line_width(width)
    cr.set_dash(list(dash))
    cr.move_to(x, y)
    cr.line_to(x + w, y)
    cr.stroke()
    cr.restore()


def nice_ticks(lo: float, hi: float, target: int = 5) -> tuple[float, float, float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / target
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    return math.floor(lo / step) * step, math.ceil(hi / step) * step, step


def y_range(series: Sequence[Series], unit: str, banded: bool) -> Optional[tuple[float, float, float]]:
    """(lo, hi, step), or None when there is nothing to draw. Fan RPM: from 0
    to a little above the highest value (at least 500)."""
    vals = [v for s in series for b in s.buckets if b is not None
            for v in ((b[2],) if banded else (b[0],))]
    if not vals:
        return None
    return FIXED_RANGE.get(unit) or nice_ticks(0.0, max(max(vals) * 1.08, 500.0))


TIME_STEPS = (60, 120, 300, 600, 900, 1800, 3600, 2 * 3600, 3 * 3600, 6 * 3600)


def time_ticks(t0: float, t1: float, max_ticks: int = 7) -> list[float]:
    span = t1 - t0
    step = next((s for s in TIME_STEPS if span / s <= max_ticks), TIME_STEPS[-1])
    off = time.localtime(t1).tm_gmtoff          # align to local wall-clock
    first = math.ceil((t0 + off) / step) * step - off
    out, t = [], first
    while t <= t1:
        out.append(t)
        t += step
    return out


def value_at(buckets: Sequence[Optional[tuple]], col: int) -> Optional[float]:
    for d in range(MAX_GAP + 1):
        for c in (col - d, col + d):
            if 0 <= c < len(buckets) and buckets[c] is not None:
                return buckets[c][0]
    return None


def draw(cr, width: int, height: int, *, title: str, unit: str,
         series: Sequence[Series], t0: float, t1: float,
         fg: tuple[float, float, float], banded: bool = False,
         hover_col: Optional[int] = None,
         font: tuple[str, float] = DEFAULT_FONT) -> None:
    family, fs = font
    cr.select_font_face(family)
    cr.set_font_size(fs)
    px, pw = h_layout(width, fs)
    cr.set_source_rgb(*fg)
    base = round(fs * 1.3)
    cr.move_to(px, base)
    cr.show_text(f"{title} ({UNIT_SYMBOL[unit]})")
    bottom = _draw_legend(cr, series, unit, cr.get_current_point()[0] + fs * 1.5,
                          base, px, px + pw, fs * 1.4, fg)
    py = bottom + fs * 1.8      # clear of the top y label
    ph = height - py - round(fs * 2)
    if pw < 40 or ph < 30:
        return

    rng = y_range(series, unit, banded)
    if rng is None:
        cr.set_source_rgba(*fg, 0.6)
        cr.move_to(px + pw / 2 - 30, py + ph / 2)
        cr.show_text("No data yet" if series else "No sensors shown")
        return
    lo, hi, step = rng

    def ty(v: float) -> float:
        return py + ph - (v - lo) / (hi - lo) * ph

    cr.set_line_width(1)
    v = lo
    while v <= hi + step / 2:
        y = round(ty(v)) + 0.5
        cr.set_source_rgba(*fg, 0.12)
        cr.move_to(px, y)
        cr.line_to(px + pw, y)
        cr.stroke()
        cr.set_source_rgba(*fg, 0.7)
        txt = f"{v:g}"
        ext = cr.text_extents(txt)
        cr.move_to(px - round(fs * 0.7) - ext.width, y + fs * 0.35)
        cr.show_text(txt)
        v += step

    # time labels
    for t in time_ticks(t0, t1):
        x = round(px + (t - t0) / (t1 - t0) * pw) + 0.5
        cr.set_source_rgba(*fg, 0.08)
        cr.move_to(x, py)
        cr.line_to(x, py + ph)
        cr.stroke()
        txt = time.strftime("%H:%M", time.localtime(t))
        ext = cr.text_extents(txt)
        cr.set_source_rgba(*fg, 0.7)
        cr.move_to(min(max(x - ext.width / 2, px), px + pw - ext.width), py + ph + fs * 1.4)
        cr.show_text(txt)

    cr.save()
    cr.rectangle(px, py, pw, ph)
    cr.clip()
    for s in series:
        _draw_series(cr, s, px, pw, ty, banded)
    cr.restore()

    if hover_col is not None and series:
        _draw_hover(cr, series, unit, hover_col, t0, t1, px, py, pw, ph, fg)


def _draw_series(cr, s: Series, px, pw, ty, banded: bool) -> None:
    n = len(s.buckets)
    if not n:
        return
    rgb = hex_rgb(s.color)

    def tx(c: int) -> float:
        return px + (c + 0.5) / n * pw

    segments: list[list[int]] = []
    last = None
    for c, b in enumerate(s.buckets):
        if b is None:
            continue
        if last is None or c - last > MAX_GAP + 1:
            segments.append([])
        segments[-1].append(c)
        last = c
    if banded:
        cr.set_source_rgba(*rgb, 0.16)
        for seg in segments:
            if len(seg) < 2:
                continue
            cr.move_to(tx(seg[0]), ty(s.buckets[seg[0]][2]))
            for c in seg[1:]:
                cr.line_to(tx(c), ty(s.buckets[c][2]))
            for c in reversed(seg):
                cr.line_to(tx(c), ty(s.buckets[c][1]))
            cr.close_path()
            cr.fill()
    cr.set_source_rgb(*rgb)
    cr.set_line_width(1.8)
    cr.set_line_join(1)   # ROUND
    cr.set_dash(list(s.dash))
    for seg in segments:
        cr.move_to(tx(seg[0]), ty(s.buckets[seg[0]][0]))
        if len(seg) == 1:
            cr.rel_line_to(0.1, 0)
        for c in seg[1:]:
            cr.line_to(tx(c), ty(s.buckets[c][0]))
        cr.stroke()
    cr.set_dash([])


def _draw_legend(cr, series, unit, x, y, x_min, x_max, line_h, fg) -> float:
    """Draw swatch + label per series from (x, y), wrapping to x_min on the
    next line when one does not fit. Returns the last baseline."""
    fs = cr.get_font_matrix().xx
    box = fs * 1.8
    gap = fs * 0.4
    for s in series:
        text = s.label if s.now is None else f"{s.label} ({fmt(s.now, unit)})"
        w = box + gap + cr.text_extents(text).x_advance
        if x + w > x_max and x > x_min:
            x, y = x_min, y + line_h
        draw_swatch(cr, x, y - fs * 0.35, box, s.color, s.dash)
        cr.set_source_rgba(*fg, 0.85)
        cr.move_to(x + box + gap, y)
        cr.show_text(text)
        x += w + fs
    return y


def _draw_hover(cr, series, unit, col, t0, t1, px, py, pw, ph, fg) -> None:
    n = len(series[0].buckets)
    if not 0 <= col < n:
        return
    x = round(px + (col + 0.5) / n * pw) + 0.5
    cr.set_source_rgba(*fg, 0.45)
    cr.set_line_width(1)
    cr.move_to(x, py)
    cr.line_to(x, py + ph)
    cr.stroke()

    t = t0 + (col + 0.5) / n * (t1 - t0)
    rows: list = [(None, time.strftime("%H:%M:%S", time.localtime(t)))]
    for s in series:
        v = value_at(s.buckets, col)
        if v is not None:
            rows.append((s, f"{s.label}: {fmt(v, unit, temp_decimals=1)}"))
    fs = cr.get_font_matrix().xx
    row_h = fs * 1.45
    box = fs * 1.8
    w = max(cr.text_extents(r[1]).x_advance for r in rows) + box + 20
    h = row_h * len(rows) + fs * 0.7
    bx = x + 10 if x + 10 + w < px + pw else x - 10 - w
    by = py + 6
    bg = 0.12 if sum(fg) > 1.5 else 0.97      # dark box on dark themes
    cr.set_source_rgba(bg, bg, bg, 0.92)
    cr.rectangle(bx, by, w, h)
    cr.fill()
    for i, (s, text) in enumerate(rows):
        yy = by + row_h * (i + 1)
        if s:
            draw_swatch(cr, bx + 8, yy - fs * 0.35, box, s.color, s.dash)
        cr.set_source_rgb(*fg)
        cr.move_to(bx + (box + 14 if s else 8), yy)
        cr.show_text(text)
