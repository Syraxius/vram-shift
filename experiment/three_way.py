"""Local opt-in, three independent server processes and real, overlapping requests."""
import argparse
import asyncio
from contextlib import ExitStack
import json
from pathlib import Path
from types import SimpleNamespace

from controller import Controller
from desktop import reserve_when_ready
from lab import Lab
from pilot import (BUILD, GRAPHS, WAN, Model, ObservedBroker, Renderer, Timeline,
                   manifest, render, require, run)
from qualification import check_three_way


def execute(lean, out, result, timeline, reserve):
    models, graphs, descriptions = {}, {}, {}
    for job, workload in (("image", "qwen"), ("video", "wan")):
        opts = SimpleNamespace(workload=workload, context=16384, budget=19456, pins=8192, wan=WAN,
                               reserve_vram=reserve if job == "video" else None,
                               solo_hold_mib=0, cpu_check=False, lean=lean)
        models[job] = opts
        graphs[job] = json.loads((GRAPHS / (workload + ".json")).read_bytes())
        descriptions[job] = manifest(opts)
    result["inputs"] = descriptions
    with ExitStack() as stack:
        broker = ObservedBroker(Controller(stack, lean), timeline, desktop=True)
        opts = models["image"]
        clients = {}
        for job in ("llm", "image", "video"):
            folder = out / job
            folder.mkdir()
            reserve_when_ready(broker, job, opts.budget, opts.pins)
            if job == "llm":
                model = clients[job] = Model(stack, broker, opts, folder)
                run(broker, model.ready)
                run(broker, model.stream, timeline, True)
            else:
                clients[job] = Renderer(stack, broker, models[job], folder, job)
                run(broker, clients[job].ready_for, graphs[job])
        result["pids"] = {job: c.proc.pid for job, c in clients.items()}

        async def overlap():
            async def photo():
                result["image"] = await render(clients["image"], graphs["image"], model,
                                               "interrupt", timeline)
            async with asyncio.TaskGroup() as tasks:
                async def submit():
                    tasks.create_task(photo())
                result["video"] = await render(clients["video"], graphs["video"], None,
                                               "managed", timeline, submit)

        run(broker, lambda: asyncio.run(overlap()), timeout=1800)
        for client in clients.values():
            client.alive()
        result.update(final_pids={job: c.proc.pid for job, c in clients.items()},
                      restored_bytes=broker.compared, retries=broker.retries, mode="interrupt")
        result["events"].sort(key=lambda e: e["ms"])
        check_three_way(result)
        from qualification import load_archive
        evidence = GRAPHS.parent / "evidence"
        qwen = load_archive(evidence / "windows/qwen-16k")
        wan = load_archive(evidence / "wan-4090")
        def baseline(rows, mode, field):
            return next(r[field] for r in rows if r["mode"] == mode)
        require(result["image"]["pixels_sha256"] == baseline(qwen, "solo", "pixels_sha256")
                and result["image"]["reply_digest"] == baseline(qwen, "interrupt", "reply_digest")
                and result["video"]["pixels_sha256"] == baseline(wan, "solo", "pixels_sha256"),
                "Outputs differ from archived controls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--lean", type=Path, default=BUILD / "vramshift-policy.exe")
    parser.add_argument("--reserve-vram", type=float)
    args = parser.parse_args()
    lab = Lab("Three simultaneous apps", 1)
    folder = BUILD / ("three-" + lab.run)
    folder.mkdir()
    print(folder, flush=True)
    clock = Timeline()
    row = dict(events=clock.events, passed=False)
    if lab.ready("Glimmer + Qwen + Wan"):
        try:
            execute(args.lean, folder, row, clock, args.reserve_vram)
            row["passed"] = True
            lab.done += 1
        except Exception as exc:
            lab.failed += 1
            row["failure"] = type(exc).__name__
            raise
        finally:
            (folder / "result.json").write_text(json.dumps(row, indent=2))
            lab.update("Failed" if lab.failed else "Completed")
