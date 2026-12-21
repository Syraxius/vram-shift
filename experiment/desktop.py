"""Windows desktop resource accounting and process-local policy recovery."""
import ctypes
from dataclasses import dataclass
import subprocess
import time

MIB = 1 << 20
STAGING = 32
CONTEXT = 512
MAX_WORKERS = 32


@dataclass(frozen=True)
class Capacity:
    total: int
    free: int
    commit: int
    available: int
    physical: int


def measure():
    import psutil
    row = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=memory.total,memory.free",
                                   "--format=csv,noheader,nounits"], text=True, timeout=8)
    total, free = map(int, row.strip().split(","))
    if not 0 <= free <= total:
        raise ValueError("Invalid device counters")

    class Info(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong)] + [(name, ctypes.c_size_t) for name in
            "used limit peak physical available cache kernel paged nonpaged page".split()] + [
                (name, ctypes.c_ulong) for name in ("handles", "processes", "threads")]
    info = Info()
    if not ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError()
    ram = psutil.virtual_memory()
    return Capacity(total, free, (info.limit - info.used) * info.page // MIB,
                    ram.available // MIB, ram.total // MIB)


@dataclass(frozen=True)
class Reservation:
    cap: int
    pins: int


class CapacityError(RuntimeError):
    """No charges were made. Retry only when physical capacity may change."""


class Budget:
    def __init__(self, policy, sample=measure):
        self.policy, self.sample = policy, sample
        self.rows = {}

    def keep(self, owner, target, movable):
        """Fit the target's entire budget with an additional 512 MiB pressure buffer."""
        m = self.sample()
        if owner == target or movable <= 0 or m.total < movable:
            return 0
        free = min(m.total - movable, m.free)
        need = self.rows[target].cap + CONTEXT + max(512, m.total // 32) + 512
        reply = self.policy(f"retain {free} {movable} {need}")
        if not reply.isdecimal() or int(reply) > min(movable, max(0, free + movable - need)):
            return 0
        return int(reply)

    def reserve(self, job, reclaim=0, requested=0, pins=0):
        if job in self.rows or len(self.rows) >= MAX_WORKERS:
            raise RuntimeError("Invalid or excessive reservation")
        m = self.sample()
        # Never count a sibling's untracked allocations as reclaimable.
        room = max(0, min(m.total, m.free + reclaim) - CONTEXT - max(512, m.total // 32))
        cap = requested or min(room, 20480)
        if not requested and room < 256:
            raise CapacityError(f"GPU short by {256-room} MiB for minimum automatic budget")
        if cap < 256 or cap > 20480 or (pins is not None and not 0 <= pins <= cap):
            raise ValueError("Use 256–20480 MiB for a sharing budget, with pins no larger than the budget.")
        used = sum(x.cap + STAGING for x in self.rows.values())
        locked = sum(x.pins + STAGING for x in self.rows.values())
        # Conservative even if Windows already charged some of the reservations.
        commit = max(0, m.commit - used - 2048)
        pin_room = max(0, min(m.available - 2048, m.physical // 4) - locked)
        if pins is None:
            # Leave room for another row and its scratch buffers, never overcommit.
            pins = max(0, min(cap, m.physical // 8 - STAGING, pin_room - 2 * STAGING))
        ask = (cap, cap + STAGING, pins + STAGING)
        have = (room, commit, pin_room)
        deficit = self.policy("budget " + " ".join(map(str, have + ask)))
        if deficit != "0":
            reasons = [f"{name} short by {need-left} MiB" for name, need, left in
                       zip(("GPU", "Host commit", "Pinned RAM"), ask, have) if need > left]
            if reasons:
                raise CapacityError(", ".join(reasons))
            raise RuntimeError("Policy refused the reservation")
        self.rows[job] = Reservation(cap, pins)
        return self.rows[job]


def reserve_when_ready(broker, job, budget, pins=0, timeout=8):
    """Wait for asynchronous driver cleanup after a previous trial or app exit."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            broker.reserve(job, budget, pins)
            return
        except CapacityError:
            if time.monotonic() >= deadline:
                raise
        broker.pump(.2)


class Policy:
    """The supervisor alone owns pipes. Replay only acknowledged Lean transitions.

    No worker command is replayed. A new policy process has no handle to a
    worker, and starts at the last fully retired epoch.
    """
    def __init__(self, stack, lean_path, distro=None):
        self.command = (["wsl.exe", "--distribution", distro, "--exec"] if distro else []) + [
            str(lean_path), "--live"]
        self.retired = 0
        self.journal = []
        self.process = None
        self.restarts = 0
        stack.callback(self.close)
        self.start()

    def close(self):
        child, self.process = self.process, None
        if child is None:
            return
        try:
            child.stdin.close()
        except OSError:
            pass
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        child.stdout.close()

    def start(self):
        self.close()
        self.process = subprocess.Popen(self.command + [str(self.retired)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, text=True, encoding="ascii",
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if self.exchange("choose image llm") != "llm":
            raise RuntimeError("Invalid policy executable")
        for command, expected in self.journal:
            if self.exchange(command) != expected:
                raise RuntimeError("Policy replay diverged. Submission gate remains closed.")

    def exchange(self, cmd):
        self.process.stdin.write(cmd + "\n")
        self.process.stdin.flush()
        reply = self.process.stdout.readline(128)
        if not reply.endswith("\n"):
            raise BrokenPipeError("Incomplete policy response")
        return reply.strip()

    def __call__(self, cmd):
        try:
            reply = self.exchange(cmd)
        except OSError:
            self.start()
            self.restarts += 1
            reply = self.exchange(cmd)
        action = cmd.split()[0]
        if reply == "ok" and action in ("parked", "departed", "rollback"):
            self.retired = int(cmd.split()[-1])
            self.journal.clear()
        elif reply != "denied" and action in ("claim", "restored", "pause", "drained", "copied"):
            self.journal.append((cmd, reply))
        return reply
