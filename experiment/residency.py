"""One slot, serialized by the compiled Lean broker. No application traffic here."""
from dataclasses import dataclass
import queue
import threading
import time

LIMIT = 96 << 20
INFERENCE_LIMIT = 20 << 30


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


@dataclass(frozen=True)
class Report:
    kind: str
    epoch: int
    blocks: int
    saved_bytes: int
    charge: int
    submissions: int
    queries: int
    age_ms: int
    graphs: int
    tracked: int = 0
    pinned: int = 0
    copied: int = 0

    @classmethod
    def parse(cls, line, expected, epoch, limit=LIMIT):
        fields = line.split()
        require(len(fields) in (9, 11, 12) and fields[0] == expected
                and all(v.isascii() and v.isdigit() and len(v) <= 20 and int(v) < 2**64
                        for v in fields[1:]), f"invalid {expected} event {line!r}")
        r = cls(fields[0], *map(int, fields[1:]))
        require(r.epoch == epoch and r.blocks <= (4096 if limit > LIMIT else 256)
                and r.blocks <= r.saved_bytes <= r.charge <= limit
                and (r.blocks > 0 or r.charge == 0), f"invalid counters {r}")
        if len(fields) >= 11:
            require(r.copied <= r.saved_bytes and (not r.copied or expected == "copied"), "invalid transfer size")
            require(r.charge <= r.tracked <= limit and r.pinned <= r.tracked, "invalid retained memory")
        return r

    @property
    def layout(self):
        return self.blocks, self.saved_bytes, self.charge


class WorkerExit(RuntimeError):
    def __init__(self, job, message):
        self.job = job
        super().__init__(f"{job} {message}")


