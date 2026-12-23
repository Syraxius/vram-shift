"""Compare completion of both jobs. Export only times, digests, and the supplied local key."""
import argparse
import json
from pathlib import Path
import statistics

ARCHIVE = Path(__file__).resolve().parents[1] / "evidence/concurrent-4090.json"


def finish(row):
    return max(row["image_us"], row["reply_us"])


def ready(row):
    return row["ready_us"]


def wait(row):
    return row["first_us"] - ready(row)


def observation(row):
    return dict(ready_us=ready(row), sent_us=row["sent_us"], first_us=row["first_us"],
                reply_us=row["reply_us"], background_us=row["image_us"], free_mib=row["free_mib"],
                outputs=[row["pixels"], row["text"]])


def study(rows, key):
    rounds = []
    for suite in ("original", "fresh"):
        part = [r for r in rows if r["suite"] == suite]
        pairs = []
        for seed in sorted({r["seed"] for r in part}):
            case = [r for r in part if r["seed"] == seed]
            if (len(case) != 2 or {r["mode"] for r in case} != {"serial", "concurrent"}
                    or len({(r["tokens"], r["prompt_tokens"]) for r in case}) != 1):
                raise ValueError("Unmatched case")
            pairs.append(dict(case=str(seed), **{r["mode"]: observation(r) for r in case}))
        if len(pairs) < 3:
            raise ValueError("Incomplete comparison")
        rounds.append(pairs)
    return dict(key=key, rounds=rounds)


def summary(rows):
    return {name: dict(cases=len(group), total_s=round(sum(map(finish, group))/1e6, 3),
            image_s=round(sum(r["image_us"] for r in group)/1e6, 3),
            median_wait_ms=round(statistics.median(map(wait, group))/1e3, 1),
            median_request_ms=round(statistics.median(r["first_us"] - r["sent_us"] for r in group)/1e3, 1),
            early=sum(r["first_us"] < r["image_us"] for r in group),
            min_free_mib=min(r["free_mib"] for r in group))
            for name in sorted({r["mode"] for r in rows})
            for group in [[r for r in rows if r["mode"] == name]]}


def validate_row(row, simultaneous, count, handoff=False, *, standalone=False):
    import re
    steps = row["steps_us"]
    stamps = [*steps, row["sent_us"], row["first_us"], row["reply_us"], row["image_us"], ready(row)]
    if (len(steps) != 8 or any(type(t) is not int or not 0 < t < 600_000_000 for t in stamps)
            or any(a >= b for a, b in zip(steps, steps[1:]))
            or steps[-1] >= row["image_us"]
            or not ready(row) <= row["sent_us"] < row["first_us"] <= row["reply_us"]
            or not (ready(row) < steps[0] if simultaneous else ready(row) == steps[1])
            or (row["mode"] == "serial") != (row["sent_us"] >= row["image_us"])
            or not 0 < row["prompt_tokens"] <= 4096 or row["tokens"] != count
            or not all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("pixels", "text"))
            or not 0 < row["free_mib"] < 24564 or not 0 < row["ram_free_mib"] < 131072
            or row["samples"] < 2):
        raise ValueError("Invalid overlap, sampling, or response")
    if standalone:
        if (handoff or row["owners"] != 0 or row["transfers"] != []
                or row["tracked_mib"] != {"llama": None, "comfy": None}):
            raise ValueError("Unexpected management in standalone control")
    elif handoff:
        # Retention can avoid copying entirely. Check the interruption at step
        # two and exclusive ownership instead of inferring it from copy volume.
        if row["owners"] != 1 or row["steps_us"][2] <= row["reply_us"]:
            raise ValueError("Missing exclusive handoff")
    elif row["owners"] != 2 or row["transfers"]:
        raise ValueError("Unexpected handoff during shared residency")


def matching(a, b):
    return all(a[k] == b[k] for k in ("tokens", "prompt_tokens", "pixels", "text", "seed"))


def validate(archive):
    import hashlib
    if (hashlib.sha256((ARCHIVE.parents[1] / "workflows/qwen.json").read_bytes()).hexdigest()
            != archive["graph_sha256"]):
        raise ValueError("Image workflow changed")
    runs = archive["runs"]
    if set(runs) != {"glimmer", "initial", "cache", "trigger", "independent", "priority"}:
        raise ValueError("Missing control")
    for name, run in runs.items():
        pilot = name == "glimmer"
        handoff = name == "priority"
        independent = name == "independent"
        engine = "glimmer" if pilot else "qwen-cache" if name == "cache" else "qwen"
        if (not run["passed"] or not run["cleanup_complete"] or run["llm"] != engine
                or run["layers"] != (10 if pilot else 99)
                or run["preload"] != (name not in ("glimmer", "initial"))
                or run["independent"] != independent
                or run["llm_mib"] != 5120 or run["image_mib"] != 15360
                or run["cpus"] != [16, 17, 20, 21, 24, 25, 28, 29]
                or run["build"] not in archive["kits"]):
            raise ValueError("Invalid model or resource limits")
        expected = []
        suites = [("original", 710)] if pilot else [("original", 710), ("fresh", 720)]
        if name == "trigger":
            suites.append(("holdout", 730))
            if run["pair_mode"] != "concurrent" or run["screen"]["qualified"] is not True:
                raise ValueError("Measured launch unconfirmed")
            if (not matching(run["warm"], run["second_warm"])
                    or run["warm"]["seed"] != 700):
                raise ValueError("Relaunched renderer warmup changed")
        for suite, seed in suites:
            order = ["serial", "concurrent"] if seed == 710 else ["concurrent", "serial"]
            for mode in (["exclusive"] if handoff else order):
                expected.extend((suite, seed + i, mode) for i in range(2 if pilot else 4))
        rows = run["rounds"]
        if [(r["suite"], r["seed"], r["mode"]) for r in rows] != expected:
            raise ValueError("Invalid launch order")
        for row in rows:
            validate_row(row, independent, 48 if pilot else 64, handoff)
            if row["mode"] == "serial":
                continue
            control = runs["trigger"]["rounds"] if handoff or independent else rows
            before = next(r for r in control if r["mode"] == "serial" and r["seed"] == row["seed"])
            if not matching(row, before):
                raise ValueError("Response or image changed")
            if independent:
                local = next(r for r in rows if r["mode"] == "serial" and r["seed"] == row["seed"])
                if not matching(row, local):
                    raise ValueError("Independent control changed")
        if name == "trigger":
            recorded = run["screen"]["rounds"]
            for part, decision in zip(("original", "fresh"), recorded, strict=True):
                group = [r for r in rows if r["suite"] == part]
                for mode in ("serial", "concurrent"):
                    subset = [r for r in group if r["mode"] == mode]
                    if (sum(map(finish, subset)) != decision[mode + "_us"]
                            or sum(map(wait, subset)) != decision[mode + "_wait_us"]
                            or not decision["qualified"]):
                        raise ValueError("Live decision does not match timestamps")
    return {name: run["rounds"] for name, run in runs.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=("cache", "trigger", "independent"))
    args = parser.parse_args()
    runs = validate(json.loads(ARCHIVE.read_bytes()))
    if args.study:
        print(json.dumps(study(runs[args.study], "0" * 64)))
        return
    for name, rows in runs.items():
        for suite in ("original", "fresh", "holdout"):
            group = [r for r in rows if r["suite"] == suite]
            if group:
                print(name, suite, json.dumps(summary(group)))


if __name__ == "__main__":
    main()
