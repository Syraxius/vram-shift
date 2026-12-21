"""Disposable Windows CUDA test for the desktop gate and policy process restart."""
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
from statistics import median
import sys
import tempfile
import time

from desktop import Policy
from driver_client import check
from live import Agent, BUILD
from residency import Broker, require


# Run inside a nonblocking stream. A CPU that is stopped at its next
# submission cannot release the graph. Bound the simulated wait to 500 ms.
WAIT_PTX = b"""
.version 7.0
.target sm_70
.address_size 64
.visible .entry wait_cpu(.param .u64 flag) {
    .reg .b64 %ptr,%start,%t;
    .reg .b32 %x;
    .reg .pred %a;
    ld.param.u64 %ptr,[flag];
    mov.u64 %start,%globaltimer;
    mov.u32 %x,1;
    st.volatile.global.u32 [%ptr+4],%x;
    membar.sys;
spin:
    ld.volatile.global.u32 %x,[%ptr];
    setp.ne.u32 %a,%x,0;
    @%a bra done;
    mov.u64 %t,%globaltimer;
    sub.u64 %t,%t,%start;
    setp.lt.u64 %a,%t,500000000;
    @%a bra spin;
    mov.u32 %x,2;
    st.volatile.global.u32 [%ptr+4],%x;
    membar.sys;
done:
    ret;
}
"""
RETRY = ("capture", "capture-graph", "progress", "whole", "vmm", "detached", "held")
BLOCK = 64 << 20


def host_dependency(driver, stream, ptr):
    module, kernel, graph, instance, host = (c.c_void_p() for _ in range(5))
    device = c.c_uint64()
    check(driver.cuMemHostAlloc, c.byref(host), c.c_size_t(4096), 2)
    check(driver.cuMemHostGetDevicePointer_v2, c.byref(device), host, 0)
    flag = (c.c_uint32 * 2).from_address(host.value)
    flag[0] = flag[1] = 0
    check(driver.cuModuleLoadData, c.byref(module), WAIT_PTX)
    check(driver.cuModuleGetFunction, c.byref(kernel), module, b"wait_cpu")
    params = (c.c_void_p * 1)(c.addressof(device))
    check(driver.cuStreamBeginCapture_v2, stream, 1)
    check(driver.cuLaunchKernel, kernel, 1, 1, 1, 1, 1, 1, 0, stream, params, None)
    check(driver.cuStreamEndCapture, stream, c.byref(graph))
    check(driver.cuGraphInstantiateWithFlags, c.byref(instance), graph, c.c_uint64())
    check(driver.cuGraphLaunch, instance, stream)
    require(driver.cuStreamQuery(stream) == 600, "Expected pending graph")
    deadline = time.monotonic() + 2
    while flag[1] == 0:
        require(time.monotonic() < deadline, "Graph did not start")
        time.sleep(.001)
    require(flag[1] == 1, "Graph timed out before pause")
    Path("entered").touch()
    wait_marker(Path("continue"))
    # This gated call must return before the CPU publishes the flag.
    check(driver.cuMemsetD2D8Async, ptr, c.c_size_t(4), 0x5a, c.c_size_t(4), c.c_size_t(1), stream)
    flag[0] = 1
    check(driver.cuStreamSynchronize, stream)
    require(flag[1] == 1, "Graph timed out waiting for a gated CPU submission")
    flag[1] = 0
    check(driver.cuLaunchCooperativeKernel, kernel, 1, 1, 1, 1, 1, 1, 0, stream, params)
    check(driver.cuStreamSynchronize, stream)
    require(flag[1] == 1, "Cooperative launch did not run")
    check(driver.cuGraphExecDestroy, instance)
    check(driver.cuGraphDestroy, graph)
    check(driver.cuMemFreeHost, host)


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
    if mode == "retain":
        blocks = [c.c_uint64() for _ in range(3)]
        for i, block in enumerate(blocks):
            check(driver.cuMemAlloc_v2, c.byref(block), c.c_size_t(BLOCK))
            check(driver.cuMemsetD8_v2, block, i + 1, c.c_size_t(BLOCK))
        check(driver.cuCtxSynchronize)
        Path("entered").touch()
        buf = c.create_string_buffer(BLOCK)
        for turn in range(len(TURNS)):
            wait_marker(Path(f"resume-{turn}"))
            for i, block in enumerate(blocks):
                check(driver.cuMemcpyDtoH_v2, buf, block, c.c_size_t(BLOCK))
                require(buf.raw == bytes([i+1]) * BLOCK, "Retained or restored bytes changed")
            Path(f"verified-{turn}").touch()
        time.sleep(10)
        return
    check(driver.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(1 << 20))
    check(driver.cuMemcpyHtoD_v2, ptr, b"test", c.c_size_t(4))
    check(driver.cuStreamCreate, c.byref(stream), 1)
    if mode == "capture":
        check(driver.cuStreamBeginCapture_v2, stream, 0)
    elif mode == "capture-graph":
        check(driver.cuGraphCreate, c.byref(graph), 0)
        check(driver.cuStreamBeginCaptureToGraph, stream, graph, None, None, c.c_size_t(), 1)
    elif mode == "progress":
        host_dependency(driver, stream, ptr)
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
    if mode not in ("progress", "whole", "vmm", "detached", "held"):
        Path("entered").touch()
        wait_marker(Path("continue"))
    if mode in RETRY:
        if mode in ("capture", "capture-graph"):
            check(driver.cuStreamEndCapture, stream, c.byref(graph))
            check(driver.cuGraphDestroy, graph)
        Path("ended").touch()
        wait_marker(Path("resume"))
    data = c.create_string_buffer(4)
    check(driver.cuMemcpyDtoH_v2, data, ptr, c.c_size_t(4))
    require(data.raw == (b"ZZZZ" if mode == "progress" else b"test"), "Readback mismatch")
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


