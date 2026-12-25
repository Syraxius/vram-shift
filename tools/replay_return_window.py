"""Replay the Windows return-window trials without CUDA or model files."""

import json
import math
import re
from pathlib import Path
from statistics import median

EVIDENCE = Path(__file__).resolve().parents[1] / "evidence" / "auto-return-4090.jsonl"
WORKER = "cd86b97578170a2f0fafd98cc9cdcbb8113753171e39f1ad2c8d58f18408b786"
FOLLOWUP = EVIDENCE.with_name("auto-return-followup-4090.jsonl")
BOUNDED = "6eea388810c9350c30ab754801e45f581f677b78c7dca47d0a1ec9ddc89a8f85"
CANDIDATE = EVIDENCE.with_name("auto-alpha6-return-4090.jsonl")
FINAL = EVIDENCE.with_name("auto-alpha6-final-4090.jsonl")
FINAL_ORDER = {"muse": "dhhd", "big": "dhhddh", "video": "hddhhd", "long": "hddh"}
# Cross-built from release commit 156d41070f15c6dc4a3feec405a2ce7eb27c7e3e.
FINAL_WORKER = "5e037b2b723b407af95123143506c5c953dfca344bce1f649cbbb3f6c085b9bb"
# Local cross-build of the Windows worker in the first alpha.6 candidate. The GitHub
# installer is a separate build with its own provenance and checks.
ALPHA6 = "cf47493cc7dfb3b24bdad94c4f603779d9c6811b025f149437e7c3511efeb272"
# Run order, context, input tokens, sampling steps, question step, frames.
CASES = {
    "muse": ("dhhdhddh", 131072, 197, 8, 2, 1),
    "big": ("hddh", 8192, 139, 8, 2, 1),
    "video": ("dhhd", 131072, 197, 24, 6, 9),
    "long": ("hddh", 131072, 7223, 8, 2, 1),
}


def read(followup=False):
    source = FOLLOWUP if followup else EVIDENCE
    return [json.loads(line) for line in source.read_text().splitlines()]


def require(ok, label):
    if not ok:
        raise ValueError(label)


def check_row(r, worker=WORKER):
    managed = r["mode"] == "high"
    require(r["mode"] in ("direct", "high") and
            r["library"] == (worker if managed else "native"), "unexpected worker")
    require(len(r["driver"]) == 2 and all(
        x["windows"] is True and x["injected"] is managed and x["checks"] > 0
        for x in r["driver"]), "worker identity")
    _, context, prompt, steps, trigger, frames = CASES[r["workload"]]
    require((r["context"], r["prompt_tokens"], r["step"], r["frames"]) ==
            (context, prompt, trigger, frames), "workload")
    if r["workload"] == "big":
        require(r["llm_buffer"] == "21315.24 MiB", "llama.cpp auto-fit")
    for k, n in (("answer_sha256", 2), ("image_sha256", 2), ("control_sha256", 3)):
        h = r[k]
        require(len(h) == n and len(set(h)) == 1 and re.fullmatch("[a-f0-9]{64}", h[0]), k)
    require(re.fullmatch("[a-f0-9]{64}", r["graph"]), "graph")
    progress = r["progress"]
    require([p[0] for p in progress] == list(range(1, steps+1)) and
            all(0 < x[1] <= y[1] for x, y in zip(progress, progress[1:])) and
            progress[-1][1]*1000 <= r["render"]+1, "sampler progress")
    q = r["question"]
    require(-3 <= q - 1000*progress[trigger-1][1] < 500 and
            0 < q < r["render"], "question trigger")
    ticks = r["tokens"]
    require(len(ticks) == 128 and ticks == sorted(ticks) and
            0 < ticks[0] <= ticks[-1] <= r["reply"] and
            abs(ticks[0]-r["first"]) <= .1 and
            round(max(y-x for x, y in zip(ticks, ticks[1:])), 2) == r["gap"], "stream")
    require(all(math.isfinite(r[k]) and r[k] > 0 for k in
                ("solo", "reference", "first", "gap", "reply", "render", "both")) and
            abs(r["both"]-max(q+r["reply"], r["render"])) < 1, "two clocks")
    require(0 < r["initial_control"] <= r["interval"]-r["reference"]+1 and
            abs(r["sequence"]-r["interval"]-r["both"]) < 1, "warmup included")
    turns = r["turns"]
    require(bool(turns) == managed, "unexpected controller state")
    if managed:
        require(all(0 <= t < r["render"]-q+1 for t, _, _ in turns) and
                [t for t, _, _ in turns] == sorted(t for t, _, _ in turns), "turn clock")
        require(any(a == "active" and x <= r["first"] + 2 and
                    any(b == "active" and y > x for y, _, b in turns)
                    for x, a, _ in turns), "GPU return")


