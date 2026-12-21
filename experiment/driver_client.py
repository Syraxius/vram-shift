"""Single-threaded CUDA Driver API fixture. No scheduler or checkpoint calls."""
import argparse
import ctypes as c
import os

SIZE = 8 * 1024 * 1024
# Each thread complements one 32-bit word in the allocation.
PTX = b"""
.version 7.0
.target sm_70
.address_size 64
.visible .entry invert(.param .u64 buffer) {
    .reg .b32 %i, %b, %t, %v;
    .reg .b64 %a, %off;
    ld.param.u64 %a, [buffer];
    mov.u32 %b, %ctaid.x;
    mov.u32 %t, %tid.x;
    mad.lo.u32 %i, %b, 256, %t;
    mul.wide.u32 %off, %i, 4;
    add.u64 %a, %a, %off;
    ld.global.u32 %v, [%a];
    not.b32 %v, %v;
    st.global.u32 [%a], %v;
    ret;
}
"""


def check(fn, *args):
    status = fn(*args)
    if status:
        raise RuntimeError(f"{fn.__name__} returned CUDA status {status}")


def run(rounds, library):
    if os.name == "nt":
        driver = c.WinDLL("nvcuda.dll")
        memory = c.WinDLL(library) if library else driver
    else:
        driver = c.CDLL("libcuda.so.1", mode=c.RTLD_GLOBAL)
        memory = c.CDLL(None)  # process-global driver symbols

    n = c.c_size_t(SIZE)
    ctx, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    ptr = c.c_uint64()

    def info():
        free, total = c.c_size_t(), c.c_size_t()
        check(memory.cuMemGetInfo_v2, c.byref(free), c.byref(total))
        return free.value, total.value

    check(driver.cuInit, 0)
    check(driver.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(driver.cuCtxSetCurrent, ctx)
    check(driver.cuModuleLoadData, c.byref(module), PTX)
    check(driver.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    before = info()
    check(memory.cuMemAlloc_v2, c.byref(ptr), n)
    during = info()

    data = os.urandom(SIZE)
    inverted = data.translate(bytes(reversed(range(256))))
    check(driver.cuMemcpyHtoD_v2, ptr, data, n)
    out = c.create_string_buffer(SIZE)
    params = (c.c_void_p * 1)(c.addressof(ptr))
    for i in range(rounds):
        check(driver.cuLaunchKernel, kernel, SIZE // (4 * 256), 1, 1, 256, 1, 1,
              0, c.c_void_p(), params, c.c_void_p())
        check(memory.cuCtxSynchronize)
        check(driver.cuMemcpyDtoH_v2, out, ptr, n)
        if out.raw != (inverted if i % 2 == 0 else data):
            raise RuntimeError(f"buffer mismatch after kernel {i + 1}")
        if info() != during and during[1] == SIZE:
            raise RuntimeError("private budget changed")
    check(memory.cuMemFree_v2, ptr)
    after = info()
    check(driver.cuModuleUnload, module)
    check(driver.cuDevicePrimaryCtxRelease_v2, 0)
    print("verified", rounds, ptr.value, *before, *during, *after, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--memory-library", help="Explicit Windows memory provider")
    args = parser.parse_args()
    run(args.rounds, args.memory_library)
