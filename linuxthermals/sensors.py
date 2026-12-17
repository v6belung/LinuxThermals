"""Sensor discovery and reading.

Two sources, both read in-process (no subprocesses, no libsensors):

* hwmon (``/sys/class/hwmon``): CPU, board Super I/O chip (fans), NVMe, RAM,
  AMD GPUs... Every ``tempN_input`` / ``fanN_input`` becomes a ``Sensor``.
* NVML (``libnvidia-ml.so.1`` via ctypes): the proprietary NVIDIA driver
  does not register an hwmon device, so GPU temperature, fan speed (RPM,
  or % of max on drivers older than 535) and utilization come from NVML.
  Missing library / driver mismatch → no NVIDIA sensors, no error.
* Utilization: CPU from ``/proc/stat`` (busy share between two reads), AMD
  GPUs from DRM ``gpu_busy_percent``.

Each sensor has a stable ``key`` (``chip@device/attr``) that survives reboots
and hwmon renumbering; the config stores visibility by that key.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

log = logging.getLogger(__name__)

HWMON_ROOT = "/sys/class/hwmon"

# Unit ids, in table/chart order. PCT is fan duty; UTIL (CPU/GPU load) is
# also shown in %, but is its own table section and chart.
TEMP, FAN, PCT, UTIL = "°C", "RPM", "%", "util"
UNIT_ORDER = (TEMP, UTIL, FAN, PCT)
UNIT_TITLES = {TEMP: "Temperatures", UTIL: "Utilization", FAN: "Fans", PCT: "Fan duty"}
UNIT_SYMBOL = {TEMP: "°C", FAN: "RPM", PCT: "%", UTIL: "%"}

PROC_STAT = "/proc/stat"
DRM_ROOT = "/sys/class/drm"

# Chips whose reads talk to the device itself rather than a register:
# every NVMe temperature read is an admin command (~10-20 ms, and it pulls
# the drive out of its idle power states); drivetemp queries SATA disks and
# can keep spun-down HDDs awake. Hidden NVMe sensors are read once a minute
# (for the table); hidden drivetemp sensors never.
SLOW_IF_HIDDEN = {"nvme"}
NEVER_IF_HIDDEN = {"drivetemp"}
SLOW_HIDDEN_S = 60

# Fan header names for chips whose driver exposes no fanN_label.
# nct6687 = Nuvoton NCT6687D on MSI boards (mainline nct6683 driver); the
# header order below is MSI's (fan1 CPU, fan2 pump, fan3.. system fans).
BUILTIN_LABELS: dict[str, dict[str, str]] = {
    "nct6687": {
        "fan1": "CPU_FAN1",
        "fan2": "PUMP_FAN1",
        **{f"fan{i + 3}": f"SYS_FAN{i + 1}" for i in range(6)},
    },
}

# Temperatures shown by default (chip, raw driver label).
DEFAULT_VISIBLE_TEMPS = {
    ("k10temp", "Tctl"),
    ("coretemp", "Package id 0"),
    ("amdgpu", "edge"),
}

_BDF = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]$")
_I2C = re.compile(r"^\d+-[0-9a-f]{4}$")
_INPUT = re.compile(r"^(temp|fan)(\d+)_input$")


@dataclass(eq=False)
class Sensor:
    key: str                     # stable id, e.g. "k10temp@0000:00:18.3/temp1"
    chip: str                    # hwmon name / "nvidia"
    label: str                   # display label
    unit: str                    # TEMP / UTIL / FAN / PCT
    read: Callable[[], Optional[float]] = field(repr=False)
    # None = visible by default iff the first reading is non-zero (fans).
    default_visible: Optional[bool] = False


def natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def _read_text(path: str) -> Optional[str]:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _device_id(hwmon_dir: str) -> Optional[str]:
    """Stable id of the device behind an hwmon node: its PCI address or I2C
    address when there is one (nvme0/nvme1 are renumbered between boots;
    the PCI slot is not), else the device's own name."""
    dev = os.path.join(hwmon_dir, "device")
    if not os.path.exists(dev):
        return None
    parts = os.path.realpath(dev).split("/")
    for p in reversed(parts):
        if _BDF.match(p) or _I2C.match(p):
            return p
    return parts[-1] or None


