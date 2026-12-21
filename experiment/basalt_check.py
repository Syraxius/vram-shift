"""Windows-only full model check. Only start the configured local engine on a free loopback port."""
import argparse
import asyncio
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

from basalt_client import Basalt
from inference import run
from interrupt_render import ObservedBroker, Timeline
from model_session import listeners
from desktop import CapacityError, Policy, measure, reserve_when_ready
from live import BUILD, Agent
from recipes import ENGINE
from residency import Broker, require


def completion(model):
    reply = model.api("/v1/chat/completions", dict(
        model=model.alias, messages=[{"role":"user", "content":"Please output only the single word NECTAR."}],
        temperature=0, max_tokens=80, enable_thinking=False, stream=False))
    answer = reply["choices"][0]["message"]["content"].strip()
    require(answer.upper().rstrip(".") == "NECTAR", "Wrong or empty response")
    return sha256(answer.encode()).hexdigest()


def rate(model, prefix):
    t = time.monotonic()
    reply = model.api("/v1/chat/completions", dict(model=model.alias,
        messages=[{"role":"user","content":" river"*prefix + " Count upward from 1 to 500."}],
        temperature=0, max_tokens=96, enable_thinking=False, stream=False))
    elapsed = time.monotonic() - t
    answer = reply["choices"][0]["message"]["content"]
    return dict(prompt=reply["usage"]["prompt_tokens"], generated=reply["usage"]["completion_tokens"],
                answer=sha256(answer.encode()).hexdigest(), seconds=elapsed)


def render_check(stack, broker, model, folder, result):
    """Exercise a real render. Basalt is non-streaming here, so record no TTFT."""
    from pilot import GRAPHS, Renderer, render
    from types import SimpleNamespace
    from qualification import check_transfers
    graph = json.loads((GRAPHS / "qwen.json").read_bytes())
    reserve_when_ready(broker, "image", 0)
    result["image_budget_mib"] = broker.budget.rows["image"].cap
    require(result["image_budget_mib"] >= 17000, "Insufficient reclaimable VRAM for the full graph")
    image = Renderer(stack, broker, SimpleNamespace(workload="qwen", cpu_check=False), folder)
    run(broker, image.ready_for, graph)
    result["pids"] = {"basalt":model.proc.pid, "image":image.proc.pid}

    class Request:
        def stream(self, timeline):
            timeline.mark("sent")
            digest = completion(model)
            timeline.mark("response")
            return {"second":digest}

        def infer(self, prompt):
            require(completion(model) == result["first"], "Follow-up answer changed")

    result.update(run(broker, lambda: asyncio.run(render(image, graph, Request(), "interrupt", broker.timeline)),
                      timeout=600))
    events = broker.timeline.events
    steps = [e for e in events if e["event"] == "step"]
    pid, = [e["prompt_id"] for e in events if e["event"] == "submitted"]
    response, = [e["ms"] for e in events if e["event"] == "response"]
    require([s["value"] for s in steps] == list(range(1, 9)) and
            steps[1]["ms"] <= response <= steps[2]["ms"], "Missed interruption")
    window = [e for e in events if steps[1]["ms"] <= e["ms"] <= steps[2]["ms"]]
    require([e["job"] for e in window if e["event"] == "opened"] == ["basalt", "image"] and
            any(e["event"] == "queue_check" and e["running"] == [pid] and not e["pending"] for e in window),
            "Render did not stay active across the handoff")
    image.alive()
    model.alive()
    check_transfers(dict(mode="interrupt", events=events, pids=result["pids"],
                         restored_bytes=broker.compared, retries=broker.retries))
    require(result["first"] == result["second"] and broker.restores >= 2, "Model round trip failed")
    reference = BUILD.parent / "evidence/windows/qwen-16k/observations.jsonl"
    solo = next(json.loads(s) for s in reference.read_text().splitlines() if json.loads(s)["mode"] == "solo")
    require(result["pixels_sha256"] == solo["pixels_sha256"], "Different Qwen pixels")


