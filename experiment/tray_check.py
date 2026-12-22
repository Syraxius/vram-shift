"""Windows real app check through the packaged row controller, with an isolated catalog."""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
from uuid import uuid4

from pilot import GRAPHS, WAN, Model, Renderer, Timeline, render
from recipes import defaults, port_of
from residency import require
from server_client import listener


class LocalModel(Model):
    def __init__(self, port, key, pid):
        self.port, self.key, self.pid = port, key, pid
        self.tokenized = False
        self.prefix = " river" * 65536 + "\n"

    def alive(self):
        require(listener(self.port) == self.pid, "Model process changed")


class LocalRenderer(Renderer):
    def __init__(self, port, out):
        self.port, self.out = port, out


def main(package, workload, agent_loop=False, video_models=None, coding=None, record=None, soak=None):
    # The packaged controller uses Windows byte-range locks. Keep control
    # files on a local Windows volume even when the checkout lives on WSL.
    root = Path(os.environ["LOCALAPPDATA"]) / "VRAMShift-Dev" / ("tray-trial-" + uuid4().hex)
    data = root / "VRAMShift"
    data.mkdir(parents=True)
    print("Test directory", root, flush=True)
    state = data / "runtime.json"
    key = secrets.token_hex(24)
    catalog = []
    env = dict(os.environ, LOCALAPPDATA=str(root))
    def agent(*args):
        run = subprocess.run([package / "vramshiftctl.exe", *args],
                             env=env, capture_output=True, timeout=900)
        reply = json.loads(run.stdout)
        if run.returncode:
            raise RuntimeError(reply["error"])
        return reply["result"]
    rows = {}
    fresh = None
    targets = ("llama", "comfy", "video") if soak else ("llama", "comfy")
    for role in targets:
        adapter = "comfy" if role == "video" else role
        entry = next(p for p in defaults() if p["Adapter"] == adapter)
        entry.pop("Id", None)
        port = port_of(entry)
        if role == "video":
            from inference import vacant_port
            fresh = vacant_port()
            entry["Name"] += " Video"
            entry["Arguments"] = entry["Arguments"].replace("--port " + str(port), "--port " + str(fresh))
            entry["Url"] = entry["Url"].replace(":" + str(port), ":" + str(fresh))
            entry["Rank"] = 1
            port = fresh
        require(port and not listener(port), "Leave existing service alone")
        if adapter == "llama":
            entry["Variables"] = "\n".join(
                ("LLAMA_API_KEY=@file:" + str(root / "trial.key") if line.startswith("LLAMA_API_KEY=") else line)
                for line in entry["Variables"].splitlines())
        else:
            output = root / role if soak else root
            (output / "user").mkdir(parents=True)
            entry["Arguments"] += " " + subprocess.list2cmdline([
                "--output-directory", str(output), "--user-directory", str(output / "user"),
                "--temp-directory", str(output / "temp")])
            if soak:
                entry["Arguments"] += " --cache-none"
            if role == "video" or (not soak and (workload == "wan" or video_models)):
                if video_models:
                    (root / "input").mkdir()
                    entry["Arguments"] += " " + subprocess.list2cmdline(["--input-directory", str(root / "input")])
                paths = root / "paths.yaml"
                paths.write_text(json.dumps({"wan": {"base_path": str(video_models or WAN), "diffusion_models": "diffusion_models",
                    "text_encoders": "text_encoders", "vae": "vae"}}))
                entry["Arguments"] += " " + subprocess.list2cmdline(["--reserve-vram", "8.5",
                                                                    "--extra-model-paths-config", str(paths)])
        catalog.append({k: str(v).lower() if isinstance(v, bool) else str(v) for k,v in entry.items()})
    config = root / "input.json"
    config.write_text(json.dumps(catalog))
    plan = agent("preview", config)
    applied = agent("apply", config, "--preview", plan["preview"])
    for entry in applied["changes"]:
        role = "video" if fresh is not None and entry["port"] == fresh else entry["adapter"]
        rows[role] = entry["id"], entry["port"]
    require(all(c["action"] == "keep" for c in agent("preview", config)["changes"]), "Duplicate configuration")

    def instances():
        if not state.exists():
            return {}
        return {i["row"]: i for i in json.loads(state.read_bytes())["instances"].values()}

    def stop(row):
        import time
        item = instances().get(row)
        if item:
            for attempt in range(121):
                try:
                    agent("stop", row, "--token", item["token"])
                    return
                except RuntimeError as exc:
                    if "app is busy" not in str(exc).lower() or attempt == 120:
                        raise
                    time.sleep(1)

    def start(row):
        info = agent("start", row, "--revision", agent("status")["revision"])
        require(info["token"] == instances()[row]["token"], "Started instance mismatch")
        return info["instance_id"]

    a, llm_port = rows["llama"]
    b, image_port = rows["comfy"]
    raw = (package / "manifest.json").read_bytes()
    result = dict(passed=False, revision=json.loads(raw)["revision"], workload=workload,
                  manifest_sha256=sha256(raw).hexdigest(), context=131072, catalog_idempotent=True)
    try:
        (root / "trial.key").write_text(key)
        start(a)
        llm = LocalModel(llm_port, key, instances()[a]["pid"])
        require(llm.http("/props")[1]["default_generation_settings"]["n_ctx"] == 131072, "Wrong context")
        if coding:
            # Fixed public sources only. Never sample a user's checkout or conversation.
            sources = ["catalog", "cli", "groups", "session", "watch", "windows"]
            files = GRAPHS.parent / "runtime/src"
            llm.prefix = "Review the following VRAMShift Rust modules.\n" + "".join(
                "\n// " + f + ".rs\n" + (files / (f + ".rs")).read_text(encoding="utf-8") for f in sources)
            llm.completion_suffix = ("\nWrite a Rust regression test and explain how it prevents a stale Stop "
                                     "command from stopping a replacement worker. Include the failure path.\n"
                                     "Here is a test for the supervisor:\n" + chr(96)*3 + "rust\n#[test]\nfn ")
            llm.completion_limit = 256
            result.update(coding=coding, prefix_sha256=sha256(llm.prefix.encode()).hexdigest())
        if not agent_loop:
            llm.stream(Timeline(), True)
        renderer_id = start(b)
        if soak:
            start(rows["video"][0])
        before = instances()
        require(set(before) == {r for r, _ in rows.values()}, "Missing rows")
        result["budgets_mib"] = {k:before[row]["budget"] for k,(row,_) in rows.items()}
        print("Rows started", result["budgets_mib"], flush=True)
        server = LocalRenderer(image_port, root.resolve())
        if soak:
            from windows_soak import exercise
            servers = {kind: (rows[role][0], LocalRenderer(rows[role][1], root / role))
                       for kind, role in (("qwen", "comfy"), ("wan", "video"))}
            exercise(soak, servers, llm, state, a, result)
            stop(rows["video"][0])
            stop(b)
            stop(a)
            require(not instances(), "Workers left running")
            result.update(cleanup_complete=True, passed=True)
            return
        graph = json.loads((GRAPHS / (workload + ".json")).read_bytes())
        result["frames"] = graph["9"]["inputs"].get("length", 1)
        if agent_loop:
            from agent_loop import run

            def watch(job, seconds):
                event = agent("watch", b, "--instance", renderer_id, "--prompt", job, "--timeout", str(seconds))
                require(event["prompt_id"] == job and event["instance_id"] == renderer_id, "Unexpected job")
                return event["event"]

            video = json.loads((GRAPHS / "i2v.json").read_bytes()) if video_models else None
            capture = None
            if record:
                from record_agent import Capture
                capture = Capture(record, llm, server, agent)
                result["client"] = "codex exec"
            try:
                run(llm, server, graph, watch, result, video, capture)
            finally:
                if capture:
                    capture.close(result)
            after = instances()
            require(all(before[r]["token"] == after[r]["token"] and before[r]["pid"] == after[r]["pid"]
                        for r in (a,b)), "Replaced worker")
            result["telemetry"] = json.loads(state.read_bytes())["telemetry"]
            require(result["telemetry"]["restored"] > 0, "No restored bytes")
            if capture:
                require(result["interrupted"] and result["resumed"], "Missing mid-sampler reply and resume")
                capture.finish()
            result.update(same_instances=True, passed=True)
            return
        watchers = []
        class StopDuringRender(Timeline):
            def mark(self, event, **fields):
                super().mark(event, **fields)
                print("Event", event, self.events[-1]["ms"], fields.get("value", fields.get("prompt_id","")), flush=True)
                if event == "submitted":
                    for seconds in (1, 600):
                        watchers.append(subprocess.Popen([
                            package / "vramshiftctl.exe", "watch", b, "--instance", renderer_id,
                            "--prompt", fields["prompt_id"], "--timeout", str(seconds)],
                            stdout=subprocess.PIPE, env=env))
                if event == "execution_start":
                    try:
                        agent("stop", b, "--token", before[b]["token"])
                    except RuntimeError as exc:
                        require("app is busy" in str(exc).lower(), "Unexpected stop refusal")
                    else:
                        raise RuntimeError("Stop accepted during a render")
                    result["busy_stop_refused"] = True
        trace = StopDuringRender()
        try:
            result.update(asyncio.run(render(server, graph, llm, "defer" if coding == "defer" else "interrupt", trace)))
            result["watch"] = []
            for watcher in watchers:
                reply = json.loads(watcher.communicate(timeout=12)[0])["result"]
                require(watcher.returncode == 0 and reply["prompt_id"] == trace.events[0]["prompt_id"]
                        and reply["instance_id"] == renderer_id, "Wrong watch target")
                result["watch"].append(reply["event"])
            require(result["watch"] == ["timeout", "completed"], "Missing alarm or completion")
        finally:
            for watcher in watchers:
                if watcher.poll() is None:
                    watcher.kill()
                    watcher.wait()
        result["events"] = trace.events
        result["telemetry"] = json.loads(state.read_bytes())["telemetry"]
        require(result["cached"] >= (16000 if coding else 50000) and result["telemetry"]["restored"] > 0, "No cache reuse or restore")
        steps = [e for e in trace.events if e["event"] == "step"]
        response, = [e for e in trace.events if e["event"] == "response"]
        require([s["value"] for s in steps] == list(range(1,graph["14"]["inputs"]["steps"]+1)) and
                (steps[-1]["ms"] < response["ms"] if coding == "defer" else
                 steps[1]["ms"] <= response["ms"] <= steps[2]["ms"]), "Unexpected response order")
        after = instances()
        require(all(before[row]["token"] == after[row]["token"] and before[row]["pid"] == after[row]["pid"]
                    for row in (a, b)), "Process replaced")
        result["same_instances"] = True
        agent("stop", b, "--token", before[b]["token"])
        require(list(instances()) == [a], "Individual stop failed")
        llm.infer("The ivory cup was")
        agent("stop", a, "--token", before[a]["token"])
        require(not instances(), "Workers left running")
        result["independent_stop"] = True
        result["followup"] = True
        result["passed"] = True
        print("PASS 131K,", coding or "interrupt", workload, "individual stop and follow-up", result["cached"], flush=True)
    finally:
        # Attempt all cleanup even when a worker or a report write fails.
        with ExitStack() as cleanup:
            cleanup.callback((root / "trial.key").unlink, missing_ok=True)
            cleanup.callback(config.unlink, missing_ok=True)
            for row, _ in rows.values():
                cleanup.callback(stop, row)
            (root / "report.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--workload", choices=("qwen", "wan"), default="qwen")
    parser.add_argument("--agent-loop", action="store_true")
    parser.add_argument("--video-models", type=Path, help="Continue the agent demo with local Wan 2.2 weights")
    parser.add_argument("--coding", choices=("defer", "interrupt"))
    parser.add_argument("--record", type=Path, help="New directory for the isolated Codex recording")
    args = parser.parse_args()
    if args.record and not args.video_models:
        parser.error("Recording requires the image-to-video fixture")
    if args.video_models:
        args.agent_loop = True
        args.video_models = args.video_models.resolve(strict=True)
        from pilot import digest
        for name, size, sha in json.loads((GRAPHS / "i2v-models.json").read_bytes())["files"]:
            path = args.video_models / name
            require(path.stat().st_size == size and digest(path) == sha, "Wrong video model " + name)
    if args.agent_loop and args.workload != "qwen":
        parser.error("The agent demo requires the Qwen image graph.")
    if args.coding and args.agent_loop:
        parser.error("Use one workload at a time")
    main(args.package.resolve(), args.workload, args.agent_loop, args.video_models, args.coding, args.record)
