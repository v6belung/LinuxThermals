# LinuxThermals

A lightweight tray monitor for temperatures, fan speeds and CPU/GPU load on Linux.

- **Hover** the tray icon: current readings of the sensors you've picked
  (CPU, GPU, fans by default).
- **Click** it: a window with trend graphs (5 min / 15 min / 1 h / 6 h / 24 h),
  temperature, utilization and fan charts (temperature and utilization on a
  fixed 0–100 scale), synced hover crosshair, and a table of every sensor with
  now/min/max. Tick sensors to chart them and show them in the tooltip.
- **Scroll back** through the last 24 h at any range: mouse wheel or drag on a
  chart, or the timeline bar under the charts; **Now** returns to live.
- **Right-click**: Open / Quit.

It reads `/sys/class/hwmon` and NVIDIA's NVML directly: no root, no daemon, no
`sensors` subprocesses, one timer every 2 s. Every reading of the last 24 h is
kept in memory (about 10 MB), plus a per-minute mean/min/max that is saved to
disk, so the 24 h history survives reboots (at per-minute detail). Charts draw
the mean as a line with the min/max as a band around it.

## Requirements

- Python 3.10+, GTK 3, PyGObject + pycairo, XApp (`gir1.2-xapp-1.0`). All
  pre-installed on Linux Mint Cinnamon; XApp's status icon also works on
  other desktops' tray (StatusNotifier) hosts.
- Fan readings need your motherboard's Super I/O driver loaded. Many boards'
  drivers are *not* auto-loaded: MSI AM5/Intel boards use the **NCT6687D**
  (`sudo modprobe nct6683`; persist with
  `echo nct6683 | sudo tee /etc/modules-load.d/nct6683.conf`), ASUS/ASRock
  usually `nct6775`, Gigabyte `it87`. The window shows a hint if no fans are
  found, and picks sensors up within a minute once the driver loads.

## Install

```bash
git clone https://github.com/v6belung/LinuxThermals.git ~/LinuxThermals
cd ~/LinuxThermals
bash install.sh
```

Installs to `~/.local/bin/linuxthermals`, adds a menu entry and an XDG
autostart entry (tray only), and starts it. Or build a `.deb` with
`bash build-deb.sh`.

## Usage

```
linuxthermals                open the window (starts the tray if not running)
linuxthermals --background   tray only (what autostart runs)
linuxthermals list           every sensor: key, reading, label
pkill -x linuxthermals       stop
```

## Config

`~/.config/linuxthermals/config.json`, written by the window (ticked sensors,
range, window size); editable by hand:

```json
{
  "interval_s": 2,
  "range_s": 900,
  "sensors": {
    "nct6687@nct6683.2592/fan1": { "visible": true },
    "nvme@0000:61:00.0/temp1":   { "visible": true }
  }
}
```

Sensor keys are `chip@device/attr` with the device's PCI/I2C address, so they
survive reboots and hwmon/NVMe renumbering. Find them with
`linuxthermals list`.

History: `~/.local/share/linuxthermals/history.json`. Log:
`~/.local/share/linuxthermals/linuxthermals.log`.
