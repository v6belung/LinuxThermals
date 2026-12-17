import pytest
import os

from linuxthermals import sensors as S


def _chip(root, n, name, device, files):
    d = root / f"hwmon{n}"
    d.mkdir()
    (d / "name").write_text(name + "\n")
    if device:
        dev = root.parent / "devices" / device
        dev.mkdir(parents=True)
        os.symlink(dev, d / "device")
    for fname, content in files.items():
        (d / fname).write_text(content + "\n")
    return d


def _tree(tmp_path):
    root = tmp_path / "hwmon"
    root.mkdir()
    _chip(root, 0, "nvme", "pci0000:00/0000:00:01.2/0000:61:00.0/nvme/nvme1",
          {"temp1_input": "39850", "temp1_label": "Composite"})
    _chip(root, 1, "k10temp", "pci0000:00/0000:00:18.3",
          {"temp1_input": "44750", "temp1_label": "Tctl",
           "temp3_input": "35000", "temp3_label": "Tccd1"})
    _chip(root, 2, "nct6687", "platform/nct6683.2592",
          {"fan1_input": "803", "fan2_input": "2764", "fan4_input": "0",
           "temp3_input": "38000", "temp3_label": "Thermistor 15",
           "temp7_input": "38000", "temp7_label": "Thermistor 15"})
    _chip(root, 3, "spd5118", "pci0000:00/0000:00:14.0/i2c-1/1-0051", {"temp1_input": "43500"})
    _chip(root, 10, "acpitz", None, {"temp1_input": "27800"})
    return root


def test_keys_are_stable_device_ids(tmp_path):
    keys = {s.key for s in S.discover_hwmon(str(_tree(tmp_path)))}
    assert "nvme@0000:61:00.0/temp1" in keys          # PCI slot, not nvme1
    assert "k10temp@0000:00:18.3/temp1" in keys
    assert "nct6687@nct6683.2592/fan1" in keys
    assert "spd5118@1-0051/temp1" in keys
    assert "acpitz/temp1" in keys                     # no device link


def test_labels_and_defaults(tmp_path):
    by = {s.key: s for s in S.discover_hwmon(str(_tree(tmp_path)))}
    assert by["nct6687@nct6683.2592/fan1"].label == "CPU_FAN1"
    assert by["nct6687@nct6683.2592/fan2"].label == "PUMP_FAN1"
    assert by["nct6687@nct6683.2592/fan4"].label == "SYS_FAN2"
    assert by["nvme@0000:61:00.0/temp1"].label == "NVMe 61:00.0 Composite"
    assert by["k10temp@0000:00:18.3/temp1"].label == "CPU Tctl"
    assert by["k10temp@0000:00:18.3/temp1"].default_visible is True
    assert by["k10temp@0000:00:18.3/temp3"].default_visible is False
    assert by["nct6687@nct6683.2592/fan1"].default_visible is None   # decided by spin
    assert by["nct6687@nct6683.2592/temp7"].label == "Thermistor 15 (2)"


def test_reading_scales_and_handles_errors(tmp_path):
    root = _tree(tmp_path)
    by = {s.key: s for s in S.discover_hwmon(str(root))}
    assert by["k10temp@0000:00:18.3/temp1"].read() == 44.75
    assert by["nct6687@nct6683.2592/fan2"].read() == 2764
    (root / "hwmon1" / "temp1_input").unlink()
    assert by["k10temp@0000:00:18.3/temp1"].read() is None
    (root / "hwmon1" / "temp3_input").write_text("garbage")
    assert by["k10temp@0000:00:18.3/temp3"].read() is None


def test_read_all_survives_exceptions():
    def boom():
        raise RuntimeError("driver")
    a = S.Sensor("a", "x", "A", S.TEMP, lambda: 1.0)
    b = S.Sensor("b", "x", "B", S.TEMP, boom)
    assert S.read_all([a, b]) == {"a": 1.0, "b": None}


