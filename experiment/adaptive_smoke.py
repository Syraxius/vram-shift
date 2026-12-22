"""Opt-in on an idle Windows GPU. Three disposable rows and the packaged controller."""
import ctypes as c
import json
import os
import random
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

if __package__:
    from .driver_client import check
    from .residency import require
else:
    from driver_client import check
    from residency import require

SIZE = 64 << 20
# Each layer reads its own immutable weight buffer and updates a shared output.
ADD = b"""
.version 7.0
.target sm_70
.address_size 64
.visible .entry add_weight(.param .u64 weight, .param .u64 output) {
    .reg .b32 %i,%a,%b,%v,%w;
    .reg .b64 %x,%y,%off;
    mov.u32 %a,%ctaid.x;
    mov.u32 %b,%tid.x;
    mad.lo.u32 %i,%a,256,%b;
    mul.wide.u32 %off,%i,4;
    ld.param.u64 %x,[weight];
    ld.param.u64 %y,[output];
    add.u64 %x,%x,%off;
    add.u64 %y,%y,%off;
    ld.global.u32 %w,[%x];
    ld.global.u32 %v,[%y];
    add.u32 %v,%v,%w;
    st.global.u32 [%y],%v;
    ret;
}
"""


def read_published(path):
    """Windows can briefly deny opening a file during atomic replacement."""
    for attempt in range(6):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.02)


