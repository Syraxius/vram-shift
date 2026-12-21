"""CUDA conformance fixture for the managed 8 MiB arena, using ordinary driver calls."""
import argparse
import ctypes as c
import os

from driver_client import PTX, SIZE, check

MIB = 1 << 20
INVALID_VALUE = 1
OUT_OF_MEMORY = 2


def expect(actual, expected, operation):
    if actual != expected:
        raise RuntimeError(f"{operation} returned {actual}, expected {expected}")


def run(rounds, library, first_mib):
    if os.name == "nt":
        driver = c.WinDLL("nvcuda.dll")
        memory = c.WinDLL(library) if library else driver
    else:
        driver = c.CDLL("libcuda.so.1", mode=c.RTLD_GLOBAL)
        memory = c.CDLL(None)

    def info(remaining):
        free, total = c.c_size_t(), c.c_size_t()
        check(memory.cuMemGetInfo_v2, c.byref(free), c.byref(total))
        result = free.value, total.value
        expect(result, (remaining, SIZE), "memory view")
        return result

    def alloc(n, error=0):
        ptr = c.c_uint64()
        expect(memory.cuMemAlloc_v2(c.byref(ptr), c.c_size_t(n)), error, f"allocate {n}")
        return ptr

    def release(ptr, error=0):
        expect(memory.cuMemFree_v2(ptr), error, "free")

    ctx, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    check(driver.cuInit, 0)
    check(driver.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(driver.cuCtxSetCurrent, ctx)
    check(driver.cuModuleLoadData, c.byref(module), PTX)
    check(driver.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    before = info(SIZE)
    alloc(0, INVALID_VALUE)
    alloc(SIZE + 1, OUT_OF_MEMORY)
    # Each worker has different live offsets, even at the same total charge.
    sizes = [first_mib, 2, 4 - first_mib, 2]
    sizes = [n * MIB for n in sizes]
    pointers = [alloc(n) for n in sizes]
    base = pointers[0].value
    for i, ptr in enumerate(pointers):
        expect(ptr.value, base + sum(sizes[:i]), "initial placement")
    info(0)
    alloc(1, OUT_OF_MEMORY)
    release(c.c_uint64(base + 1), INVALID_VALUE)
    release(c.c_uint64(base + 256), INVALID_VALUE)
    release(pointers[1])
    release(pointers[1], INVALID_VALUE)
    release(pointers[3])
    info(4 * MIB)
    # There are 4 MiB free, split into two 2 MiB gaps.
    alloc(3 * MIB, OUT_OF_MEMORY)
    info(4 * MIB)
    small, rest = alloc(257), alloc(2 * MIB - 512)
    expect(small.value, pointers[1].value, "first gap")
    expect(rest.value, small.value + 512, "alignment")
    info(2 * MIB)
    release(small)
    release(rest)
    for i in (1, 3):
        replacement = alloc(sizes[i])
        expect(replacement.value, pointers[i].value, "coalesced gap")
        pointers[i] = replacement
    during = info(0)

    data = [os.urandom(n) for n in sizes]
    inverted = [raw.translate(bytes(reversed(range(256)))) for raw in data]
    for ptr, raw in zip(pointers, data):
        check(driver.cuMemcpyHtoD_v2, ptr, raw, c.c_size_t(len(raw)))
    for turn in range(rounds):
        for ptr, n in zip(pointers, sizes):
            params = (c.c_void_p * 1)(c.addressof(ptr))
            check(driver.cuLaunchKernel, kernel, n // 1024, 1, 1, 256, 1, 1,
                  0, c.c_void_p(), params, c.c_void_p())
        check(memory.cuCtxSynchronize)
        info(0)
        expected = inverted if turn % 2 == 0 else data
        for i, (ptr, raw) in enumerate(zip(pointers, expected)):
            out = c.create_string_buffer(len(raw))
            check(driver.cuMemcpyDtoH_v2, out, ptr, c.c_size_t(len(raw)))
            if out.raw != raw:
                raise RuntimeError(f"buffer {i} mismatch after round {turn+1}")
        # Exercise each client's restored layout with a real free and reallocation.
        release(pointers[1])
        info(sizes[1])
        new = alloc(sizes[1])
        expect(new.value, pointers[1].value, "reused address after restore")
        pointers[1] = new
        check(driver.cuMemcpyHtoD_v2, new, expected[1], c.c_size_t(sizes[1]))

    for i in (2, 0, 3, 1):
        release(pointers[i])
    after = info(SIZE)
    check(driver.cuModuleUnload, module)
    check(driver.cuDevicePrimaryCtxRelease_v2, 0)
    print("verified", rounds, base, *before, *during, *after, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--memory-library")
    parser.add_argument("--first-mib", type=int, choices=(1, 2, 3), required=True)
    args = parser.parse_args()
    run(args.rounds, args.memory_library, args.first_mib)
