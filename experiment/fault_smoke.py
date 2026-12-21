"""Windows hardware tests. Terminate only disposable subprocesses owned by this test."""
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import psutil

from controller import Controller
from desktop import CapacityError, Policy
from kit import LEAN, hardware, package_check, worker
from live import Agent
from residency import Broker, WorkerExit, require


def launch(stack, job, broker, folder, size=256, pins=0):
    broker.reserve(job, size, pins)
    agent = Agent(stack, job, [sys.executable, "-B", Path(__file__).resolve(), job, folder, size], broker,
                  target=sys.executable, inference_cwd=folder, log_dir=folder)
    broker.wait((folder / (job + "-ready")).exists, 30)
    return agent


def read(folder, job, broker, index=0):
    marker = folder / f"{job}-{index}"
    marker.touch()
    broker.wait(marker.with_suffix(".pass").exists, 30)
    broker.clients[job].alive()
    require(broker.owner == job, "Survivor bypassed the gate")


def fault(phase):
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        broker = Broker(Policy(stack, LEAN), inference=True, desktop=True)
        if phase == "refusal":
            # On the 128 GiB host, 2 x 18 GiB exceeds the pinned allowance.
            # Only the tiny worker allocates any of the reserved space.
            original = launch(stack, "llm", broker, folder, 18432, 18432)
            try:
                broker.reserve("image", 18432, 18432)
            except CapacityError as exc:
                require("Pinned RAM" in str(exc), "Unexpected refusal")
            else:
                raise RuntimeError("Expected a real capacity refusal on this host")
            require(list(broker.budget.rows) == ["llm"], "Leaked reservation")
            read(folder, "llm", broker)
            original.alive()
            return
        broker.test_pressure = phase == "pressure"
        launch(stack, "llm", broker, folder)
        broker.test_pressure = False
        launch(stack, "image", broker, folder)
        require(broker.owner == "image" and "llm" in broker.snapshots, "Missing parked survivor")
        if phase == "pressure":
            read(folder, "llm", broker)
            require(broker.retries == 1 and broker.restores == 1, "Failed to retry once")
            return

        victim = "llm" if phase in ("Restoring", "Opening") else "image"
        survivor = "image" if victim == "llm" else "llm"
        def interrupt():
            if broker.phase == phase:
                require(broker.owner == victim, "Wrong process")
                client = broker.clients[victim]
                client.proc.kill()
                client.proc.wait(timeout=10)
        broker.changed = interrupt
        try:
            read(folder, "llm", broker)
        except WorkerExit as exc:
            require(exc.job == victim, "Lost the wrong worker")
            require(broker.policy("claim video") == "denied", "Premature grant")
            broker.changed = None
            broker.unregister(victim, broker.clients[victim])
        else:
            raise RuntimeError("Expected a worker exit")
        require(victim not in broker.snapshots and victim not in broker.budget.rows,
                "Retired state survived the process")
        read(folder, survivor, broker)
        require(broker.restores == 1, "Survivor was not restored exactly once")


def recovery():
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        controller = Controller(stack, LEAN)
        broker = Broker(controller, inference=True, desktop=True)
        workers = [launch(stack, job, broker, folder) for job in ("llm", "image")]
        phases = {"Draining", "Saving", "Parking", "Restoring", "Opening"}
        def crash():
            if broker.phase in phases:
                phases.remove(broker.phase)
                controller.process.kill()
                controller.process.wait(timeout=5)
        broker.changed = crash
        read(folder, "llm", broker)
        broker.changed = None
        read(folder, "image", broker)
        for client in workers:
            client.alive()
        require(not phases and controller.restarts == 5 and broker.restores == 2,
                "Expected one recovery per phase and one restore per worker")


def incremental():
    with ExitStack() as stack:
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        broker = Broker(Controller(stack, LEAN), inference=True, desktop=True)
        broker.partial = True
        launch(stack, "llm", broker, folder)
        launch(stack, "image", broker, folder)
        require(broker.last_park["llm"].charge == 0 and
                broker.last_park["llm"].tracked == 8 << 20, "Expected resident allocation")
        broker.partial = False
        for index in range(3):
            for job in ("llm", "image"):
                read(folder, job, broker, index)
        copies = [item["mib"] for item in broker.transfers if item["kind"] == "copied"]
        # First read uses the conservative per-thread hook. Second read is read-only.
        require(copies == [8, 8, 8, 0, 0, 8], f"Unexpected dirty bytes {copies}")


def supervisor(folder):
    with ExitStack() as stack:
        broker = Broker(Policy(stack, LEAN), inference=True, desktop=True)
        clients = [launch(stack, job, broker, folder) for job in ("llm", "image")]
        (folder / "pids").write_text(json.dumps([a.proc.pid for a in clients]))
        (folder / "both").touch()
        time.sleep(45)


def loss():
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        child = subprocess.Popen([sys.executable, "-B", Path(__file__).resolve(), "controller", name])
        try:
            deadline = time.monotonic() + 30
            while not (folder / "both").exists():
                require(child.poll() is None and time.monotonic() < deadline, "Lost supervisor fixture")
                time.sleep(.1)
            workers = [psutil.Process(pid) for pid in json.loads((folder / "pids").read_bytes())]
            require(len(workers) == 2 and all(w.ppid() == child.pid for w in workers), "Wrong children")
        finally:
            child.kill()
            child.wait(timeout=10)
        for w in workers:
            require(w.wait(timeout=15) in (None, 71), "Unexpected worker failure")
        require(not any(w.is_running() for w in workers), "Orphaned CUDA worker")


if __name__ == "__main__":
    if len(sys.argv) in (3, 4):
        job, folder = sys.argv[1], Path(sys.argv[2])
        if job == "controller":
            supervisor(folder)
        else:
            worker(folder, job, 3, int(sys.argv[3]))
    else:
        print(package_check(), hardware())
        for phase in ("refusal", "pressure", "Draining", "Saving", "Parking", "Restoring", "Opening"):
            fault(phase)
            print("PASS", phase)
        recovery()
        print("PASS controller restart at five transition stages")
        incremental()
        print("PASS retention, invalidation and read-only reuse")
        loss()
        print("PASS guardian loss closes both workers (work is lost)")