def worker(kit, model):
    d = c.WinDLL("nvcuda.dll")
    ctx, stream, module, fn = (c.c_void_p() for _ in range(4))
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuStreamCreate, c.byref(stream), 1)
    out = c.c_uint64()
    check(d.cuMemAlloc_v2, c.byref(out), c.c_size_t(SIZE))
    check(d.cuMemsetD32_v2, out, 0, c.c_size_t(SIZE // 4))
    weights = []

    def protect(ptr, flags):
        access = (c.c_uint32 * 3)(1, 0, flags)
        check(d.cuMemSetAccess, ptr, c.c_size_t(SIZE), access, c.c_size_t(1))

    def fill(ptr, value):
        protect(ptr, 3)
        check(d.cuMemsetD32_v2, ptr, value, c.c_size_t(SIZE // 4))
        check(d.cuCtxSynchronize)
        protect(ptr, 1)

    cold = "--cold" in sys.argv
    if model:
        dll = c.WinDLL(str(kit / "build/nvsb-apps.dll"))
        launch = dll.VRAMShiftLaunchLayerV1
        check(d.cuModuleLoadData, c.byref(module), ADD)
        check(d.cuModuleGetFunction, c.byref(fn), module, b"add_weight")
        for i in range(4):
            props = (c.c_uint32 * 8)(1, 0, 1, 0)
            ptr, handle = c.c_uint64(), c.c_uint64()
            size, zero = c.c_size_t(SIZE), c.c_uint64()
            if cold and i == 3:
                src = (c.c_uint32 * (SIZE // 4)).from_buffer_copy((i + 1).to_bytes(4, "little") * (SIZE // 4))
                check(dll.VRAMShiftColdV1, c.byref(ptr), src, size)
                weights.append(ptr)
                del src
                continue
            check(d.cuMemAddressReserve, c.byref(ptr), size, zero, zero, zero)
            check(d.cuMemCreate, c.byref(handle), size, props, zero)
            check(d.cuMemMap, ptr, size, zero, handle, zero)
            check(d.cuMemRelease, handle)
            fill(ptr, i + 1)
            weights.append(ptr)
    check(d.cuCtxSynchronize)
    buf = c.create_string_buffer(SIZE)
    expected, step = 0, 10
    Path("ready").touch()
    for turn in range(100):
        marker = Path(f"go-{turn}")
        while not marker.exists():
            time.sleep(.005)
        mode = read_published(marker).decode("ascii")
        ahead = []
        t = time.perf_counter()
        if model:
            for i, w in enumerate(weights):
                params = (c.c_void_p * 2)(c.addressof(w), c.addressof(out))
                args = (fn, SIZE // 1024, 1, 1, 256, 1, 1, 0, stream, params)
                if mode == "ordinary":
                    check(d.cuLaunchKernel, *args, None)
                else:
                    pending = c.c_uint()
                    deps = (c.c_uint64 * 2)(w.value, out.value)
                    check(launch, *args, deps, len(deps), c.byref(pending))
                    ahead.append(pending.value)
                if not i:
                    check(d.cuStreamSynchronize, stream)
                    first_ms = (time.perf_counter() - t) * 1000
            expected += step
        else:
            check(d.cuMemsetD32_v2, out, turn, c.c_size_t(SIZE // 4))
            expected = turn
            first_ms = 0
        check(d.cuStreamSynchronize, stream)
        check(d.cuMemcpyDtoH_v2, buf, out, c.c_size_t(SIZE))
        require(buf.raw == expected.to_bytes(4, "little") * (SIZE // 4), "Layer output changed")
        if mode == "rewrite":
            fill(weights[0], 11)
            step = 20
        if model and cold and mode == "release":
            check(dll.VRAMShiftFreeColdV1, weights[-1])
            require(dll.VRAMShiftFreeColdV1(weights[-1]) != 0, "Repeated release accepted")
        dest = Path(f"pass-{turn}")
        Path("tmp-result").write_text(json.dumps(dict(pending=ahead, first_ms=round(first_ms, 2))))
        Path("tmp-result").replace(dest)
    time.sleep(30)


def wait_for(fn):
    end = time.monotonic() + (150 if "--large" in sys.argv else 30)
    while time.monotonic() < end:
        if result := fn():
            return result
        time.sleep(.02)
    raise TimeoutError("Missing worker marker or state")


def extension_worker(large):
    """An ordinary CUDA pointer, including a kernel across the tier boundary."""
    from driver_client import PTX
    d = c.WinDLL("nvcuda.dll")
    ctx, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuModuleLoadData, c.byref(module), PTX)
    check(d.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    device, extra = (16384, 9216) if large else (256, 64)
    length = (device + extra) << 20
    # Small case keeps 32 MiB for scratch. The large case needs the entire
    # device budget to honor a 25 GiB request within 9 GiB + 64 MiB of RAM.
    chunk = 32 << 20
    reserve = 0 if large else chunk
    boundary = (device << 20) - reserve
    base, other, scratch, overflow = (c.c_uint64() for _ in range(4))
    def budget(left):
        free, total = c.c_size_t(), c.c_size_t()
        check(d.cuMemGetInfo_v2, c.byref(free), c.byref(total))
        require((free.value, total.value) == (left, length + SIZE),
                f"Budget mismatch {free.value} / {total.value}")
    budget(length + SIZE)
    check(d.cuMemAlloc_v2, c.byref(base), c.c_size_t(length))
    budget(SIZE)
    check(d.cuMemAlloc_v2, c.byref(other), c.c_size_t(SIZE - reserve))
    check(d.cuMemsetD8_v2, other, 97, c.c_size_t(SIZE - reserve))
    if reserve:
        budget(reserve)
        check(d.cuMemAlloc_v2, c.byref(scratch), c.c_size_t(reserve))
        check(d.cuMemsetD8_v2, scratch, 39, c.c_size_t(reserve))
    budget(0)
    require(d.cuMemAlloc_v2(c.byref(overflow), c.c_size_t(1)) == 2, "Exceeded host limit")
    budget(0)
    def address(offset):
        return c.c_uint64(base.value + offset)
    for off in range(0, length, chunk):
        check(d.cuMemsetD8_v2, address(off), 1 + off // chunk % 249, c.c_size_t(chunk))
    crossing = address(boundary - chunk)
    params = (c.c_void_p * 1)(c.addressof(crossing))
    check(d.cuLaunchKernel, kernel, 2 * chunk // 1024, 1, 1, 256, 1, 1, 0, None, params, None)
    check(d.cuCtxSynchronize)
    Path("ready").touch()
    wait_for(Path("go-0").exists)
    out = c.create_string_buffer(chunk)
    for off in range(0, length, chunk):
        expected = 1 + off // chunk % 249
        if boundary - chunk <= off < boundary + chunk:
            expected ^= 255
        check(d.cuMemcpyDtoH_v2, out, address(off), c.c_size_t(chunk))
        require(out.raw == bytes([expected]) * chunk, f"Mismatch at {off >> 20} MiB")
    check(d.cuMemcpyDtoH_v2, out, other, c.c_size_t(chunk))
    require(out.raw == bytes([97]) * chunk, "Lost host-only allocation")
    if reserve:
        check(d.cuMemcpyDtoH_v2, out, scratch, c.c_size_t(reserve))
        require(out.raw == bytes([39]) * reserve, "Lost scratch allocation")
    check(d.cuMemFree_v2, base)
    budget(length)
    if reserve:
        check(d.cuMemFree_v2, scratch)
    check(d.cuMemFree_v2, other)
    budget(length + SIZE)
    Path("tmp-result").write_text(json.dumps(dict(device_mib=device, prefix_mib=boundary >> 20, ram_mib=(length-boundary) >> 20, checked_mib=length >> 20)))
    Path("tmp-result").replace("pass-0")
    time.sleep(30)


def remote_worker():
    """Ordinary private allocations. Verify remote writes and later promotion."""
    from driver_client import PTX
    d = c.WinDLL("nvcuda.dll")
    ctx, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuModuleLoadData, c.byref(module), PTX)
    check(d.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    hot, cold = c.c_uint64(), c.c_uint64()
    for ptr, seed in ((hot, 42), (cold, 73)):
        check(d.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(SIZE))
        check(d.cuMemsetD8_v2, ptr, seed, c.c_size_t(SIZE))
    check(d.cuCtxSynchronize)
    expected = 73
    out = c.create_string_buffer(SIZE)
    params = (c.c_void_p * 1)(c.addressof(cold))
    Path("ready").touch()
    for turn in range(32):
        marker = Path(f"go-{turn}")
        while not marker.exists():
            time.sleep(.005)
        mode = read_published(marker).decode("ascii")
        check(d.cuMemcpyDtoH_v2, out, hot, c.c_size_t(SIZE))
        require(out.raw == bytes([42]) * SIZE, "hot data lost")
        if mode == "opaque":
            check(d.cuLaunchKernel, kernel, SIZE // 1024, 1, 1, 256, 1, 1, 0, None, params, None)
            check(d.cuCtxSynchronize)
            expected ^= 255
        n = SIZE if mode in ("dense", "free") else 4096
        check(d.cuMemcpyDtoH_v2, out, cold, c.c_size_t(n))
        require(out[:n] == bytes([expected]) * n, "remote bytes changed")
        if mode == "free":
            check(d.cuMemFree_v2, cold)
            check(d.cuMemFree_v2, hot)
        Path("tmp-result").write_text("{}")
        Path("tmp-result").replace(f"pass-{turn}")
    time.sleep(30)


def tile_worker():
    """One contiguous allocation. Test every byte, partial tiles and final-byte changes."""
    d = c.WinDLL("nvcuda.dll")
    ctx, device = c.c_void_p(), c.c_uint64()
    size = 3 * SIZE + 65539
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuMemAlloc_v2, c.byref(device), c.c_size_t(size))
    expected = bytearray(size)
    expected[0] = 41
    expected[2 << 20:4 << 20] = random.Random(7).randbytes(2 << 20)
    expected[-1] = 99
    # One isolated 64 KiB region in the third 2 MiB tile. Moving the sign
    # bit between these words preserved all three original tag fields.
    pair = (4 << 20) + 64519
    host = (c.c_ubyte * size).from_buffer(expected)
    check(d.cuMemcpyHtoD_v2, device, host, c.c_size_t(size))
    out = c.create_string_buffer(size)
    Path("ready").touch()
    for turn in range(10):
        marker = Path(f"go-{turn}")
        while not marker.exists():
            time.sleep(.005)
        check(d.cuMemcpyDtoH_v2, out, device, c.c_size_t(size))
        require(out.raw == expected, "Changed tile, zero fill or partial tail was lost")
        mode = read_published(marker).decode("ascii")
        if mode == "pair":
            for i in (pair, pair+4):
                expected[i] ^= 0x80
                check(d.cuMemsetD8_v2, c.c_uint64(device.value+i), expected[i], c.c_size_t(1))
        if mode == "change":
            expected[pair] = 0x80
            check(d.cuMemsetD8_v2, c.c_uint64(device.value+pair), expected[pair], c.c_size_t(1))
            for i in (0, (6 << 20)-1, size-1):
                expected[i] ^= 0x5a
                check(d.cuMemsetD8_v2, c.c_uint64(device.value+i), expected[i], c.c_size_t(1))
        if mode == "overwrite":
            expected[(4 << 20)-1] ^= 0x23
            check(d.cuMemsetD8_v2, c.c_uint64(device.value+(4 << 20)-1), expected[(4 << 20)-1], c.c_size_t(1))
        if mode == "free":
            check(d.cuMemFree_v2, device)
        Path("tmp-result").write_text("{}")
        Path("tmp-result").replace(f"pass-{turn}")
    time.sleep(30)


def exercise(kit, root, tiles=False, disk=False):
    source = root / "source.bin"
    if disk:
        # The first candidate differs only at its final byte. The second
        # starts at a nonzero offset within a record.
        source.write_bytes(bytes([41]) + bytes((2 << 20)-2) + bytes([1]) +
                           bytes(64) + random.Random(7).randbytes(2 << 20))
    env = dict(os.environ, LOCALAPPDATA=str(root))
    data = root / "VRAMShift"
    data.mkdir()
    apps, started, turns = [], {}, {}
    for i, name in enumerate(("model", "peer", "third")):
        path = root / name
        path.mkdir()
        args = ["-B", str(Path(__file__).resolve()), "--worker", str(kit), name]
        apps.append(dict(Name=name, Id=name, Rank=str(3-i), Adapter="cuda", BudgetMiB="512",
                         File=sys._base_executable, Folder=str(path), Arguments=subprocess.list2cmdline(args)))
        if "--extension" in sys.argv and name == "model":
            large = "--large" in sys.argv
            apps[-1]["Arguments"] += " --extension" + (" --large" if large else "")
            apps[-1]["BudgetMiB"] = "16384" if large else "256"
            apps[-1]["Variables"] = "VRAMSHIFT_TRANSFER=remote\nVRAMSHIFT_HOST_MIB=" + ("9280" if large else "128")
        if "--remote" in sys.argv and name == "model":
            apps[-1]["Arguments"] += " --remote"
            apps[-1]["Variables"] = "VRAMSHIFT_TRANSFER=remote"
        if "--cold" in sys.argv:
            apps[-1]["Arguments"] += " --cold"
            apps[-1]["AutoPin"] = "true"
        if "--fit" in sys.argv:
            apps[-1]["Variables"] = "VRAMSHIFT_WORKING_SET_MIB=512"
        if tiles:
            apps[-1]["Variables"] = "VRAMSHIFT_TRANSFER=split,zero,delta,gpu-check,overlap,stream"
            apps[-1]["Arguments"] += " --tiles"
            if disk and name == "model":
                apps[-1]["Variables"] += f"\nVRAMSHIFT_BACKING_FILE={source}\nVRAMSHIFT_BACKING_FREE_MIB=1048576"
        turns[name] = 0
    (data / "apps.v1.json").write_text(json.dumps(dict(schema=1, apps=apps)))

    def op(action, **kwargs):
        res = subprocess.run([kit / "vramshiftctl.exe", "--desktop"], env=env, capture_output=True,
                             input=json.dumps(dict(op=action, **kwargs)).encode(), timeout=120)
        response = json.loads(res.stdout)
        require(not res.returncode, response.get("error", "Controller error"))
        return response["result"]

    def state():
        return json.loads(read_published(data / "runtime.json"))

    def start(name):
        op("start", id=name, revision=op("list")["revision"])
        row = state()["instances"][name]
        started[name] = (row["pid"], row["token"])
        wait_for((root / name / "ready").exists)

    def work(name, mode="ordinary"):
        folder = root / name
        turn = turns[name]
        turns[name] += 1
        (folder / "cmd").write_text(mode)
        (folder / "cmd").replace(folder / f"go-{turn}")
        result = folder / f"pass-{turn}"
        def finished():
            if result.exists():
                return True
            snapshot = state()
            require(name in snapshot["instances"], f"{name} exited at turn {turn}: {snapshot.get('warning')}")
            return False
        wait_for(finished)
        wait_for(lambda: name in state().get("owners", []))
        return json.loads(read_published(result))

    def current():
        return state()["instances"]["model"]

    try:
        start("model")
        start("peer")
        if "--extension" in sys.argv:
            start("third")
            result = work("model")
            events = [e for e in state()["transfers"] if e["row"] == "model"]
            require(any(e["kind"] == "restored" and e["bytes"] == result["device_mib"] << 20
                        for e in events), "Device prefix was not restored")
            require(current()["pid"] == started["model"][0], "Unexpected restart")
            print(result)
            print("PASS contiguous allocation, host-only allocation, budget, crossing kernel, handoff and free")
            return
        if "--remote" in sys.argv:
            start("third")
            modes = ["light", "light", "opaque", "dense", "light", "light", "dense",
                     "light", "light", "light", "light", "light", "light", "free"]
            expected = [0, 0, 64, 0, 0, 0, 64, 0, 0, 64, 64, 64, 0, 64]
            for mode, mib in zip(modes, expected, strict=True):
                work("model", mode)
                events = [e for e in state()["transfers"] if e["row"] == "model" and e["kind"] == "restored"]
                last = events[-1]
                actual = last.get("remote_bytes", 0)
                print(mode, last["ms"], actual >> 20, flush=True)
                require(actual == mib << 20 and last["bytes"] + actual == 2 * SIZE, "Unexpected remote selection")
                work("peer")
            require(current()["pinned"] == 0, "Freed remote snapshot still charged")
            print("PASS same addresses, promotion after remote writes, hot fallback, refresh and free")
            return
        if "--fit" in sys.argv:
            require(state()["adaptive"]["mode"] == "concurrent", "Joint admission failed")
            before = state().get("transfers", [])
            for _ in range(3):
                work("model")
                work("peer")
            require(before == state().get("transfers", []), "A co-resident worker was evicted")
            op("stop", id="model", token=started["model"][1])
            wait_for(lambda: state().get("owner") == "peer")
            work("peer")
            require(state()["instances"]["peer"]["pid"] == started["peer"][0], "Peer restarted")
            print("PASS joint admission, alternating demand, no transfers, original owner stopped first")
            return
        if "--cold" in sys.argv:
            require(current()["kept_bytes"] == 4 * SIZE, "Mapped weight charged to device")
            start("third")
            for mode in ["ordinary", "layers"] * 3 + ["release"]:
                result = work("model", mode)
                work("peer")
                print("cold", mode, result, flush=True)
            print("PASS 64 MiB host weight, every output byte and guarded release")
            return
        if tiles:
            start("third")
            work("model")
            work("peer")
            work("model", "change")
            work("peer")
            work("model")
            work("peer")
            work("model")
            events = state()["transfers"]
            saves = [e for e in events if e["kind"] == "copied" and e["row"] == "model"]
            loads = [e for e in events if e["kind"] == "restored" and e["row"] == "model"]
            # Two dirty full tiles and a 65,539 byte tail. The other dense tile is unchanged.
            require(saves[-2]["bytes"] == (4 << 20) + 65539, "Wrong changed byte count")
            require(saves[-1]["bytes"] == 0, "Redundant save on a clean turn")
            require(saves[-1]["delta_bytes"] == (6 << 20) + 65539, "Wrong clean byte count")
            require(saves[-1]["fill_bytes"] == 186 << 20, "Missing zero tiles")
            require(loads[-1]["gpu_checked_bytes"] == 3 * SIZE + 65539, "Missing GPU check")
            if disk:
                require(loads[-1]["file_bytes"] == 2 << 20, "Expected one verified file chunk")
                try:
                    with source.open("r+b"):
                        raise AssertionError("Writable file reopened while in use")
                except PermissionError:
                    pass
                try:
                    source.rename(root / "renamed.bin")
                    raise AssertionError("Source renamed while in use")
                except PermissionError:
                    pass
                work("peer")
                work("model", "overwrite")
                work("peer")
                require(current()["file_backed_bytes"] == 0, "A changed file tile was reused")
                work("model")
                print("PASS locked file, exact matching, changed final byte and fallback to RAM")
            else:
                require(loads[-1]["preloaded_bytes"] >= SIZE, "No prefix restored")
            work("model", "pair")
            work("peer")
            pair_save = next(e for e in reversed(state()["transfers"])
                             if e["kind"] == "copied" and e["row"] == "model")
            require(pair_save["bytes"] == 2 << 20, "Paired change did not save exactly one tile")
            work("model")
            print("PASS paired change detected and restored byte for byte")
            require(started == {k: (v["pid"], v["token"]) for k, v in state()["instances"].items()},
                    "Unexpected process replacement")
            print(json.dumps(dict(changed=saves[-2], clean=saves[-1], returned=loads[-1], pair=pair_save)))
            work("peer", "free")
            work("model", "free")
            print("PASS 3 processes, same addresses, 1-byte writes, every output byte, split free")
            return
        require(current()["kept_bytes"] == 5 * SIZE, "Expected five retained mappings on an idle GPU")
        start("third")
        require(current()["snapshot"] == 320 and not current()["kept_bytes"], "Third arrival did not trim")
        print("PASS kept then reclaimed 320 MiB", flush=True)
        def cycle(mode):
            before = current()["reused_bytes"]
            result = work("model", mode)
            work("peer")
            reused = current()["reused_bytes"] - before
            require(reused == (3 if mode == "rewrite" else 4) * SIZE, "Protected snapshot reuse mismatch")
            print(mode, result, "reused MiB", reused >> 20, flush=True)
            return result
        cycle("ordinary")
        cycle("rewrite")
        for mode in ("layers", "ordinary", "ordinary", "layers") * 2:
            result = cycle(mode)
            if mode == "layers":
                require(result["pending"][0] > 0 and result["pending"][-1] == 0,
                        "Missing early submission or final dependency")
        require(current()["prepared_bytes"] > 0, "No background preparation")
        require(started == {k: (v["pid"], v["token"]) for k, v in state()["instances"].items()},
                "Unexpected process replacement")
        print("PASS same workers, complete byte checks, staged MiB", current()["prepared_bytes"] >> 20)
    finally:
        for name, (_, token) in reversed(started.items()):
            if (data / "runtime.json").exists() and name in state()["instances"]:
                op("stop", id=name, token=token)


if __name__ == "__main__":
    if sys.argv[1] == "--worker":
        try:
            if "--extension" in sys.argv:
                extension_worker("--large" in sys.argv)
            elif "--remote" in sys.argv:
                remote_worker()
            elif "--tiles" in sys.argv:
                tile_worker()
            else:
                worker(Path(sys.argv[2]), sys.argv[3] == "model")
        except Exception:
            import traceback
            Path("failure").write_text(traceback.format_exc())
            raise
    else:
        with TemporaryDirectory(prefix="adaptive-") as folder:
            try:
                exercise(Path(sys.argv[1]).resolve(), Path(folder), "--tiles" in sys.argv, "--disk" in sys.argv)
            finally:
                for log in Path(folder).glob("*/failure"):
                    print(log.read_text()[-700:])
