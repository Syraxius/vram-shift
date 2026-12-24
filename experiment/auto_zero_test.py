"""Run the actual automatic zero-scan kernel on an idle GPU, outside the worker."""
import ast
import ctypes as c
import json
import os
from pathlib import Path
import re

TILE = 2 << 20
COUNT = 32
ptr = c.c_void_p
word = c.c_uint


def check(fn, *args):
    rc = fn(*args)
    if rc:
        raise RuntimeError(f"{fn.__name__} failed with CUDA status {rc}")


def create(fn, *args):
    out = ptr()
    check(fn, c.byref(out), *args)
    return out


def run():
    if os.getenv("CUDA_INJECTION64_PATH") or c.sizeof(ptr) != 8:
        raise RuntimeError("Use a clean 64-bit test shell without injection")
    d = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")
    source = Path(__file__).with_name("auto_zero.h").read_text(encoding="utf-8")
    code = "".join(ast.literal_eval(s) for s in re.findall(r'^(".*")', source, re.M)).encode()
    check(d.cuInit, 0)
    version = c.c_int()
    check(d.cuDriverGetVersion, c.byref(version))
    ctx = create(d.cuDevicePrimaryCtxRetain, 0)
    check(d.cuCtxSetCurrent, ctx)
    mod = create(d.cuModuleLoadData, code)
    kernel = create(d.cuModuleGetFunction, mod, b"vrs_zero")
    stream = create(d.cuStreamCreate, 1)
    mem = create(d.cuMemAlloc_v2, c.c_size_t(TILE * COUNT))
    host = create(d.cuMemAllocHost_v2, c.c_size_t(TILE))
    dev = create(d.cuMemHostGetDevicePointer_v2, host, 0)
    args = (ptr * 2)(c.addressof(mem), c.addressof(dev))
    votes = (word * (COUNT + 1)).from_address(host.value)

    def test(hot):
        check(d.cuMemsetD8Async, mem, 0, c.c_size_t(TILE * COUNT), stream)
        for index, offset in hot.items():
            check(d.cuMemsetD8Async, ptr(mem.value + index*TILE + offset),
                  1 << (index % 8), c.c_size_t(1), stream)
        c.memset(host, 0, COUNT * 4)
        votes[COUNT] = 99
        check(d.cuLaunchKernel, kernel, COUNT, 1, 1, 256, 1, 1, 0, stream, args, None)
        check(d.cuStreamSynchronize, stream)
        if list(votes) != [0 if i in hot else i+1 for i in range(COUNT)] + [99]:
            raise RuntimeError("Incorrect zero vote or guard overwrite")

    test({})
    test({0: 0, 1: 15, 2: 16, 5: 4095, 8: 4096, 19: TILE-16, 31: TILE-1})
    # A lone set bit at every byte position across the 256 lanes. Exercise
    # both the first and final iteration, then clear all previous votes.
    for row in (0, TILE-4096):
        for base in range(0, 4096, COUNT):
            test({i: row + base + i for i in range(COUNT)})
    test({})
    check(d.cuMemFreeHost, host)
    check(d.cuMemFree_v2, mem)
    check(d.cuStreamDestroy_v2, stream)
    check(d.cuModuleUnload, mod)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)
    return dict(cuda=version.value, platform=os.name, scans=3 + 8192//COUNT,
                single_bit_tiles=8199, votes=3 * COUNT + 8192)


if __name__ == "__main__":
    print(json.dumps(run()))
