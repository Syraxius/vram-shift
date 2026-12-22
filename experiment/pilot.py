"""Opt-in Windows model trial. Isolated ports, outputs and processes, no existing app shutdown."""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import platform
import secrets
import subprocess
import sys
import time
from uuid import uuid4

from inference import (Comfy, Muse, LOCAL, COMFY, MODELS, MODEL, VISION, LORA, RUNTIME, SERVER,
                      ROOT, BUILD, VERSION, run, vacant_port, comfy_args, muse_args)
from interrupt_render import Timeline, ObservedBroker
from controller import Controller
from desktop import measure, reserve_when_ready
from interrupt_evidence import sampler_step
from live import Agent
from qualification import MODES, check_trial, compare
from residency import require

GRAPHS = ROOT / "workflows"
WAN = Path(os.environ.get("VRAMSHIFT_WAN_MODELS", Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev/models"))


def digest(file):
    with file.open("rb") as stream:
        return __import__("hashlib").file_digest(stream, "sha256").hexdigest()


def render_args(port, opts):
    args = comfy_args(port)
    reserve = getattr(opts, "reserve_vram", None)
    if reserve is not None:
        args += ["--reserve-vram", str(reserve)]
    return args


def manifest(opts):
    import importlib.metadata
    require((LOCAL / "source-revision.txt").read_text().strip() == VERSION, "Wrong ComfyUI source")
    models = json.loads((GRAPHS / (opts.workload + "-models.json")).read_bytes())
    inputs = {}
    if opts.workload == "qwen":
        weights = [(COMFY / "models" / f["path"], f["bytes"], f["sha256"]) for f in models]
    else:
        weights = [(opts.wan / f, size, h) for f, size, h in models["files"]]
    for file, size, expected in weights:
        require(file.stat().st_size == size and digest(file) == expected, "Wrong model " + file.name)
        inputs[file.name] = expected
    for file in (MODEL, VISION, LORA, SERVER, *sorted(SERVER.parent.glob("*.dll")),
                 GRAPHS / (opts.workload + ".json"), BUILD / "nvsb-apps.dll", opts.lean):
        inputs[file.name] = digest(file)
    info = subprocess.check_output(["nvidia-smi", "-i", "0", "--format=csv,noheader,nounits",
        "--query-gpu=name,driver_version,memory.total,pcie.link.gen.max,pcie.link.width.max"], text=True)
    return dict(sha256=inputs, gpu=info.strip(), ram_mib=measure().physical, os=platform.platform(),
                solo_hold_mib=opts.solo_hold_mib,
                batch_probe=getattr(opts, "batch_probe", None),
                prefix=getattr(opts, "prefix", None),
                tokenized=getattr(opts, "tokenized", False), return_tokens=True,
                partial=getattr(opts, "partial", False),
                save_lanes=getattr(opts, "partial", False) or os.getenv("NVSB_LAB_SAVE") is not None,
                incremental=getattr(opts, "partial", False) or os.getenv("NVSB_LAB_DELTA") is not None,
                python=platform.python_version(), torch=importlib.metadata.version("torch"), comfy=VERSION,
                llm_flags=list(map(str, muse_args(0, opts.context, "mrf")[1:])),
                comfy_flags=render_args(0, opts)[1:], pins_mib=opts.pins, staging_mib=32, budget_mib=opts.budget)


class Renderer(Comfy):
    def __init__(self, stack, broker, opts, out, job="image"):
        self.port = vacant_port()
        self.out = out.resolve()
        args = render_args(self.port, opts) + ["--output-directory", str(self.out)]
        (out / "user").mkdir()
        args.extend(["--user-directory", str(out / "user"), "--temp-directory", str(out / "tmp")])
        if getattr(opts, "batch_probe", None) is not None:
            args[2:3] = [str(ROOT / "experiment/batch_trace.py"), str(self.out / "batches.jsonl"), str(opts.batch_probe)]
        if opts.cpu_check:
            args.append("--cpu")
        self.device = "cpu" if opts.cpu_check else "cuda"
        if opts.workload == "wan":
            paths = out / "paths.yaml"
            paths.write_text(json.dumps({"wan": {"base_path": str(opts.wan),
                "diffusion_models": "diffusion_models", "text_encoders": "text_encoders", "vae": "vae"}}))
            args += ["--extra-model-paths-config", str(paths)]
        env = dict(PYTHONNOUSERSITE="1", PYTHONPATH=str(LOCAL / ".venv/Lib/site-packages"),
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTORCH_CUDA_ALLOC_CONF="backend:native")
        Agent.__init__(self, stack, job, args, broker, inference_cwd=COMFY, target=args[0],
                       log_dir=out, extra_env=env)

    def ready_for(self, graph):
        for _ in range(1600):
            self.alive()
            try:
                info = self.api("/object_info")
                for node in graph.values():
                    spec = info[node["class_type"]]["input"]["required"]
                    for name in ("clip_name", "vae_name", "unet_name", "lora_name"):
                        if name in node["inputs"]:
                            options = spec[name]
                            choices = options[0] if isinstance(options[0], list) else options[1]["options"]
                            require(node["inputs"][name] in choices, f"Missing {name}")
                require(self.api("/system_stats")["devices"][0]["type"] == self.device, "Wrong ComfyUI device")
                return
            except (ConnectionError, TimeoutError):
                time.sleep(.1)
        raise TimeoutError("Renderer failed to start")

    def output(self, pid, graph):
        from PIL import Image
        item = self.api("/history/" + pid)[pid]
        images = item["outputs"]["16"]["images"]
        spec = graph["9"]["inputs"]
        require(len(images) == spec.get("length", 1), "Incorrect frame count")
        require(list(self.api("/history")) == [pid], "Unexpected second job")
        result = sha256()
        for image in images:
            file = (self.out / image["subfolder"] / image["filename"]).resolve()
            require(file.is_relative_to(self.out) and file.suffix == ".png", "Unexpected image")
            with Image.open(file) as decoded:
                require(decoded.size == (spec["width"], spec["height"]), "Wrong size")
                result.update(decoded.convert("RGBA").tobytes())
        return result.hexdigest()


class Model(Muse):
    def __init__(self, stack, broker, opts, out):
        self.port, self.context, self.variant = vacant_port(), opts.context, "mrf"
        self.key = secrets.token_hex(24)
        args = muse_args(self.port, self.context, self.variant)
        env = dict(LLAMA_API_KEY=self.key, PATH=str(RUNTIME / "cuda13") + os.pathsep + os.environ["PATH"])
        Agent.__init__(self, stack, "llm", args, broker, inference_cwd=MODELS, target=SERVER,
                       extra_env=env, log_dir=out)
        self.tokenized = getattr(opts, "tokenized", False)
        self.prefix = (" river" * (getattr(opts, "prefix", None) or 65536) if self.context == 131072 else "A quiet morning.") + "\n"

    def stream(self, timeline, warm=False):
        suffix = getattr(self, "completion_suffix", "A red teapot stood by the window. It")
        if warm and self.tokenized:
            # A separate client experiment. Do all tokenizer work before the render starts.
            status, data = self.http("/tokenize", dict(content=self.prefix + suffix, add_special=True))
            require(status == 200 and data.get("tokens"), "Cannot prepare exact token IDs")
            self.prepared = data["tokens"]
        prompt = self.prefix + "Day" if warm else self.prepared if self.tokenized else self.prefix + suffix
        body = dict(prompt=prompt, n_predict=1 if warm else getattr(self, "completion_limit", 24), temperature=0, seed=113,
                    cache_prompt=True, stream=True, return_tokens=True)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=1200)
        parts, token_ids, final = [], [], {}
        if not warm:
            timeline.mark("sent")
        try:
            conn.request("POST", "/completion", json.dumps(body),
                         {"Content-Type":"application/json", "Authorization":"Bearer " + self.key})
            response = conn.getresponse()
            require(response.status == 200, f"LLM HTTP {response.status}")
            for line in response:
                if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                    continue
                item = json.loads(line[5:])
                token_ids.extend(item.get("tokens", []))
                if item.get("content"):
                    if not parts and not warm:
                        timeline.mark("first_token")
                    parts.append(item["content"])
                if item.get("stop"):
                    final = item
        finally:
            conn.close()
        require(final and (warm or parts), "Missing completion")
        if not warm:
            timeline.mark("response")
        require(warm or len(token_ids) == final["tokens_predicted"] > 0, "Missing streamed token IDs")
        return dict(token_digest=sha256(json.dumps(token_ids).encode()).hexdigest(), reply_digest=sha256("".join(parts).encode()).hexdigest(),
                    prompt_tokens=final["tokens_evaluated"],
                    cached=final.get("timings", {}).get("cache_n", 0),
                    generated_tokens=final["tokens_predicted"],
                    decode_tps=final["timings"]["predicted_per_second"])


def control(opts, out, managed):
    """Use the identical warm prefix and request with no renderer running."""
    folder = out / ("llm-managed" if managed else "llm-solo")
    folder.mkdir()
    timeline = Timeline()
    with ExitStack() as stack:
        broker = None
        if managed:
            broker = ObservedBroker(Controller(stack, opts.lean), timeline, desktop=True)
            reserve_when_ready(broker, "llm", opts.budget, opts.pins)
        model = Model(stack, broker, opts, folder)
        run(broker, model.ready)
        start = timeline.now()
        run(broker, model.stream, timeline, True, timeout=1500)
        warm_ms = timeline.now() - start
        answer = run(broker, model.stream, timeline, timeout=1500)
        events = {e["event"]:e["ms"] for e in timeline.events}
        model.alive()
        if managed:
            require(broker.command("status", "status").kind == "status", "Unsupported control")
        return dict(**answer, warm_ms=warm_ms, ttft_ms=events["first_token"]-events["sent"],
                    completion_ms=events["response"]-events["sent"])


async def render(server, graph, model, mode, timeline, on_second=None):
    import aiohttp
    sid = uuid4().hex
    base = f"http://127.0.0.1:{server.port}"
    steps = graph["14"]["inputs"]["steps"]
    inference = None
    async with aiohttp.ClientSession() as client, client.ws_connect(base + "/ws?clientId=" + sid) as ws:
        hello = await ws.receive_json(timeout=10)
        require(hello["data"]["sid"] == sid, "Unrelated socket")
        data = await asyncio.to_thread(server.api, "/prompt", dict(prompt=graph, client_id=sid))
        pid = data["prompt_id"]
        timeline.mark("submitted", prompt_id=pid)
        while True:
            message = await ws.receive(timeout=900)
            if message.type == aiohttp.WSMsgType.BINARY:
                continue
            event = message.json()
            if event.get("data", {}).get("prompt_id") != pid:
                continue
            kind = event["type"]
            require(kind not in ("execution_error", "execution_interrupted"), "Render failed")
            if kind in ("execution_start", "execution_success"):
                timeline.mark(kind, prompt_id=pid)
                if kind == "execution_success":
                    break
            step = sampler_step(event, pid, steps)
            if step:
                timeline.mark("step", prompt_id=pid, value=step)
                if step == 2 and on_second:
                    await on_second()
                if step == 2 and model:
                    timeline.mark("request")
                    if mode == "interrupt":
                        inference = asyncio.create_task(asyncio.to_thread(model.stream, timeline))
    result = {}
    if model:
        result = await inference if inference else await asyncio.to_thread(model.stream, timeline)
        model.infer("A small ivory cup was")
        timeline.mark("followup")
    return dict(pixels_sha256=server.output(pid, graph), **result)


def trial(row, opts, out):
    graph = json.loads((GRAPHS / (opts.workload + ".json")).read_bytes())
    row["steps"] = graph["14"]["inputs"]["steps"]
    timeline = Timeline()
    row["events"] = timeline.events
    mode = row["mode"]
    broker = model = None
    with ExitStack() as stack:
        if mode == "solo" and opts.solo_hold_mib:
            # Separate experiment. Lower physical headroom for the *unmodified*
            # renderer without attaching CUDA instrumentation to it.
            import ctypes as c
            from driver_client import check
            driver = c.WinDLL("nvcuda.dll")
            context, ptr = c.c_void_p(), c.c_uint64()
            check(driver.cuInit, 0)
            check(driver.cuDevicePrimaryCtxRetain, c.byref(context), 0)
            stack.callback(check, driver.cuDevicePrimaryCtxRelease_v2, 0)
            check(driver.cuCtxSetCurrent, context)
            size = c.c_size_t(opts.solo_hold_mib << 20)
            check(driver.cuMemAlloc_v2, c.byref(ptr), size)
            stack.callback(check, driver.cuMemFree_v2, ptr)
            check(driver.cuMemsetD8_v2, ptr, 1, size)
            check(driver.cuCtxSynchronize)
            row.update(held_mib=opts.solo_hold_mib, free_mib=measure().free)
        if mode != "solo":
            broker = ObservedBroker(Controller(stack, opts.lean), timeline, desktop=True)
            broker.partial = getattr(opts, "partial", False)
            broker.classes["image"] = "video" if opts.workload == "wan" else "image"
        clients = {}
        for job in row["order"].split("-") if mode in ("deferred", "interrupt") else ["image"]:
            if broker:
                reserve_when_ready(broker, job, opts.budget, opts.pins)
            if job == "llm":
                model = clients[job] = Model(stack, broker, opts, out)
                run(broker, model.ready)
                warm = run(broker, model.stream, timeline, True, timeout=1500)
                row["warm_tokens"] = warm["prompt_tokens"]
            else:
                server = clients[job] = Renderer(stack, broker, opts, out)
                run(broker, server.ready_for, graph)
        row["pids"] = {k: v.proc.pid for k,v in clients.items()}
        row.update(run(broker, lambda: asyncio.run(render(server, graph, model, mode, timeline)), timeout=3600))
        for client in clients.values():
            client.alive()
        row["final_pids"] = {k: v.proc.pid for k,v in clients.items()}
        if broker:
            if getattr(opts, "profile", False):
                require(broker.command("status", "status").kind == "status", "Unsupported renderer")
            row.update(restored_bytes=broker.compared, retries=broker.retries)
        row["events"].sort(key=lambda e: e["ms"])
        row["metrics"] = check_trial(row)


def main():
    from batch_trace import probe_mode
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-probe", type=probe_mode,
                        help="Observe batches (0), split all (1), or replay selected Wan steps "
                             "(split:3,6,15 or pressure:768:3,6,15).")
    parser.add_argument("--tokenized", action="store_true", help="Send precomputed token IDs for the measured request")
    parser.add_argument("--prefix", type=int, help="Number of repeated tokens in the 131K context experiment")
    parser.add_argument("--workload", choices=("qwen", "wan"), default="qwen")
    parser.add_argument("--context", type=int, choices=(16384, 131072), default=16384)
    parser.add_argument("--reserve-vram", type=float, help="ComfyUI reserve in GiB for every comparison mode")
    parser.add_argument("--budget", type=int, default=19456)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--pins", type=lambda x: None if x == "auto" else int(x), default=0)
    parser.add_argument("--solo-hold-mib", type=int, default=0,
                         help="Separate solo-only control with an external live CUDA allocation.")
    parser.add_argument("--modes", nargs="+", choices=MODES, default=MODES)
    parser.add_argument("--orders", nargs="+", choices=("llm-image", "image-llm"),
                        default=("llm-image", "image-llm"))
    parser.add_argument("--wan", type=Path, default=WAN)
    parser.add_argument("--lean", type=Path, default=BUILD / "vramshift-policy.exe")
    parser.add_argument("--repeat", type=int, default=1, choices=range(1, 101))
    parser.add_argument("--llm-controls", action="store_true",
                        help="Also measure standalone and managed LLM-only inference before rendering.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--cpu-check", action="store_true",
                      help="Start an isolated CPU ComfyUI and verify graph nodes and model names without rendering.")
    opts = parser.parse_args()
    if isinstance(opts.batch_probe, str) and (opts.workload != "wan" or opts.modes != ["solo"] or
                                              not opts.execute or opts.solo_hold_mib):
        parser.error("Step replay requires --execute --workload wan --modes solo without --solo-hold-mib")
    if opts.prefix is not None:
        require(opts.context == 131072 and 1 <= opts.prefix <= 131000, "Invalid long prompt")
    if opts.solo_hold_mib:
        require(opts.execute and opts.modes == ["solo"] and not opts.llm_controls and
                0 < opts.solo_hold_mib <= 4096,
                "Use --modes solo and 1-4096 MiB in a separate control")
    out = BUILD / ("pilot-" + uuid4().hex)
    out.mkdir()
    description = out / "inputs.json"
    description.write_text(json.dumps(manifest(opts), indent=2))
    print("Verified inputs", description, flush=True)
    if opts.cpu_check:
        graph = json.loads((GRAPHS / (opts.workload + ".json")).read_bytes())
        with ExitStack() as stack:
            renderer = Renderer(stack, None, opts, out)
            renderer.ready_for(graph)
            print(f"PASS ComfyUI CPU preflight for {len(graph)} nodes")
    if not opts.execute:
        return
    controls = None
    if opts.llm_controls:
        controls = {name: control(opts, out, managed) for name, managed in (("solo", False), ("managed", True))}
        (out / "controls.json").write_text(json.dumps(controls, indent=2))
        print("LLM controls", controls, flush=True)
        require(all(controls["solo"][k] == controls["managed"][k] for k in ("reply_digest", "token_digest")),
                "Managed answer mismatch before handoff")
    rows = []
    for number in range(opts.repeat):
        for order in opts.orders:
            for mode in opts.modes if number % 2 == 0 else reversed(opts.modes):
                row = dict(order=order, mode=mode, context=opts.context, workload=opts.workload,
                           manifest=digest(description), trial=number)
                if controls and mode in ("interrupt", "deferred"):
                    row["baseline_digest"] = controls["solo"]["reply_digest"]
                    row["baseline_tokens"] = controls["solo"]["token_digest"]
                folder = out / f"{order}-{mode}-{number}"
                folder.mkdir()
                print("Starting", folder.name, flush=True)
                try:
                    trial(row, opts, folder)
                except Exception as exc:
                    row["failure"] = type(exc).__name__
                    raise
                finally:
                    with (out / "observations.jsonl").open("a") as log:
                        log.write(json.dumps(row) + "\n")
                print(json.dumps(row["metrics"]), flush=True)
                rows.append(row)
    if set(opts.modes) == set(MODES):
        print(json.dumps(compare(rows), indent=2))


if __name__ == "__main__":
    main()
