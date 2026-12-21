"""Per-user Linux guardian for direct, dynamically linked loopback servers."""
import contextlib
import ctypes
import fcntl
import hashlib
import http.client
import json
import mmap
import os
from pathlib import Path
import shlex
import signal
import socket
import struct
import subprocess
import sys
import time
import uuid

import psutil
from controller import Controller
from linux_checkpoint import Driver, LOCKED, PARKED, RUNNING, available, gpu
from recipes import binding, config_path, environment, port_of, resolve
from residency import require

ROOT = Path(__file__).resolve().parents[1]
DATA = config_path().parent
STATE = DATA / "live.json"
ADDRESS = "\0nvsb." + str(os.getuid()) + "." + hashlib.sha256(bytes(DATA)).hexdigest()[:16]
RANK = {3: "llm", 2: "image", 1: "video"}


def snapshots():
    if STATE.exists():
        state = json.loads(STATE.read_bytes())
        try:
            if psutil.Process(state["broker"]).create_time() == state["created"]:
                return state
        except psutil.NoSuchProcess:
            pass
    return {"instances": {}, "transfers": []}


def request(command):
    with (DATA / "control.lock").open("a+b") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(390)
            try:
                client.connect(ADDRESS)
            except ConnectionRefusedError:
                require(command["op"] == "start", "Session ended. Refresh and try again.")
                with (DATA / "guardian.log").open("ab") as log:
                    proc = subprocess.Popen([sys.executable, "-EsBu", __file__], stdin=subprocess.DEVNULL,
                                            stdout=log, stderr=log, start_new_session=True)
                for _ in range(100):
                    require(proc.poll() is None, "Cannot start guardian. Check guardian.log.")
                    try:
                        client.connect(ADDRESS)
                        break
                    except ConnectionRefusedError:
                        time.sleep(.05)
                else:
                    raise TimeoutError("Guardian did not start.")
            peer = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            require(peer[1] == os.getuid(), "Guardian belongs to another user")
            client.sendall(json.dumps(command).encode() + b"\n")
            result = json.loads(client.makefile("rb").readline(4096))
            require(not result.get("error"), result.get("error"))


def attach(parent):
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        os._exit(126)


class Engine:
    """The one --serve child of this launch, never a system-wide process search."""
    def __init__(self, parent, folder):
        self.parent = parent
        target = (Path(folder) / "bin/basalt").resolve(strict=True)
        candidates = [child for child in psutil.Process(parent.pid).children()
                      if Path(child.exe()) == target and child.cmdline()[1:2] == ["--serve"]]
        require(len(candidates) == 1, "Expected a single Basalt --serve engine under the selected server")
        self.child, = candidates
        self.pid = self.child.pid

    def poll(self):
        if (self.parent.poll() is not None or not self.child.is_running() or
                self.child.ppid() != self.parent.pid or self.child.status() == psutil.STATUS_ZOMBIE):
            return 1
        return None


