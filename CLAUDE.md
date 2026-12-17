# LinuxThermals — CLAUDE.md

## What this is
Tray icon (XApp.StatusIcon) whose tooltip shows chosen temperatures / fan
speeds; clicking it opens a GTK 3 window with trend charts and a sensor table.

## Related projects
Same author: **LinuxZones** and **LinuxAudioSwitcher**. Packaging, autostart
and single-instance patterns come from there. Loading the Super I/O driver
(e.g. `nct6683`) at boot is machine setup, not part of this repo.

## Commands
```bash
python3 -m pytest -q                 # all tests, headless (window tests skip)
xvfb-run -a python3 -m pytest -q     # including window tests
python3 -m linuxthermals list        # sensors without GTK
python3 -m linuxthermals             # run from the checkout
bash install.sh                      # user install + autostart + start
bash build-deb.sh                    # .deb
```

## Architecture
| File | Role |
|---|---|
| `__main__.py` | CLI, logging, single-instance handoff |
| `instance.py` | flock'd PID file in `$XDG_RUNTIME_DIR`; SIGUSR1 → open window |
| `sensors.py` | hwmon + NVML + utilization discovery/reading, stable keys, labels |
| `history.py` | raw (2 h) + minute (24 h, mean/min/max) ring tiers; persistence |
| `chart.py` | pure cairo chart drawing (testable on an ImageSurface) |
| `app.py` | GLib sampling timer, prefs, tray icon + tooltip |
| `window.py` | window: range buttons, `ChartArea` per unit, sensor TreeStore |
| `config.py` | config load/save |

## Key decisions

**One timer, one worker thread.** `App._tick` (GLib, every `interval_s`)
submits `read_all` to a single-worker executor; `_on_read_done` (via
`GLib.idle_add`) records, sets the tooltip, and redraws only while the
window is visible. Reads can't run on the main loop: each NVMe drive
costs ~10-25 ms per sample (each read is an NVMe admin command),
everything else < 4 ms total. A tick is skipped while a read is still
in flight. `sample()` is the synchronous variant (startup, tests).

**Read in-process; never spawn `sensors` / `nvidia-smi`.** hwmon files are
read directly; NVIDIA comes from `libnvidia-ml.so.1` via ctypes (the
proprietary driver registers no hwmon). NVML init failure (e.g. driver/
userspace mismatch after an update without reboot) just means no GPU
sensors; it is retried at each rediscovery while none are found.

**Stable keys: `chip@device/attr`.** `device` is the PCI BDF or I2C address
found walking up the hwmon device's real path (nvme0/1 swap between boots;
the slot doesn't), else the device name (`nct6683.2592`), else none. Config
visibility is keyed by this; changing the scheme resets users' choices.

**Utilization (`UTIL`) is a sensor unit like the others** (own table
section, history, tooltip, chart). Temperature, utilization and fan-duty
charts are fixed 0–100 (ticks every 20, `chart.FIXED_RANGE`) so they never
rescale; only the RPM chart scales to the data. It is a separate unit from `PCT` (fan duty). CPU load = busy share of `/proc/stat` jiffies since
the previous read (first read → None); NVIDIA via NVML utilization rates,
AMD via DRM `gpu_busy_percent`.

**Colour = component, line style = series.** `sensors.family()` puts
each sensor in CPU / GPU / storage / other (board `CPU*`/`PUMP*` fan headers
count as CPU); `chart.FAMILY_COLORS` gives each family one colour (light
and dark theme variants), the same in every chart, so ticking a sensor
never recolours another. Within a family in one chart, series differ by dash
(`chart.DASHES`, by rank among shown sensors). The palette avoids red-vs-
green: orange CPU, blue GPU, violet storage, grey rest, checked under
protan/deutan simulation. The table swatch draws the same line sample.
No user colour choice.

**Rediscovery every 60 s** picks up drivers loaded after start. The window
rebuilds its table when the key list changes.

**Device-command sensors are throttled while hidden.** `SLOW_IF_HIDDEN`
(nvme): read once per `SLOW_HIDDEN_S` (60 s) when not ticked, every tick
when ticked; each read also pulls the drive out of its idle power state.
`NEVER_IF_HIDDEN` (drivetemp): never read unless ticked, since it can keep
spun-down HDDs awake. `History.latest` is merged, not replaced, so a
sensor not read this tick keeps its last value in the table.

