"""Controlled Windows-only experiment. Submit one identical job per fresh server."""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

from inference import (BUILD, PROJECT, PROMPTS, REVIEW, TRIAL, Comfy,
                      Muse, check_files, desktop_slot, gpu_check, run)
from scene_plan import plan
from interrupt_evidence import diff_rgba, sampler_step, validate
from live import policy_process
from residency import Broker, require


class Timeline:
    def __init__(self):
        self.start = time.monotonic_ns()
        self.events = []

    def now(self):
        return (time.monotonic_ns() - self.start) // 1000 / 1000

    def mark(self, event, **fields):
        self.events.append(dict(event=event, ms=self.now(), **fields))


class ObservedBroker(Broker):
    """Observe the existing Lean scheduler. Never inject requests or force a grant."""
    def __init__(self, policy, timeline, desktop=False):
        super().__init__(policy, inference=True, desktop=desktop)
        self.timeline = timeline

    def notice(self, job, line):
        super().notice(job, line)
        if line == "need":
            self.timeline.mark(line, job=job, epoch=self.epoch)

    def command(self, action, expected):
        begin = self.timeline.now()
        result = super().command(action, expected)
        if action != "status":
            self.timeline.mark(result.kind, job=self.owner, begin_ms=begin, **vars(result))
        return result

    def park(self):
        old = self.owner
        parked = super().park()
        if parked and old in ("image", "video"):
            q = self.clients[old].api("/queue")
            self.timeline.mark("queue_check", job=old, running=[row[1] for row in q["queue_running"]],
                               pending=[row[1] for row in q["queue_pending"]])
        return parked


def interrupt(muse, timeline):
    timeline.mark("request")
    print("Requesting Glimmer inference at step 2", flush=True)
    _, tokens, count = muse.infer("A red teapot sat beside an ivory cup. Through the window,")
    timeline.mark("response", tokens=count, token_ids=tokens)
    print(f"Glimmer completed {count} tokens", flush=True)


async def observe(comfy, graph, timeline, muse):
    import aiohttp
    sid = uuid4().hex
    base = f"http://127.0.0.1:{comfy.port}"
    async with aiohttp.ClientSession() as client, client.ws_connect(base + "/ws?clientId=" + sid) as ws:
        hello = await ws.receive_json(timeout=10)
        require(hello["data"]["sid"] == sid, "wrong ComfyUI session")
        begin = timeline.now()
        reply = await asyncio.to_thread(comfy.api, "/prompt", {"prompt": graph, "client_id": sid})
        pid = reply["prompt_id"]
        timeline.mark("submitted", prompt_id=pid, begin_ms=begin)
        print("Submitted", pid, flush=True)
        inference = None
        while True:
            msg = await ws.receive_json(timeout=180)
            if msg.get("data", {}).get("prompt_id") != pid:
                continue
            event = msg["type"]
            if event in ("execution_error", "execution_interrupted"):
                raise RuntimeError(f"{pid} {event}")
            if event in ("execution_start", "execution_success"):
                timeline.mark(event, prompt_id=pid)
                if event == "execution_success":
                    break
            step = sampler_step(msg, pid, 8)
            if step is not None:
                timeline.mark("step", value=step, prompt_id=pid)
                print(f"Step {step}/8", flush=True)
                if step == 2 and muse is not None and inference is None:
                    inference = asyncio.create_task(asyncio.to_thread(interrupt, muse, timeline))
        if inference is not None:
            await inference
    return pid


def render(comfy, graph, timeline, muse):
    from PIL import Image
    pid = asyncio.run(observe(comfy, graph, timeline, muse))
    path = comfy.receive(pid, graph)
    require(list(comfy.api("/history")) == [pid], "expected exactly one completed job")
    q = comfy.api("/queue")
    require(not q["queue_running"] and not q["queue_pending"], "queue still busy")
    with Image.open(path) as img:
        require(img.mode == "RGBA", "unexpected render mode")
        pixels = img.tobytes()
    return dict(prompt_id=pid, image=path.name, sha256=sha256(path.read_bytes()).hexdigest(),
                rgba_sha256=sha256(pixels).hexdigest()), pixels


def trial(graph, lean=None, distro=None):
    timeline = Timeline()
    broker = muse = None
    with ExitStack() as stack:
        if lean:
            broker = ObservedBroker(policy_process(stack, lean, distro), timeline)
            muse = Muse(stack, broker)
            run(broker, muse.ready)
            run(broker, muse.infer, "The sky at dawn is")
            require(broker.owner == "llm", "missing warmup residency")
        comfy = Comfy(stack, broker)
        require(run(broker, comfy.ready) == "cuda", "CUDA required")
        try:
            result, pixels = run(broker, render, comfy, graph, timeline, muse, timeout=600)
        finally:
            trace = BUILD / f"interrupt-{time.time_ns()}.json"
            trace.write_text(json.dumps(timeline.events, indent=2))
        comfy.alive()
        if broker:
            muse.alive()
            require(muse.http("/health")[0] == 200, "Glimmer unavailable after restore")
            result.update(owners=broker.history, restores=broker.restores, bytes_verified=broker.compared)
        result["events"] = sorted(timeline.events, key=lambda e: e["ms"])
        print("Saved", result["image"], flush=True)
        return result, pixels


def recipe():
    prompt_file = PROMPTS / (TRIAL + ".txt")
    graph = plan(PROJECT, prompt_file.read_text(encoding="utf8").strip())
    require(graph == json.loads((REVIEW / (TRIAL + "-plan.json")).read_bytes()), "recipe changed")
    require(graph["14"]["inputs"]["steps"] == 8 and graph["14"]["inputs"]["seed"] == 42,
            "expected original seed and step count")
    return graph


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--lean")
    parser.add_argument("--distro", default="Ubuntu")
    args = parser.parse_args()
    check_files()
    graph = recipe()
    if not args.execute:
        print("PASS offline comparison preflight")
        return
    require(args.lean, "compiled Lean policy required")
    require(Path(sys.executable) == Path(sys._base_executable), "launch the base interpreter directly")
    # Keep previous runs and logs intact. The two independent queues use the same recipe.
    tag = time.strftime("%Y%m%d-%H%M%S")
    output = REVIEW / f"{TRIAL}-interrupt-{tag}.json"
    require(not output.exists(), "report already present")
    for name in ("image-base", "image-managed", "llm-managed"):
        log = BUILD / f"inference-{name}.log"
        if log.exists():
            log.rename(BUILD / f"inference-{name}-before-{tag}.log")
    report = {}
    with desktop_slot():
        print("Solo ComfyUI baseline", flush=True)
        report["solo"], control = trial(graph)
        (BUILD / f"solo-{tag}.json").write_text(json.dumps(report["solo"], indent=2))
        validate(report["solo"], managed=False)
        gpu_check()
        print("Managed ComfyUI with higher-priority Muse Glimmer", flush=True)
        report["managed"], resumed = trial(graph, args.lean, args.distro)
    report["comparison"] = diff_rgba(control, resumed)
    with output.open("x", encoding="utf8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    print("Report", output.name, report["comparison"], flush=True)
    validate(report["managed"], managed=True)
    require(report["solo"]["prompt_id"] != report["managed"]["prompt_id"], "reused prompt")
    require(report["comparison"]["changed_pixels"] == 0, "decoded images differ")
    print("PASS one mid-sampling switch and return, identical RGBA pixels")


if __name__ == "__main__":
    main()
