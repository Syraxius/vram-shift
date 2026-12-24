"""Measure automatic CUDA sharing with two independent ordinary processes.

Run on an idle device. Use --library /absolute/path/to/library or --native
in a clean shell. CUDA settings and rows are private to the test children.
"""
import argparse
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

from auto_smoke import read_status
from driver_client import PTX, check


def private_bytes(handle=-1):
    if os.name != "nt":
        return None
    # PROCESS_MEMORY_COUNTERS_EX.PrivateUsage is private committed memory.
    class Counters(c.Structure):
        _fields_ = [("cb", c.c_uint32), ("faults", c.c_uint32), ("sizes", c.c_size_t * 9)]

    mem = Counters()
    mem.cb = c.sizeof(mem)
    if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(handle), c.byref(mem), mem.cb):
        raise c.WinError()
    return mem.sizes[-1]


def worker(mib, index, sparse):
    d = c.WinDLL("nvcuda.dll") if os.name == "nt" else c.CDLL("libcuda.so.1")
    ctx, module, kernel, ptr = c.c_void_p(), c.c_void_p(), c.c_void_p(), c.c_uint64()
    n = mib << 20
    check(d.cuInit, 0)
    check(d.cuDevicePrimaryCtxRetain, c.byref(ctx), 0)
    check(d.cuCtxSetCurrent, ctx)
    check(d.cuModuleLoadData, c.byref(module), PTX)
    check(d.cuModuleGetFunction, c.byref(kernel), module, b"invert")
    check(d.cuCtxSynchronize)
    before = private_bytes()
    t = time.perf_counter_ns()
    check(d.cuMemAlloc_v2, c.byref(ptr), c.c_size_t(n))
    alloc_us = (time.perf_counter_ns() - t) / 1000
    after = private_bytes()
    params = (c.c_void_p * 1)(c.addressof(ptr))
    chunk = min(n, 4 << 20)
    output = c.create_string_buffer(chunk)
    seed = 31 + 59 * index

    def initial(i):
        # The inversion kernel exchanges the holes and the data each turn.
        # Identical payload sizes must never imply identical offsets.
        return (255 if i % 2 else 0) if sparse and i else (seed + i) % 256

    for i, offset in enumerate(range(0, n, chunk)):
        check(d.cuMemsetD8_v2, c.c_uint64(ptr.value + offset), initial(i),
              c.c_size_t(min(n-offset, chunk)))
    check(d.cuCtxSynchronize)
    print(json.dumps(dict(alloc_us=alloc_us, commit=None if before is None else after-before)), flush=True)
    inverted, marker = False, seed
    for line in sys.stdin:
        if line.strip() == "commit":
            print(private_bytes(), flush=True)
            continue
        if line.strip() in ("grow", "scratch"):
            extra = c.c_uint64()
            amount = (4 if line.strip() == "scratch" else 68) << 20
            check(d.cuMemAlloc_v2, c.byref(extra), c.c_size_t(amount))
            check(d.cuMemsetD8_v2, extra, seed, c.c_size_t(amount))
            for offset in range(0, amount, chunk):
                size = min(amount - offset, chunk)
                check(d.cuMemcpyDtoH_v2, output, c.c_uint64(extra.value + offset), c.c_size_t(size))
                if output[:size] != bytes([seed])*size:
                    raise RuntimeError("Expanded allocation corrupted")
            check(d.cuMemFree_v2, extra)
        elif line.strip() == "verify":
            for i, offset in enumerate(range(0, n, chunk)):
                size = min(n - offset, chunk)
                check(d.cuMemcpyDtoH_v2, output, c.c_uint64(ptr.value + offset), c.c_size_t(size))
                value = initial(i) ^ (255 if inverted else 0)
                expected = bytes([value]) * size
                if not offset:
                    expected = bytes([marker]) + expected[1:]
                if output[:size] != expected:
                    raise RuntimeError(f"client {index}, incorrect data at chunk {i}")
        else:
            check(d.cuLaunchKernel, kernel, n // 1024, 1, 1, 256, 1, 1, 0,
                  c.c_void_p(), params, c.c_void_p())
            check(d.cuCtxSynchronize)
            inverted = not inverted
            check(d.cuMemcpyDtoH_v2, output, ptr, c.c_size_t(1))
            if output[0][0] != 255-marker:
                raise RuntimeError("Incorrect per-turn marker")
            marker = (marker + 17) % 256
            check(d.cuMemsetD8_v2, ptr, marker, c.c_size_t(1))
        print("ok", flush=True)
    check(d.cuMemFree_v2, ptr)
    check(d.cuModuleUnload, module)
    check(d.cuDevicePrimaryCtxRelease_v2, 0)


