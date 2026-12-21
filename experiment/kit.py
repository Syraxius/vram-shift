"""Local validation, no network. Only the explicit GPU test starts CUDA workers."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

from desktop import Policy
from residency import Broker, require

ROOT = Path(__file__).resolve().parents[1]
WIN = os.name == "nt"
LEAN = ROOT / ("build/vramshift-policy.exe" if WIN else "build/vramshift-policy")
MIB = 1 << 20


def package_check():
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    for file, expected in manifest["files"].items():
        actual = hashlib.sha256((ROOT / file).read_bytes()).hexdigest()
        require(actual == expected, f"Damaged package file: {file}")
    with ExitStack() as stack:
        policy = Policy(stack, LEAN)
        require(policy("pick 3 3000 0 video/60000 llm/500") == "1", "Wrong policy build")
        require(policy("budget 8 9 10 9 9 10") == "1", "Budget check failed")
        require(policy("claim llm") == "llm 1", "Invalid epoch")
        policy.process.kill()
        policy.process.wait()
        require(policy("claim image") == "denied", "Duplicate grant")
        require(policy("departed llm 1") == "ok", "Policy restart failed")
    if WIN:
        import ctypes
        import psutil
        import model_session
        require(model_session.preflight()[0] is None, "Native runtime missing")
        require(psutil.Process().pid == os.getpid(), "psutil failed")
        ctypes.WinDLL(str(ROOT / "build/nvsb-apps.dll"))
    else:
        import ctypes
        ctypes.CDLL(str(ROOT / "build/libnvsb.so"))
    return manifest["revision"]


def worker(folder, job, rounds, budget=256):
    import ctypes as c
    from driver_client import check
    d = c.WinDLL("nvcuda.dll")
    ctx, ptr = c.c_void_p(), c.c_uint64()
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(8 * MIB))
    src = os.urandom(8 * MIB)
    out = c.create_string_buffer(len(src))
    check(d.cuMemcpyHtoD_v2, ptr, src, c.c_size_t(len(src)))
    free, total = c.c_size_t(), c.c_size_t()
    check(d.cuMemGetInfo_v2, c.byref(free), c.byref(total))
    require(total.value == budget * MIB and free.value == (budget - 8) * MIB, "Incorrect memory view")
    if os.environ.get("NVSB_LAB_PRESSURE"):
        extra = c.c_uint64()
        check(d.cuMemAlloc_v2, c.byref(extra), c.c_size_t(MIB))
        check(d.cuMemcpyHtoD_v2, extra, b"rollback", c.c_size_t(8))
    (folder / (job + "-ready")).touch()
    addr, status = c.c_void_p(), c.c_int()
    check(d.cuGetProcAddress_v2, b"cuMemcpyDtoH", c.byref(addr), 7000, c.c_uint64(2), c.byref(status))
    require(addr.value and status.value == 0, "Missing per-thread copy")
    per_thread_read = c.WINFUNCTYPE(c.c_int, c.c_void_p, c.c_uint64, c.c_size_t)(addr.value)
    for index in range(rounds):
        marker = folder / f"{job}-{index}"
        while not marker.exists():
            time.sleep(.01)
        copy = per_thread_read if index % 2 == 0 else d.cuMemcpyDtoH_v2
        require(copy(out, ptr, c.c_size_t(len(src))) == 0, "Readback failed")
        require(out.raw == src, "Changed content")
        if os.environ.get("NVSB_LAB_PRESSURE"):
            check(d.cuMemcpyDtoH_v2, out, extra, c.c_size_t(8))
            require(out[:8] == b"rollback", "Rollback lost second allocation")
        marker.with_suffix(".pass").touch()
    while True:
        time.sleep(1)


def pace(start, index, rounds, duration, stop, clock=time.monotonic, sleep=time.sleep):
    """Span the full duration. Never count a suspend or missed slot as stress."""
    if not duration:
        return
    require(rounds > 1, "A timed test needs at least two rounds")
    target = start + duration * index / (rounds - 1)
    previous = clock()
    while True:
        require(not stop or not stop.exists(), "Stopped by user")
        now = clock()
        require(0 <= now - previous <= 10 and now - target <= 10, "Missed test interval")
        if now >= target:
            return
        previous = now
        sleep(min(1, target - now))


def windows_test(rounds, duration=0, progress=None, stop=None):
    import psutil
    from live import Agent
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        b = Broker(Policy(stack, LEAN), inference=True, desktop=True)

        def wait(file):
            def done():
                for client in b.clients.values():
                    client.alive()
                return file.is_file()
            b.wait(done, 60)

        for job in ("llm", "image"):
            b.reserve(job, 256, 0)
            Agent(stack, job, [sys.executable, "-B", __file__, "--worker", folder, job, str(rounds)], b,
                  target=sys.executable, inference_cwd=folder, log_dir=folder)
            wait(folder / (job + "-ready"))
        samples = []
        processes = [psutil.Process(pid) for pid in (os.getpid(), *(c.proc.pid for c in b.clients.values()))]
        start = time.monotonic()
        for index in range(rounds):
            pace(start, index, rounds, duration, stop)
            for job in ("llm", "image"):
                marker = folder / f"{job}-{index}"
                marker.touch()
                wait(marker.with_suffix(".pass"))
                require(b.owner == job, "CUDA call bypassed the active lease")
            if duration or index in (0, 1, rounds // 2, rounds - 1) or index % 50 == 0:
                sample = dict(round=index, handles=sum(p.num_handles() for p in processes),
                              rss=sum(p.memory_info().rss for p in processes),
                              elapsed_s=round(time.monotonic() - start, 3), restores=b.restores,
                              bytes=b.compared, retries=b.retries, switches=b.epoch-1)
                samples.append(sample)
                if progress:
                    print(json.dumps(sample), file=progress, flush=True)
        require(b.restores == rounds * 2 and b.compared == b.restores * 8 * MIB,
                "Missing restore or verification")
        require(len(b.history) == 2 and not b.pending and not b.waiting, "Unbounded scheduler state")
        elapsed = time.monotonic() - start
        require(elapsed >= duration, "Insufficient runtime")
        return dict(samples=samples, grants=b.epoch, switches=b.epoch - 1, restores=b.restores,
                    active_s=round(elapsed, 3),
                    bytes=b.compared, max_wait_ms=round(1000 * b.max_wait), retries=b.retries)


def hardware():
    info = subprocess.check_output(["nvidia-smi", "-i", "0",
        "--query-gpu=name,driver_version,memory.total,memory.free,utilization.gpu",
        "--format=csv,noheader,nounits"], text=True, timeout=10).strip().split(", ")
    name, driver, total, free, usage = info
    require(int(free) >= 1500 and int(usage) <= 20, "GPU is busy. No workers started.")
    return dict(device=name, driver=driver, vram_mib=int(total), free_mib=int(free))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpu", action="store_true")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--duration-seconds", type=int, default=0,
                        help="Windows GPU only. Spread rounds over this duration and record progress.")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--worker", nargs=3, help=argparse.SUPPRESS)
    opts = parser.parse_args()
    if opts.worker:
        folder, job, rounds = opts.worker
        return worker(Path(folder), job, int(rounds))
    require(1 <= opts.rounds <= 10000, "Choose 1 to 10000 rounds")
    if opts.duration_seconds:
        require(WIN and opts.gpu and opts.report and opts.rounds > 1 and opts.duration_seconds > 0,
                "Timed runs need Windows --gpu --report and at least two rounds")
    require(not opts.report or not opts.report.exists(), "Use a new report path")
    start = time.monotonic()
    report = dict(schema=1, os=platform.system(), kernel=platform.release(),
                  test="offline", passed=False)
    try:
        report["revision"] = package_check()
        report["manifest_sha256"] = hashlib.sha256((ROOT / "manifest.json").read_bytes()).hexdigest()
        if opts.gpu:
            report["test"] = "windows-live" if WIN else "linux-arena"
            report["hardware"] = hardware()
            if WIN:
                if opts.duration_seconds:
                    stop = opts.report.with_suffix(".stop")
                    require(not stop.exists(), "Stop marker already present")
                    with opts.report.with_suffix(".progress.jsonl").open("x", encoding="utf8") as progress:
                        report["result"] = windows_test(opts.rounds, opts.duration_seconds, progress, stop)
                else:
                    report["result"] = windows_test(opts.rounds)
            else:
                from run import schedule
                report["result"] = schedule("linux", opts.rounds, bursts=True, multi=True)
        report["passed"] = True
    except Exception as error:
        report["failure"] = type(error).__name__
        raise
    finally:
        report["seconds"] = round(time.monotonic() - start, 3)
        text = json.dumps(report, indent=2)
        print(text)
        if opts.report:
            with opts.report.open("x", encoding="utf8") as output:
                output.write(text + "\n")


if __name__ == "__main__":
    main()
