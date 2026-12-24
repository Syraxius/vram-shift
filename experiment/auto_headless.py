"""Check two independently launched Linux clients using their inherited settings.

Start one copy from a user service and one from a system service as the same
regular user. Pass 'user' or 'system' and a shared private test directory.
Use an empty directory per trial. No system configuration is changed here.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def run(role, folder):
    if role not in ("user", "system") or not os.getuid():
        raise ValueError("Expected user or system under a normal account")
    assert folder.stat().st_uid == os.getuid() and not folder.stat().st_mode & 0o077
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    start = time.clock_gettime(time.CLOCK_BOOTTIME)
    out = folder / f"{boot}-{role}.json"
    record = dict(role=role, boot=boot, started=start, checks=0, turns=[], passed=False)

    def save():
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps(record)+"\n")
        tmp.replace(out)

    def marker(name):
        return folder / f"{boot}-{name}"

    def wait(name):
        until = time.monotonic()+50
        while not marker(name).exists():
            if time.monotonic() > until:
                raise TimeoutError(name)
            time.sleep(.05)

    save()
    library = Path(os.environ["CUDA_INJECTION64_PATH"])
    assert library.parent.as_posix() in os.environ["LD_LIBRARY_PATH"].split(":")
    config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home()/".config") / "vramshift-auto"
    assert (config/"enabled").read_text() == str(library)
    # An early user manager may be ready before udev and the NVIDIA driver.
    for _ in range(45):
        if subprocess.run(["nvidia-smi", "-L"], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=10).returncode == 0:
            break
        time.sleep(1)
    if role == "system":
        wait("user-ready")
    worker = Path(__file__).with_name("auto_smoke.py")
    p = subprocess.Popen([sys.executable, "-B", worker, "--worker"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().startswith("allocated")
        row = config / f"app-{p.pid}"
        assert row.is_file()
        record["pid"] = p.pid
        save()
        marker(role+"-ready").touch()
        for i in range(3):
            if role == "user":
                wait("system-ready" if i == 0 else f"system-{i-1}")
            else:
                wait(f"user-{i}")
            p.stdin.write("step\n")
            p.stdin.flush()
            assert p.stdout.readline().strip() == "verified"
            state = row.read_text().strip().split("\t")
            assert state[0] == "active" and int(state[2]) >= i+2
            record["turns"].append(int(state[2]))
            record["checks"] += 1
            save()
            marker(f"{role}-{i}").touch()
        if role == "user":
            wait("system-2")
        p.stdin.close()
        assert p.wait(timeout=25) == 0
        record.update(passed=True, finished=time.clock_gettime(time.CLOCK_BOOTTIME))
        save()
        print(json.dumps(record))
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    run(sys.argv[1], Path(sys.argv[2]))
