"""Time four local coding requests. No agent account, network service or user workspace."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time

from auto_inference import serve
from auto_servers import request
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


UNEVEN = (64, 256, 96, 160)


def prompt(index, wave, uneven=False):
    trace = ""
    if uneven:
        calls = [f'queue.submit("project_{i % 6}", {1 + (i * 13 + wave) % 37})' for i in range(48)]
        trace = "\n".join(["\n# Example workload", "queue = WorkQueue()", *calls, "queue.start(12)\n"])
    return ("You are one of four engineers working on a local scheduler. "
            "Work independently on your assigned task. Return only your work product.\n"
            f"File queue_{wave}.py\n{SOURCE}{trace}\nAssignment: {TASKS[index]}\nAnswer:\n")


def burst(ports, wave, serial, slots, request=measure, *, uneven=False):
    # Time from one common release instant to each streamed output and completion.
    zero = []
    jobs = len(TASKS)
    barrier = None if serial else threading.Barrier(jobs, action=lambda: zero.append(time.perf_counter()))

    def task(index):
        who = index % len(ports)
        text = prompt(index, wave, uneven)
        count = UNEVEN[index] if uneven else 128
        if barrier:
            barrier.wait(timeout=10)
        offset = (time.perf_counter() - zero[0]) * 1000
        reply = request(ports[who], text, count, slot=(index // len(ports)) % slots)
        if uneven:
            # measure() rejects streams missing even one token.
            reply["generated"] = count
        return dict(server=who, task=index, offset=round(offset, 3), **reply)

    if serial:
        zero.append(time.perf_counter())
        rows = [task(i) for i in range(jobs)]
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            rows = list(pool.map(task, range(jobs)))
    return rows


def model_digest(path, expected):
    # Fingerprint before timing. A launcher pointing at a different GGUF
    # must fail before creating a single CUDA process.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 << 20), b""):
            digest.update(block)
    sha = digest.hexdigest()
    if expected and sha != expected.lower():
        raise ValueError("Model file differs from the requested benchmark")
    return sha


def server_options(cfg, slots):
    context = cfg.context_pool or 2048 * slots
    extra = []
    if cfg.shared_kv:
        if not cfg.context_pool:
            raise ValueError("Set an explicit total context pool for shared KV")
        extra.extend(["--kv-unified", "--kv-unified-per-slot", str(context)])
    if cfg.context_pool:
        extra.extend(["-fa", "on", "--cache-ram", "0", "--no-ui"])
    if cfg.mmproj:
        extra.extend(["--mmproj", str(cfg.mmproj), "--image-max-tokens", "4096"])
    if cfg.lora:
        extra.extend(["--lora", str(cfg.lora)])
    return context, extra


def verify_context(props, slots, window):
    if props["total_slots"] != slots or props["default_generation_settings"]["n_ctx"] != window:
        raise RuntimeError("Server reported different slot or context limits")


def crossover(ports, root, clients, slots, uneven, order, states):
    # Keep both servers alive, prime both, then alternate treatments.
    # Each pair of consecutive bursts receives identical prompts.
    prime = [measure(port, "Write a function to reverse an array.", 32, slot=0) for port in ports]
    history = [states()]
    direct = not history[0]
    batches = []
    waits = []
    for wave, arm in enumerate(order, 1):
        time.sleep(.25)
        code = f"{wave}{arm}"
        if not direct:
            (root/"graph-trial").write_text(code, encoding="ascii")
        batches.append(burst(ports, (wave-1)//2, False, slots, uneven=uneven))
        history.append(states())
        waits.append([] if direct else [parse_waits(log.read_bytes(), code) for _, _, log in clients])
    return dict(order=order, prime=prime, history=history, batches=batches, waits=waits)


def parse_waits(log, code):
    marks = [int(n) for n in re.findall(b"VSPACING " + code.encode("ascii") + rb" (\d+)", log)]
    if (not marks or marks[0] != 0 or any(not 1 <= n <= 64 for n in marks[1:])
            or (code[1] == "A" and len(marks) != 1)):
        raise RuntimeError("Missing phase acknowledgement or invalid wait")
    return marks[1:]


def run(cfg, folder):
    model = model_digest(cfg.model, cfg.expect_model)
    binary = model_digest(cfg.server, None)
    env, root = environment(cfg.library, folder)
    clients, ports, warmups = [], [], []
    slots = 1 if cfg.single_slot else len(TASKS) // cfg.servers
    context, extra = server_options(cfg, slots)
    window = context if cfg.shared_kv else context // slots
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
            serve(cfg, env, folder, clients, context=context, slots=slots, extra=extra)
            if cfg.context_pool or cfg.repeat_first:
                verify_context(request(clients[-1][1] + "/props"), slots, window)
            port = int(clients[-1][1].rsplit(":", 1)[1])
            ports.append(port)
            warmups.append(measure(port, "Write one short Python function.\ndef clamp(x, lo, hi):\n", 32, slot=0))
        launch_ms = round(1000 * (time.perf_counter() - start), 3)
        if cfg.delay_ms:
            time.sleep(cfg.delay_ms / 1000)
        if cfg.crossover:
            result = crossover(ports, root, clients, slots, cfg.uneven, cfg.crossover, states)
        else:
            history = [states()]
            batches = []
            waves = [0] * cfg.repeat_first if cfg.repeat_first else range(2)
            for wave in waves:
                batches.append(burst(ports, wave, cfg.serial, slots, uneven=cfg.uneven))
                history.append(states())
            result = dict(history=history, batches=batches)
            if cfg.repeat_first:
                result["repeated_wave"] = 0
        if any(p.poll() is not None for p, _, _ in clients):
            raise RuntimeError("A server exited during the burst")
        return dict(library=profile, model_sha256=model, server_sha256=binary, slots=slots,
                    servers=len(ports), serial=cfg.serial, context_pool=context, slot_context=window,
                    shared_kv=cfg.shared_kv, projector=bool(cfg.mmproj), adapter=bool(cfg.lora),
                    launch_ms=launch_ms, delay_ms=cfg.delay_ms,
                    warmups=warmups, **result)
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
    parser.add_argument("--expect-model", help="Require this GGUF SHA-256 before starting the server")
    parser.add_argument("--servers", type=int, choices=(1, 2), required=True)
    parser.add_argument("--context-pool", type=int, help="Explicit total context, flash attention, no CPU prompt cache")
    parser.add_argument("--shared-kv", action="store_true", help="Allow each slot to use the full shared pool")
    parser.add_argument("--mmproj", type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--lora", type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--serial", action="store_true")
    parser.add_argument("--uneven", action="store_true",
                        help="Include a longer queue log with 64, 256, 96 and 160 token replies")
    parser.add_argument("--single-slot", action="store_true")
    parser.add_argument("--delay-ms", type=int, default=400, choices=(0, 400))
    sample = parser.add_mutually_exclusive_group()
    sample.add_argument("--repeat-first", type=int, metavar="N",
                        help="Repeat the same group N times to measure output variation")
    sample.add_argument("--crossover", choices=("ABBABAAB", "BAABABBA"),
                        help="Alternate control A and graph pacing B, or repeat the inputs twice with --native")
    args = parser.parse_args()
    if args.repeat_first is not None and not 1 <= args.repeat_first <= 64:
        parser.error("The repetition count must be between 1 and 64")
    if args.crossover and (args.servers != 2 or args.serial):
        parser.error("Crossover requires two concurrent servers")
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(args, Path(tmp))))