**Fan default visibility = spinning at first reading.** Super I/O chips
expose every header (nct6687 shows fan1–fan10), mostly 0 RPM. Sensors with
`default_visible=None` get decided on the first sample and that decision is
not persisted; an explicit tick in the table is.

**History in `array` rings, two tiers.** Raw tier (24 h of samples, ~6 MB
for ~40 sensors, memory only) for ranges ≤ 2 h; minute tier (mean/min/max)
beyond, and for panned views entirely before the app started (raw is empty
there). `Tier.window` bisects the ring, so a panned redraw costs the same as
a live one. Every range draws mean + min/max band per
column (raw columns take min/max over their samples; at 5 min a column is
one sample, so the band is invisible). Keeps redraws to a few thousand
points per series and memory ~1–2 MB. Only the minute tier is persisted
(every 15 min and on quit, including SIGTERM at logout), and points older
than 24 h are dropped on load.

**Chart columns = min(plot_width/2, range/resolution)** so sparse ranges
don't render as dots. `Tier.grid` makes each column a whole number of
samples wide and aligns columns to absolute time, so a sample never changes
column between redraws. Columns anchored at `now - range` made spiky series
(fans) wobble on ranges ≥ 15 min. Boundaries sit half a sample period off the samples' own phase
(`Tier._phase`, sticky): on whole seconds, a timer firing near a boundary
plus read time made the 5 min chart step 0 or 2 columns per tick. The live
view ends at the newest sample (`History.live_end`), never the clock: any
redraw between samples (resize, hover) otherwise shifted the chart early. Gaps of ≤ `MAX_GAP` empty columns are bridged (timer
jitter), longer gaps (app not running) break the line.

**No renaming, no help text.** Labels come only from `sensors.py`
(driver labels, `BUILTIN_LABELS`, `_display_label`); the config stores just
visibility. Old configs' `label` fields are ignored and dropped on next save.

**Panning.** `MainWindow.view_end` (None = live) is shared by every chart
and the table's min/max. Wheel / drag on a chart / the scrollbar under the
charts pan. The scrollbar is thick (`TIMELINE_CSS`); "Now" sits at its right
end, highlighted while panned. Clamped to the oldest stored sample; at/after
now = live. A drag starts only after `DRAG_THRESHOLD_PX` (a click isn't a
pan); scroll steps are never thresholded (hi-res wheels send 1/120-notch
deltas). "Now" and reopening the window return to live.

**Window close hides.** `toggle()` treats "lost focus < 0.4 s ago" as
focused, so a tray click hides an active window instead of re-raising it.

**Autostart — XDG `.desktop` only, no systemd service** (same reasoning as
LinuxZones: `graphical-session.target` is often never reached). Autostart
runs `--background`; the menu entry opens the window.

**Single instance trusts `/proc/<pid>/comm` only** (set to `linuxthermals`
via prctl before taking the lock).

**`.deb` launcher does `cd /` before `python3 -m`** (CWD would be first on
`sys.path`).

## Testing
Tests run without a display, except `tests/test_window.py` (real GTK
window; skipped headless, run with `xvfb-run -a python3 -m pytest`, as CI
does). `tests/test_app.py` builds `App` via
`object.__new__` and sets only the attributes the logic touches: when adding
`App` attributes used by `sample()`/prefs, add them to that fixture. Chart
tests draw on a cairo `ImageSurface`. Sensor tests build a fake hwmon tree
(with `device` symlinks) under `tmp_path`.

## Versioning
`linuxthermals/__init__.py` `__version__` is the source of truth;
`pyproject.toml` must match. Release = bump both, commit, push tag
`v<version>` (release workflow checks the tag matches and builds the .deb).

## Config
`~/.config/linuxthermals/config.json`, atomic writes, parsed per field so a
bad entry drops only itself (a full fallback to defaults would be saved over
the user's sensor choices by the next change). On disk:
`"sensors": {key: {"visible": bool}}`; in memory `Config.visible`.
