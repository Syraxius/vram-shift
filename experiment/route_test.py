"""Run the experimental page-table copy against an independent CPU reference."""
import ctypes as c
import json
import os
from pathlib import Path
import random

from auto_zero_test import check, create, ptr
from route_plan import PAGE, compile_pages

PAGES = 32
STRIDE = 16


def run():
    if os.getenv("CUDA_INJECTION64_PATH") or c.sizeof(ptr) != 8:
        raise RuntimeError("Use a clean 64-bit test shell without injection")
    d = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")
    check(d.cuInit, 0)
    ctx = create(d.cuDevicePrimaryCtxRetain, 0)
    check(d.cuCtxSetCurrent, ctx)
    module = create(d.cuModuleLoadData, Path(__file__).with_name("route_gather.ptx").read_bytes())
    kernel = create(d.cuModuleGetFunction, module, b"gather")
    stream = create(d.cuStreamCreate, 1)
    length = PAGE*PAGES
    data = random.Random(123).randbytes(length)
    src = create(d.cuMemAllocHost_v2, c.c_size_t(length))
    c.memmove(src, data, length)
    mapped = create(d.cuMemHostGetDevicePointer_v2, src, 0)
    ptrs = (c.c_uint64 * PAGES)()
    table = create(d.cuMemAlloc_v2, c.c_size_t(c.sizeof(ptrs)))
    cache = create(d.cuMemAlloc_v2, c.c_size_t(length))
    dst = create(d.cuMemAlloc_v2, c.c_size_t(length + 2*STRIDE))
    readback = c.create_string_buffer(length + 2*STRIDE)

    def gather(start, destination, size):
        if (start < 0 or start % STRIDE or destination % STRIDE or size % STRIDE
                or not 0 < size <= length-start):
            raise ValueError("Unaligned or invalid request")
        values = (table, c.c_uint64(start), ptr(destination), c.c_uint64(size))
        args = (ptr * 4)(*[c.addressof(x) for x in values])
        check(d.cuLaunchKernel, kernel, (size + 4095)//4096, 1, 1, 256, 1, 1, 0, stream, args, None)

    def publish():
        # Table publication, preload and consumers use the same stream.
        check(d.cuMemcpyHtoDAsync_v2, table, ptrs, c.c_size_t(c.sizeof(ptrs)), stream)
        check(d.cuStreamSynchronize, stream)

    training = [(i*PAGE, PAGE) for i in range(0, PAGES, 2)]
    training += [(i*PAGE+STRIDE, PAGE-STRIDE) for i in range(1, PAGES, 2)]
    guard = b"\x7f"*STRIDE
    checks = total = 0
    for count in (0, PAGES//2, PAGES):
        hot = compile_pages(training, length, count*PAGE)
        if hot:
            for pos, page in enumerate(hot):
                ptrs[pos] = mapped.value + page*PAGE
            publish()
            gather(0, cache.value, len(hot)*PAGE)
            check(d.cuStreamSynchronize, stream)
        for i in range(PAGES):
            ptrs[i] = mapped.value + i*PAGE
        for pos, page in enumerate(hot):
            ptrs[page] = cache.value + pos*PAGE
        publish()
        requests = [(0, length), (STRIDE, length-2*STRIDE), (length-STRIDE, STRIDE)]
        requests += [(i*PAGE-STRIDE, 2*STRIDE) for i in range(1, PAGES)]
        for start, size in requests:
            check(d.cuMemsetD8Async, dst, 127, c.c_size_t(size + 2*STRIDE), stream)
            gather(start, dst.value + STRIDE, size)
            check(d.cuStreamSynchronize, stream)
            check(d.cuMemcpyDtoH_v2, readback, dst, c.c_size_t(size + 2*STRIDE))
            if readback[:size+2*STRIDE] != guard + data[start:start+size] + guard:
                raise RuntimeError("Invalid copy or destination guard")
            checks += 1
            total += size
    for p in (dst, cache, table):
        check(d.cuMemFree_v2, p)
    check(d.cuMemFreeHost, src)
    check(d.cuStreamDestroy_v2, stream)
    check(d.cuModuleUnload, module)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)
    return dict(platform=os.name, checks=checks, bytes=total)


if __name__ == "__main__":
    print(json.dumps(run()))
