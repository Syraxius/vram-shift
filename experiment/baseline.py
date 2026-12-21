"""Compare the unmodified CUDA driver's free estimate to device telemetry."""
import ctypes as c
import os
import shutil
import subprocess

MIB = 1024 ** 2


def main():
    smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
    cuda = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")

    def device_free():
        return int(subprocess.check_output([smi, "-i", "0", "--query-gpu=memory.free",
                                           "--format=csv,noheader,nounits"], text=True))

    def check(fn, *args):
        rc = fn(*args)
        if rc:
            raise RuntimeError(f"{fn.__name__} returned CUDA status {rc}")

    if device_free() < 1500:
        raise SystemExit("low GPU headroom, skipping test")
    ctx = c.c_void_p()
    free, total = c.c_size_t(), c.c_size_t()
    check(cuda.cuInit, 0)
    check(cuda.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    try:
        check(cuda.cuCtxSetCurrent, ctx)
        before = device_free()
        check(cuda.cuMemGetInfo_v2, c.byref(free), c.byref(total))
        after = device_free()
        print(f"CUDA free {free.value / MIB:.1f} of {total.value / MIB:.1f} MiB,"
              f" nvidia-smi free before/after {before}/{after} MiB")
    finally:
        check(cuda.cuDevicePrimaryCtxRelease_v2, 0)


if __name__ == "__main__":
    main()
