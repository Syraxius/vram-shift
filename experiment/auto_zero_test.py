"""Run the actual automatic zero-scan kernel on an idle GPU, outside the worker."""
import argparse
import ast
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import re
import time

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


def source_bytes(path):
    source = path.read_text(encoding="utf-8")
    return "".join(ast.literal_eval(s) for s in re.findall(r'^(".*")', source, re.M)).encode()


def width(n):
    return 256 // n if 8 <= n < 128 else 1


def run(previous=None):
    if os.getenv("CUDA_INJECTION64_PATH") or c.sizeof(ptr) != 8:
        raise RuntimeError("Use a clean 64-bit test shell without injection")
    d = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")
    code = source_bytes(Path(__file__).with_name("auto_zero.h"))
    check(d.cuInit, 0)
    version = c.c_int()
    check(d.cuDriverGetVersion, c.byref(version))
    ctx = create(d.cuDevicePrimaryCtxRetain, 0)
    check(d.cuCtxSetCurrent, ctx)
    mod = create(d.cuModuleLoadData, code)
    kernel = create(d.cuModuleGetFunction, mod, b"vrs_zero")
    stream = create(d.cuStreamCreate, 1)
    mem = create(d.cuMemAlloc_v2, c.c_size_t(TILE * (512 if previous else COUNT)))
    host = create(d.cuMemAllocHost_v2, c.c_size_t(TILE))
    dev = create(d.cuMemHostGetDevicePointer_v2, host, 0)
    args = (ptr * 2)(c.addressof(mem), c.addressof(dev))
    scans = positives = total = 0

    def test(hot, slices=1):
        nonlocal scans, positives, total
        n = COUNT * slices
        votes = (word * (n + 1)).from_address(host.value)
        check(d.cuMemsetD8Async, mem, 0, c.c_size_t(TILE * COUNT), stream)
        for index, offset in hot.items():
            check(d.cuMemsetD8Async, ptr(mem.value + index*TILE + offset),
                  1 << (index % 8), c.c_size_t(1), stream)
        c.memset(host, 0, n * 4)
        votes[n] = 99
        check(d.cuLaunchKernel, kernel, COUNT, slices, 1, 256, 1, 1, 0, stream, args, None)
        check(d.cuStreamSynchronize, stream)
        expected = list(range(1, n+1)) + [99]
        for tile, byte in hot.items():
            expected[tile*slices + byte//4096 % slices] = 0
        if list(votes) != expected:
            raise RuntimeError("Incorrect zero vote or guard overwrite")
        scans += 1
        positives += len(hot)
        total += n

    test({})
    test({0: 0, 1: 15, 2: 16, 5: 4095, 8: 4096, 19: TILE-16, 31: TILE-1})
    # A lone set bit at every byte position across the 256 lanes. Exercise
    # both the first and final iteration, then clear all previous votes.
    for row in (0, TILE-4096):
        for base in range(0, 4096, COUNT):
            test({i: row + base + i for i in range(COUNT)})
    test({})
    # Include uneven partitions, the final byte of every tile and a full
    # all-zero launch after each mixed one. Cover every split we can emit.
    for slices in sorted({width(n) for n in range(8, 128)}):
        test({t: 4096*t + 4095 for t in range(COUNT)}, slices)
        test({t: TILE-1-4096*t for t in range(COUNT)}, slices)
        test({}, slices)

    # Independent contiguous fill verifier. Place a single set bit at
    # every byte offset, varying the bit and the output tag origin.
    verify = create(d.cuModuleGetFunction, mod, b"vrs_filled")
    segment = 65536
    pieces = TILE * COUNT // segment
    first = word(0)
    args_check = (ptr * 3)(c.addressof(mem), c.addressof(dev), c.addressof(first))
    fill_votes = 0
    for turn in range(segment // pieces + 2):
        check(d.cuMemsetD8Async, mem, 0, c.c_size_t(TILE * COUNT), stream)
        first.value = turn % 11
        flags = (word * (pieces + first.value + 1)).from_address(host.value)
        expected = [0] * first.value + list(range(first.value+1, first.value+1+pieces)) + [99]
        for i in range(pieces):
            if turn == 0 or (turn > segment // pieces and i % 2 == 0):
                continue
            off = ((turn - 1) * pieces + i) % segment
            check(d.cuMemsetD8Async, ptr(mem.value + i*segment + off),
                  1 << ((i+turn) % 8), c.c_size_t(1), stream)
            expected[first.value+i] = 0
        c.memset(host, 0, (pieces + first.value) * 4)
        flags[-1] = 99
        check(d.cuLaunchKernel, verify, pieces, 1, 1, 256, 1, 1, 0, stream, args_check, None)
        check(d.cuStreamSynchronize, stream)
        if list(flags) != expected:
            raise RuntimeError("Incorrect fill verification or guard overwrite")
        fill_votes += pieces

    results = dict(cuda=version.value, platform=os.name, scans=scans, single_bit_tiles=positives,
                   fill_votes=fill_votes, corrupted_offsets=segment,
                   votes=total, kernel=hashlib.sha256(code).hexdigest())
    if previous:
        baseline = source_bytes(previous)
        old = create(d.cuModuleLoadData, baseline)
        prior = create(d.cuModuleGetFunction, old, b"vrs_zero")
        results.update(previous=hashlib.sha256(baseline).hexdigest(), timings=[])
        for tiles in (8, 32, 93, 128, 512):
            for dense in (False, True):
                check(d.cuMemsetD8Async, mem, int(dense), c.c_size_t(TILE * tiles), stream)
                check(d.cuStreamSynchronize, stream)
                order = [(prior, 1, "before"), (kernel, width(tiles), "after")]
                row = dict(tiles=tiles, dense=dense, slices=width(tiles), before=[], after=[])
                for turn in range(12):
                    for fn, slices, name in order:
                        n = tiles * slices
                        votes = (word * (n + 1)).from_address(host.value)
                        votes[n] = 99
                        start = time.perf_counter_ns()
                        for _ in range(10):
                            c.memset(host, 0, n * 4)
                            check(d.cuLaunchKernel, fn, tiles, slices, 1, 256, 1, 1, 0, stream, args, None)
                            check(d.cuStreamSynchronize, stream)
                        elapsed = time.perf_counter_ns() - start
                        expected = [0] * n if dense else list(range(1, n+1))
                        if list(votes) != expected + [99]:
                            raise RuntimeError("Invalid scan result in timed sample")
                        if turn >= 2:
                            row[name].append(round(elapsed / 10000, 3))  # us per synchronized scan
                    order.reverse()
                results["timings"].append(row)
        check(d.cuModuleUnload, old)
    check(d.cuMemFreeHost, host)
    check(d.cuMemFree_v2, mem)
    check(d.cuStreamDestroy_v2, stream)
    check(d.cuModuleUnload, mod)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="Time against the old single-block auto_zero.h")
    print(json.dumps(run(parser.parse_args().previous)))