class Worker:
    def __init__(self, row):
        self.row, self.port = row, port_of(row)
        self.token = uuid.uuid4().hex
        self.rank = RANK[row["Rank"]]
        self.mode = row["Adapter"]
        self.direct = row.get("Standalone") == "true"
        self.proc = self.engine = self.gate = self.pending = None
        self.phase = "Starting"
        self.env = dict(os.environ, **environment(row))
        self.args = [row["File"], *shlex.split(row["Arguments"])]
        if not self.direct:
            require(self.mode in ("llama", "comfy", "basalt") and self.port,
                    "Use a direct loopback server with --port and a supported Linux integration.")
            require(not self.env.get("LD_PRELOAD") and not self.env.get("CUDA_INJECTION64_PATH"),
                    "Remove other CUDA tools or preload libraries for this test.")
        if self.port:
            with socket.socket() as check:
                check.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                check.bind(("127.0.0.1", self.port))

    def launch(self):
        parent = os.getpid()
        with contextlib.ExitStack() as stack:
            fds = ()
            if not self.direct:
                fd = os.memfd_create("nvsb")
                stack.callback(os.close, fd)
                os.ftruncate(fd, 16)
                self.gate = mmap.mmap(fd, 16)
                self.env.update(LD_PRELOAD=str(ROOT / "build/activity.so"), NVSB_ACTIVITY_FD=str(fd),
                                NVSB_ACTIVITY_PORT=str(self.port))
                fds = (fd,)
            log = stack.enter_context((DATA / (self.row["Id"] + ".log")).open("ab"))
            self.proc = subprocess.Popen(self.args, cwd=self.row["Folder"], env=self.env, pass_fds=fds,
                                         preexec_fn=lambda: attach(parent), stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=log)
        if self.direct:
            self.phase = "Standalone"
            return
        until = time.monotonic() + 300
        while time.monotonic() < until:
            require(self.proc.poll() is None, "Worker exited. Check the application log.")
            proc = psutil.Process(self.proc.pid)
            sockets = proc.net_connections if hasattr(proc, "net_connections") else proc.connections
            if any(c.status == "LISTEN" and c.laddr == ("127.0.0.1", self.port) for c in sockets("tcp")):
                try:
                    info = self.get("/system_stats" if self.mode == "comfy" else "/health")
                    if self.mode == "basalt":
                        require(info.get("service") == "basalt", "Expected the configured Basalt server")
                        if not info.get("loaded"):
                            time.sleep(.3)
                            continue
                        self.engine = Engine(self.proc, self.row["Folder"])
                    else:
                        self.engine = self.proc
                    require(self.gate[8] and self.count, "Server bypassed the receive gate")
                    if self.mode == "comfy":
                        require(any(d["type"] == "cuda" for d in info["devices"]), "Expected CUDA ComfyUI")
                    return
                except (OSError, http.client.HTTPException):
                    pass
            time.sleep(.2)
        raise TimeoutError("Expected a direct IPv4 loopback server")

    def get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        key = self.env.get("BASALT_API_KEY" if self.mode == "basalt" else "LLAMA_API_KEY")
        try:
            conn.request("GET", path, headers={"Authorization": "Bearer " + key} if key else {})
            res = conn.getresponse()
            if res.status != 200:
                raise ConnectionError("Check local server readiness and authentication")
            return json.loads(res.read())
        finally:
            conn.close()

    def idle(self):
        if self.mode == "basalt":
            info = self.get("/status")
            return info.get("busy") is False and info.get("queued") == 0
        if self.mode == "llama":
            slots = self.get("/slots")
            return bool(slots) and all(s["is_processing"] is False for s in slots)
        queue = self.get("/queue")
        return not queue["queue_running"] and not queue["queue_pending"]

    @property
    def count(self):
        return int.from_bytes(self.gate[4:8], "little")

    def close(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=15)
        if isinstance(self.engine, Engine):
            # Basalt binds the engine lifetime to its server. Refuse to retire
            # the lease if an engine is still alive after its parent has gone.
            try:
                self.engine.child.wait(timeout=10)
            except psutil.NoSuchProcess:
                pass
        if self.gate is not None:
            self.gate.close()


