"""A matched dependency test. Every engine runs four identical two-step subgraphs."""

import copy
import json
import re
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_stack import Trial, ms, require, sha, transfers


def segment(original, start, latent):
    graph = copy.deepcopy(original)
    require(start in (0, 2, 4, 6) and bool(start) == bool(latent), "Wrong checkpoint")
    spec = graph["14"]["inputs"]
    require(spec["steps"] == 8 and spec["sampler_name"] == "euler", "Expected eight Euler steps")
    graph["14"]["class_type"] = "KSamplerAdvanced"
    spec.pop("controls", None)
    spec.pop("denoise")
    spec.update(
        noise_seed=spec.pop("seed"),
        start_at_step=start,
        end_at_step=start + 2,
        add_noise="disable" if start else "enable",
        return_with_leftover_noise="disable" if start == 6 else "enable",
    )
    if start:
        require(re.fullmatch(r"boundary_[0-9]{5,}_[.]latent", latent), "Unexpected checkpoint name")
        graph["9"] = dict(class_type="LoadLatent", inputs=dict(latent=latent + " [output]"))
    if start != 6:
        del graph["15"]
        graph["16"] = dict(
            class_type="SaveLatent", inputs=dict(samples=["14", 0], filename_prefix="boundary")
        )
    return graph


def invoke(trial, graph):
    row = trial.args.comfy
    job = trial.request(row, "/prompt", dict(prompt=graph, client_id=uuid.uuid4().hex))["prompt_id"]
    require(re.fullmatch("[a-zA-Z0-9_-]+", job), "Invalid prompt ID")
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        item = trial.request(row, "/history/" + job).get(job)
        if item:
            require(
                item["status"]["completed"] and item["status"]["status_str"] == "success",
                "Could not finish this segment",
            )
            return job, item["outputs"]["16"]
        time.sleep(0.05)
    raise TimeoutError("Check the segment before any further action")


def barriers(trial, reference, before, switch_back=None):
    result, args = trial.result, trial.args
    require(args.steps == [2, 4, 6] and args.node == "14", "Expected steps 2, 4 and 6")
    stages = result["segments"] = []
    replies = result["reply_sha256"] = []
    result.update(protocol="checkpoint-v1", warmup_sha256=reference)
    latent = None
    jobs = set()
    start = time.perf_counter()
    for offset in range(0, 8, 2):
        graph = segment(trial.graph, offset, latent)
        stage = dict(
            step=offset + 2,
            graph_sha256=sha(json.dumps(graph, sort_keys=True).encode()),
            submitted_ms=ms(time.perf_counter() - start),
        )
        stages.append(stage)
        job, out = invoke(trial, graph)
        require(job not in jobs, "Duplicate segment")
        jobs.add(job)
        ready = time.perf_counter()
        stage["ready_ms"] = ms(ready - start)
        print("Segment", stage["step"], stage["ready_ms"], flush=True, file=sys.stderr)
        if offset == 6:
            result["total_ms"] = stage["ready_ms"]
            result["frame_sha256"] = trial.frames(job)
            break
        (file,) = out["latents"]
        require(file["type"] == "output" and not file["subfolder"], "Unexpected latent folder")
        latent = file["filename"]
        trial.check_empty()
        if args.mode == "native" and not switch_back:
            trial.request(args.comfy, "/free", dict(unload_models=True, free_memory=True))
            trial.released()
        first, end, digest = trial.ask()
        stage.update(first_token_ms=ms(first - ready), completion_ms=ms(end - ready))
        replies.append(digest)
        require(digest == reference, "No permission to continue from this answer")
        if switch_back:
            switch_back()
        elif args.mode == "native":
            trial.released()
    trial.check_empty()
    trial.active = False
    result["matches_warmup"] = replies == [reference] * 3
    if args.mode != "native":
        result["round_trips"] = transfers(before, trial.status()["transfers"], args.llm, args.comfy, 3)


class SegmentedTrial(Trial):
    async def probe(self, reference, before):
        barriers(self, reference, before)


if __name__ == "__main__":
    import tools.check_stack as checker

    sys.exit(checker.main(SegmentedTrial))
