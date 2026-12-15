import os

from linuxthermals import instance


def test_second_acquire_fails(tmp_path):
    p = str(tmp_path / "lt.pid")
    fd = instance.acquire(p)
    assert fd is not None
    assert open(p).read().strip() == str(os.getpid())
    assert instance.acquire(p) is None
    os.close(fd)
    fd2 = instance.acquire(p)
    assert fd2 is not None
    os.close(fd2)


def test_running_pid_trusts_only_comm(tmp_path):
    p = tmp_path / "lt.pid"
    proc = tmp_path / "proc"
    (proc / "4242").mkdir(parents=True)
    p.write_text("4242\n")
    (proc / "4242" / "comm").write_text("bash\n")
    assert instance.running_pid(str(p), str(proc)) is None
    (proc / "4242" / "comm").write_text("linuxthermals\n")
    assert instance.running_pid(str(p), str(proc)) == 4242
    p.write_text("junk")
    assert instance.running_pid(str(p), str(proc)) is None
