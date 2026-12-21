"""Windows comparison with a caller-provided llama-swap binary and isolated local fixtures."""

import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import psutil
from recipes import defaults, port_of

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_stack import Trial, connected, require, sha, validate_graph

ROOT = Path(__file__).resolve().parents[1]


class Swap(Trial):
    """Wait for a completed job before asking the proxy to replace ComfyUI."""

    saved = None

    def request(self, row, path, *args, **kwargs):
        if row == self.args.llm and path == "/completion":
            path = "/upstream/glimmer/completion"
        return super().request(row, path, *args, **kwargs)

    def release_native(self, job):
        self.check_empty()
        self.saved = self.frames(job)

    def check_empty(self):
        if self.saved is None:
            super().check_empty()

    def frames(self, job):
        return self.saved or super().frames(job)


def cmd(row):
    return subprocess.list2cmdline([Path(row["File"]).as_posix()]) + " " + row["Arguments"]


def run(exe, control, root, result):
    a, b = [next(r for r in defaults() if r["Adapter"] == kind) for kind in ("llama", "comfy")]
    lp, cp = port_of(a), port_of(b)
    with socket.socket() as proxy:
        proxy.bind(("127.0.0.1", 0))
        port = proxy.getsockname()[1]
        for check in (lp, cp):
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", check))
    measure = (
        subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,driver_version,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            text=True,
        )
        .strip()
        .split(", ")
    )
    gpu, driver, total, free = measure
    require(
        int(free) >= 21000
        and driver == control["hardware"]["driver"]
        and gpu == control["hardware"]["gpu"],
        "Expected the same idle GPU.",
    )
    data = (ROOT / "workflows/qwen.json").read_bytes()
    args = argparse.Namespace(
        llm="llama",
        comfy="comfy",
        mode="native",
        node=control["node"],
        timeout=300,
        steps=control["steps"],
    )
    trial = Swap(args, result)
    trial.graph = json.loads(data)
    trial.total = validate_graph(trial.graph, args.node, args.steps)
    require(
        control["passed"]
        and control["mode"] == "native"
        and control["cache_prompt"] is False
        and control["graph_sha256"] == sha(data),
        "Different control.",
    )
    result.update(
        mode="llama-swap",
        binary_sha256=sha(exe.read_bytes()),
        graph_sha256=sha(data),
        cache_prompt=False,
        hardware=control["hardware"],
        node=args.node,
        steps=args.steps,
    )
    (root / "user").mkdir()
    script = (Path(b["Folder"]) / "main.py").as_posix()
    b["Arguments"] = b["Arguments"].replace("main.py", subprocess.list2cmdline([script]))
    b["Arguments"] += " " + subprocess.list2cmdline(
        [
            "--output-directory",
            root.as_posix(),
            "--user-directory",
            (root / "user").as_posix(),
            "--temp-directory",
            (root / "temp").as_posix(),
        ]
    )
    config = dict(
        healthCheckTimeout=180,
        models=dict(
            glimmer=dict(cmd=cmd(a), proxy=f"http://127.0.0.1:{lp}", ttl=0),
            comfyui_auto=dict(
                cmd=cmd(b), proxy=f"http://127.0.0.1:{cp}", ttl=0, checkEndpoint="/system_stats"
            ),
        ),
    )
    path = root / "config.yaml"
    path.write_text(json.dumps(config), encoding="utf8")
    env = os.environ.copy()
    for row in (a, b):
        for line in row["Variables"].splitlines():
            name, value = line.split("=", 1)
            if name != "LLAMA_API_KEY":
                env[name] = os.path.expandvars(value)
    env.pop("LLAMA_API_KEY", None)
    with (root / "service.log").open("wb") as log:
        proc = subprocess.Popen(
            [exe, "-config", path, "-listen", f"127.0.0.1:{port}"],
            cwd=a["Folder"],
            env=env,
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            deadline = time.monotonic() + 15
            while proc.poll() is None and not connected(proc.pid, port) and time.monotonic() < deadline:
                time.sleep(0.1)
            trial.ports = {"llama": port, "comfy": cp}
            trial.started["llama"] = ("proxy", proc.pid)

            def children():
                return psutil.Process(proc.pid).children(recursive=True)

            _, _, baseline = trial.ask()
            (first,) = [p for p in children() if connected(p.pid, lp)]
            trial.request("llama", "/comfyui/system_stats")
            (renderer,) = [p for p in children() if connected(p.pid, cp)]
            require(not first.is_running(), "First server still active.")
            trial.started["comfy"] = ("renderer", renderer.pid)
            trial.check_empty()
            if control.get("protocol") == "checkpoint-v1":
                from step_barriers import barriers

                def switch_back():
                    nonlocal renderer
                    require(not renderer.is_running(), "Renderer was not replaced")
                    (model,) = [p for p in children() if connected(p.pid, lp)]
                    trial.request("llama", "/comfyui/system_stats")
                    (renderer,) = [p for p in children() if connected(p.pid, cp)]
                    require(not model.is_running(), "Model was not replaced")
                    trial.started["comfy"] = ("renderer", renderer.pid)

                barriers(trial, baseline, [], switch_back)
                require(
                    [s["graph_sha256"] for s in result["segments"]]
                    == [s["graph_sha256"] for s in control["segments"]],
                    "Different checkpoints.",
                )
            else:
                asyncio.run(trial.probe(baseline, []))
                (second,) = [p for p in children() if connected(p.pid, lp)]
                require(not renderer.is_running() and second != first, "Unexpected process lifetime.")
            result.update(
                same_instances=False,
                matches_control=all(
                    result[k] == control[k] for k in ("warmup_sha256", "reply_sha256", "frame_sha256")
                ),
            )
            require(result["matches_control"], "Different outputs.")
        finally:
            if proc.poll() is None:
                owned = psutil.Process(proc.pid).children(recursive=True)
                try:
                    trial.request("llama", "/api/models/unload", {}, binary=True)
                finally:
                    proc.terminate()
                    proc.wait(timeout=10)
                    for process in owned:
                        if process.is_running():
                            process.terminate()
                    _, alive = psutil.wait_procs(owned, timeout=10)
                    require(not alive, "Check test server cleanup.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--control", type=Path, required=True)
    args = parser.parse_args()
    folder = Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev" / ("swap-" + uuid4().hex)
    folder.mkdir()
    print("Local trial", folder, flush=True)
    result = dict(passed=False)
    try:
        run(args.exe.resolve(), json.loads(args.control.read_bytes()), folder, result)
        result["passed"] = True
    finally:
        (folder / "report.json").write_text(json.dumps(result, indent=2))