def _make_reader(path: str, scale: float) -> Callable[[], Optional[float]]:
    def read() -> Optional[float]:
        raw = _read_text(path)
        if raw is None:
            return None
        try:
            return int(raw) * scale
        except ValueError:
            return None
    return read


def _display_label(chip: str, devid: Optional[str], raw: Optional[str], attr: str) -> str:
    builtin = BUILTIN_LABELS.get(chip, {}).get(attr)
    if raw is None and builtin:
        return builtin
    name = raw or attr
    if chip in ("k10temp", "coretemp"):
        return f"CPU {name}"
    if chip == "nvme":
        slot = devid[5:] if devid and _BDF.match(devid) else devid
        return f"NVMe {slot} {name}" if slot else f"NVMe {name}"
    if chip == "spd5118" or chip == "jc42":
        return f"RAM {devid}" if devid else "RAM"
    if chip.startswith("r8169"):
        return "Ethernet PHY"
    if chip == "amdgpu":
        return f"GPU {name}"
    if raw is None and not chip.startswith(("nct", "it87", "it86")):
        return f"{chip} {attr}"
    return name


def discover_hwmon(root: str = HWMON_ROOT) -> list[Sensor]:
    out: list[Sensor] = []
    try:
        entries = sorted(os.listdir(root), key=natural_key)
    except OSError:
        return out
    for entry in entries:
        d = os.path.join(root, entry)
        chip = _read_text(os.path.join(d, "name"))
        if not chip:
            continue
        devid = _device_id(d)
        prefix = f"{chip}@{devid}" if devid else chip
        try:
            files = sorted(os.listdir(d), key=natural_key)
        except OSError:
            continue
        for f in files:
            m = _INPUT.match(f)
            if not m:
                continue
            kind, n = m.groups()
            attr = f"{kind}{n}"
            raw = _read_text(os.path.join(d, f"{attr}_label"))
            unit = TEMP if kind == "temp" else FAN
            if unit == TEMP:
                default = (chip, raw) in DEFAULT_VISIBLE_TEMPS
            else:
                default = None
            out.append(Sensor(
                key=f"{prefix}/{attr}",
                chip=chip,
                label=_display_label(chip, devid, raw, attr),
                unit=unit,
                read=_make_reader(os.path.join(d, f), 0.001 if unit == TEMP else 1.0),
                default_visible=default,
            ))
    _dedupe_labels(out)
    return out


def _dedupe_labels(sensors: list[Sensor]) -> None:
    """Two sensors with one label (e.g. nct6687 lists 'Thermistor 15' twice)
    get a ' (2)' suffix so the table and tooltip stay unambiguous."""
    seen: dict[str, int] = {}
    for s in sensors:
        n = seen.get(s.label, 0) + 1
        seen[s.label] = n
        if n > 1:
            s.label = f"{s.label} ({n})"


# ---------------------------------------------------------------- utilization

def _cpu_times(path: str) -> Optional[tuple[int, int]]:
    """(busy, total) jiffies since boot from the aggregate ``cpu`` line."""
    text = _read_text(path)
    line = text.partition("\n")[0] if text else ""
    if not line.startswith("cpu "):
        return None
    try:
        # user nice system idle iowait irq softirq steal (guest* are already
        # counted in user/nice)
        v = [int(x) for x in line.split()[1:9]]
    except ValueError:
        return None
    total = sum(v)
    return total - v[3] - (v[4] if len(v) > 4 else 0), total


def discover_cpu_util(path: str = PROC_STAT) -> list[Sensor]:
    """Overall CPU busy %, averaged since the previous read (so the first
    read gives None). /proc/stat's first line is read only."""
    if _cpu_times(path) is None:
        return []
    prev: list = [None]

    def read() -> Optional[float]:
        now = _cpu_times(path)
        last, prev[0] = prev[0], now
        if now is None or last is None or now[1] <= last[1]:
            return None
        return max(0.0, min(100.0, 100.0 * (now[0] - last[0]) / (now[1] - last[1])))

    return [Sensor("cpu/util", "cpu", "CPU load", UTIL, read, True)]


