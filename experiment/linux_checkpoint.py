"""Native Linux test of CUDA process checkpointing. Only controls its own two children."""
import argparse
from contextlib import ExitStack
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import platform
import select
import signal
import subprocess
import sys
import time

if __package__:
    from .desktop import Policy
    from .residency import require
    from .run import Child, SCHEDULER
else:
    from desktop import Policy
    from residency import require
    from run import Child, SCHEDULER

MIB = 1 << 20
BLOCK = 64  # MiB per FP16 weight matrix
JOBS = ("llm", "image")
RUNNING, LOCKED, PARKED = range(3)


def workload(seed, mib):
    """No checkpoint calls or injected library in this process."""
    # Ensure blocked CUDA calls cannot orphan a test worker after supervisor loss.
    parent = os.getppid()
    require(parent != 1 and c.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) == 0
            and os.getppid() == parent, "Unable to bind test worker lifetime")
    import torch
    torch.set_num_threads(2)
    rng = torch.Generator(device="cuda")

    def weight():
        return torch.empty((4096, 8192), device="cuda", dtype=torch.float16).uniform_(
            -0.01, 0.01, generator=rng)

    rng.manual_seed(seed)
    weights = [weight() for _ in range(mib // BLOCK)]
    addresses = [w.data_ptr() for w in weights]
    x = torch.ones((4, 8192), device="cuda", dtype=torch.float16)
    counter = torch.zeros(1, device="cuda", dtype=torch.int32)
    reference = [torch.nn.functional.linear(x, w).cpu() for w in weights]
    torch.cuda.synchronize()
    print("ready", torch.__version__, torch.version.cuda, flush=True)
    for turn, line in enumerate(sys.stdin, 1):
        require(line.strip() == str(turn), "Turn out of order")
        print("calling", turn, flush=True)
        # The controller submits this request while GPU state is absent.
        counter.add_(1)
        require(counter.item() == turn, "Lost update")
        rng.manual_seed(seed)
        print("resumed", turn, flush=True)
        for w, addr, output in zip(weights, addresses, reference):
            require(w.data_ptr() == addr, "Pointer changed")
            expected = weight()
            if turn % 2 == 0:
                expected.neg_()
            require(torch.equal(w.view(torch.uint8).cpu(), expected.view(torch.uint8).cpu()),
                    "Weight bytes changed")
            if turn % 2 == 0:
                w.neg_()
            require(torch.equal(torch.nn.functional.linear(x, w).cpu(), output), "Inference changed")
            if turn % 2 == 1:
                w.neg_()
        torch.cuda.synchronize()
        print("verified", turn, mib * MIB, flush=True)


class Driver:
    """cuCheckpointProcess* with default storage and explicit state checks."""
    def __init__(self):
        self.lib = c.CDLL("libcuda.so.1")
        require(self.lib.cuInit(0) == 0, "cuInit failed")
        for action in ("GetState", "Lock", "Checkpoint", "Restore", "Unlock"):
            getattr(self.lib, "cuCheckpointProcess" + action).argtypes = [c.c_int, c.c_void_p]

    def call(self, proc, action, args=None):
        require(proc.poll() is None, "Worker exited")
        rc = getattr(self.lib, "cuCheckpointProcess" + action)(proc.pid, args)
        require(rc == 0, f"CUDA {action} failed ({rc})")

    def expect(self, proc, expected):
        state = c.c_int(-1)
        self.call(proc, "GetState", c.byref(state))
        require(state.value == expected, f"Expected CUDA state {expected}, got {state.value}")


def transition(driver, proc, policy, job, epoch, restore):
    """Keep the lease until the driver confirms both copy and release."""
    def ack(event):
        require(policy(f"{event} {job} {epoch}") == "ok", f"Refused {event}")

    start = time.monotonic()
    if restore:
        driver.expect(proc, PARKED)
        driver.call(proc, "Restore")
        driver.expect(proc, LOCKED)
        driver.call(proc, "Unlock")
        driver.expect(proc, RUNNING)
        ack("restored")
    else:
        ack("pause")
        driver.expect(proc, RUNNING)
        driver.call(proc, "Lock")
        driver.expect(proc, LOCKED)
        # Checkpoint combines drain, copy to host and release in one operation.
        driver.call(proc, "Checkpoint")
        driver.expect(proc, PARKED)
        for event in ("drained", "copied", "parked"):
            ack(event)
    return round(1000 * (time.monotonic() - start), 3)


def on_mains():
    sources = list(Path("/sys/class/power_supply").glob("*"))
    mains = [s for s in sources if (s / "type").read_text().strip() == "Mains"]
    if mains:
        return any((s / "online").read_text().strip() == "1" for s in mains)
    return not any((s / "capacity").exists() for s in sources)


def available():
    line = next(s for s in Path("/proc/meminfo").read_text().splitlines()
                if s.startswith("MemAvailable:"))
    return int(line.split()[1]) // 1024


def gpu():
    data = subprocess.check_output(["nvidia-smi",
        "--query-gpu=name,driver_version,memory.total,memory.free,temperature.gpu,utilization.gpu",
        "--format=csv,noheader,nounits"], text=True, timeout=8).strip()
    require(len(data.splitlines()) == 1, "Requires one physical GPU")
    name, driver, total, free, temp, usage = data.split(", ")
    return dict(device=name, driver=driver, vram_mib=int(total), free_mib=int(free),
                temperature_c=int(temp), utilization=int(usage))


def preflight(info, mib, ram, ac):
    require(ac, "AC power required")
    require(info["temperature_c"] < 80, "GPU temperature limit reached")
    require(info["free_mib"] >= mib + 1536, "Insufficient free VRAM")
    require(ram >= 2 * mib + 4096, "Insufficient available RAM")


def memory(procs):
    rss = fds = 0
    for proc in procs:
        path = Path("/proc") / str(proc.pid)
        rss += int((path / "statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        fds += len(list((path / "fd").iterdir()))
    return dict(rss=rss, fds=fds, available_mib=available())


def dispose(worker):
    # Even a blocked or checkpointed process must exit on a failed test.
    if worker.proc.poll() is None:
        worker.proc.kill()
    worker.close()


def boottime():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def exercise(args, report, output):
    from kit import pace
    info = report["hardware"] = gpu()
    mib = args.mib
    require(info["utilization"] <= 20, "GPU is busy")
    preflight(info, mib, available(), on_mains())
    driver = Driver()
    stop = args.report.with_suffix(".stop")
    with ExitStack() as stack:
        policy = Policy(stack, SCHEDULER)
        workers = {}
        epoch = 0
        times = []
        suspend_offset = boottime() - time.monotonic()
        for turn in range(args.rounds + 1):
            if turn:
                pace(start, turn - 1, args.rounds, args.duration_seconds, stop, clock=boottime)
            for job in JOBS:
                signal.alarm(90)
                require(abs(boottime() - time.monotonic() - suspend_offset) < 1, "Sleep detected")
                require(not stop.exists(), "Stopped by user")
                preflight(gpu(), mib, available(), on_mains())
                epoch += 1
                pending = "image llm" if job == "llm" else "image"
                require(policy("claim " + pending) == f"{job} {epoch}", "Unexpected grant")
                if not turn:
                    child = Child([sys.executable, "-B", __file__, "--worker", str(epoch), str(mib)])
                    stack.callback(dispose, child)
                    workers[job] = child
                    event, torch, cuda = child.read().split()
                    require(event == "ready", "Initialization failed")
                    report.update(torch=torch, cuda=cuda)
                    driver.expect(child.proc, RUNNING)
                    require(policy(f"restored {job} {epoch}") == "ok", "Start refused")
                else:
                    child = workers[job]
                    require(child.request(str(turn)) == f"calling {turn}", "Missing request")
                    require(not select.select([child.events], [], [], 0.1)[0], "CUDA did not wait")
                    restore = transition(driver, child.proc, policy, job, epoch, True)
                    require(child.read() == f"resumed {turn}", "Missing counter update")
                    require(child.read() == f"verified {turn} {mib * MIB}", "Bad readback")
                    times.append(restore)
                before = gpu()
                save = transition(driver, child.proc, policy, job, epoch, False)
                after = gpu()
                freed = after["free_mib"] - before["free_mib"]
                require(freed >= mib, "GPU memory was not released")
                require(max(before["temperature_c"], after["temperature_c"]) < 80, "GPU too warm")
                sample = dict(job=job, round=turn, epoch=epoch, save_ms=save, freed_mib=freed,
                              free_mib=after["free_mib"], temperature_c=after["temperature_c"],
                              **memory([policy.process, *[w.proc for w in workers.values()]]))
                if turn:
                    sample.update(restore_ms=restore, elapsed_s=round(boottime() - start, 3))
                print(json.dumps(sample), file=output, flush=True)
                signal.alarm(0)
            if not turn:
                start = boottime()
        elapsed = boottime() - start
        require(elapsed >= args.duration_seconds and len(times) == 2 * args.rounds,
                "Incomplete duration or round count")
        require(abs(boottime() - time.monotonic() - suspend_offset) < 1, "Sleep detected")
        require(not stop.exists() and on_mains(), "Stopped or unplugged")
        return dict(grants=epoch, switches=epoch-1, restores=len(times), bytes=len(times)*mib*MIB,
                    elapsed_s=round(elapsed, 3), min_restore_ms=min(times), max_restore_ms=max(times))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, type=int, help=argparse.SUPPRESS)
    parser.add_argument("--mib", type=int, default=256)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--duration-seconds", type=int, default=0)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.worker:
        return workload(*args.worker)
    require(sys.platform == "linux" and "microsoft" not in platform.release().lower(), "Native Linux only")
    require(args.report and args.report.suffix == ".json" and not args.report.exists(), "Use a new .json path")
    require(BLOCK <= args.mib <= 20480 and args.mib % BLOCK == 0, "Use 64 MiB multiples")
    require(1 <= args.rounds <= 10000 and args.duration_seconds >= 0
            and (not args.duration_seconds or args.rounds > 1), "Invalid timing")
    require(not args.report.with_suffix(".stop").exists(), "Stop marker exists")
    progress = args.report.with_suffix(".progress.jsonl")
    report = dict(schema=1, test="linux-checkpoint", kernel=platform.release(), passed=False,
                  mib=args.mib, rounds=args.rounds, duration_s=args.duration_seconds,
                  source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  scheduler_sha256=hashlib.sha256(SCHEDULER.read_bytes()).hexdigest())

    def timeout(*_):
        raise TimeoutError("Checkpoint test deadline exceeded")

    signal.signal(signal.SIGALRM, timeout)
    with progress.open("x", encoding="utf8") as output:
        try:
            report["result"] = exercise(args, report, output)
            report["passed"] = True
        except BaseException as error:
            report["failure"] = type(error).__name__
            raise
        finally:
            signal.alarm(0)
            report["progress_sha256"] = hashlib.sha256(progress.read_bytes()).hexdigest()
            with args.report.open("x", encoding="utf8") as result:
                print(json.dumps(report, indent=2), file=result)
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