class Broker:
    def __init__(self, policy, *, inference=False, desktop=False):
        self.limit = INFERENCE_LIMIT if inference else LIMIT
        self.transition_timeout = 180 if inference else 20
        self.test_pressure = False
        self.policy = policy
        self.events = queue.Queue()
        self.clients = {}
        self.classes = {}
        self.pending = set()
        self.ready = set()
        self.late_exits = set()
        self.snapshots = {}
        self.owner = None
        self.epoch = 0
        self.retries = 0
        self.restores = 0
        self.compared = 0
        self.history = []
        self.last_park = {}
        self.budget = None
        if desktop:
            from desktop import Budget
            self.budget = Budget(policy)
        self.waiting = {}
        self.backoff = {}
        self.reports = {}
        self.active_since = 0
        self.phase = "Idle"
        self.progress = time.monotonic()
        self.max_wait = 0
        self.changed = None
        self.transfers = []
        self.partial = False
        self.keep_mib = 0

    def stage(self, phase):
        self.phase, self.progress = phase, time.monotonic()
        if self.changed:
            self.changed()

    def decide(self, idle=0):
        now = time.monotonic()
        order = [j for j in self.waiting if j in self.pending and now >= self.backoff.get(j, 0)]
        if not order:
            return None
        rank = {"llm": 3, "image": 2, "video": 1}[self.priority(self.owner)] if self.owner else 0
        ages = " ".join(f"{self.priority(j)}/{int(1000*(now-self.waiting[j]))}" for j in order)
        index = int(self.policy(f"pick {rank} {int(1000*(now-self.active_since))} {idle} {ages}"))
        require(0 <= index <= len(order), "invalid policy selection")
        return order[index - 1] if index else None

    def reserve(self, job, requested, pins):
        report = self.command("status", "status") if self.owner else None
        require(not report or report.kind != "blocked", "Current worker uses an unsupported CUDA path. Stop it when idle.")
        reclaim = (report.charge >> 20) if report else 0
        self.budget.reserve(job, reclaim, requested, pins)


    def register(self, job, client):
        require(self.priority(job) in ("image", "llm", "video") and job not in self.clients, "invalid identity")
        self.clients[job] = client

        def read():
            try:
                for raw in iter(client.reader.readline, b""):
                    require(len(raw) <= 256 and raw.endswith(b"\n"), "broken event")
                    self.events.put((job, raw.decode("ascii").strip(), client))
            finally:
                self.events.put((job, "disconnected", client))
        threading.Thread(target=read, daemon=True).start()

    def priority(self, job):
        return self.classes.get(job, job)

    def candidates(self, jobs):
        # A single class can contain many rows. Choose its least recently served
        # requester. Lean selects the class and authenticates the unique epoch.
        ordered = dict.fromkeys(sorted(jobs))
        for job in self.history:
            if job in ordered:
                del ordered[job]
                ordered[job] = None
        result = {}
        for job in ordered:
            result.setdefault(self.priority(job), job)
        return result

    def unregister(self, job, client):
        require(self.clients.get(job) is client and client.proc.poll() is not None,
                "retirement requires the original child's confirmed exit")
        if self.owner == job:
            self.ack("departed")
            self.owner = None
        del self.clients[job]
        for table in (self.snapshots, self.last_park, self.classes, self.waiting, self.backoff, self.reports):
            table.pop(job, None)
        if self.budget and job in self.history:
            self.history.remove(job)
        self.late_exits.discard(job)
        if self.budget:
            self.budget.rows.pop(job, None)
        self.ready.discard(job)
        self.pending.discard(job)

    def receive(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            job, line, *source = self.events.get(timeout=max(0, deadline - time.monotonic()))
            if source and self.clients.get(job) is not source[0]:
                continue  # Late EOF or demand from an older instance.
            return job, line

    def notice(self, job, line):
        if line == "disconnected" or line.startswith("fault "):
            raise WorkerExit(job, line)
        if line == "ready" and job not in self.ready:
            self.ready.add(job)
        elif line == "need" and job in self.ready:
            self.pending.add(job)
            self.waiting.setdefault(job, time.monotonic())
        else:
            raise RuntimeError(f"{job} unexpected control event {line!r}")

    def command(self, action, expected):
        started = time.monotonic()
        worker = self.clients[self.owner]
        limit = self.budget.rows[self.owner].cap << 20 if self.budget else self.limit
        if action != "status":
            self.stage({"pause":"Draining", "copy":"Saving", "unmap":"Parking",
                        "restore":"Restoring", "open":"Opening"}[action])
        if hasattr(self.policy, "authorize"):
            self.policy.authorize(action, self.priority(self.owner), self.epoch)
        try:
            extra = f" {self.keep_mib}" if action == "pause" and self.keep_mib else ""
            if action == "pause":
                self.keep_mib = 0
            worker.writer.write(f"{action} {self.epoch}{extra}\n".encode("ascii"))
            worker.writer.flush()
        except OSError as exc:
            raise WorkerExit(self.owner, "control pipe closed") from exc
        deadline = time.monotonic() + self.transition_timeout
        while True:
            try:
                job, event = self.receive(max(0, deadline - time.monotonic()))
            except queue.Empty:
                if self.budget:
                    raise WorkerExit(self.owner, f"timeout waiting for {expected}") from None
                raise TimeoutError(f"{self.owner} waiting for {expected}") from None
            if job == self.owner:
                kind = event.split(" ", 1)[0]
                if kind == expected or (action, kind) in (("restore", "pressure"), ("pause", "busy"),
                                                          ("pause", "blocked"), ("status", "blocked")):
                    try:
                        result = Report.parse(event, kind, self.epoch, limit)
                    except RuntimeError as exc:
                        raise WorkerExit(job, f"invalid {kind} counters") from exc
                    if kind in ("copied", "restored") and result.saved_bytes:
                        ms = max(1, round((time.monotonic()-started)*1000))
                        self.transfers.append(dict(job=job, epoch=self.epoch, kind=kind, ms=ms,
                            mib=(result.copied if kind == "copied" and len(event.split()) == 12
                                 else result.saved_bytes) >> 20, at=time.strftime("%H:%M:%S")))
                        del self.transfers[:-64]
                    self.reports[job] = result
                    return result
            if job != self.owner and (event == "disconnected" or event.startswith("fault ")):
                # Finish the active transaction before handling a sibling exit.
                self.late_exits.add(job)
                self.pending.discard(job)
                continue
            self.notice(job, event)

    def ack(self, event):
        cmd = f"{event} {self.priority(self.owner)} {self.epoch}"
        require(self.policy(cmd) == "ok", f"handoff refused at {cmd}")

    def grant(self, target=None):
        require(self.owner is None and self.pending, "invalid grant")
        if target:
            require(target in self.pending, "stale decision")
        rows = self.candidates([target] if target else self.pending)
        reply = self.policy("claim " + " ".join(sorted(rows))).split()
        require(len(reply) == 2 and reply[0] in rows and reply[1] == str(self.epoch + 1),
                f"invalid grant {reply}")
        self.owner, self.epoch = rows[reply[0]], int(reply[1])
        self.pending.remove(self.owner)
        previous = self.snapshots.get(self.owner, (0, 0, 0))
        deadline = time.monotonic() + 15
        while True:
            restored = self.command("restore", "restored")
            require(restored.layout == previous, "restored layout changed")
            if restored.kind == "restored":
                break
            require(restored.blocks, "empty pressure report")
            if self.budget:
                # Native code rolled back all mappings. Let other rows run
                # while external pressure persists, preserving FIFO age.
                self.ack("rollback")
                self.pending.add(self.owner)
                self.backoff[self.owner] = time.monotonic() + 3
                self.owner = None
                self.retries += 1
                self.stage("Waiting for memory")
                return
            require(time.monotonic() < deadline, "restore pressure timeout")
            self.retries += 1
            print(f"  pressure {self.owner} | retrying grant {self.epoch}", flush=True)
            time.sleep(.1)
        self.ack("restored")
        opened = self.command("open", "opened")
        require(opened.layout == previous, "layout changed before opening")
        if hasattr(self.policy, "opened"):
            self.policy.opened(self.priority(self.owner), self.epoch)
        if restored.blocks:
            self.restores += 1
            self.compared += restored.saved_bytes
        self.active_since = time.monotonic()
        since = self.waiting.pop(self.owner, self.active_since)
        self.max_wait = max(self.max_wait, self.active_since - since)
        self.backoff.pop(self.owner, None)
        if self.budget and self.owner in self.history:
            self.history.remove(self.owner)
        self.history.append(self.owner)
        self.stage("Resident")
        print(f"  grant {self.epoch} {self.owner} | restored {restored.saved_bytes} bytes", flush=True)

    def park(self):
        require(self.owner is not None, "cannot park an empty slot")
        drained = self.command("pause", "drained")
        if drained.kind in ("busy", "blocked"):
            self.waiting.pop(self.owner, None)
            self.pending.discard(self.owner)
            self.stage("Waiting for safe point")
            return None
        self.ack("pause")
        self.ack("drained")
        copied = self.command("copy", "copied")
        require(copied.layout == drained.layout, "layout changed during save")
        self.ack("copied")
        parked = self.command("unmap", "parked")
        require(parked.layout == drained.layout, "layout changed during unmap")
        self.ack("parked")
        self.last_park[self.owner] = parked
        self.snapshots[self.owner] = parked.layout
        print(f"  parked {self.owner} | {parked.blocks} blocks | {parked.charge} bytes unmapped"
              f" | {parked.submissions} submissions | {parked.queries} memory queries | {parked.graphs} graph launches", flush=True)
        self.owner = None
        self.stage("Idle")
        return parked

    def park_ready(self, keep=0, timeout=3):
        """Explicit fixture handoff. The scheduler itself retries on its next tick."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.keep_mib = keep
            parked = self.park()
            if parked:
                return parked
            require(self.reports[self.owner].kind == "busy", "Worker held resident")
            time.sleep(.001)
        raise TimeoutError("Idle worker did not reach a safe point")

    def pump(self, timeout=0.01):
        try:
            if self.late_exits:
                raise WorkerExit(self.late_exits.pop(), "disconnected")
            job, line = self.receive(timeout)
            self.notice(job, line)
            while True:
                self.notice(*self.receive(0))
        except queue.Empty:
            pass
        if not self.pending:
            return
        if self.budget:
            status = self.command("status", "status") if self.owner else None
            if status and status.kind == "blocked":
                if self.phase != "Unsupported CUDA path":
                    self.stage("Unsupported CUDA path")
                return
            target = self.decide(status.age_ms if status else 0)
            if target:
                self.keep_mib = 0
                if (self.partial and status and status.tracked and len(self.clients) == 2
                        and not self.backoff and target in self.budget.rows):
                    self.keep_mib = self.budget.keep(self.owner, target, status.charge >> 20)
                if self.owner and self.park() is None:
                    return
                if target in self.pending:
                    self.grant(target)
            return
        if self.owner is not None:
            # A higher class may interrupt. Lower classes wait for GPU inactivity.
            # This threshold is a lab policy and does not detect request boundaries.
            rows = self.candidates(self.pending | {self.owner})
            best = self.policy("choose " + " ".join(sorted(rows)))
            require(best in rows, "priority query failed")
            if best == self.priority(self.owner) and self.command("status", "status").age_ms < 250:
                return
            if self.park() is None:
                return
        self.grant()

    def wait(self, condition, timeout=90):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= deadline:
                raise TimeoutError("application did not complete")
            self.pump()