def discover_drm_util(root: str = DRM_ROOT) -> list[Sensor]:
    """AMD (amdgpu) GPU busy % from ``cardN/device/gpu_busy_percent``."""
    out: list[Sensor] = []
    try:
        cards = sorted((e for e in os.listdir(root) if re.match(r"^card\d+$", e)),
                       key=natural_key)
    except OSError:
        return out
    for card in cards:
        path = os.path.join(root, card, "device", "gpu_busy_percent")
        if not os.path.exists(path):
            continue
        dev = os.path.realpath(os.path.join(root, card, "device")).split("/")[-1]
        devid = dev if _BDF.match(dev) else card
        out.append(Sensor(f"amdgpu@{devid}/util", "amdgpu", "GPU load", UTIL,
                          _make_reader(path, 1.0), True))
    if len(out) > 1:
        for i, s in enumerate(out):
            s.label = f"GPU{i} load"
    return out


# ---------------------------------------------------------------- NVIDIA / NVML

_NVML_SUCCESS = 0
_NVML_TEMPERATURE_GPU = 0


class _Utilization(ctypes.Structure):       # nvmlUtilization_t
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _FanSpeedInfo(ctypes.Structure):      # nvmlFanSpeedInfo_v1_t
    _fields_ = [("version", ctypes.c_uint), ("fan", ctypes.c_uint), ("speed", ctypes.c_uint)]


_FAN_SPEED_INFO_V1 = ctypes.sizeof(_FanSpeedInfo) | (1 << 24)   # NVML_STRUCT_VERSION


def discover_nvidia(libname: str = "libnvidia-ml.so.1") -> list[Sensor]:
    try:
        lib = ctypes.CDLL(libname)
    except OSError:
        return []
    try:
        if lib.nvmlInit_v2() != _NVML_SUCCESS:
            log.info("NVML present but nvmlInit failed (driver mismatch?)")
            return []
        u = ctypes.c_uint
        lib.nvmlDeviceGetHandleByIndex_v2.argtypes = [u, ctypes.POINTER(ctypes.c_void_p)]
        lib.nvmlDeviceGetTemperature.argtypes = [ctypes.c_void_p, u, ctypes.POINTER(u)]
        lib.nvmlDeviceGetUUID.argtypes = [ctypes.c_void_p, ctypes.c_char_p, u]
        lib.nvmlDeviceGetNumFans.argtypes = [ctypes.c_void_p, ctypes.POINTER(u)]
        lib.nvmlDeviceGetFanSpeed_v2.argtypes = [ctypes.c_void_p, u, ctypes.POINTER(u)]
        lib.nvmlDeviceGetUtilizationRates.argtypes = [ctypes.c_void_p,
                                                      ctypes.POINTER(_Utilization)]
        rpm_fn = getattr(lib, "nvmlDeviceGetFanSpeedRPM", None)    # driver >= 535
        if rpm_fn is not None:
            rpm_fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_FanSpeedInfo)]
        count = u()
        if lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != _NVML_SUCCESS:
            return []
    except AttributeError:          # very old NVML without the _v2 entry points
        return []

    out: list[Sensor] = []
    for i in range(count.value):
        h = ctypes.c_void_p()
        if lib.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(h)) != _NVML_SUCCESS:
            continue
        buf = ctypes.create_string_buffer(96)
        lib.nvmlDeviceGetUUID(h, buf, 96)
        uuid = buf.value.decode(errors="replace") or str(i)
        prefix = f"nvidia@{uuid[:12]}"
        gpu = "GPU" if count.value == 1 else f"GPU{i}"

        def temp(h=h) -> Optional[float]:
            v = u()
            ok = lib.nvmlDeviceGetTemperature(h, _NVML_TEMPERATURE_GPU, ctypes.byref(v))
            return float(v.value) if ok == _NVML_SUCCESS else None

        out.append(Sensor(f"{prefix}/temp", "nvidia", gpu, TEMP, temp, True))

        def util(h=h) -> Optional[float]:
            v = _Utilization()
            ok = lib.nvmlDeviceGetUtilizationRates(h, ctypes.byref(v))
            return float(v.gpu) if ok == _NVML_SUCCESS else None

        if util() is not None:
            out.append(Sensor(f"{prefix}/util", "nvidia", f"{gpu} load", UTIL, util, True))

        nfans = u()
        if lib.nvmlDeviceGetNumFans(h, ctypes.byref(nfans)) != _NVML_SUCCESS:
            continue
        for f in range(nfans.value):
            def fan_rpm(h=h, f=f) -> Optional[float]:
                info = _FanSpeedInfo(_FAN_SPEED_INFO_V1, f, 0)
                ok = rpm_fn(h, ctypes.byref(info))
                return float(info.speed) if ok == _NVML_SUCCESS else None

            def fan_pct(h=h, f=f) -> Optional[float]:
                v = u()
                ok = lib.nvmlDeviceGetFanSpeed_v2(h, f, ctypes.byref(v))
                return float(v.value) if ok == _NVML_SUCCESS else None

            # Real RPM where the driver offers it (then GPU fans chart with the
            # board fans); older drivers only report % of max speed.
            if rpm_fn is not None and fan_rpm() is not None:
                read, unit = fan_rpm, FAN
            else:
                read, unit = fan_pct, PCT
            label = f"{gpu} fan" if nfans.value == 1 else f"{gpu} fan {f + 1}"
            out.append(Sensor(f"{prefix}/fan{f + 1}", "nvidia", label, unit, read, f == 0))
    return out


