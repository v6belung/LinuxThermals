"""Command line.

  linuxthermals                tray + open the window (if running: open its window)
  linuxthermals --background   tray only (autostart)
  linuxthermals list           print every sensor with its key and reading
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import time

from . import __version__


def _setup_logging() -> None:
    from .config import data_dir
    os.makedirs(data_dir(), exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(data_dir(), "linuxthermals.log"), maxBytes=256_000, backupCount=1)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler, logging.StreamHandler()])


def cmd_list() -> int:
    from . import sensors
    found = sensors.discover()
    if not found:
        print("No sensors found.")
        return 1
    util = [s for s in found if s.unit == sensors.UTIL]
    if util:                      # CPU load is a delta between two reads
        sensors.read_all(util)
        time.sleep(0.5)
    readings = sensors.read_all(found)
    w = max(len(s.key) for s in found)
    for s in found:
        print(f"{s.key:<{w}}  {sensors.fmt(readings.get(s.key), s.unit):>10}  {s.label}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="linuxthermals",
                                description="Fan speed and temperature tray monitor.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--background", action="store_true",
                   help="start in the tray without opening the window")
    p.add_argument("command", nargs="?", choices=["list"], help="list: print all sensors")
    args = p.parse_args(argv)

    if args.command == "list":
        return cmd_list()

    from . import instance
    instance.set_proc_name()
    fd = instance.acquire()
    if fd is None:
        if not args.background:
            instance.signal_running()
        return 0

    _setup_logging()
    logging.getLogger(__name__).info("LinuxThermals %s starting (pid %d)", __version__, os.getpid())
    try:
        from .app import App
    except (ImportError, ValueError) as e:
        print(f"GTK 3 / XApp bindings missing ({e}).\n"
              "Install: sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-xapp-1.0",
              file=sys.stderr)
        return 1
    App().run(show=not args.background)
    return 0


if __name__ == "__main__":
    sys.exit(main())
