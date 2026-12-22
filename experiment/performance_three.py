"""Opt-in Windows replay of Experiment 09 using the packaged Rust controller."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.check_stack import connected, fresh_transfers, identities, require
from tools.replay_three import PERFORMANCE, measure

JOBS = ("llm", "image", "video")


def execute(kit, folder, result):
    reserve = 6.5
    from pilot import (COMFY, GRAPHS, LOCAL, MODELS, RUNTIME, WAN, Model, Renderer, Timeline,
                       comfy_args, muse_args, render, vacant_port)

    reference = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
    graphs = {k: json.loads((GRAPHS / f"{w}.json").read_bytes())
              for k, w in (("image", "qwen"), ("video", "wan"))}
    key = folder / "trial.key"
    key.write_text(secrets.token_hex(24))
    started, apps, rows = {}, {}, []
    env = dict(os.environ, LOCALAPPDATA=str(folder))
    clock = Timeline()
    result.update(events=clock.events, context=16384, transfer=PERFORMANCE,
                  budget_mib=19456, auto_pin=True, wan_reserve_gib=reserve)

    def ctl(*args, data=None):
        p = subprocess.run([kit / "vramshiftctl.exe", *args], env=env, capture_output=True,
                           timeout=930, input=json.dumps(data).encode() if data else None)
        if p.returncode:
            raise RuntimeError(f"{args[0]}: {(p.stderr or p.stdout).decode(errors='replace')[:400]}")
        return json.loads(p.stdout)["result"]

    def status():
        state = ctl("status")
        identities(state, started, revision)
        return state

    class Service:
        def alive(self):
            require(connected(self.pid, self.port), "Unexpected listener")

    class Chat(Service, Model):
        def __init__(self, port):
            self.port, self.context, self.variant = port, 16384, "mrf"
            self.key, self.prefix, self.tokenized = key.read_text(), "A quiet morning.\n", False

    class Render(Service, Renderer):
        def __init__(self, port, out):
            self.port, self.out, self.device = port, out, "cuda"

    async def overlap():
        async with asyncio.TaskGroup() as tasks:
            async def photo():
                result["image"] = await render(apps["image"], graphs["image"], apps["llm"], "interrupt", clock)

            async def submit():
                tasks.create_task(photo())

            result["video"] = await render(apps["video"], graphs["video"], None, "managed", clock, submit)

    try:
        for rank, job in enumerate(JOBS):
            port = vacant_port()
            require(port not in [s.port for s in apps.values()], "Repeated port")
            variables = [f"VRAMSHIFT_TRANSFER={PERFORMANCE}"]
            if job == "llm":
                args = muse_args(port, 16384, "mrf")
                apps[job] = Chat(port)
                variables += ["LLAMA_API_KEY=@file:" + str(key), "PATH=" + str(RUNTIME / "cuda13") + ";%PATH%"]
            else:
                out = folder / job
                (out / "user").mkdir(parents=True)
                apps[job] = Render(port, out)
                args = comfy_args(port) + ["--output-directory", str(out), "--user-directory",
                                           str(out / "user"), "--temp-directory", str(out / "tmp")]
                variables += ["PYTHONNOUSERSITE=1", "PYTHONPATH=" + str(LOCAL / ".venv/Lib/site-packages"),
                              "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1", "PYTORCH_CUDA_ALLOC_CONF=backend:native"]
                if job == "video":
                    paths = out / "paths.yaml"
                    paths.write_text(json.dumps({"wan": dict(base_path=str(WAN), diffusion_models="diffusion_models",
                                                               text_encoders="text_encoders", vae="vae")}))
                    args += ["--reserve-vram", str(reserve), "--extra-model-paths-config", str(paths)]
            rows.append(dict(Name=job, File=str(args[0]), Folder=str(MODELS if job == "llm" else COMFY),
                             Arguments=subprocess.list2cmdline(args[1:]), Rank=str(3 - rank),
                             AutoPin="true", BudgetMiB="19456", Adapter="llama" if job == "llm" else "comfy",
                             Variables="\n".join(variables), Url=f"http://127.0.0.1:{port}/"))
        plan = ctl("preview", "-", data=rows)
        ctl("apply", "-", "--preview", plan["preview"], data=rows)
        initial = ctl("status")
        revision = initial["revision"]
        ids = {r["name"]: r["id"] for r in initial["rows"]}
        require(set(ids) == set(JOBS), "Catalog mismatch")
        require(ctl("check")["passed"] and ctl("check-gpu")["status"] == "passed", "GPU check failed")
        for job in JOBS:
            print("Starting", job, flush=True)
            status()
            ident = ids[job]
            instance = ctl("start", ident, "--revision", revision)
            service = apps[job]
            service.pid = instance["pid"]
            started[ident] = instance["instance_id"], service.pid
            status()
            if job == "llm":
                service.ready()
                service.stream(clock, True)
            else:
                service.ready_for(graphs[job])
                queue = service.api("/queue")
                require(not queue["queue_running"] and not queue["queue_pending"], "Foreign work")
        before = status()["transfers"]
        print("Submitting video", flush=True)
        asyncio.run(overlap())
        for app in apps.values():
            app.alive()
        later = status()["transfers"]
        reverse = {row: name for name, row in ids.items()}
        result["transfers"] = [
            dict({k: v for k, v in e.items() if k.endswith("bytes") or k in ("sequence", "epoch", "ms", "kind")},
                 app=reverse[e["row"]]) for e in fresh_transfers(before, later)]
        result["same_instances"] = True
        print(json.dumps(measure(result, reference)), flush=True)
        result["matched"] = True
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
                raise ExceptionGroup("Could not stop all trial instances", errors)
        finally:
            key.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--execute", required=True, action="store_true")
    args = parser.parse_args()
    gpu = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
                                   "--format=csv,noheader,nounits"], text=True, timeout=10)
    free, usage, temp = map(float, gpu.split(","))
    require(free >= 21000 and usage <= 20 and temp < 78, "Wait for an idle GPU")
    trial = Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev" / ("three-" + uuid4().hex)
    trial.mkdir(parents=True)
    os.environ["VRAMSHIFT_GLIMMER_HOME"] = str(trial)
    print(trial, flush=True)
    data = dict(passed=False)
    try:
        execute(args.kit.resolve(strict=True), trial, data)
        data["passed"] = True
    finally:
        (trial / "result.json").write_text(json.dumps(data, indent=2))
