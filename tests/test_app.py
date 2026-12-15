"""App logic without a display: App is built via object.__new__ with only
the attributes the logic touches (add new ones here when App grows)."""
import pytest

pytest.importorskip("gi")
try:
    from linuxthermals import app as A
except (ImportError, ValueError):
    pytest.skip("GTK 3 / XApp typelibs not installed", allow_module_level=True)

from linuxthermals import config as C
from linuxthermals.history import History
from linuxthermals.sensors import FAN, TEMP, Sensor


@pytest.fixture
def app(monkeypatch):
    a = object.__new__(A.App)
    a.cfg = C.Config()
    a.history = History(2.0)
    a._auto_visible = {}
    a._nvidia = []
    a._last_discovery = 1e18          # never rediscover
    a.window = None
    a.tray = None
    a._slow_last = -1e18
    a._busy = False
    a._tooltip = ""
    a._executor = None
    a.sensors = [
        Sensor("cpu", "k10temp", "CPU Tctl", TEMP, lambda: 45.0, True),
        Sensor("f1", "nct6687", "CPU_FAN1", FAN, lambda: 803.0, None),
        Sensor("f4", "nct6687", "SYS_FAN2", FAN, lambda: 0.0, None),
        Sensor("hdd", "drivetemp", "sda", TEMP, lambda: pytest.fail("woke the disk"), False),
        Sensor("ssd", "nvme", "NVMe", TEMP, lambda: next(nvme_reads), False),
    ]
    nvme_reads = iter([40.0, 41.0, 42.0])
    monkeypatch.setattr(C, "save", lambda cfg, path=None: None)
    return a


def test_spinning_fans_visible_by_default_and_hdd_not_polled(app):
    app.sample()
    vis = [s.key for s in app.sensors if app.is_visible(s)]
    assert vis == ["cpu", "f1"]
    assert "hdd" not in app.history.latest


def test_prefs_override_and_tooltip(app):
    app.sample()
    app.set_label("f1", "Radiator")
    app.set_visible("f4", True)
    app.set_visible("cpu", False)
    assert A.tooltip_text(app) == "Radiator: 803 RPM\nSYS_FAN2: 0 RPM"
    app.set_label("f1", "   ")              # blank resets to default
    assert app.label(app.sensors[1]) == "CPU_FAN1"


def test_tooltip_when_nothing_visible(app):
    for s in app.sensors:
        app.cfg.prefs(s.key).visible = False
    assert "no sensors" in A.tooltip_text(app)


def test_hidden_nvme_read_once_a_minute(app, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(A.time, "monotonic", lambda: clock[0])
    app.sample()
    assert app.history.latest["ssd"] == 40.0
    clock[0] += 2
    app.sample()                                  # not due: value carried over
    assert app.history.latest["ssd"] == 40.0
    clock[0] += 60
    app.sample()
    assert app.history.latest["ssd"] == 41.0
    app.set_visible("ssd", True)
    clock[0] += 2
    app.sample()                                  # visible: every tick
    assert app.history.latest["ssd"] == 42.0
