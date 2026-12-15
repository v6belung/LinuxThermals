"""Single instance: an flock'd PID file in $XDG_RUNTIME_DIR.

A second launch doesn't start another tray; it sends SIGUSR1 to the
running one, which opens its window. The PID is trusted only when
/proc/<pid>/comm is "linuxthermals" (set via prctl before taking the lock),
never by a cmdline substring.
"""
from __future__ import annotations

import ctypes
import fcntl
import os
import signal
from typing import Optional

PROC_NAME = "linuxthermals"
_PR_SET_NAME = 15


def set_proc_name(name: str = PROC_NAME) -> None:
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        libc.prctl(_PR_SET_NAME, name.encode()[:15], 0, 0, 0)
    except (OSError, AttributeError):
        pass


def lock_path() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/linuxthermals-{os.getuid()}"
    os.makedirs(base, mode=0o700, exist_ok=True)
    return os.path.join(base, "linuxthermals.pid")


def acquire(path: Optional[str] = None) -> Optional[int]:
    """Take the lock and write our PID. Returns the fd (keep it open for the
    process lifetime), or None when another instance holds it."""
    path = path or lock_path()
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    return fd


def running_pid(path: Optional[str] = None, proc: str = "/proc") -> Optional[int]:
    path = path or lock_path()
    try:
        with open(path) as f:
            pid = int(f.read().strip())
        with open(f"{proc}/{pid}/comm") as f:
            comm = f.read().strip()
    except (OSError, ValueError):
        return None
    return pid if comm == PROC_NAME else None


def signal_running(sig: int = signal.SIGUSR1, path: Optional[str] = None) -> bool:
    pid = running_pid(path)
    if pid is None or pid == os.getpid():
        return False
    try:
        os.kill(pid, sig)
    except OSError:
        return False
    return True
