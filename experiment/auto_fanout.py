"""Time four local coding requests. No agent account, network service or user workspace."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time

from auto_inference import serve
from auto_performance import environment, read_status
from oversize_probe import measure


SOURCE = """class WorkQueue:
    def __init__(self):
        self.ready = []
        self.running = {}
        self.next_id = 0

    def submit(self, project, weight):
        self.next_id += 1
        self.ready.append((self.next_id, project, weight))
        return self.next_id

    def start(self, remaining):
        self.ready.sort(key=lambda row: row[2], reverse=True)
        if not self.ready or self.ready[0][2] > remaining:
            return None
        task = self.ready.pop(0)
        self.running[task[0]] = task
        return task

    def finish(self, task_id):
        return self.running.pop(task_id)
"""

TASKS = (
    "Review start for stalls. Give a minimal failing sequence with concrete weights.",
    "Write a replacement start method that picks the heaviest job that fits, preserving FIFO ties.",
    "Write two pytest tests for a too-large first job and for equal weights. Use only the public API.",
    "Document the public API with a short worked example and explain how to handle unknown task ids.",
)


def prompt(index, wave):
    return ("You are one of four engineers working on a local scheduler. "
            "Work independently on your assigned task. Return only your work product.\n"
            f"File queue_{wave}.py\n{SOURCE}\nAssignment: {TASKS[index]}\nAnswer:\n")


def burst(ports, wave, serial, slots, request=measure):
    # Time from one common release instant to each streamed output and completion.
    zero = []
    jobs = len(TASKS)
    barrier = None if serial else threading.Barrier(jobs, action=lambda: zero.append(time.perf_counter()))

    def task(index):
        who = index % len(ports)
        text = prompt(index, wave)
        if barrier:
            barrier.wait(timeout=10)
        offset = (time.perf_counter() - zero[0]) * 1000
        reply = request(ports[who], text, 128, slot=(index // len(ports)) % slots)
        return dict(server=who, task=index, offset=round(offset, 3), **reply)

    if serial:
        zero.append(time.perf_counter())
        rows = [task(i) for i in range(jobs)]
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(task, range(jobs)))
    return rows


def run(cfg, folder):
    env, root = environment(cfg.library, folder)
    clients, ports, warmups = [], [], []
    slots = 1 if cfg.single_slot else len(TASKS) // cfg.servers
    profile = hashlib.sha256(cfg.library.read_bytes()).hexdigest() if cfg.library else "native"

    def states():
        if not cfg.library:
            return []
        result = []
        for proc, _, _ in clients:
            row = read_status(root, proc)
            if len(row) != 5 or row[0] not in ("active", "parked"):
                raise RuntimeError("Could not verify CUDA process state")
            result.append([row[0], int(row[2])])
        return result

    try:
        start = time.perf_counter()
        for i in range(cfg.servers):
            serve(cfg, env, folder, clients, context=2048 * slots, slots=slots)
            port = int(clients[-1][1].rsplit(":", 1)[1])
            ports.append(port)
            warmups.append(measure(port, "Write one short Python function.\ndef clamp(x, lo, hi):\n", 32, slot=0))
        launch_ms = round(1000 * (time.perf_counter() - start), 3)
        if cfg.delay_ms:
            time.sleep(cfg.delay_ms / 1000)
        history = [states()]
        batches = []
        for wave in range(2):
            batches.append(burst(ports, wave, cfg.serial, slots))
            history.append(states())
        if any(p.poll() is not None for p, _, _ in clients):
            raise RuntimeError("A server exited during the burst")
        return dict(library=profile, slots=slots, servers=len(ports), serial=cfg.serial,
                    launch_ms=launch_ms, delay_ms=cfg.delay_ms, history=history,
                    warmups=warmups, batches=batches)
    finally:
        for p, _, _ in reversed(clients):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--native", action="store_true")
    mode.add_argument("--library", type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--servers", type=int, choices=(1, 2), required=True)
    parser.add_argument("--serial", action="store_true")
    parser.add_argument("--single-slot", action="store_true")
    parser.add_argument("--delay-ms", type=int, default=400, choices=(0, 400))
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(parser.parse_args(), Path(tmp))))
