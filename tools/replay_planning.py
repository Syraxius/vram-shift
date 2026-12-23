"""Recompute pair totals and print study inputs for offline controller checks."""
import argparse
import json
from pathlib import Path
import re

if __package__:
    from .replay_joint import study, validate_row
else:
    from replay_joint import study, validate_row

ARCHIVE = Path(__file__).resolve().parents[1] / "evidence/planning.json"
LINUX = ("packed", "split", "packed2", "split2", "gpu")
WINDOWS = ("separate", "spread")
MODES = ("serial", "concurrent")


def check(condition):
    if not condition:
        raise ValueError("Unexpected planning evidence")


def finish(timing):
    return max(timing["reply_us"], timing["background_us"])


def cases(row):
    return [pair for rnd in row["rounds"] for pair in rnd]


def compare(observations, outputs):
    for pair in observations:
        a, b = (pair[m] for m in MODES)
        for mode in MODES:
            t = pair[mode]
            check(all(type(t[k]) is int for k in
                      ("ready_us", "sent_us", "first_us", "reply_us", "background_us", "free_mib")))
            check(0 < t["ready_us"] <= t["sent_us"] < t["first_us"] <= t["reply_us"])
            check(t["ready_us"] < t["background_us"] and t["free_mib"] >= 512)
            check(len(t["outputs"]) == 2 and all(re.fullmatch("[0-9a-f]{64}", h) for h in t["outputs"]))
        check(b["sent_us"] < b["background_us"] and a["sent_us"] >= a["background_us"])
        check(outputs.setdefault(pair["case"], a["outputs"]) == a["outputs"] == b["outputs"])


def replay(data):
    check(data["schema"] == 1 and set(data["linux"]) == set(LINUX) and set(data["windows"]) == set(WINDOWS))
    inputs, shared = {}, {}
    for name in LINUX:
        run = data["linux"][name]
        spread = not name.startswith("packed")
        check(run["spread"] is spread and run["layers"] == (99 if name == "gpu" else 18))
        check(run["cpu_sets"] == (["12,16,13,17", "14,18,15,19"] if spread else
                                 ["12,13,14,15", "16,17,18,19"]))
        check([len(part) for part in run["rounds"]] == [3, 3])
        check([c["case"] for c in cases(run)] == [f"r{r}-{i}" for r in range(2) for i in range(3)])
        check(run["screen"]["qualified"] is (name != "gpu"))
        check(("holdout" in run) == (name != "gpu"))
        compare(cases(run), shared if name != "gpu" else {})
        if "holdout" in run:
            compare([dict(run["holdout"], case="extra")], shared)
        inputs[name] = dict(key="0"*64, rounds=run["rounds"])
    shared = {}
    for name in WINDOWS:
        run = data["windows"][name]
        check(run["passed"] and run["cleanup_complete"] and len(run["rounds"]) == 16)
        check(run["host_experts"] == 37 and [run["llm_mib"], run["image_mib"]] == [5850, 15360])
        check(run["threads"] == (6 if name == "separate" else 7))
        for r in run["rounds"]:
            validate_row(r, False, 64)
        inputs[name] = study(run["rounds"], "0"*64)
        check([p["case"] for p in cases(inputs[name])] == [str(i+j) for i in (710, 720) for j in range(4)])
        compare(cases(inputs[name]), shared)
    return inputs


def total(inputs, names, mode):
    return sum(finish(item[mode]) for name in names for item in cases(inputs[name]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=LINUX+WINDOWS)
    args = parser.parse_args()
    inputs = replay(json.loads(ARCHIVE.read_bytes()))
    if args.study:
        print(json.dumps(inputs[args.study]))
    else:
        for names in [("packed", "packed2"), ("split", "split2"), ("gpu",), ("separate",), ("spread",)]:
            base, overlap = (total(inputs, names, mode) for mode in MODES)
            print(*names, f"{base/1e6:.3f}s to {overlap/1e6:.3f}s, {100*(1-overlap/base):.1f}% saved")