def environment(library, folder):
    env = dict(os.environ)
    env.pop("CUDA_INJECTION64_PATH", None)
    if os.name != "nt":
        # Exclude inherited login gates from the direct control.
        paths = env.get("LD_LIBRARY_PATH", "").split(":")
        env["LD_LIBRARY_PATH"] = ":".join(p for p in paths if p and not (Path(p)/"libcuda.so.1").exists())
    root = folder / "vramshift-auto"
    if library:
        env["LOCALAPPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"] = str(folder)
        root.mkdir(mode=0o700)
        (root / "enabled").write_text(str(library), encoding="utf-8")
        (root / "rules").write_bytes(b"")
        env["CUDA_INJECTION64_PATH"] = str(library)
        if os.name != "nt":
            env["LD_LIBRARY_PATH"] = ":".join(filter(None, (str(library.parent), env["LD_LIBRARY_PATH"])))
    return env, root


def observe(root, clients):
    """Reproduce a second scheduler in the middle of its exclusive poll.
    A genuine queued waiter uses a shared lock. No application work enters
    CUDA while the artificial observer holds its lock."""
    path = root / ("demand" if os.name == "nt" else "waiters")
    with path.open("r+b") as handle:
        if os.name == "nt":
            import msvcrt

            def lock():
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            def lock():
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)

        deadline = time.monotonic() + 3
        while True:
            try:
                lock()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.01)
        time.sleep(.45)
        return [read_status(root, p)[0] for p, _ in clients]