class Session:
    def __init__(self, stack):
        self.workers, self.events = {}, []
        self.driver = self.owner = self.policy = None
        self.epoch = 0
        self.stack = stack
        self.created = psutil.Process().create_time()
        self.last_error = ""
        self.retry = 0

    def publish(self):
        rows = {binding(w.row): dict(row=w.row["Id"], pid=w.proc.pid if w.proc else 0, token=w.token,
                                     gpu=w.phase, adapter="standalone" if w.direct else w.mode)
                for w in self.workers.values()}
        temp = STATE.with_suffix(".tmp")
        temp.write_text(json.dumps(dict(broker=os.getpid(), created=self.created, instances=rows,
                                        owner=binding(self.owner.row) if self.owner else None,
                                        transfers=self.events, warning=self.last_error)))
        temp.replace(STATE)

    def ack(self, op, w):
        require(self.policy(f"{op} {w.rank} {self.epoch}") == "ok", "Lease denied at " + op)

    def record(self, w, action, start):
        self.events.append(dict(row=w.row["Id"], action=action, epoch=self.epoch,
                                ms=round((time.monotonic()-start)*1000)))
        del self.events[:-64]

    def park(self):
        w = self.owner
        if not w:
            return
        require(available() > gpu()["vram_mib"] + 2048, "Insufficient RAM for a safe checkpoint")
        self.policy.authorize("pause", w.rank, self.epoch)
        require(w.idle(), "Waiting for an idle server before switching")
        w.baseline = w.count
        w.gate[0:4] = (1).to_bytes(4, "little")
        start = time.monotonic()
        try:
            self.driver.expect(w.engine, RUNNING)
            self.driver.call(w.engine, "Lock")
            try:
                self.driver.expect(w.engine, LOCKED)
                self.driver.call(w.engine, "Checkpoint")
            except Exception:
                self.driver.call(w.engine, "Unlock")
                raise
        except Exception:
            w.gate[0:4] = bytes(4)
            raise
        self.driver.expect(w.engine, PARKED)
        for op in ("pause", "drained", "copied", "parked"):
            self.ack(op, w)
        self.owner, w.phase = None, "Parked"
        self.record(w, "Saved", start)
        self.publish()

    def grant(self, w):
        start = time.monotonic()
        require(self.owner is None, "Another server still owns this lease")
        require(self.policy("claim " + w.rank) == f"{w.rank} {self.epoch+1}", "Unexpected grant")
        self.epoch += 1
        self.policy.authorize("restore", w.rank, self.epoch)
        try:
            if w.proc is None:
                w.launch()
                self.driver.expect(w.engine, RUNNING)
            else:
                self.driver.expect(w.engine, PARKED)
                self.driver.call(w.engine, "Restore")
                self.driver.expect(w.engine, LOCKED)
        except Exception:
            self.ack("rollback", w)
            raise
        self.ack("restored", w)
        self.policy.authorize("open", w.rank, self.epoch)
        if w.phase != "Starting":
            self.driver.call(w.engine, "Unlock")
            self.driver.expect(w.engine, RUNNING)
        require(self.policy(f"admit {w.rank} {self.epoch} 1 {int(bool(w.gate[8]))}") == "ok",
                "Controller did not authorize this worker")
        self.policy.opened(w.rank, self.epoch)
        self.owner, w.pending, self.since = w, None, time.monotonic()
        self.record(w, "Started" if w.phase == "Starting" else "Restored", start)
        w.phase, w.gate[:4] = "Running", bytes(4)
        self.last_error = ""
        self.publish()

    def remove(self, w):
        w.close()
        if self.owner is w:
            self.ack("departed", w)
            self.owner = None
        del self.workers[w.row["Id"]]
        self.publish()

    def command(self, cmd):
        row = cmd["id"]
        if cmd["op"] == "stop":
            w = self.workers.get(row)
            require(w and cmd["token"] == w.token, "Instance changed. Refresh and try again.")
            if self.owner is w:
                require(w.idle(), "App is busy. Stop it when the current job finishes.")
            self.remove(w)
            return
        require(cmd["op"] == "start" and row not in self.workers, "Invalid or duplicate launch")
        w = Worker(resolve(row))
        require(all(binding(x.row) != binding(w.row) for x in self.workers.values()), "Port in use")
        if not w.direct:
            if self.driver is None:
                driver = Driver()
                self.policy = Controller(self.stack, ROOT / "build/vramshift-policy")
                self.driver = driver
            self.park()
        self.workers[row] = w
        try:
            if w.direct:
                w.launch()
            else:
                self.grant(w)
        except Exception:
            self.remove(w)
            raise
        self.publish()

    def tick(self):
        for w in list(self.workers.values()):
            if w.proc.poll() is not None or (w.engine and w.engine.poll() is not None):
                self.remove(w)
        now = time.monotonic()
        if now < self.retry:
            return
        waiting = []
        for w in self.workers.values():
            if w is self.owner or w.direct:
                continue
            if not self.owner or w.count != w.baseline:
                w.pending = w.pending or now
                waiting.append(w)
        if not waiting:
            return
        waiting.sort(key=lambda w: w.pending)
        rank = self.owner.row["Rank"] if self.owner else 0
        elapsed = int(1000*(now-self.since)) if rank else 0
        if rank and elapsed < 350:
            return
        ages = " ".join(f"{w.rank}/{int(1000*(now-w.pending))}" for w in waiting)
        index = int(self.policy(f"pick {rank} {elapsed} 250 {ages}"))
        if index:
            self.park()
            self.grant(waiting[index-1])


def serve():
    os.umask(0o077)
    with contextlib.ExitStack() as stack:
        listener = stack.enter_context(socket.socket(socket.AF_UNIX))
        listener.bind(ADDRESS)
        listener.listen(16)
        listener.settimeout(.08)
        session = Session(stack)
        deadline = time.monotonic() + 20
        try:
            while time.monotonic() < deadline or session.workers:
                try:
                    client, _ = listener.accept()
                except socket.timeout:
                    client = None
                if client:
                    with client:
                        peer = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                        if peer[1] != os.getuid():
                            continue
                        client.settimeout(3)
                        try:
                            session.command(json.loads(client.makefile("rb").readline(1024)))
                            answer = {}
                        except Exception as e:
                            answer = {"error": str(e)[:500]}
                        with contextlib.suppress(OSError):
                            client.sendall(json.dumps(answer).encode() + b"\n")
                    deadline = time.monotonic() + 2
                try:
                    session.tick()
                except Exception as e:
                    session.retry = time.monotonic() + 1
                    session.last_error = str(e)
                    session.publish()
        finally:
            for w in session.workers.values():
                w.close()
            STATE.unlink(missing_ok=True)


if __name__ == "__main__":
    serve()
