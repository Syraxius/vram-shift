"""Local, single-shot Muse Glimmer -> Qwen -> Muse Glimmer qualification."""
import argparse
import contextlib
import hashlib
import http.client
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

from vision_client import direct_shot, review_shot
from scene_plan import REPO, PROJECT, TRIAL, plan, verify_render
from live import Agent, Llama, RUNTIME, SERVER, ROOT, BUILD, policy_process, task, run
from residency import Broker, require

from local_fixtures import LOCAL
COMFY = LOCAL / "ComfyUI"
PY = LOCAL / ".venv/Scripts/python.exe"
MODELS = RUNTIME.parent / "models/glimmer-1.5"
MODEL = MODELS / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf"
VISION = MODELS / "mmproj-Muse-Glimmer-1.5-30B-INT4.gguf"
LORA = MODELS / "abliteration-lora.gguf"
WORK = BUILD / "inference" / PROJECT
PROMPTS = WORK / "02-prompts"
REVIEW = WORK / "05-review"
VERSION = "d165b10a4d38dd71a2e3202429fe8ce187b2cfb5"


def vacant_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check_files(*, trial=True, job=None):
    if job != "llm":
        require((LOCAL / "source-revision.txt").read_text().strip() == VERSION, "unexpected ComfyUI source")
    needed = [BUILD / "nvsb-inference.dll"]
    if job != "image":
        needed.extend((SERVER, MODEL, VISION, LORA))
    if job != "llm":
        needed.extend((PY, COMFY / "main.py"))
    for f in needed:
        require(f.is_file(), f"missing {f.name}")
    if trial:
        for folder in (PROMPTS, REVIEW, WORK / "03-renders"):
            folder.mkdir(exist_ok=True, parents=True)
    if job == "llm":
        return
    for spec in json.loads((REPO / "workflows/qwen-models.json").read_text()):
        f = COMFY / "models" / spec["path"]
        require(f.stat().st_size == spec["bytes"], f"model length differs for {f.name}")


def gpu_check():
    deadline = time.monotonic() + 60
    while True:
        row = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=memory.free,utilization.gpu",
                                       "--format=csv,noheader,nounits"], text=True)
        free, usage = map(int, row.strip().split(","))
        if free >= 21504 and usage <= 20:
            print(f"GPU ready with {free} MiB free", flush=True)
            return
        require(time.monotonic() < deadline, f"insufficient headroom ({free} MiB)")
        time.sleep(1)


def muse_args(port, context, variant):
    require(context in (16384, 131072) and variant in ("mrf", "base"), "Unknown Glimmer settings")
    args = [SERVER, "-m", MODEL.name, "--host", "127.0.0.1", "--port", str(port),
            "--mmproj", VISION.name, "--lora", LORA.name, "-c", str(context),
            "-np", "1", "-ngl", "all", "-fa", "on", "--fit", "off",
            "--image-max-tokens", "4096" if context == 131072 else "1024",
            "--alias", "glimmer", "--reasoning-effort", "low",
            "--no-ui", "--no-warmup", "--cache-ram", "0"]
    return args + (["--lora-init-without-apply"] if variant == "base" else [])


class Muse(Llama):
    def __init__(self, stack, broker, *, port=None, api_key=None, log_dir=None, context=16384,
                 variant="mrf", argv=None):
        self.context = context
        self.variant = variant
        self.port = port or vacant_port()
        Agent.__init__(self, stack, "llm", [SERVER, *argv] if argv else muse_args(self.port, context, variant),
                       broker, inference_cwd=MODELS, api_key=api_key, log_dir=log_dir)

    def ready(self):
        for _ in range(1200):
            self.alive()
            try:
                if self.http("/health")[0] == 200:
                    props = self.http("/props")[1]
                    require(props["modalities"]["vision"], "vision is unavailable")
                    require(props["default_generation_settings"]["n_ctx"] == self.context,
                            "Glimmer did not open the requested context")
                    status, adapters = self.http("/lora-adapters")
                    require(status == 200 and len(adapters) == 1 and
                            adapters[0]["scale"] == int(self.variant == "mrf") and
                            Path(adapters[0]["path"]).name == LORA.name, "Unexpected Glimmer adapter")
                    return True
            except (ConnectionError, TimeoutError):
                pass
            time.sleep(.1)
        raise TimeoutError("Glimmer startup timeout")


