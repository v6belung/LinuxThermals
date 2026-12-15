"""User config: ~/.config/linuxthermals/config.json.

Written atomically (temp file + fsync + os.replace). Parsed field by field:
a malformed entry drops only itself, never the whole file, because the next
save would otherwise persist the defaults over the user's labels.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)

RANGES = (300, 900, 3600, 6 * 3600, 24 * 3600)


def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "linuxthermals")


def data_dir() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "linuxthermals")


@dataclass
class SensorPrefs:
    label: Optional[str] = None
    visible: Optional[bool] = None


@dataclass
class Config:
    interval_s: int = 2
    range_s: int = 900
    window_size: tuple[int, int] = (1100, 680)
    sensors: dict[str, SensorPrefs] = field(default_factory=dict)

    def prefs(self, key: str) -> SensorPrefs:
        return self.sensors.setdefault(key, SensorPrefs())


def _path() -> str:
    return os.path.join(config_dir(), "config.json")


def load(path: Optional[str] = None) -> Config:
    path = path or _path()
    cfg = Config()
    try:
        with open(path) as f:
            raw = json.load(f)
    except FileNotFoundError:
        return cfg
    except (OSError, ValueError) as e:
        log.warning("config unreadable (%s), using defaults", e)
        return cfg
    if not isinstance(raw, dict):
        return cfg

    iv = raw.get("interval_s")
    if isinstance(iv, int) and not isinstance(iv, bool) and 1 <= iv <= 60:
        cfg.interval_s = iv
    rg = raw.get("range_s")
    if rg in RANGES:
        cfg.range_s = rg
    ws = raw.get("window_size")
    if (isinstance(ws, list) and len(ws) == 2
            and all(isinstance(v, int) and 200 <= v <= 10000 for v in ws)):
        cfg.window_size = (ws[0], ws[1])
    sensors = raw.get("sensors")
    if isinstance(sensors, dict):
        for key, p in sensors.items():
            if not isinstance(key, str) or not isinstance(p, dict):
                continue
            prefs = SensorPrefs()
            if isinstance(p.get("label"), str) and p["label"].strip():
                prefs.label = p["label"].strip()
            if isinstance(p.get("visible"), bool):
                prefs.visible = p["visible"]
            cfg.sensors[key] = prefs
    return cfg


def save(cfg: Config, path: Optional[str] = None) -> None:
    path = path or _path()
    sensors = {}
    for key, p in sorted(cfg.sensors.items()):
        entry = {}
        if p.label is not None:
            entry["label"] = p.label
        if p.visible is not None:
            entry["visible"] = p.visible
        if entry:
            sensors[key] = entry
    data = {
        "interval_s": cfg.interval_s,
        "range_s": cfg.range_s,
        "window_size": list(cfg.window_size),
        "sensors": sensors,
    }
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def atomic_write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
