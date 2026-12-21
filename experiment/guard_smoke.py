"""Disposable Windows CUDA test for the desktop gate and policy process restart."""
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import sys
import tempfile
import time

from desktop import Policy
from driver_client import check
from live import Agent, BUILD
from residency import Broker, require


def wait_marker(marker):
    end = time.monotonic() + 30
    while not marker.exists():
        require(time.monotonic() < end, "Test marker timeout")
        time.sleep(.01)


def child(mode):
    driver = c.WinDLL("nvcuda.dll")
    ctx, stream, graph = c.c_void_p(), c.c_void_p(), c.c_void_p()
    ptr = c.c_uint64()
    check(driver.cuInit, 0)
    check(driver.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(driver.cuCtxSetCurrent, ctx)
    check(driver.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(1 << 20))
    check(driver.cuMemcpyHtoD_v2, ptr, b"test", c.c_size_t(4))
    check(driver.cuStreamCreate, c.byref(stream), 1)
    if mode == "capture":
        check(driver.cuStreamBeginCapture_v2, stream, 0)
    elif mode == "pool":
        other = c.c_uint64()
        check(driver.cuMemAllocAsync, c.byref(other), c.c_size_t(4096), stream)
        check(driver.cuStreamSynchronize, stream)
    elif mode == "managed":
        other = c.c_uint64()
        check(driver.cuMemAllocManaged, c.byref(other), c.c_size_t(4096), 1)
    elif mode in ("whole", "alias", "held"):
        props = (c.c_uint32 * 8)(1, 0, 1, 0)
        handle, va, gran = c.c_uint64(), c.c_uint64(), c.c_size_t()
        access = (c.c_uint32 * 3)(1, 0, 3)
        check(driver.cuMemGetAllocationGranularity, c.byref(gran), props, 0)
        size = c.c_size_t(gran.value * 2)
        initial, total = c.c_size_t(), c.c_size_t()
        check(driver.cuMemGetInfo_v2, c.byref(initial), c.byref(total))
        check(driver.cuMemAddressReserve, c.byref(va), size, c.c_size_t(), c.c_uint64(), c.c_uint64())
        for i in range(2):
            addr = c.c_uint64(va.value + i * gran.value)
            if mode != "alias" or i == 0:
                check(driver.cuMemCreate, c.byref(handle), gran, props, c.c_uint64())
            check(driver.cuMemMap, addr, gran, c.c_size_t(), handle, c.c_uint64())
            if i == 0 and mode != "alias":
                Path("entered").touch()
                wait_marker(Path("continue"))
                check(driver.cuMemRelease, handle)
            check(driver.cuMemSetAccess, addr, gran, access, c.c_size_t(1))
            if i == 1 and mode != "held":
                check(driver.cuMemRelease, handle)
            check(driver.cuMemcpyHtoD_v2, addr, bytes([42+i]), c.c_size_t(1))
    elif mode in ("vmm", "detached"):
        # CUDA pinned device allocation on device 0 without export handles.
        props = (c.c_uint32 * 8)(1, 0, 1, 0)
        handle = c.c_uint64()
        gran = c.c_size_t()
        check(driver.cuMemGetAllocationGranularity, c.byref(gran), props, 0)
        check(driver.cuMemCreate, c.byref(handle), gran, props, c.c_uint64(0))
        if mode == "detached":
            va = c.c_uint64()
            access = (c.c_uint32 * 3)(1, 0, 3)
            check(driver.cuMemAddressReserve, c.byref(va), gran, c.c_size_t(), c.c_uint64(), c.c_uint64())
            check(driver.cuMemMap, va, gran, c.c_size_t(), handle, c.c_uint64())
            check(driver.cuMemSetAccess, va, gran, access, c.c_size_t(1))
            check(driver.cuMemUnmap, va, gran)
            check(driver.cuMemAddressFree, va, gran)
        Path("entered").touch()
        wait_marker(Path("continue"))
        check(driver.cuMemRelease, handle)
    elif mode == "context":
        other = c.c_void_p()
        extra = c.c_uint64()
        check(driver.cuCtxCreate_v2, c.byref(other), 0, 0)
        require(driver.cuMemAlloc_v2(c.byref(extra), c.c_size_t(4096)) == 801,
                "Expected unsupported second-context allocation")
        check(driver.cuCtxDestroy_v2, other)
        check(driver.cuCtxSetCurrent, ctx)
    elif mode == "callback":
        callback = c.WINFUNCTYPE(None,c.c_void_p)(lambda _: None)
        check(driver.cuLaunchHostFunc, stream, callback, None)
        check(driver.cuStreamSynchronize, stream)
    if mode not in ("whole", "vmm", "detached", "held"):
        Path("entered").touch()
        wait_marker(Path("continue"))
    if mode in ("capture", "whole", "vmm", "detached", "held"):
        if mode == "capture":
            check(driver.cuStreamEndCapture, stream, c.byref(graph))
            check(driver.cuGraphDestroy, graph)
        Path("ended").touch()
        wait_marker(Path("resume"))
    data = c.create_string_buffer(4)
    check(driver.cuMemcpyDtoH_v2, data, ptr, c.c_size_t(4))
    require(data.raw == b"test", "Readback mismatch")
    if mode in ("whole", "alias", "held"):
        if mode == "held":
            free, total = c.c_size_t(), c.c_size_t()
            check(driver.cuMemGetInfo_v2, c.byref(free), c.byref(total))
            require(initial.value - free.value == size.value, "Held memory not charged")
            # Use the same live handle after the lease was returned. A
            # substituted device mapping would lose the original data.
            current = c.c_uint64(va.value + gran.value)
            check(driver.cuMemUnmap, current, gran)
            check(driver.cuMemMap, current, gran, c.c_size_t(), handle, c.c_uint64())
            check(driver.cuMemSetAccess, current, gran, access, c.c_size_t(1))
            check(driver.cuMemRelease, handle)
        for i in range(2):
            addr = c.c_uint64(va.value + i * gran.value)
            check(driver.cuMemcpyDtoH_v2, data, addr, c.c_size_t(1))
            require(data.raw[0] == (43 if mode == "alias" else 42+i), "VMM readback mismatch")
        check(driver.cuMemUnmap, va, size)
        check(driver.cuMemAddressFree, va, size)
    Path("verified").touch()
    time.sleep(10)


def test(mode):
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        policy = Policy(stack, BUILD / "vramshift-policy.exe")
        broker = Broker(policy, inference=True, desktop=True)
        broker.reserve("llm", 256, 0)
        worker = Agent(stack, "llm", [sys.executable, "-B", __file__, mode], broker,
                       inference_cwd=root, target=sys.executable, log_dir=root)
        try:
            broker.wait((root / "entered").exists, 30)
            require(broker.park() is None, "Unsafe park accepted")
            require(broker.owner == "llm" and not broker.snapshots, "Lost owner")
            policy.process.kill()
            policy.process.wait()
            require(policy("claim image") == "denied", "Duplicate grant")
            (root / "continue").touch()
            if mode in ("capture", "whole", "vmm", "detached", "held"):
                broker.wait((root / "ended").exists, 30)
                require(broker.park().blocks == {"whole":3, "held":2}.get(mode, 1),
                        "Wrong number of reclaimable mappings")
                (root / "resume").touch()
            else:
                require(broker.command("status", "status").kind == "blocked", "Missing hold")
            broker.wait((root / "verified").exists, 30)
            worker.alive()
            if mode in ("whole", "held"):
                status = broker.command("status", "status")
                require(status.blocks == 1 and status.kind == "status", "Pool release leaked a mapping")
            print("PASS", mode, "protected during policy restart")
        except Exception:
            print(next(root.glob("*.log")).read_text(errors="replace")[-1000:])
            raise


if __name__ == "__main__":
    if len(sys.argv) == 2:
        child(sys.argv[1])
    else:
        for case in ("capture", "pool", "managed", "callback", "vmm", "context", "whole", "alias", "detached", "held"):
            test(case)