def test_fmt():
    assert S.fmt(None, S.TEMP) == "—"
    assert S.fmt(41.25, S.TEMP) == "41 °C"
    assert S.fmt(41.25, S.TEMP, temp_decimals=1) == "41.2 °C"
    assert S.fmt(803.4, S.FAN) == "803 RPM"
    assert S.fmt(37.0, S.UTIL, temp_decimals=1) == "37 %"


def test_order_puts_cpu_gpu_board_first(tmp_path):
    found = S.order(S.discover_hwmon(str(_tree(tmp_path)))
                    + [S.Sensor("nvidia@x/temp", "nvidia", "GPU", S.TEMP, lambda: 1.0)])
    chips = [s.chip for s in found]
    assert chips.index("k10temp") < chips.index("nvidia") < chips.index("nct6687") \
        < chips.index("spd5118") < chips.index("nvme") < chips.index("acpitz")


def test_missing_root_and_nvml():
    assert S.discover_hwmon("/nonexistent") == []
    assert S.discover_nvidia("libdefinitely-not-here.so") == []


def test_fmt():
    assert S.fmt(44.6, S.TEMP) == "45 °C"
    assert S.fmt(803.0, S.FAN) == "803 RPM"
    assert S.fmt(None, S.FAN) == "—"


def test_cpu_util_from_proc_stat(tmp_path):
    stat = tmp_path / "stat"
    #                user nice system idle iowait irq softirq steal guest guest_nice
    stat.write_text("cpu  100 0 50 800 50 0 0 0 30 0\ncpu0 1 2 3 4\n")
    [s] = S.discover_cpu_util(str(stat))
    assert (s.key, s.unit, s.default_visible) == ("cpu/util", S.UTIL, True)
    assert s.read() is None                       # first read: no interval yet
    # +60 busy (user 40, system 20), +140 idle/iowait → 30 %
    stat.write_text("cpu  140 0 70 920 70 0 0 0 30 0\n")
    assert s.read() == pytest.approx(30.0)
    assert s.read() is None                       # no time passed
    assert S.discover_cpu_util(str(tmp_path / "missing")) == []


def test_drm_gpu_util(tmp_path):
    pci = tmp_path / "devices" / "0000:0e:00.0"
    pci.mkdir(parents=True)
    (pci / "gpu_busy_percent").write_text("42\n")
    drm = tmp_path / "drm"
    drm.mkdir()
    (drm / "card1").mkdir()
    (drm / "card1" / "device").symlink_to(pci)
    (drm / "card1-DP-1").mkdir()                  # connector, not a card
    (drm / "card0").mkdir()                       # card without busy %
    [s] = S.discover_drm_util(str(drm))
    assert (s.key, s.label, s.read()) == ("amdgpu@0000:0e:00.0/util", "GPU load", 42.0)


def test_util_sorts_with_cpu_and_gpu():
    mk = lambda key, chip, unit: S.Sensor(key, chip, key, unit, lambda: 1.0)  # noqa: E731
    found = S.order([mk("n", "nvme", S.TEMP), mk("g", "nvidia", S.UTIL), mk("c", "cpu", S.UTIL)])
    assert [s.key for s in found] == ["c", "g", "n"]
    assert S.fmt(12.4, S.UTIL) == "12 %"


def test_family():
    from linuxthermals.sensors import FAN, TEMP, UTIL, Sensor, family

    def f(chip, label, unit=TEMP):
        return family(Sensor("k", chip, label, unit, lambda: None))
    assert f("k10temp", "CPU Tctl") == f("cpu", "CPU load", UTIL) == "cpu"
    assert f("nct6687", "CPU_FAN1", FAN) == f("nct6687", "PUMP_FAN1", FAN) == "cpu"
    assert f("nct6687", "SYS_FAN1", FAN) == f("nct6687", "CPU temp") == "other"
    assert f("nvidia", "GPU fan 1", FAN) == f("amdgpu", "GPU edge") == "gpu"
    assert f("nvme", "NVMe") == f("drivetemp", "sda") == "storage"
    assert f("spd5118", "RAM") == f("r8169_0_600:00", "Ethernet PHY") == "other"
