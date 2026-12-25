"""Exercise partial parking, revocation and re-entry with real CUDA allocations.

Windows lab only. Pass the return-window build, on one idle GPU. This
uses disposable clients, local pipes and a private session directory.
"""
import argparse
import ctypes as c
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import time
import threading

from driver_client import check

MIB = 1 << 20


def worker(mib, expire):
    d = c.WinDLL("nvcuda.dll")
    ctx, ptr, extra = c.c_void_p(), c.c_uint64(), c.c_uint64()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    size = mib * MIB - 1
    check(d.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(size))
    check(d.cuMemsetD8_v2, ptr, 0, c.c_size_t(size))
    # In the expiry check exercise both pinned dense and sparse regions.
    # Keep an untouched suffix so the last few slices stay sparse.
    dense = max(0, (mib - 2048)*MIB) if expire else 0
    if dense:
        check(d.cuMemsetD8_v2, ptr, 91, c.c_size_t(dense))
    # Mark the last byte of every slice, including the unaligned tail.
    # Check an untouched byte in every slice after delayed spills.
    ends = [min(i + 256*MIB, size)-1 for i in range(0, size, 256*MIB)]
    markers = [(os.getpid() + i) % 255 + 1 for i in range(len(ends))]
    for off, value in zip(ends, markers):
        check(d.cuMemsetD8_v2, c.c_uint64(ptr.value+off), value, c.c_size_t(1))
    check(d.cuCtxSynchronize)
    print("ready", flush=True)
    for line in sys.stdin:
        action = line.strip()
        if action == "grow":
            check(d.cuMemAlloc_v2, c.byref(extra), c.c_size_t(1024*MIB))
            check(d.cuMemsetD8_v2, extra, 17, c.c_size_t(1024*MIB))
        if action == "release":
            check(d.cuMemFree_v2, extra)
        for off, value in zip(ends, markers):
            for index, expected in ((off, value), (off-2*MIB, 91 if off-2*MIB < dense else 0)):
                out = c.c_ubyte()
                check(d.cuMemcpyDtoH_v2, c.byref(out), c.c_uint64(ptr.value+index), c.c_size_t(1))
                if out.value != expected:
                    raise RuntimeError(f"incorrect byte at {index}")
        print("verified", flush=True)
    check(d.cuMemFree_v2, ptr)


def test(folder, dll, expire):
    import msvcrt
    # Require a large, idle device for this deliberately oversized experiment.
    env = os.environ.copy()
    env.pop("CUDA_INJECTION64_PATH", None)
    gpu = subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
        env=env, text=True).strip()
    total, free = map(int, gpu.split(","))
    if not 23500 <= total <= 25000 or free < 21000:
        raise RuntimeError("Run on one idle 24 GiB device")
    if expire:
        # Dense backing for two large workers plus the transfer buffers.
        import ctypes.wintypes as w
        class Memory(c.Structure):
            _fields_ = [("length", w.DWORD), ("load", w.DWORD), ("total", c.c_uint64),
                        ("available", c.c_uint64), ("page", c.c_uint64), ("commit", c.c_uint64),
                        ("rest", c.c_uint64 * 3)]
        mem = Memory(length=c.sizeof(Memory))
        if not c.windll.kernel32.GlobalMemoryStatusEx(c.byref(mem)) or min(
                mem.available, mem.commit) < 64*1024*MIB:
            raise RuntimeError("The dense expiry test needs 64 GiB free RAM and commit")
    root = folder/"vramshift-auto"
    root.mkdir()
    (root/"enabled").write_text(str(dll), encoding="utf-8")
    rules = f"high\t{Path(sys.executable).name}\n" if expire else ""
    (root/"rules").write_bytes(rules.encode("utf-8"))
    env.update(LOCALAPPDATA=str(folder), CUDA_INJECTION64_PATH=str(dll))
    clients = []

    def receive(child, msg):
        events = queue.Queue()
        threading.Thread(target=lambda: events.put(child.stdout.readline().strip()), daemon=True).start()
        if events.get(timeout=60) != msg:
            raise RuntimeError("CUDA client failed")

    def start(size):
        args = [sys.executable, "-B", __file__, "--worker", str(size)]
        if expire:
            args.append("--expire")
        child = subprocess.Popen(args,
                                 env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        clients.append(child)
        receive(child, "ready")
        return child

    def step(child, msg="check"):
        child.stdin.write(msg+"\n")
        child.stdin.flush()
        receive(child, "verified")

    def locked(name, offset=0, length=1048576):
        with (root/name).open("r+b") as handle:
            handle.seek(offset)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, length)
            except OSError as err:
                if err.errno not in (13, 36):
                    raise
                return True
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, length)
            return False

    def expect_cache(present):
        if locked("return-space") != present:
            raise RuntimeError("Unexpected parked reservation")

    def host_count():
        return sum(locked("return-host", i, 1) for i in (0, 1))

    try:
        a = start(15360)
        b = start(14848)
        # The first borrower may still own both shared seats. Exercise
        # one complete exchange before checking exclusive returns.
        step(a)
        step(b)
        step(a)
        expect_cache(True)
        if expire:
            if host_count() != 2:
                raise RuntimeError("Expected a host slot for each client")
            time.sleep(34)
            expect_cache(False)
            if host_count() != 1:
                raise RuntimeError("Only the parked client's backing should survive idle trim")
            step(b)
            step(a)
            expect_cache(True)
            print("PASS idle eviction and return with dense and sparse snapshots")
        step(a, "grow")
        expect_cache(False)
        step(a, "release")
        step(b)
        expect_cache(True)
        third = start(512)
        expect_cache(False)
        step(a)
        step(b)
        step(third)
        for p in reversed(clients):
            step(p)
            p.stdin.close()
            if p.wait(timeout=45):
                raise RuntimeError("CUDA client failed on release")
    finally:
        for child in clients:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=15)
    print("PASS retained mappings, growth, third client, sparse data and return")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    select = parser.add_mutually_exclusive_group(required=True)
    select.add_argument("--worker", type=int)
    select.add_argument("--library", type=Path)
    parser.add_argument("--expire", action="store_true", help="also verify idle retirement on a high-RAM PC")
    options = parser.parse_args()
    if options.worker:
        worker(options.worker, options.expire)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            test(Path(tmp), options.library.resolve(strict=True), options.expire)
