"""Opt-in Windows pair experiment. Never operate an existing catalog or retry a job."""
import argparse
import asyncio
from contextlib import contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.replay_joint import study
from tools.check_stack import connected, fresh_transfers, identities, require
from oversize_probe import measure, prompts, validation_prompts
from pilot import COMFY, GRAPHS, LOCAL, MODELS, RUNTIME, Renderer, comfy_args, vacant_port
from inference import MODEL, SERVER, VERSION
from interrupt_evidence import sampler_step


@contextmanager
def observe(stats):
    """Sample board-wide VRAM and available system RAM, including other programs."""
    import psutil

    class Memory(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("total", "free", "used")]

    nv = ctypes.WinDLL(str(Path(os.environ["SystemRoot"]) / "System32/nvml.dll"))
    handle = ctypes.c_void_p()
    require(nv.nvmlInit_v2() == 0, "NVML init failed")
    stop = threading.Event()
    errors = []

    def sample():
        mem = Memory()
        if nv.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem)):
            errors.append(True)
            return
        free = mem.free >> 20
        ram = psutil.virtual_memory().available >> 20
        stats["samples"] = stats.get("samples", 0) + 1
        stats["free_mib"] = min(stats.get("free_mib", free), free)
        stats["ram_free_mib"] = min(stats.get("ram_free_mib", ram), ram)

    def watch():
        while not stop.wait(.05):
            try:
                sample()
            except Exception:
                errors.append(True)
                return

    try:
        require(nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(handle)) == 0, "Missing device")
        sample()
        thread = threading.Thread(target=watch, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            sample()
            require(not errors, "Memory samples missing")
    finally:
        nv.nvmlShutdown()


class Image(Renderer):
    def __init__(self, port, out):
        self.port, self.out, self.device = port, out, "cuda"

    def alive(self):
        require(connected(self.pid, self.port), "Renderer listener changed")

    def pixels(self, pid, graph):
        from PIL import Image
        entry = self.api("/history/" + pid)[pid]
        require(entry["status"]["completed"], "Image missing")
        items = entry["outputs"]["16"]["images"]
        require(len(items) == 1 and items[0]["type"] == "output", "Expected a single saved image")
        item = items[0]
        path = (self.out / item["subfolder"] / item["filename"]).resolve()
        require(path.is_relative_to(self.out) and path.suffix == ".png", "Unexpected saved image")
        with Image.open(path) as decoded:
            spec = graph["9"]["inputs"]
            require(decoded.size == (spec["width"], spec["height"]), "Unexpected dimensions")
            return hashlib.sha256(decoded.convert("RGBA").tobytes()).hexdigest()


async def trial(image, port, graph, prompt, count, mode, independent):
    """Time from submitting the image through the last complete response."""
    import aiohttp
    row = {"mode": mode, "tokens": count, "seed": graph["14"]["inputs"]["seed"], "steps_us": []}
    sid = uuid4().hex
    base = f"http://127.0.0.1:{image.port}"
    trigger = 2
    task = None

    def now():
        return (time.perf_counter_ns() - start) // 1000

    def reply():
        row["sent_us"] = now()
        result = measure(port, prompt, count)
        row["reply_us"] = now()
        row["first_us"] = row["sent_us"] + round(result["ttft_ms"] * 1000)
        row["text"] = result["digest"]
        row["prompt_tokens"] = result["prompt_tokens"]

    async with aiohttp.ClientSession() as client, client.ws_connect(base + "/ws?clientId=" + sid) as ws:
        hello = await ws.receive_json(timeout=10)
        require(hello["data"]["sid"] == sid, "Unrelated socket")
        with observe(row):
            start = time.perf_counter_ns()
            data = await asyncio.to_thread(image.api, "/prompt", dict(prompt=graph, client_id=sid))
            pid = data["prompt_id"]
            async with asyncio.TaskGroup() as tasks:
                while True:
                    message = await ws.receive(timeout=180)
                    if message.type == aiohttp.WSMsgType.BINARY:
                        continue
                    event = message.json()
                    if event.get("data", {}).get("prompt_id") != pid:
                        continue
                    kind = event["type"]
                    require(kind not in ("execution_error", "execution_interrupted"), "Render failed")
                    if kind == "execution_start" and independent:
                        require("ready_us" not in row, "Repeated background submission")
                        row["ready_us"] = now()
                        if mode != "serial":
                            task = tasks.create_task(asyncio.to_thread(reply))
                    if kind == "execution_success":
                        row["image_us"] = now()
                        break
                    step = sampler_step(event, pid, graph["14"]["inputs"]["steps"])
                    if step:
                        require(step == len(row["steps_us"]) + 1, "Skipped or duplicate step")
                        row["steps_us"].append(now())
                        if step == trigger and not independent:
                            row["ready_us"] = row["steps_us"][-1]
                            if mode != "serial":
                                task = tasks.create_task(asyncio.to_thread(reply))
                require(len(row["steps_us"]) == graph["14"]["inputs"]["steps"], "Incomplete sampler")
                if mode == "serial":
                    task = tasks.create_task(asyncio.to_thread(reply))
                require(task is not None and "ready_us" in row, "Missing reply or trigger")
    row["pixels"] = image.pixels(pid, graph)
    return row


def execute(args, folder, result):
    import psutil
    require((LOCAL / "source-revision.txt").read_text().strip() == VERSION, "Check ComfyUI build")
    key = folder / "trial.key"
    key.write_text(secrets.token_hex(24))
    env = dict(os.environ, LOCALAPPDATA=str(folder))
    started, rows = {}, []
    p = vacant_port()
    image = Image(vacant_port(), folder / "image")
    require(image.port != p, "Repeated port")
    (image.out / "user").mkdir(parents=True)
    graph = json.loads((GRAPHS / "qwen.json").read_bytes())
    graph["16"]["inputs"]["filename_prefix"] = "pair"
    kit = args.kit.resolve(strict=True)
    result["llm"] = "qwen-cache" if args.cache else "qwen" if args.qwen else "glimmer"
    result["preload"] = args.preload or args.cache
    result["standalone"] = args.standalone
    result.update(build=json.loads((kit / "manifest.json").read_bytes())["revision"],
                  layers=args.layers, llm_mib=args.llm_mib, image_mib=args.image_mib,
                  cpus=psutil.Process().cpu_affinity(), independent=args.independent, rounds=[])

    def ctl(*cmd, data=None):
        proc = subprocess.run([kit / "vramshiftctl.exe", *cmd], env=env, capture_output=True,
                              timeout=450, input=json.dumps(data).encode() if data else None)
        if proc.returncode:
            raise RuntimeError(f"{cmd[0]}: {(proc.stderr or proc.stdout).decode(errors='replace')[:300]}")
        return json.loads(proc.stdout)["result"]

    def status():
        s = ctl("status")
        identities(s, started, revision)
        return s

    affinity = {"llama": args.llm_cpus, "comfy": args.image_cpus}
    result.update(threads=args.threads, host_experts=args.host_experts, affinity=affinity)

    def setup(name, port, argv, cwd, cap, rank, variables):
        exclusive = "true" if args.exclusive else "false"
        if not args.standalone:
            variables += [f"VRAMSHIFT_WORKING_SET_MIB={cap}"]
        if selected := affinity[name]:
            variables.append("VRAMSHIFT_CPUS=" + selected)
        rows.append(dict(Name=name, Adapter=name, File=str(argv[0]), Folder=str(cwd),
                         Variables="\n".join(variables), Rank=str(rank), AutoPin="true",
                         BudgetMiB=str(cap), Exclusive=exclusive, Standalone=str(args.standalone).lower(),
                         Arguments=subprocess.list2cmdline(argv[1:]), Url=f"http://127.0.0.1:{port}/"))

    try:
        path = (Path(os.environ["VRAMSHIFT_MODELS"]) / "Qwen3.5-35B-A3B-Q6_K.gguf"
                if args.qwen else MODEL)
        cmd = [SERVER, "-m", path.name, "--host", "127.0.0.1", "--port", str(p),
               "-c", "4096", "-np", "1", "-ngl", str(args.layers), "-fa", "on",
               "-t", str(args.threads), "-tb", str(args.threads), "--fit", "off", "--no-ui", "--cache-ram", "0"]
        if args.qwen:
            cmd += ["-ncmoe", "40" if args.cache else str(args.host_experts), "-b", "256", "-ub", "256"]
        if args.cache:
            cmd += ["--moe-cache-mib", "1536", "--moe-cache-cpu-share", "0"]
        if result["preload"]:
            cmd += ["-lm", "none"]
        setup("llama", p, cmd, path.parent, args.llm_mib, 3, ["LLAMA_API_KEY=@file:" + str(key),
              "PATH=" + str(RUNTIME / "cuda13") + ";%PATH%"])
        render = comfy_args(image.port) + ["--output-directory", str(image.out),
             "--user-directory", str(image.out / "user"), "--temp-directory", str(image.out / "tmp")]
        setup("comfy", image.port, render, COMFY, args.image_mib, 2,
              ["PYTHONNOUSERSITE=1", "PYTHONPATH=" + str(LOCAL / ".venv/Lib/site-packages"),
               "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1", "PYTORCH_CUDA_ALLOC_CONF=backend:native"])
        plan = ctl("preview", "-", data=rows)
        ctl("apply", "-", "--preview", plan["preview"], data=rows)
        initial = ctl("status")
        revision = initial["revision"]
        ids = {r["name"]: r["id"] for r in initial["rows"]}
        require(set(ids) == {"llama", "comfy"} and
                all(row["shared"] == (not args.standalone) for row in initial["rows"]), "Catalog mismatch")
        require(ctl("check")["passed"], "Package check failed")
        for attempt in range(4):
            try:
                require(ctl("check-gpu")["status"] == "passed", "GPU check failed")
                break
            except RuntimeError as exc:
                if "GPU is busy" not in str(exc) or attempt == 3:
                    raise
                time.sleep(3)
        os.environ["LLAMA_API_KEY"] = key.read_text()
        def launch(row, profile=None):
            name = row["Name"]
            print("Starting", name, flush=True)
            ident = ids[name]
            status()
            flags = ["--pair", "-"] if profile is not None else []
            worker = ctl("start", ident, "--revision", revision, *flags, data=profile)
            started[ident] = worker["instance_id"], worker["pid"]
            if affinity[name]:
                expected = sorted(map(int, affinity[name].split(",")))
                require(psutil.Process(worker["pid"]).cpu_affinity() == expected, "CPU selection changed")
            if profile is not None:
                result["pair_mode"] = worker["pair_mode"]
                require(worker["pair_mode"] == "concurrent", "Profile did not clear live admission")
            status()
            port = p if name == "llama" else image.port
            # Standalone starts return as soon as the process is created.
            if args.standalone:
                deadline = time.monotonic() + 120
                while not connected(worker["pid"], port):
                    require(time.monotonic() < deadline, "Standalone listener timeout")
                    time.sleep(.25)
                status()
            require(connected(worker["pid"], port), "Changed listener")
            if name == "llama":
                import http.client
                for _ in range(600):
                    conn = http.client.HTTPConnection("127.0.0.1", p, timeout=10)
                    try:
                        conn.request("GET", "/health", headers={"Authorization": "Bearer " + key.read_text()})
                        if conn.getresponse().status == 200:
                            break
                    finally:
                        conn.close()
                    time.sleep(.25)
                else:
                    raise TimeoutError("LLM readiness")
                measure(p, "The next number after 1 and 2 is", 16)
            else:
                image.pid = worker["pid"]
                image.ready_for(graph)
            print(name, [(r["name"], r["status"], r.get("tracked_mib")) for r in status()["rows"]], flush=True)

        profile_key = None
        if args.confirm:
            profile_key = ctl("tune", "pair-key", ids["llama"], ids["comfy"])["key"]
        for row in rows:
            launch(row)

        def run(mode, seed, prompt, size):
            graph["14"]["inputs"]["seed"] = seed
            start = status()
            if not args.exclusive and not args.standalone:
                require(start["adaptive"]["mode"] == "concurrent" and (seed == 700 or all(r["owner"] for r in start["rows"])),
                        "Admission refused")
            require(connected(started[ids["llama"]][1], p), "LLM listener changed")
            image.alive()
            row = asyncio.run(trial(image, p, graph, prompt, size, mode, args.independent))
            end = status()
            transfers = fresh_transfers(start["transfers"], end["transfers"])
            row.update(transfers=[e["kind"] for e in transfers],
                       tracked_mib={r["name"]: r["tracked_mib"] for r in end["rows"]},
                       owners=sum(r["owner"] for r in end["rows"]))
            if args.standalone:
                require(not transfers and row["owners"] == 0 and all(
                    not r["shared"] and r["tracked_mib"] is None for r in end["rows"]),
                    "Unexpected GPU management on standalone rows")
            elif not args.exclusive:
                require((seed == 700 or not transfers) and row["owners"] == 2 and end["adaptive"]["mode"] == "concurrent",
                        "Pair fell back to exclusive")
            print(mode, seed, *[round(row[k] / 1000) for k in ("image_us", "sent_us", "first_us", "reply_us")],
                  row["free_mib"], row["tracked_mib"], row["text"][:8], row["pixels"][:8], flush=True)
            return row

        result["warm"] = run("serial", 700, "The next number after 2 and 3 is", 12)
        for suite in args.suites:
            inputs = prompts() if suite == "original" else validation_prompts()
            order = [1, 3, 4, 5, 0, 2]
            if result["preload"] and suite == "fresh":
                order = [0, 2, 3, 4, 1, 5]
            modes = ["serial", "concurrent"]
            if suite == "fresh":
                modes.reverse()
            if args.exclusive:
                modes = ["exclusive"]
            for mode in modes:
                for i in range(args.cases):
                    prompt = inputs[order[i]]
                    seed = (710 if suite == "original" else 720) + i
                    row = run(mode, seed, prompt, args.tokens)
                    row["suite"] = suite
                    result["rounds"].append(row)
                    (folder / "partial.json").write_text(json.dumps(result))
        if args.confirm:
            profile = study(result["rounds"], profile_key)
            result["screen"] = ctl("tune", "pair", "-", data=profile)
            print(result["screen"], flush=True)
            if result["screen"]["qualified"]:
                # Keep the existing llama.cpp process. Replace only our own disposable renderer.
                ident = ids["comfy"]
                ctl("stop", ident, "--instance", started[ident][0])
                del started[ident]
                launch(rows[1], profile)
                result["second_warm"] = run("serial", 700, "The next number after 2 and 3 is", 12)
                holdout = [
                    "Give a numbered checklist for checking a still image before animating it.\n1.",
                    "Write a short weather report about an alpine lake in early winter.\n",
                    "Describe how a camera could follow a hot air balloon.\n",
                    "Give three concise ideas for lighting a product photograph.\n1.",
                ]
                for mode in ("concurrent", "serial"):
                    for i, prompt in enumerate(holdout):
                        row = run(mode, 730+i, prompt, args.tokens)
                        row["suite"] = "holdout"
                        result["rounds"].append(row)
                        (folder / "partial.json").write_text(json.dumps(result))
    finally:
        try:
            errors = []
            for ident in reversed(started):
                try:
                    ctl("stop", ident, "--instance", started[ident][0])
                except Exception as exc:
                    errors.append(exc)
            result["cleanup_complete"] = not errors
            if errors:
                raise ExceptionGroup("Could not stop trial instances", errors)
        finally:
            key.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", required=True, action="store_true")
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--exclusive", action="store_true")
    parser.add_argument("--standalone", action="store_true", help="Use both engines without CUDA interception")
    parser.add_argument("--independent", action="store_true", help="Send at execution start instead of step two")
    parser.add_argument("--qwen", action="store_true")
    parser.add_argument("--cache", action="store_true")
    parser.add_argument("--preload", action="store_true")
    parser.add_argument("--confirm", action="store_true", help="Screen both rounds, then test the measured launch")
    parser.add_argument("--layers", type=int, default=10)
    parser.add_argument("--threads", type=int, default=6, choices=range(1, 33))
    parser.add_argument("--host-experts", type=int, default=39, choices=range(1, 41))
    parser.add_argument("--llm-cpus")
    parser.add_argument("--image-cpus")
    parser.add_argument("--llm-mib", type=int, default=5120)
    parser.add_argument("--image-mib", type=int, default=15360)
    parser.add_argument("--cases", type=int, choices=range(2, 7), default=4)
    parser.add_argument("--tokens", type=int, default=48)
    parser.add_argument("--suites", nargs="+", choices=("original", "fresh"), default=["original", "fresh"])
    args = parser.parse_args()
    require(not args.standalone or not (args.exclusive or args.confirm or args.llm_cpus or args.image_cpus),
            "Standalone controls use the parent CPU mask and no shared scheduling")
    require(not (args.independent and args.exclusive), "Use step two for the priority interruption")
    require(not args.confirm or (not args.exclusive and args.cases >= 3 and
            args.suites == ["original", "fresh"]), "Confirmation requires both paired rounds")
    require(not args.cache or args.qwen, "Cache test requires Qwen")
    import psutil
    require(os.name == "nt" and psutil.virtual_memory().available > 56 << 30, "Need spare Windows host memory")
    for _ in range(12):
        gpu = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
                                        "--format=csv,noheader,nounits"], text=True, timeout=10)
        require(len(gpu.splitlines()) == 1, "Use a single GPU")
        free, usage, temp = map(float, gpu.split(","))
        if free >= 21000 and usage <= 20 and temp < 78:
            break
        time.sleep(2)
    else:
        raise RuntimeError("Wait for an idle GPU")
    trial_dir = Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev" / ("joint-" + uuid4().hex)
    trial_dir.mkdir(parents=True)
    print(trial_dir.name, flush=True)
    result = dict(passed=False)
    try:
        with observe(result):
            execute(args, trial_dir, result)
        result["passed"] = True
    finally:
        (trial_dir / "result.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