def main(opts):
    require("basalt" not in listeners(), "Port 8090 in use. Leave the existing service alone.")
    folder = BUILD / ("basalt-" + opts.alias + "-" + uuid.uuid4().hex)
    folder.mkdir()
    print("Isolated test", folder, flush=True)
    host = Path(__file__).with_name("basalt_host.py").resolve()
    args = ["-B", "-u", str(host), "--model", opts.alias, "--port", "8090", "--loopback"]
    if opts.elastic:
        args.append("--lab-elastic")
    if opts.resident_gib is not None:
        args.extend(["--resident-gib", str(opts.resident_gib)])
    args = subprocess.list2cmdline(args)
    preset = dict(Arguments=args, File=sys._base_executable, Folder=str(ENGINE),
                  Variables=f"TEMP={folder}\nTMP={folder}")
    start = time.monotonic()
    result = dict(model=opts.alias, budget=opts.budget, passed=False, resident_gib_override=opts.resident_gib,
                  engine_sha256=sha256((ENGINE / "bin/basalt.exe").read_bytes()).hexdigest(),
                  dll_sha256=sha256((BUILD / "nvsb-apps.dll").read_bytes()).hexdigest())
    candidate = BUILD.parent / "candidate.json"
    if candidate.exists():
        result.update(json.loads(candidate.read_bytes()))
    try:
        with ExitStack() as stack:
            policy = Policy(stack, opts.lean)
            broker = (ObservedBroker(policy, Timeline(), desktop=True) if opts.qwen_render else
                      Broker(policy, inference=True, desktop=True))
            broker.classes["basalt"] = "llm"
            reserve_when_ready(broker, "basalt", opts.budget)
            model = Basalt(stack, broker, "basalt", preset, folder)
            run(broker, model.ready, timeout=480)
            require("basalt" in broker.ready and broker.owner == "basalt", "No active CUDA lease")
            result["ready_s"] = time.monotonic()-start
            print("Loaded", round(result["ready_s"], 2), flush=True)
            result["first"] = run(broker, completion, model, timeout=360)
            status = broker.command("status", "status")
            result["status"] = vars(status)
            result["commit_left_mib"] = measure().commit
            require(status.blocks and status.kind == "status", "Untracked or unsupported allocator")
            if opts.rates:
                result["rates"] = [run(broker, rate, model, 0, timeout=360)]
            if opts.elastic:
                result["elastic"] = {}
                for target in ((18432,) if opts.qwen_render else (16384, None)):
                    free = measure().free
                    t = time.monotonic()
                    run(broker, model.api, "/v1/vram", {"reserve_mib": target}, timeout=150)
                    result["elastic"][str(target)] = dict(elapsed_s=time.monotonic()-t,
                        delta_free_mib=measure().free-free, free_mib=measure().free)
                    start_resize_answer = time.monotonic()
                    answer = run(broker, completion, model, timeout=360)
                    result["elastic"][str(target)]["completion_s"] = time.monotonic()-start_resize_answer
                    require(answer == result["first"], "Answer changed after resize")
                    if opts.rates:
                        result["rates"].append(run(broker, rate, model, 0, timeout=360))
            if opts.rates:
                result["context_test"] = run(broker, rate, model, 130850, timeout=1200)
                require(130000 < result["context_test"]["prompt"] < 131072, "Incorrect context")

            if opts.qwen_render:
                result["events"] = broker.timeline.events
                render_check(stack, broker, model, folder, result)
                if opts.elastic:
                    run(broker, model.api, "/v1/vram", {"reserve_mib": None}, timeout=150)
                    require(run(broker, completion, model, timeout=360) == result["first"], "Cache recovery failed")
                    result["reset_free_mib"] = measure().free
                result.update(passed=True, bytes_verified=broker.compared, restores=broker.restores,
                              grants=broker.epoch, retries=broker.retries)
                return
            # Use a second process to take the lease after the model is idle.
            reserve_when_ready(broker, "image", 256)
            kit = Path(__file__).with_name("kit.py").resolve()
            image = Agent(stack, "image", [sys._base_executable, "-B", kit, "--worker", folder, "image", 1],
                          broker, target=sys._base_executable, inference_cwd=folder, log_dir=folder)
            broker.wait((folder / "image-ready").exists, 90)
            require(broker.owner == "image", "No handoff to second worker")
            result["second"] = run(broker, completion, model, timeout=360)
            require(result["first"] == result["second"], "Different completion after restore")
            require(broker.owner == "basalt", "No automatic model restore")
            (folder / "image-0").touch()
            broker.wait((folder / "image-0.pass").exists, 90)
            image.alive()
            model.alive()
            require(broker.restores == 2 and broker.owner == "image", "Round trip incomplete")
            result.update(passed=True, bytes_verified=broker.compared, restores=broker.restores,
                          grants=broker.epoch, retries=broker.retries)
    except Exception as exc:
        result["failure"] = type(exc).__name__
        if isinstance(exc, CapacityError):
            result["deficit"] = str(exc)
        raise
    finally:
        result["seconds"] = round(time.monotonic()-start, 3)
        (folder / "report.json").write_text(json.dumps(result, indent=2))
        print(json.dumps({k:v for k,v in result.items() if k != "events"}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--alias", choices=("unbound","deepseek"), required=True)
    parser.add_argument("--budget", type=int, default=19456)
    parser.add_argument("--resident-gib", type=int)
    parser.add_argument("--qwen-render", action="store_true")
    parser.add_argument("--elastic", action="store_true")
    parser.add_argument("--rates", action="store_true")
    parser.add_argument("--lean", type=Path, default=BUILD / "vramshift-policy.exe")
    main(parser.parse_args())
