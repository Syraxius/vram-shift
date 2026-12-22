"""Native Linux only. Exercise CUDA migration with an independent blocked process."""
import argparse
import ctypes as c
import json
import subprocess
import sys
from pathlib import Path
from time import monotonic

MIB = 1 << 20


def check(rc):
    if rc:
        raise RuntimeError(f"CUDA driver returned {rc}")


def open_device():
    d = c.CDLL("libcuda.so.1")
    check(d.cuInit(0))
    v = c.c_int()
    check(d.cuDeviceGetCount(c.byref(v)))
    if v.value != 1:
        raise ValueError("Expose one idle GPU.")
    check(d.cuDeviceGetAttribute(c.byref(v), 89, 0))
    if v.value != 1:
        raise ValueError("Full managed memory support required.")
    ctx = c.c_void_p()
    check(d.cuDevicePrimaryCtxRetain(c.byref(ctx), 0))
    check(d.cuCtxPushCurrent_v2(ctx))
    return d


def memory(d):
    free, total = c.c_size_t(), c.c_size_t()
    check(d.cuMemGetInfo_v2(c.byref(free), c.byref(total)))
    return free.value // MIB, total.value // MIB


def child(mib):
    d = open_device()
    p = c.c_uint64()
    check(d.cuMemAllocManaged(c.byref(p), c.c_size_t(mib * MIB), 1))
    chunk = 4 * MIB
    for i in range(mib // 4):
        check(d.cuMemsetD8_v2(c.c_uint64(p.value + chunk*i), 1 + i % 251, chunk))
    check(d.cuCtxSynchronize())
    print("ready", flush=True)
    if input() != "resume":
        raise ValueError("Missing resume.")
    check(d.cuMemPrefetchAsync(p, c.c_size_t(mib*MIB), 0, None))
    check(d.cuCtxSynchronize())
    buf = c.create_string_buffer(chunk)
    for i in range(mib // 4):
        check(d.cuMemcpyDtoH_v2(buf, c.c_uint64(p.value + chunk*i), chunk))
        if buf.raw != bytes([1 + i % 251]) * chunk:
            raise ValueError("Data mismatch")
    check(d.cuMemFree_v2(p))
    print("verified")


def pressure(mib):
    if sys.platform != "linux" or not 256 <= mib <= 8192 or mib % 4:
        raise ValueError("Use native Linux and 256–8192 MiB in multiples of four.")
    d = open_device()
    free, total = memory(d)
    ram = int(Path("/proc/meminfo").read_text().split("MemAvailable:")[1].split()[0]) // 1024
    if free < mib + 1024 or ram < mib + 4096 or 2*mib <= total:
        raise ValueError("Need RAM headroom and two allocations that fit only individually.")
    w = subprocess.Popen([sys.executable, __file__, "--worker", str(mib)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        if w.stdout.readline().strip() != "ready":
            raise ValueError("Managed allocation failed.")
        state = c.c_int()
        check(d.cuCheckpointProcessLock(w.pid, (c.c_uint*16)(1800)))
        check(d.cuCheckpointProcessGetState(w.pid, c.byref(state)))
        if state.value != 1:
            raise ValueError("Expected locked worker.")
        available, _ = memory(d)
        if available >= mib:
            raise ValueError("No actual pressure.")
        other = c.c_uint64()
        start = monotonic()
        check(d.cuMemAlloc_v2(c.byref(other), c.c_size_t(mib*MIB)))
        check(d.cuMemsetD8_v2(other, 0, c.c_size_t(mib*MIB)))
        check(d.cuCtxSynchronize())
        elapsed = round((monotonic()-start)*1000)
        check(d.cuMemFree_v2(other))
        check(d.cuCheckpointProcessUnlock(w.pid, None))
        check(d.cuCheckpointProcessGetState(w.pid, c.byref(state)))
        if state.value != 0:
            raise ValueError("Expected unlocked worker.")
        out, _ = w.communicate("resume\n", timeout=90)
        if w.returncode or out.strip() != "verified":
            raise ValueError("Worker failed.")
        return dict(total_mib=total, each_mib=mib, free_before_second_mib=available,
                    allocate_and_fill_ms=elapsed, verified_bytes=mib*MIB)
    finally:
        if w.poll() is None:
            w.kill()
        w.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--run-mib", type=int)
    options.add_argument("--worker", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        child(args.worker)
    else:
        print(json.dumps(pressure(args.run_mib)))