def comfy_args(port):
    return [getattr(sys, "_base_executable", sys.executable), "-B", "main.py",
            "--listen", "127.0.0.1", "--port", str(port),
            "--disable-all-custom-nodes", "--disable-api-nodes", "--disable-cuda-malloc",
            "--disable-auto-launch", "--offline", "--disable-dynamic-vram",
            "--disable-async-offload", "--disable-pinned-memory", "--preview-method", "none"]


class Comfy(Agent):
    def __init__(self, stack, broker, cpu=False, *, port=None, log_dir=None, argv=None):
        self.port = port or vacant_port()
        args = [sys._base_executable, *argv] if argv else comfy_args(self.port)
        args += ["--cpu"] if cpu else []
        super().__init__(stack, "image", args, broker, inference_cwd=COMFY, log_dir=log_dir)

    def api(self, path, data=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        try:
            conn.request("GET" if data is None else "POST", path,
                         None if data is None else json.dumps(data), {"Content-Type": "application/json"})
            resp = conn.getresponse()
            raw = resp.read()
            require(resp.status == 200, f"ComfyUI {path} {resp.status}: {raw[:500]!r}")
            return json.loads(raw)
        finally:
            conn.close()

    def ready(self):
        for _ in range(1500):
            self.alive()
            try:
                info = self.api("/object_info")
                graph = plan(PROJECT, "Test only")
                for node in graph.values():
                    cls = node["class_type"]
                    require(cls in info, f"missing {cls}")
                    for name in ("lora_name", "clip_name", "unet_name", "vae_name"):
                        if name in node["inputs"]:
                            spec = info[cls]["input"]["required"][name]
                            names = spec[0] if isinstance(spec[0], list) else spec[1]["options"]
                            require(node["inputs"][name] in names, f"missing {name}")
                q = self.api("/queue")
                require(not q["queue_running"] and not q["queue_pending"], "nonempty queue")
                return self.api("/system_stats")["devices"][0]["type"]
            except (ConnectionError, TimeoutError):
                time.sleep(.1)
        raise TimeoutError("ComfyUI startup timeout")

    def render(self, graph):
        response = self.api("/prompt", {"prompt": graph})
        ident = response["prompt_id"]
        print("Local ComfyUI job", ident, flush=True)
        return self.receive(ident, graph)

    def receive(self, ident, graph):
        from PIL import Image

        for _ in range(1350):
            self.alive()
            item = self.api("/history/" + ident).get(ident)
            if item:
                require(item["status"]["status_str"] == "success", "ComfyUI job failed, see inference-image-managed.log")
                images = item["outputs"]["16"]["images"]
                require(len(images) == 1, "unexpected output count")
                image = images[0]
                src = (COMFY / "output" / image["subfolder"] / image["filename"]).resolve()
                require(src.parent == (COMFY / "output/vramshift" / PROJECT).resolve()
                        and src.name.startswith(TRIAL) and src.suffix.lower() == ".png", "unexpected output")
                with Image.open(src) as result:
                    verify_render(result, graph)
                target = WORK / "03-renders" / src.name
                with src.open("rb") as source, target.open("xb") as out:
                    shutil.copyfileobj(source, out)
                require(hashlib.sha256(src.read_bytes()).digest() == hashlib.sha256(target.read_bytes()).digest(),
                        "PNG copy mismatch")
                return target
            time.sleep(.5)
        raise TimeoutError("Local render timed out")


def preflight():
    with contextlib.ExitStack() as stack:
        worker = Comfy(stack, None, cpu=True)
        require(worker.ready() == "cpu", "CPU preflight expected")
        print("PASS local ComfyUI workflow nodes, models and idle queue")


def record_recipe(choice, text):
    path = PROMPTS / (TRIAL + ".txt")
    if path.exists():
        require(path.read_text(encoding="utf8").strip() == text, "trial name already has a different prompt")
    else:
        path.write_text(text + "\n", encoding="utf8")
    graph = plan(PROJECT, text)
    (REVIEW / (TRIAL + "-direction.json")).write_text(json.dumps(choice, indent=2) + "\n", encoding="utf8")
    (REVIEW / (TRIAL + "-plan.json")).write_text(json.dumps(graph, indent=2) + "\n", encoding="utf8")
    return graph


@contextlib.contextmanager
def desktop_slot():
    """Require a free GPU. Never stop or restart an external server."""
    gpu_check()
    yield


def execute(lean, distro):
    check_files()
    require(not list((WORK / "03-renders").glob(TRIAL + "*.png")), "existing output needs review")
    require(not list((COMFY / "output/vramshift" / PROJECT).glob(TRIAL + "*.png")),
            "local server output already exists")
    with contextlib.ExitStack() as parent:
        broker = Broker(policy_process(parent, lean, distro), inference=True)
        with desktop_slot():
            with contextlib.ExitStack() as stack:
                muse = Muse(stack, broker)
                run(broker, muse.ready)
                require(broker.owner == "llm", "Glimmer did not request GPU residency")
                print("Managed Muse Glimmer ready", flush=True)
                recipe_file = REVIEW / (TRIAL + "-direction.json")
                if recipe_file.is_file():
                    from scene_plan import prompt
                    choice = json.loads(recipe_file.read_text(encoding="utf8"))
                    text = prompt(choice)
                    # Exercise the fresh model before retrying a saved composition.
                    run(broker, muse.infer, "Describe a red enamel teapot in one phrase.")
                else:
                    choice, text = run(broker, direct_shot, muse.port, muse.key)
                graph = record_recipe(choice, text)
                view = broker.command("status", "status")
                require(view.saved_bytes > 10 << 30, "Glimmer weights were not tracked")
                print("Muse composition ready", choice, "tracked", view.saved_bytes, flush=True)
                comfy = Comfy(stack, broker)
                require(run(broker, comfy.ready) == "cuda", "ComfyUI did not select CUDA")
                print("ComfyUI ready, sending one local prompt", flush=True)
                image = run(broker, comfy.render, graph, timeout=950)
                print("Saved", image.name, flush=True)
                require(broker.owner == "image" and broker.snapshots["llm"][1] > 10 << 30,
                        "no evidence of a managed handoff")
                require(muse.http("/health")[0] == 200, "parked Muse stopped responding")
                image_view = broker.command("status", "status")
                require(image_view.saved_bytes > 1 << 30, "ComfyUI payload missing")
                review = run(broker, review_shot, muse.port, muse.key, image, text)
                require(broker.owner == "llm" and broker.restores >= 1, "Glimmer was not restored")
                (REVIEW / (TRIAL + "-muse.txt")).write_text(review + "\n", encoding="utf8")
                print("Muse visual review:", review[:750], flush=True)
                # Return the slot to ComfyUI without queuing a second render.
                broker.park_ready()
                broker.pending.add("image")
                broker.grant()
                require(not comfy.api("/queue")["queue_running"], "unexpected queue")
                require(broker.restores >= 2, "missing image restore")
                print(f"PASS {broker.restores} restores, {broker.compared} bytes compared", flush=True)
                report = dict(history=broker.history, restores=broker.restores, bytes_verified=broker.compared,
                              last_park={k:vars(v) for k,v in broker.last_park.items()},
                              image=image.name, sha256=hashlib.sha256(image.read_bytes()).hexdigest())
                (REVIEW / (TRIAL + "-handoff.json")).write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", help="Stop the idle Glimmer instance and run the trial")
    parser.add_argument("--lean")
    parser.add_argument("--distro", default="Ubuntu")
    args = parser.parse_args()
    if args.execute:
        require(args.lean, "compiled Lean scheduler required")
        execute(args.lean, args.distro)
    else:
        preflight()
