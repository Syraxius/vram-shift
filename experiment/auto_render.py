"""Test llama.cpp with ComfyUI running Wan 2.1 or Qwen Image 2.1.

Run with the ComfyUI virtual environment's Python on an idle test card.
Both processes use their normal endpoints. No user login or catalog edits.
"""
import argparse
import asyncio
from contextlib import ExitStack
import hashlib
import io
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import uuid

if os.name == "nt":
    import psutil

import aiohttp
from PIL import Image


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop(p):
    if p.poll() is None:
        if os.name == "nt":
            # The virtual environment's launcher owns the Python interpreter.
            # Only stop descendants of this test's still-live process.
            try:
                for child in psutil.Process(p.pid).children(recursive=True):
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
            except psutil.NoSuchProcess:
                pass
        p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


async def run(args, base, stack, http):
    env = dict(os.environ, XDG_CONFIG_HOME=str(base), PYTHONDONTWRITEBYTECODE="1",
               OMP_NUM_THREADS="3")
    win = os.name == "nt"
    if win:
        env["LOCALAPPDATA"] = str(base)
    env.pop("CUDA_INJECTION64_PATH", None)

    def ctl(*words):
        out = subprocess.check_output([args.controller, "auto", *words], env=env, timeout=15)
        return json.loads(out)["result"]

    if args.native_driver:
        # Keep the CUDA runtime dependencies, remove inherited driver overrides.
        if not win:
            paths = env.get("LD_LIBRARY_PATH", "").split(os.pathsep)
            env["LD_LIBRARY_PATH"] = os.pathsep.join(
                p for p in paths if p and not (Path(p)/"libcuda.so.1").exists())
        gate = "native"
    else:
        launch = ctl("enable", "--session")
        if not win and not launch.get("driver_dir"):
            raise RuntimeError("The kit did not select a live CUDA driver gate")
        if not args.equal_priority:
            ctl("rule", args.server.resolve().name, "high")
        env["CUDA_INJECTION64_PATH"] = launch["library"]
        if not win:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (
                launch["driver_dir"], env.get("LD_LIBRARY_PATH"))))
        gate_path = Path(launch["library"]).resolve(strict=True)
        gate = hashlib.sha256(gate_path.read_bytes()).hexdigest()
    servers = []
    timings = []
    replies = []

    workers = {}

    def cuda_pid(p, *, verify=False):
        if not win:
            return p.pid
        if p.poll() is not None:
            raise RuntimeError("Server exited during the test")
        if not verify and p.pid in workers:
            return workers[p.pid]
        # Never attribute an unrelated Python process to a launcher by name.
        root = psutil.Process(p.pid)
        matches = []
        for process in [root, *root.children(recursive=True)]:
            modules = {Path(m.path) for m in process.memory_maps()}
            if not any(m.name.lower() == "nvcuda.dll" for m in modules):
                continue
            if args.native_driver and (args.native_driver.resolve(strict=True) not in modules
                                       or any(m.name.lower() == "nvsb-apps.dll" for m in modules)):
                raise RuntimeError("Unexpected CUDA driver in direct Windows control")
            if args.controller and verify:
                injected = {m.resolve() for m in modules if m.name.lower() == "nvsb-apps.dll"}
                if injected != {gate_path}:
                    raise RuntimeError("Unexpected CUDA worker in managed Windows trial")
            matches.append(process.pid)
        if len(matches) != 1 or workers.setdefault(p.pid, matches[0]) != matches[0]:
            raise RuntimeError("Missing, replaced or ambiguous GPU worker")
        return matches[0]

    def verify_direct():
        if win:
            for p in servers:
                cuda_pid(p, verify=True)
            return
        if not args.native_driver:
            return
        for p in servers:
            paths = [line.split(maxsplit=5)[-1] for line in
                     Path(f"/proc/{p.pid}/maps").read_text().splitlines()]
            drivers = {Path(name).resolve() for name in paths if Path(name).name.startswith("libcuda.so")}
            if drivers != {args.native_driver.resolve(strict=True)}:
                raise RuntimeError("The direct control did not load just the expected NVIDIA driver")

    def turns():
        if args.native_driver:
            return ()
        rows = {r["pid"]: r for r in ctl("status")["apps"]}
        current = [rows[cuda_pid(p)] for p in servers]
        if any(row["state"] == "resident" for row in current):
            raise RuntimeError("A worker must stay resident. Check CUDA allocator compatibility.")
        return tuple(row["turns"] for row in current)

    async def request(url, data=None):
        async with http.request("GET" if data is None else "POST", url, json=data) as reply:
            reply.raise_for_status()
            return await reply.json()

    async def start(name, health, command):
        port = free_port()
        url = f"http://127.0.0.1:{port}"
        stream = stack.enter_context((base/f"{name}.log").open("wb"))
        cwd = None
        if args.probe_wan and name == "comfy":
            # Observe only the uninterrupted control in a disposable process.
            cwd = args.comfy.resolve()
            command = [command[0], Path(__file__).resolve().with_name("batch_trace.py"),
                       base/"batches.jsonl", args.probe_mode, *command[2:]]
        p = subprocess.Popen([*command, "--port", str(port)], stdin=subprocess.DEVNULL,
                             stdout=stream, stderr=stream, env=env, cwd=cwd)
        stack.callback(stop, p)
        servers.append(p)
        for _ in range(480):
            if p.poll() is not None:
                raise RuntimeError(f"{name} exited with {p.returncode}")
            try:
                await request(url+health)
                print(name, p.pid, "ready", flush=True)
                return url
            except aiohttp.ClientError:
                await asyncio.sleep(.25)
        raise TimeoutError(f"{name} did not start")

    slots = 4 if args.agents in ("serial", "parallel") else 1
    window = args.slot_context
    llm = await start("llama", "/health", [
        args.server, "-m", args.model, "--host", "127.0.0.1", "-c", str(slots * window),
        "-ngl", "999", "-t", "3", "--parallel", str(slots), "--no-warmup"])

    async def ask():
        start = time.perf_counter()
        data = await request(llm+"/completion", {
            "prompt": "Count from one to ten. One, two,", "n_predict": 16,
            "cache_prompt": False, "seed": 17, "temperature": 0, "return_tokens": True})
        assert data["content"] and data["tokens_predicted"] == 16
        elapsed = round(1000*(time.perf_counter() - start), 2)
        assert len(data["tokens"]) == 16
        digest = hashlib.sha256(json.dumps([data["content"], data["tokens"]]).encode()).hexdigest()
        replies.append(dict(ms=elapsed, digest=digest, tokens=data["tokens_predicted"]))
        return digest

    agents = {}
    if args.agents:
        from auto_fanout import burst, prompt, verify_context
        from oversize_probe import measure

        verify_context(await request(llm+"/props"), slots, window)
        port = int(llm.rsplit(":", 1)[1])

        if args.review_sources:
            from source_review import source_prompt

            question = source_prompt()
            agents["input_sha256"] = hashlib.sha256(question.encode()).hexdigest()
        elif args.agents == "single":
            question = prompt(0, 0)

        async def group():
            if args.agents == "single":
                reply = await asyncio.to_thread(measure, port, question, 128, slot=0, capture_stream=args.qwen_image)
                return [dict(server=0, task=0, offset=0, **reply)]
            return await asyncio.to_thread(burst, [port], 0, args.agents == "serial", slots)

        agents.update(mode=args.agents, slots=slots, slot_context=window, reference=await group())

    answer = await ask()
    extra = ["--offline", "--disable-cuda-malloc"] if win else []
    if args.windows_static:
        # Run both the direct and automatic controls with these same switches.
        extra.extend(["--disable-dynamic-vram", "--disable-async-offload", "--disable-pinned-memory"])
        env["PYTORCH_CUDA_ALLOC_CONF"] = "backend:native"
    comfy = await start("comfy", "/system_stats", [
        sys.executable, args.comfy/"main.py", "--listen", "127.0.0.1",
        "--base-directory", base/"comfy", "--extra-model-paths-config", args.paths.resolve(),
        "--disable-all-custom-nodes", "--preview-method", "none", "--cache-none",
        "--disable-auto-launch", *extra])
    graph = json.loads(args.graph.read_bytes())
    if not win:
        graph["1"]["inputs"]["unet_name"] = "wan2.1_t2v_1.3B_fp16.safetensors"
    if args.qwen_image:
        width, height, length, steps, trigger = 1024, 1024, 1, 8, 2
    else:
        width, height, length, steps = (832, 480, 33, 20) if args.wan_480p else (320, 192, 9, 24)
        graph["9"]["inputs"]["length"] = length
        trigger = 6
    graph["9"]["inputs"].update(width=width, height=height)
    graph["14"]["inputs"]["steps"] = steps

    def write_result(record):
        if args.pressure_mib:
            record["pressure_mib"] = args.pressure_mib
        with args.result.open("x", encoding="utf-8") as stream:
            print(json.dumps(record), file=stream)

    def workflow_failure(failure, interrupt):
        # Keep an explicit failure record. Raw errors may include local model paths.
        if args.native_driver and args.agents and args.result:
            verify_direct()
            message = str(failure.get("exception_message", "")).strip().lower()
            growth = re.fullmatch(r"vram grow failed: ([0-9]{1,20}) bytes", message)
            if growth:
                reason = f"VRAM grow failed: {growth[1]} bytes"
            else:
                reason = next((s for s in ("cuda out of memory", "cuda error: out of memory",
                                           "cublas_status_alloc_failed", "out of memory",
                                           "allocation on device") if s in message), "unknown")
            record = dict(library=gate, agents=agents, failed="live" if interrupt else "reference",
                          node=failure.get("node_type"), error=failure.get("exception_type"),
                          reason=reason)
            write_result(record)
        raise RuntimeError(f"Workflow failed in {failure.get('node_type')}: "
                           f"{failure.get('exception_type')}")

    async def render(interrupt):
        client = uuid.uuid4().hex
        async with http.ws_connect(comfy+"/ws?clientId="+client) as ws:
            step = None
            start = time.perf_counter()
            job = (await request(comfy+"/prompt", {
                "prompt": graph, "client_id": client}))["prompt_id"]
            print("submitted", job, flush=True)
            if interrupt:
                while True:
                    try:
                        msg = await ws.receive(timeout=120)
                    except asyncio.TimeoutError:
                        # Preserve the completed control for diagnosis. Never assign a
                        # time to the unobserved render or report it as an allocation error.
                        if args.result:
                            verify_direct()
                            record = dict(library=gate, failed="live", renders=timings,
                                          reason="progress_timeout", timeout_s=120)
                            write_result(record)
                        raise
                    if msg.type == aiohttp.WSMsgType.BINARY:
                        continue
                    event = msg.json()
                    data = event.get("data", {})
                    if data.get("prompt_id") != job:
                        continue
                    if event["type"] in ("execution_success", "execution_error"):
                        raise RuntimeError("No mid-sampler interruption")
                    if event["type"] == "progress" and data["max"] == steps and data["value"] >= trigger:
                        step = data["value"]
                        if args.qwen_image and step != trigger:
                            raise RuntimeError("Missed the requested image sampling step")
                        before = turns()
                        if args.agents:
                            agents.update(before=before, start_ms=round(1000*(time.perf_counter()-start), 2))
                            rows = await group()
                            agents.update(replies=rows, after=turns(),
                                          ms=round(max(r["offset"]+r["total_ms"] for r in rows), 2))
                        else:
                            assert await ask() == answer
                        active = job not in await request(comfy+"/history/"+job)
                        if args.agents:
                            agents.update(in_progress=active)
                        if not (args.native_driver and args.agents):
                            assert active
                        if args.controller:
                            assert turns()[0] > before[0]
                        print("LLM answered", job, "active", active, "step", step, flush=True)
                        break
            for _ in range(3600 if args.wan_480p else 1200):
                entry = (await request(comfy+"/history/"+job)).get(job)
                if entry:
                    break
                await asyncio.sleep(.2)
            else:
                raise TimeoutError(job)
            if entry["status"]["status_str"] != "success":
                failure = next((data for event, data in entry["status"].get("messages", [])
                                if event == "execution_error"), {})
                workflow_failure(failure, interrupt)
            if interrupt and args.controller:
                assert turns()[1] > before[1]
            elapsed = round(1000*(time.perf_counter() - start), 2)
            hashes = []
            for node in entry["outputs"].values():
                for image in node.get("images", []):
                    params = {key: image[key] for key in ("filename", "subfolder", "type")}
                    async with http.get(comfy+"/view", params=params) as r:
                        r.raise_for_status()
                        with Image.open(io.BytesIO(await r.read())) as frame:
                            assert frame.size == (width, height)
                            hashes.append(hashlib.sha256(frame.convert("RGB").tobytes()).hexdigest())
            assert len(hashes) == length
            digest = hashlib.sha256("".join(hashes).encode()).hexdigest()
            grants = turns()
            timings.append(dict(ms=elapsed, step=step, turns=grants, frames=len(hashes), rgb=digest))
            print("completed", job, "turns", grants, "RGB digest", digest, flush=True)
            return hashes

    reference = await render(False)
    assert await ask() == answer
    if args.probe_wan:
        verify_direct()
        batches = [json.loads(line) for line in (base/"batches.jsonl").read_bytes().splitlines()]
        assert {item["step"] for item in batches} == set(range(1, steps + 1))
        assert all(not item["held_mib"] and item["chunks"] == (1 if item["step"] in args.split_steps else item["natural"])
                   for item in batches)
        write_result(dict(library=gate, frames=len(reference), rgb=timings[0]["rgb"],
                          batches=batches, split_steps=args.split_steps))
        return
    assert await render(True) == reference
    assert await ask() == answer
    assert all(p.poll() is None for p in servers)
    if args.agents == "single":
        assert agents["reference"][0]["digest"] == agents["replies"][0]["digest"]
    verify_direct()
    final = turns()
    print(f"PASS both PIDs retained, all {length} frames and control replies matched", final)
    if args.result:
        record = dict(library=gate, renders=timings, replies=replies, final=final)
        if args.qwen_image:
            record["image"] = dict(width=width, height=height, steps=steps,
                                   graph_sha256=hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest())
        if args.wan_480p:
            record["video"] = dict(width=width, height=height, length=length, steps=steps)
        if win:
            record.update(windows_static=args.windows_static,
                          priority="direct" if args.native_driver else "normal" if args.equal_priority else "high")
        if args.agents:
            record["agents"] = agents
        write_result(record)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--controller", type=Path)
    mode.add_argument("--native-driver", type=Path,
                      help="Verify direct use of this system driver (libcuda.so or nvcuda.dll).")
    parser.add_argument("--equal-priority", action="store_true", help="Use normal priority for both apps.")
    for name in ("server", "model", "comfy", "paths"):
        parser.add_argument("--"+name, required=True, type=Path)
    parser.add_argument("--graph", type=Path, help="Optional path to a matching workflow.")
    parser.add_argument("--pressure-mib", type=int, default=0,
                        help="Windows test only. Hold 1–1024 MiB in the benchmark client while both servers run.")
    parser.add_argument("--qwen-image", action="store_true",
                        help="Use Qwen Image 2.1 on Windows and ask at step two of eight.")
    parser.add_argument("--result", type=Path, help="Write results or a direct workflow failure to a new JSON file.")
    parser.add_argument("--agents", choices=("single", "serial", "parallel"),
                        help="Send one or four coding requests while sampling.")
    parser.add_argument("--review-sources", action="store_true",
                        help="Review three complete public benchmark sources in one coding request.")
    parser.add_argument("--slot-context", type=int, choices=(2048, 8192, 131072), default=2048)
    parser.add_argument("--wan-480p", action="store_true",
                        help="Run the full 832x480, 33-frame, 20-step Wan workflow instead of the small test.")
    parser.add_argument("--windows-static", action="store_true",
                        help="Test both launch modes with ComfyUI dynamic VRAM, async offload and host pinning off.")
    parser.add_argument("--probe-wan", action="store_true",
                        help="Record natural sampler batches for one uninterrupted 480p diagnostic, then stop.")
    parser.add_argument("--probe-split", type=Path, metavar="DIRECT_TRACE",
                        help="Diagnostic only. Split guidance batches on steps observed in a direct probe.")
    args = parser.parse_args()
    if args.pressure_mib and (os.name != "nt" or not 1 <= args.pressure_mib <= 1024 or args.probe_wan):
        parser.error("--pressure-mib requires Windows, 1–1024 MiB and a full comparison")
    if args.qwen_image and (os.name != "nt" or args.wan_480p or args.probe_wan or args.probe_split
                            or not args.windows_static or args.agents != "single"):
        parser.error("--qwen-image needs --windows-static --agents single on Windows and no Wan options")
    if args.graph is None:
        args.graph = Path(__file__).resolve().parents[1]/"workflows"/("qwen.json" if args.qwen_image else "wan.json")
    args.split_steps = []
    args.probe_mode = "0"
    if args.probe_split:
        if not (args.probe_wan and args.controller):
            parser.error("--probe-split requires --probe-wan and --controller")
        trace = json.loads(args.probe_split.read_bytes())
        if trace["library"] != "native" or trace["frames"] != 33 or trace.get("split_steps"):
            parser.error("Supply an unmodified direct 480p diagnostic")
        for step in range(1, 21):
            group = [b for b in trace["batches"] if b["step"] == step]
            if [b["natural"] for b in group] not in ([2], [1, 1]) or any(
                    b["held_mib"] or b["chunks"] != b["natural"] for b in group):
                parser.error("Unexpected sampler trace")
            if len(group) == 2:
                args.split_steps.append(step)
        if not args.split_steps:
            parser.error("The direct diagnostic never split a batch")
        args.probe_mode = "split:" + ",".join(map(str, args.split_steps))
    if args.probe_wan and not (args.result and args.windows_static and args.wan_480p and args.review_sources):
        parser.error("Use --probe-wan with --result, --windows-static, --wan-480p and --review-sources")
    if args.review_sources and (args.agents != "single" or args.slot_context != 131072):
        parser.error("Source review requires --agents single --slot-context 131072")
    if args.windows_static and os.name != "nt":
        parser.error("Static ComfyUI comparison requires Windows")
    if args.slot_context != 2048 and not args.agents:
        parser.error("Long contexts require a coding request")
    if args.slot_context == 131072 and args.agents != "single":
        parser.error("Use one request slot at 131072 context")
    if args.result and args.result.exists():
        parser.error("Choose a new file for the result")
    if args.equal_priority and not args.controller:
        parser.error("Equal priority requires --controller")
    if not __debug__ or sys.platform not in ("linux", "win32"):
        parser.error("Use native Linux or Windows with Python assertions enabled")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90)) as http:
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            if args.pressure_mib:
                # Keep the client's allocation independent of both test workers.
                # The driver helper refuses inherited injection and library overrides.
                from pressure_driver import pressure

                stack.enter_context(pressure(args.pressure_mib))
            await asyncio.wait_for(run(args, Path(tmp), stack, http), timeout=1500 if args.wan_480p else 540)


if __name__ == "__main__":
    asyncio.run(main())