def trial(library, mib, pairs, clients, folder, idle, scenario, sparse=False):
    env, root = environment(library, folder)
    children, alloc, samples = [], [], []

    def receive(p, out):
        for line in p.stdout:
            out.put(line.strip())
        out.put(None)

    def launch(i):
        args = [sys.executable, "-B", __file__, "--worker", str(i), "--mib", str(mib)]
        if sparse:
            args.append("--sparse")
        p = subprocess.Popen(args,
                             env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        output = queue.Queue()
        children.append((p, output))
        threading.Thread(target=receive, args=(p, output), daemon=True).start()
        alloc.append(json.loads(output.get(timeout=90)))
        if library and not (root / f"app-{p.pid}").is_file():
            raise RuntimeError("CUDA client did not enroll")
        send(children[-1], "step")

    def send(child, op):
        p, lines = child
        p.stdin.write(op+"\n")
        p.stdin.flush()
        if lines.get(timeout=90) != "ok":
            raise RuntimeError("CUDA client failed")

    try:
        for i in range(clients):
            launch(i)
        for _ in range(pairs):
            for child in children:
                t = time.perf_counter_ns()
                send(child, "step")
                samples.append(round((time.perf_counter_ns() - t) / 1e6, 3))
        recovery = []
        if scenario:
            def expect(states):
                until = time.monotonic()+3
                while time.monotonic() < until:
                    rows = [read_status(root, p) for p, _ in children]
                    if all(len(r) == 5 for r in rows) and [r[0] for r in rows] == states:
                        return [int(r[2]) for r in rows]
                    time.sleep(.01)
                raise RuntimeError(f"Expected {states}, got {rows}")

            if library:
                warm = expect(["active", "active"])
                if warm not in ([2, 1], [2, 2], [3, 3]):
                    raise RuntimeError(f"Expected two resident clients after qualification, got {warm}")
            if scenario == "observe":
                observed = observe(root, children)
            elif scenario == "third":
                launch(2)
                expect(["parked", "parked", "active"])
                send(children[-1], "verify")
                owner, _ = children.pop()
                owner.kill()
                owner.wait(timeout=10)
            elif scenario in ("growth", "recovery", "churn", "scratch"):
                if scenario == "scratch":
                    for _ in range(16):
                        for child in children:
                            send(child, "scratch")
                    filled = expect(["active", "active"])
                    if filled != warm:
                        raise RuntimeError("In-budget scratch allocation caused a handoff")
                for p, _ in children:
                    p.stdin.write("scratch\n" if scenario == "scratch" else "grow\n")
                    p.stdin.flush()
                for _, lines in children:
                    if lines.get(timeout=30) != "ok":
                        raise RuntimeError("Simultaneous growth failed")
                # Exclude the allocation race. Include every subsequent
                # handoff needed to re-establish the working sets.
                if scenario in ("recovery", "churn"):
                    for _ in range(8):
                        t = time.perf_counter_ns()
                        for child in children:
                            if scenario == "churn":
                                send(child, "grow")
                            send(child, "step")
                        elapsed = (time.perf_counter_ns() - t) / 1e6
                        counters = [int(read_status(root, p)[2]) for p, _ in children] if library else []
                        recovery.append(dict(ms=round(elapsed, 3), turns=counters))
            elif scenario == "exit":
                owner, _ = children.pop()
                owner.kill()
                owner.wait(timeout=10)
                send(children[0], "grow")
        idle_commit = []
        if idle:
            for delay in (0, idle):
                time.sleep(delay)
                p, lines = children[-1]
                p.stdin.write("commit\n")
                p.stdin.flush()
                idle_commit.append(int(lines.get(timeout=10)))
        # Read back every byte after the timed turns, before any worker exits.
        for child in children:
            send(child, "verify")
        turns = [int(read_status(root, p)[2]) for p, _ in children] if library else []
        if scenario in ("third", "growth", "scratch") and max(turns) <= max(warm):
            raise RuntimeError("No return to exclusive scheduling")
        if not scenario and turns:
            exclusive = [pairs + 2 if clients > 1 else 1] * clients
            if turns not in (exclusive, [2, 1], [2, 2]) and (pairs < 2 or turns != [3, 3]):
                raise RuntimeError(f"Unexpected number of turns {turns}")
        for p, _ in reversed(children):
            p.stdin.close()
            if p.wait(timeout=90):
                raise RuntimeError("CUDA cleanup failed")
        result = dict(scenario=scenario, library=hashlib.sha256(library.read_bytes()).hexdigest() if library else "native",
                    mib=mib, turns=turns, idle_commit=idle_commit, allocations=alloc, step_ms=samples, verified_bytes=(len(children) + (scenario == "third"))*mib*(1 << 20))
        if scenario and library:
            result["warm"] = warm
        if scenario == "scratch":
            result.update(filled=filled, scratch_mib=4, requests_per_client=17)
        if scenario == "observe":
            result["during_poll"] = observed
        if sparse:
            result["sparse"] = True
        if recovery:
            result["recovery"] = recovery
        return result
    finally:
        for p, _ in children:
            if p.poll() is None:
                p.kill()
                p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--worker", type=int)
    group.add_argument("--library", type=lambda x: Path(x).resolve(strict=True))
    group.add_argument("--native", action="store_true")
    parser.add_argument("--mib", type=int, default=16)
    parser.add_argument("--sparse", action="store_true", help="Invert alternating zero and nonzero regions")
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("--idle", type=int, default=0, help="Measure Windows private commit again after N seconds")
    parser.add_argument("--clients", type=int, choices=(1, 2), default=2)
    parser.add_argument("--scenario", choices=("observe", "warm", "growth", "scratch", "third", "exit", "recovery", "churn"))
    cfg = parser.parse_args()
    if cfg.scenario and (cfg.clients != 2 or cfg.pairs < 3):
        parser.error("Warm-pair checks need two clients and at least three pairs")
    if cfg.scenario and not cfg.library and cfg.scenario not in ("recovery", "churn"):
        parser.error("This scenario requires a sharing library")
    if cfg.idle and (cfg.idle < 1 or os.name != "nt"):
        parser.error("--idle requires Windows and a positive delay")
    if cfg.mib < 1 or cfg.mib > 16384 or cfg.pairs < 1:
        parser.error("Expected 1 to 16384 MiB and positive pair count")
    if cfg.worker is not None:
        worker(cfg.mib, cfg.worker, cfg.sparse)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            print(json.dumps(trial(cfg.library, cfg.mib, cfg.pairs, cfg.clients, Path(tmp), cfg.idle, cfg.scenario, cfg.sparse)))