def replay(rows, followup=False):
    order = {k: v[0] for k, v in CASES.items()}
    if followup:
        order = {"muse": "dhhd", "big": "dh", "video": "hd", "long": "hddh"}
    return compare(rows, BOUNDED if followup else WORKER, order)


def compare(rows, worker, expected):
    require({r["workload"] for r in rows} == set(CASES), "workloads")
    for r in rows:
        check_row(r, worker)
    for frames in {config[-1] for config in CASES.values()}:
        same = [r for r in rows if r["frames"] == frames]
        require(len({(r["graph"], r["image_sha256"][0]) for r in same}) == 1,
                "matched workflow and pixels")
    results = {}
    for name, order in expected.items():
        subset = [r for r in rows if r["workload"] == name]
        require("".join(r["mode"][0] for r in subset) == order and
                all(r["pair"] == i//2+1 for i, r in enumerate(subset)), "pair order")
        require(len({r["answer_sha256"][0] for r in subset}) == 1, "matched replies")
        metrics = ("solo", "first", "gap", "reply", "both", "sequence")
        results[name] = {
            mode: {k: round(median(r[k] for r in subset if r["mode"] == mode), 3)
                   for k in metrics} for mode in ("direct", "high")}
    return results


def both_stages():
    initial, extended = read(), read(True)
    result = {"initial": replay(initial), "bounded": replay(extended, True)}
    for name in CASES:
        require(len({(r["graph"], r["image_sha256"][0], r["answer_sha256"][0])
                     for r in initial + extended if r["workload"] == name}) == 1,
                "same inputs and outputs across builds")
    return result


PRESSURE = EVIDENCE.with_name("auto-alpha6-pressure-4090.jsonl")
EXTRA = "4bdce40a71a7155516b6fabd71511061312b70eb7ba63fede63eee98cb12f4ac"


def pressure_results(rows=None):
    if rows is None:
        rows = [json.loads(line) for line in PRESSURE.read_text().splitlines()]
    require(len(rows) == 4, "four desktop pressure launches")
    ref = next(r for r in read(True) if r["workload"] == "long")
    timings = []
    for i, (r, worker) in enumerate(zip(rows, (EXTRA, ALPHA6, ALPHA6, EXTRA))):
        require(r["workload"] == "long" and r["mode"] == "high" and r["pair"] == i//2 + 1 and
                r["pressure_mib"] == 384, "same pressure, prompt and priority")
        check_row(r, worker)
        require(all(r[k] == ref[k] for k in ("graph", "image_sha256", "answer_sha256", "control_sha256")),
                "pressure outputs")
        timings.append(dict(policy="extra_margin" if worker == EXTRA else "candidate",
                            pressure_mib=r["pressure_mib"], first=r["first"], reply=r["reply"], both=r["both"]))
    return timings


def alpha6_results(rows=None, *, final=False):
    file, worker = (FINAL, FINAL_WORKER) if final else (CANDIDATE, ALPHA6)
    if rows is None:
        rows = [json.loads(line) for line in file.read_text().splitlines()]
    order = FINAL_ORDER if final else {"muse": "dh", "big": "dhhd", "video": "hd", "long": "hddh"}
    summary = compare(rows, worker, order)
    references = {r["workload"]: r for r in read(True) if r["mode"] == "direct"}
    for r in rows:
        ref = references[r["workload"]]
        require(r["question"] + r["reply"] < r["render"], "reply must arrive during the render")
        require(all(r[k] == ref[k] for k in ("graph", "image_sha256", "answer_sha256", "control_sha256")),
                "new experiment must use the original outputs")
    return summary


def faster_pairs():
    """Count strict wins per metric. Ties count for neither method."""
    rows = [json.loads(line) for line in FINAL.read_text().splitlines()]
    alpha6_results(rows, final=True)
    pairs = {}
    for r in rows:
        pairs.setdefault((r["workload"], r["pair"]), {})[r["mode"]] = r
    return {key: sum(p["high"][key] < p["direct"][key] for p in pairs.values())
            for key in ("first", "gap", "reply", "both", "sequence", "solo", "initial_control")}


if __name__ == "__main__":
    print(json.dumps({**both_stages(), "pressure": pressure_results(), "alpha6_candidate": alpha6_results(),
                      "alpha6_faster_pairs": faster_pairs(), "alpha6_source": alpha6_results(final=True)}, indent=2))