# Warm each path once, then balance order. The peer's headroom is synthetic.
TURNS = (0, 128) + (0, 128, 128, 0) * 5


def retention(broker, root):
    samples = {0: [], 128: []}
    for turn, keep in enumerate(TURNS):
        start = time.perf_counter()
        parked = broker.park_ready(keep)
        require(parked.saved_bytes == 3 * BLOCK - (keep << 20), "Unexpected transfer size")
        broker.pending.add("llm")
        broker.grant()
        elapsed = (time.perf_counter() - start) * 1000
        if turn >= 2:
            samples[keep].append(elapsed)
        (root / f"resume-{turn}").touch()
        broker.wait((root / f"verified-{turn}").exists, 10)
    for keep, values in samples.items():
        print(f"PASS retained {keep} MiB, median {median(values):.2f} ms, samples",
              [round(v, 2) for v in values])


def test(mode):
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        policy = Policy(stack, BUILD / "vramshift-policy.exe")
        broker = Broker(policy, inference=True, desktop=True)
        broker.reserve("llm", 256, 0)
        worker = Agent(stack, "llm", [sys._base_executable, "-B", __file__, mode], broker,
                       inference_cwd=root, target=sys._base_executable, log_dir=root)
        try:
            broker.wait((root / "entered").exists, 30)
            if mode == "retain":
                retention(broker, root)
                return
            require(broker.park() is None, "Unsafe park accepted")
            require(broker.owner == "llm" and not broker.snapshots, "Lost owner")
            if mode == "progress":
                busy = broker.reports["llm"]
                require(busy.kind == "busy" and busy.graphs == 1, "Graph must remain retryable")
            else:
                policy.process.kill()
                policy.process.wait()
                require(policy("claim image") == "denied", "Duplicate grant")
            (root / "continue").touch()
            if mode in RETRY:
                broker.wait((root / "ended").exists, 30)
                parked = broker.park_ready()
                if mode == "progress":
                    require(parked.submissions >= busy.submissions + 2, "Missing fill or cooperative launch")
                require(parked.blocks == {"whole":3, "held":2}.get(mode, 1),
                        "Wrong number of reclaimable mappings")
                (root / "resume").touch()
            else:
                require(broker.command("status", "status").kind == "blocked", "Missing hold")
            broker.wait((root / "verified").exists, 30)
            worker.alive()
            if mode in ("whole", "held"):
                status = broker.command("status", "status")
                require(status.blocks == 1 and status.kind == "status", "Pool release leaked a mapping")
            print("PASS", mode, "CPU unblocked graph" if mode == "progress" else "protected during policy restart")
        except Exception:
            print(next(root.glob("*.log")).read_text(errors="replace")[-1000:])
            raise


if __name__ == "__main__":
    if len(sys.argv) == 2:
        child(sys.argv[1])
    else:
        for case in (*RETRY, "pool", "managed", "callback", "context", "alias", "retain"):
            test(case)
