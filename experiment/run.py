"""Isolated CUDA workers and the compiled Lean scheduler, driven from WSL2."""
import argparse
import contextlib
import hashlib
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
SCHEDULER = ROOT / "build/vramshift-policy" if (ROOT / "build/vramshift-policy").exists() else ROOT / ".lake/build/bin/vramshift-policy"
BUDGET = 8 * 1024 * 1024
CLIENT = ROOT / "experiment/driver_client.py"
CUDA = Path(os.getenv("CUDA_INCLUDE", "/mnt/c/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.3/include")).parent
VECTOR = CUDA / "extras/demo_suite/vectorAdd.exe"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def uint64(field):
    return field.isascii() and field.isdecimal() and len(field) <= 20 and int(field) < 2**64


def check_gpu(wait_seconds=0):
    smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
    fields = "name,memory.free,utilization.gpu"
    deadline = time.monotonic() + wait_seconds
    while True:
        row = subprocess.check_output([smi, "-i", "0", "--query-gpu=" + fields,
                                       "--format=csv,noheader,nounits"], text=True).strip()
        name, free, usage = row.split(", ")
        if (int(free) >= 1500 and int(usage) <= 20) or time.monotonic() >= deadline:
            break
        time.sleep(1)
    print(f"{name}, {free} MiB free, {usage}% utilization", flush=True)
    require(int(free) >= 1500, "low GPU headroom, skipping test")
    require(int(usage) <= 20, "GPU busy, skipping test")


class Child:
    def __init__(self, cmd, env=None, events_on_stderr=False):
        self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, bufsize=0,
                                     stderr=subprocess.PIPE if events_on_stderr else None)
        self.events = self.proc.stderr if events_on_stderr else self.proc.stdout

    def read(self):
        data = bytearray()
        deadline = time.monotonic() + 30
        while len(data) < 256:
            remain = deadline - time.monotonic()
            if remain <= 0 or not select.select([self.events], [], [], remain)[0]:
                raise TimeoutError(f"no event from {self.proc.args[0]}")
            ch = self.events.read(1)
            if not ch:
                raise RuntimeError(f"unexpected EOF from {self.proc.args[0]}")
            if ch == b"\n":
                return data.decode("ascii").strip()
            data.extend(ch)
        raise RuntimeError("oversized reply")

    def request(self, command):
        self.proc.stdin.write((command + "\n").encode("ascii"))
        return self.read()

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        finally:
            self.proc.stdout.close()
            if self.proc.stderr is not None:
                self.proc.stderr.close()


def winpath(file):
    return subprocess.check_output(["wslpath", "-w", str(file)], text=True).strip()


def cuda_env(mode):
    # Pass the toolkit's per-launch settings through WSL interop to this child.
    env = os.environ.copy()
    entries = env.get("WSLENV", "").split(":")
    for k, v in {"CUDA_INJECTION64_PATH": winpath(ROOT / "build/nvsb-test.dll"),
                 "NVSB_TEST": mode}.items():
        require(k not in env and all(x.split("/")[0] != k for x in entries),
                f"refusing to override existing {k}")
        env[k] = v
        entries.append(k + "/w")
    env["WSLENV"] = ":".join(filter(None, entries))
    return env


def windows_client(rounds, client=CLIENT):
    return ["python.exe", "-B", winpath(client), "--rounds", str(rounds)]


def start(stack, mode, rounds, first_mib=None):
    client = CLIENT.with_name("multi_client.py") if first_mib else CLIENT
    if mode == "stock":
        cmd, env = [str(VECTOR)], cuda_env(mode)
    elif mode == "fixture":
        cmd, env = windows_client(rounds, client), cuda_env(mode)
    elif mode == "explicit":
        cmd = windows_client(rounds, client) + ["--memory-library", winpath(ROOT / "build/nvsb.dll")]
        env = None
    else:
        require(mode == "linux", "unknown worker mode")
        cmd = [sys.executable, "-B", str(client), "--rounds", str(rounds)]
        env = dict(os.environ, LD_PRELOAD="./build/libnvsb.so", CUDA_CACHE_DISABLE="1")
    if first_mib:
        cmd.extend(["--first-mib", str(first_mib)])
    worker = Child(cmd, env, events_on_stderr=mode == "stock")
    stack.callback(worker.close)
    event = worker.read().split()
    require(len(event) == 3 and event[0] == "ready" and uint64(event[1])
            and 0 < int(event[1]) <= 2**64 - BUDGET and int(event[1]) % 256 == 0
            and event[2] == str(BUDGET),
            f"interposition did not reserve the expected block: {event}")
    return worker, int(event[1])


def finish(worker, va, rounds, reference):
    if reference is None:
        result = worker.read()
        expected = f"verified {rounds} {va} {BUDGET} {BUDGET} 0 {BUDGET} {BUDGET} {BUDGET}"
        require(result == expected, f"worker returned {result!r}")
        status = worker.proc.wait(timeout=5)
    else:
        # The SDK executable produces its own unmodified validation output.
        output, diagnostics = worker.proc.communicate(timeout=15)
        require(output == reference, f"unexpected SDK output: {output!r}")
        require(not diagnostics, f"unexpected diagnostic: {diagnostics!r}")
        status = worker.proc.returncode
    require(status == 0, f"worker failed ({status})")


def acquire(policy, pending, previous):
    reply = policy.request("grant " + " ".join(pending)).split()
    require(len(reply) == 2 and reply[0] in pending and uint64(reply[1]),
            f"unexpected grant {reply!r}")
    epoch = int(reply[1])
    require(epoch == previous + 1, f"invalid grant number {epoch}")
    return reply[0], epoch


