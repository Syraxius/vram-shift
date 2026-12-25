"""Exercise login-style inheritance in two ordinary CUDA processes. No app catalog."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def worker():
    import ctypes as c
    from driver_client import PTX, check

    d = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")
    context, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(context), 0)
    check(d.cuCtxSetCurrent, context)
    check(d.cuModuleLoadData, c.byref(module), PTX)
    check(d.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    free, total = c.c_size_t(), c.c_size_t()
    check(d.cuMemGetInfo_v2, c.byref(free), c.byref(total))
    size = 16 << 20
    ptr = c.c_uint64()
    check(d.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(size))
    value = os.getpid() % 251
    check(d.cuMemsetD8_v2, ptr, value, c.c_size_t(size))
    params = (c.c_void_p * 1)(c.addressof(ptr))
    result = c.create_string_buffer(size)
    print("allocated", free.value, total.value, flush=True)
    for _ in sys.stdin:
        check(d.cuLaunchKernel, kernel, size // 1024, 1, 1, 256, 1, 1,
              0, c.c_void_p(), params, c.c_void_p())
        check(d.cuCtxSynchronize)
        check(d.cuMemcpyDtoH_v2, result, ptr, c.c_size_t(size))
        value ^= 255
        if result.raw != bytes([value]) * size:
            raise RuntimeError("data changed across GPU handoff")
        print("verified", flush=True)
    check(d.cuMemFree_v2, ptr)
    check(d.cuModuleUnload, module)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)


def read_status(root, p):
    try:
        path = root / f"app-{p.pid}"
        if os.name == "nt":
            # Share deletion with the worker's delete-on-close handle.
            import ctypes as c
            import msvcrt

            open_shared = c.windll.kernel32.CreateFileW
            open_shared.restype = c.c_void_p
            handle = open_shared(str(path), 0x80000000, 7, None, 3, 0, None)
            if handle == c.c_void_p(-1).value:
                return []
            with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), encoding="utf-8") as f:
                return f.readline().strip().split("\t")
        return path.read_text(encoding="utf-8").strip().split("\t")
    except OSError:
        return []


def test(base, library, controller, contend=False):
    win = os.name == "nt"
    root = base / "vramshift-auto"
    env = dict(os.environ, **{("LOCALAPPDATA" if win else "XDG_CONFIG_HOME"): str(base)})
    env.pop("CUDA_INJECTION64_PATH", None)

    def cli(*args):
        return json.loads(subprocess.check_output([controller, "auto", *args], env=env))["result"]

    driver = None
    if controller:
        enabled = cli("enable", "--session")
        library = enabled["library"]
        driver = enabled.get("driver_dir")
    else:
        root.mkdir(mode=0o700)
        (root / "enabled").write_text(str(library), encoding="utf-8")
        (root / "rules").write_bytes(b"")
        if not win and library.name == "libcuda.so.1":
            driver = str(library.parent)
    env["CUDA_INJECTION64_PATH"] = str(library)
    if driver:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (driver, env.get("LD_LIBRARY_PATH"))))
    if contend and not driver:
        raise RuntimeError("Three-client contention test requires a Linux live gate")
    children = []

    def start():
        # A Windows venv launcher spawns the CUDA interpreter under a second
        # PID. Start the interpreter directly so app-<pid> tracks our worker.
        # This fixture only imports the standard library and driver_client.
        exe = getattr(sys, "_base_executable", None) if win else None
        p = subprocess.Popen([exe or sys.executable, "-B", __file__, "--worker"], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        children.append(p)
        return p

    def status(p):
        return read_status(root, p)

    def wait_for(p, state, turn):
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and p.poll() is None:
            row = status(p)
            if len(row) == 5 and row[0] == state and int(row[2]) >= turn:
                print(p.pid, *row, flush=True)
                return
            time.sleep(.025)
        raise RuntimeError(f"missing {state} {turn}: {[(c.poll(),status(c)) for c in children]}")

    try:
        a = start()
        wait_for(a, "active", 1)
        assert a.stdout.readline().startswith("allocated")
        b = start()
        if not win and not driver:
            wait_for(b, "waiting", 0)
            assert status(a)[0] == "active"
            # Simulate an abrupt exit. File ownership must disappear even
            # without the first application's cooperation.
            a.kill()
            a.wait(timeout=10)
            wait_for(b, "active", 1)
            assert b.stdout.readline().startswith("allocated")
            b.stdin.write("step\n")
            b.stdin.flush()
            assert b.stdout.readline().strip() == "verified"
            if controller:
                assert len(cli("status")["apps"]) == 1
                cli("rule", status(b)[4], "exclude")
                c = start()
                assert c.stdout.readline().startswith("allocated") and not status(c)
                c.stdin.close()
                assert c.wait(timeout=10) == 0
                cli("rule", status(b)[4], "default")
                assert not cli("disable")["enabled"]
            b.stdin.close()
            assert b.wait(timeout=10) == 0
            if controller:
                assert not cli("status")["apps"]
            print("PASS Linux waiting, crash release and verified GPU output")
            return
        wait_for(b, "active", 1)
        assert b.stdout.readline().startswith("allocated")
        assert status(a)[0] == "parked"
        if contend:
            c = start()
            wait_for(c, "active", 1)
            assert c.stdout.readline().startswith("allocated")
            for _ in range(8):
                for p in children:
                    p.stdin.write("step\n")
                    p.stdin.flush()
                for p in children:
                    assert p.stdout.readline().strip() == "verified"
            rows = [status(p) for p in children]
            assert min(int(row[2]) for row in rows) >= 3
            owners = [p for p in children if status(p)[0] == "active"]
            assert 1 <= len(owners) <= 2
            owner = owners[0]
            owner.kill()
            owner.wait(timeout=10)
            for p in children:
                if p != owner:
                    p.stdin.write("step\n")
                    p.stdin.flush()
                    assert p.stdout.readline().strip() == "verified"
                    p.stdin.close()
                    assert p.wait(timeout=15) == 0
            if controller:
                assert not cli("status")["apps"]
            print("PASS three live clients, 26 full-buffer checks and recovery after owner exit")
            return
        if controller:
            assert len(cli("status")["apps"]) == 2
            cli("rule", status(b)[4], "exclude")
        for _ in range(2):
            for p in (a, b):
                previous = status(p)
                assert len(previous) == 5 and previous[0] in ("active", "parked")
                needed = int(previous[2]) + (previous[0] == "parked")
                p.stdin.write("step\n")
                p.stdin.flush()
                wait_for(p, "active", needed)
                assert p.stdout.readline().strip() == "verified"
        assert int(status(a)[2]) >= 2
        if int(status(b)[2]) == 1:
            assert status(a)[0] == status(b)[0] == "active"
        if controller:
            c = start()
            assert c.stdout.readline().startswith("allocated") and not status(c)
            c.stdin.close()
            assert c.wait(timeout=10) == 0
            cli("rule", status(b)[4], "default")
            assert not cli("disable")["enabled"]
            c = start()
            assert c.stdout.readline().startswith("allocated") and not status(c)
            c.stdin.close()
            assert c.wait(timeout=10) == 0
        for p in (b, a):
            p.stdin.close()
            assert p.wait(timeout=15) == 0
        if controller:
            assert not cli("status")["apps"]
        print("PASS two unregistered CUDA clients, four full-buffer checks")
    finally:
        for p in children:
            if p.poll() is None:
                p.kill()
                p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--worker", action="store_true")
    group.add_argument("--library", type=Path)
    group.add_argument("--controller", type=Path)
    parser.add_argument("--contend", action="store_true")
    args = parser.parse_args()
    if args.worker:
        worker()
    else:
        with tempfile.TemporaryDirectory() as tmp:
            test(Path(tmp), args.library and args.library.absolute(), args.controller and args.controller.absolute(), args.contend)
