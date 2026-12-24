"""Measure the effect of another process's buffer on CUDA's free-byte report."""
from contextlib import contextmanager
import ctypes as c
import json
import os
import subprocess
import sys

from driver_client import check


@contextmanager
def device():
    if os.getenv("CUDA_INJECTION64_PATH") or os.getenv("LD_LIBRARY_PATH") or os.getenv("LD_PRELOAD"):
        raise ValueError("Use a clean test shell without CUDA injection or library overrides")
    gpu = (c.WinDLL("nvcuda.dll", winmode=0x800) if os.name == "nt"
           else c.CDLL("libcuda.so.1"))
    devices = c.c_int()
    check(gpu.cuInit, 0)
    check(gpu.cuDeviceGetCount, c.byref(devices))
    if devices.value != 1:
        raise RuntimeError("Use one visible GPU")
    ctx = c.c_void_p()
    check(gpu.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    try:
        check(gpu.cuCtxSetCurrent, ctx)
        yield gpu
    finally:
        check(gpu.cuDevicePrimaryCtxRelease_v2, 0)


@contextmanager
def buffer(gpu, mib):
    if not 0 < mib <= 1024:
        raise ValueError("Expected a buffer of up to 1024 MiB")
    ptr, n = c.c_uint64(), c.c_size_t(mib << 20)
    check(gpu.cuMemAlloc_v2, c.byref(ptr), n)
    try:
        def touch(pattern):
            check(gpu.cuMemsetD8_v2, ptr, pattern, n)
            check(gpu.cuCtxSynchronize)
        touch(3)
        yield touch
    finally:
        check(gpu.cuMemFree_v2, ptr)


@contextmanager
def pressure(mib):
    if not mib:
        yield None
        return
    with device() as gpu, buffer(gpu, mib) as touch:
        yield touch


def sample():
    with device() as gpu:
        free, total = c.c_size_t(), c.c_size_t()
        check(gpu.cuMemGetInfo_v2, c.byref(free), c.byref(total))
        if not 0 < free.value <= total.value:
            raise ValueError("Unexpected memory sample")
        return [free.value, total.value]


def compare():
    def read():
        return json.loads(subprocess.check_output([sys.executable, "-B", __file__, "--sample"],
                                                  timeout=30))
    # Keep the background context alive across all three child launches.
    with device() as gpu:
        before = read()
        with buffer(gpu, 1024):
            during = read()
        after = read()
    return dict(background_mib=1024, before=before, during=during, after=after)


if __name__ == "__main__":
    print(json.dumps(sample() if sys.argv[1:] == ["--sample"] else compare()))