def _priority(s: Sensor) -> int:
    c = s.chip
    if c in ("cpu", "k10temp", "coretemp"):
        return 0
    if c in ("nvidia", "amdgpu"):
        return 1
    if c.startswith(("nct", "it8", "w83", "asus", "dell", "thinkpad")):
        return 2
    if c in ("spd5118", "jc42"):
        return 3
    if c in ("nvme", "drivetemp"):
        return 4
    return 5


# Component families: what a sensor is about. Charts colour by family, so a
# component has the same colour in every chart.
CPU, GPU, STORAGE, OTHER = "cpu", "gpu", "storage", "other"
_CPU_CHIPS = {"cpu", "k10temp", "coretemp", "zenpower"}
_GPU_CHIPS = {"nvidia", "amdgpu", "radeon", "nouveau", "i915", "xe"}
_STORAGE_CHIPS = {"nvme", "drivetemp"}


def family(s: Sensor) -> str:
    """CPU / GPU / STORAGE / OTHER. Board fan headers named CPU* or PUMP*
    cool the CPU, so they belong to it."""
    if s.chip in _CPU_CHIPS:
        return CPU
    if s.chip in _GPU_CHIPS:
        return GPU
    if s.chip in _STORAGE_CHIPS:
        return STORAGE
    if s.unit in (FAN, PCT) and s.label.upper().startswith(("CPU", "PUMP", "AIO")):
        return CPU
    return OTHER


def order(sensors: list[Sensor]) -> list[Sensor]:
    """CPU, GPU, board, RAM, disks, rest; discovery order within a group."""
    return sorted(sensors, key=_priority)


def discover_local() -> list[Sensor]:
    """Everything but NVML (which the app discovers separately)."""
    return discover_hwmon() + discover_cpu_util() + discover_drm_util()


def discover() -> list[Sensor]:
    return order(discover_local() + discover_nvidia())


def read_all(sensors: list[Sensor]) -> dict[str, Optional[float]]:
    out: dict[str, Optional[float]] = {}
    for s in sensors:
        try:
            out[s.key] = s.read()
        except Exception:           # a misbehaving driver must not kill the sampler
            log.exception("reading %s", s.key)
            out[s.key] = None
    return out


def fmt(value: Optional[float], unit: str, temp_decimals: int = 0) -> str:
    if value is None:
        return "—"
    d = temp_decimals if unit == TEMP else 0
    return f"{value:.{d}f} {UNIT_SYMBOL[unit]}"