def run_turn(policy, worker, job, epoch, va):
    """Relay worker requests. Only the Lean process holds the live layouts."""
    event = worker.request(f"go {epoch}")
    while True:
        if event == f"saved {epoch} {va} {BUDGET}":
            return "saved"
        if event == f"freed {epoch}":
            return "finished"
        fields = event.split()
        require(len(fields) == 3 and fields[0] in ("alloc", "free")
                and fields[1] == str(epoch) and uint64(fields[2]),
                f"{job} invalid or stale event {event!r}")
        reply = policy.request(f"{fields[0]} {job} {epoch} {fields[2]}")
        if reply != "denied":
            parts = reply.split()
            expected = ("allocated", 3) if fields[0] == "alloc" else ("released", 2)
            require(parts and (parts[0], len(parts)) == expected
                    and all(uint64(x) and int(x) <= BUDGET and int(x) % 256 == 0
                            for x in parts[1:]), f"invalid scheduler reply {reply!r}")
        event = worker.request(reply)


def pending_jobs(clients, turns, bursts):
    # In burst mode each video step makes one request per higher class available.
    return [j for j in clients if not bursts or j == "video" or turns[j] < turns["video"]]


def schedule(mode, rounds, bursts=False, reference=None, multi=False):
    with contextlib.ExitStack() as stack:
        policy = Child([SCHEDULER, "--managed"])
        stack.callback(policy.close)
        sizes = {"video": 1, "image": 2, "llm": 3} if multi else {"video": None, "llm": None}
        clients = {"video": start(stack, mode, rounds, sizes["video"])}
        saved = dict.fromkeys(sizes, 0)
        turns = dict.fromkeys(sizes, 0)
        order = []
        epoch = 0
        while clients:
            pending = pending_jobs(clients, turns, bursts)
            job, epoch = acquire(policy, pending, epoch)
            order.append(job)
            turns[job] += 1
            worker, va = clients[job]
            event = run_turn(policy, worker, job, epoch, va)
            if event == "saved":
                saved[job] += 1
                require(saved[job] <= rounds, "too many checkpoints")
            elif event == "finished":
                finish(worker, va, rounds, reference)
                require(saved[job] == rounds, "missing checkpoints")
                del clients[job]
            else:
                raise RuntimeError(f"{job} unexpected checkpoint {event!r}")
            require(policy.request(f"{event} {job} {epoch}") == "ok", "release refused")
            if len(order) == 1:
                # Submit higher classes in ascending priority to force a real choice.
                for new_job, first_mib in sizes.items():
                    if new_job != "video":
                        clients[new_job] = start(stack, mode, rounds, first_mib)

        high = ["llm", "image"] if multi else ["llm"]
        if bursts:
            expected_order = (["video"] + high) * (rounds + 1)
        else:
            expected_order = (["video"] + [j for j in high for _ in range(rounds + 1)]
                              + ["video"] * rounds)
        require(order == expected_order, f"incorrect schedule {order}")
        switches = sum(a != b for a, b in zip(order, order[1:]))
        check = ("both SDK outputs match baseline" if reference is not None else
                 f"{sum(saved.values()) * BUDGET // 2**20} MiB verified")
        label = f"{mode} multi-buffer" if multi else mode
        print(f"PASS {label} | {len(order)} grants | {switches} switches | "
              f"{sum(saved.values())} round trips | {check}", flush=True)
        return dict(grants=len(order), switches=switches, checkpoints=sum(saved.values()), bytes=sum(saved.values()) * BUDGET)


def fingerprint():
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in (VECTOR, CLIENT)}


def control(cmd, env=None):
    return subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, env=env,
                          capture_output=True, timeout=30, check=True)


def transparent(rounds, bursts):
    """Same executable, same command, different child environment only."""
    before = fingerprint()
    stock = control([str(VECTOR)])
    require(b"Test PASSED" in stock.stdout and not stock.stderr, "SDK baseline failed")
    traced = control([str(VECTOR)], cuda_env("observe"))
    require(traced.stdout == stock.stdout, "observation changed SDK output")
    require(traced.stderr.splitlines() == [b"nvsb alloc 200000 0"] * 3 + [b"nvsb free 0"] * 3,
            f"unexpected vectorAdd allocation trace: {traced.stderr!r}")
    print("PASS vectorAdd control | three 200000-byte allocations and three frees", flush=True)
    schedule("stock", 1, reference=stock.stdout)
    plain = control(windows_client(rounds)).stdout.split()
    require(len(plain) == 9 and plain[0] == b"verified" and int(plain[4]) > BUDGET,
            f"missing normal device view: {plain}")
    print(f"PASS fixture control | CUDA capacity {int(plain[4]) / 2**20:.1f} MiB", flush=True)
    schedule("fixture", rounds, bursts)
    require(fingerprint() == before, "a test input changed")
    for name, digest in before.items():
        print(f"PASS unchanged {name} SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--windows", action="store_true", help="Windows explicit DLL control")
    mode.add_argument("--transparent", action="store_true", help="Windows CUDA tool and controls")
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 33))
    parser.add_argument("--multi", action="store_true",
                        help="also run three classes with four live buffers each and forced fragmentation")
    parser.add_argument("--bursts", action="store_true",
                        help="repeat one request per higher class after every video step")
    args = parser.parse_args()
    try:
        check_gpu()
        selected = "fixture" if args.transparent else ("explicit" if args.windows else "linux")
        if args.transparent:
            transparent(args.rounds, args.bursts)
        else:
            schedule(selected, args.rounds, args.bursts)
        if args.multi:
            # Exited contexts may take a moment to release their memory.
            check_gpu(wait_seconds=30)
            schedule(selected, args.rounds, args.bursts, multi=True)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
