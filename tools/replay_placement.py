"""Check the CPU scheduling study and emit inputs for vramshiftctl tune."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.replay_inference import check_requests, compare, metrics, profile

ARCHIVE = ROOT / "evidence/inference-placement-4090.json"
PAIRS = {
    "five": ("spread6", "spread5"),
    "seven": ("spread6", "spread7"),
    "seven-fresh": ("fresh-spread6", "fresh-spread7"),
    "fixed": ("spread7", "fixed7"),
    "hint": ("spread7", "hint7"),
    "isolate": ("spread6", "isolate6"),
    "split": ("spread6", "split6"),
    "combined": ("first4", "repeat-spread7"),
    "combined-fresh": ("fresh-first4", "repeat-fresh-spread7"),
    "reverse": ("first4", "spread7"),
    "reverse-fresh": ("fresh-first4", "fresh-spread7"),
    "layout": ("first7", "repeat-spread7"),
    "layout-fresh": ("fresh-first7", "repeat-fresh-spread7"),
    "large": ("large-spread6", "large-spread7"),
    "small": ("small-first7", "small-spread7"),
    "small-fresh": ("small-fresh-first7", "small-fresh-spread7"),
}
PLACED = {"fixed7": "fixed", "hint7": "hint", "split6": "split", "isolate6": "isolate"}


def validate(data):
    runs = data["runs"]
    expected = set().union(*PAIRS.values())
    if set(runs) != expected or sorted(data["launch_order"]) != sorted(expected):
        raise ValueError("Incomplete placement matrix")
    order = data["launch_order"]
    for earlier, middle, later in (("spread7", "first4", "repeat-spread7"),
                                   ("fresh-spread7", "fresh-first4", "repeat-fresh-spread7")):
        if not order.index(earlier) < order.index(middle) < order.index(later):
            raise ValueError("Expected both trial orders")
    rows = {}
    for name, run in runs.items():
        fresh = "fresh-" in name
        workers = int(name[-1])
        slots = "9000" if name.startswith("large-") else "2048" if name.startswith("small-") else "4096"
        cpus = list(range(16, 24)) if "first" in name else [16, 17, 20, 21, 24, 25, 28, 29]
        config = run["config"]
        if (run["workers"] != workers or run["mode"] != "compact" or run["cpu_affinity"] != cpus
                or run["setting"] != "default" or run["fresh"] is not fresh or run["adapt"] != 0
                or run["slots"] != slots or config["expert_slots"] != slots
                or config["expert_cache_mib"] != {"2048": "3456", "4096": "6913", "9000": "15189"}[slots]
                or config["engine"] != "Basalt-RTX40-v0.3.10" or config["commit"] != "581ff0bab5"
                or config["spec"] != "8" or config["kv"] != "int8"):
            raise ValueError(f"Incorrect setup for {name}")
        info = run.get("placement", {})
        if info.get("mode") != PLACED.get(name):
            raise ValueError("Unexpected thread policy")
        if info:
            masks = info["cpus"]
            if (len(masks) != workers + 1 or len(info["warm_cpu_percent"]) != len(masks)
                    or any(not m or not set(m) <= set(cpus) for m in masks)
                    or any(v < 35 for v in info["warm_cpu_percent"])):
                raise ValueError("Invalid thread placement")
        check_requests(name, run)
        rows[name] = run["rows"][1:]
    return rows


def tuning(rows, key):
    base, candidate = PAIRS[key]
    compare(rows, base, candidate)

    def sample(name):
        label = name.removeprefix("repeat-").replace("fresh-", "")
        return profile(rows[name], key, label)

    return dict(baseline=sample(base), candidates=[sample(candidate)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tune", choices=PAIRS)
    args = parser.parse_args()
    rows = validate(json.loads(ARCHIVE.read_bytes()))
    if args.tune:
        print(json.dumps(tuning(rows, args.tune)))
        return
    print("comparison          total seconds       sum of TTFT (s)     wins    different replies")
    for key, (base, candidate) in PAIRS.items():
        a, b = rows[base], rows[candidate]
        x, y = metrics(a), metrics(b)
        wins = sum(j["total_ms"] < i["total_ms"] for i, j in zip(a, b))
        diff = compare(rows, base, candidate)
        print(f"{key:17} {x['total_ms']/1000:6.3f} {y['total_ms']/1000:6.3f}     "
              f"{x['first_ms']/1000:5.3f} {y['first_ms']/1000:5.3f}       {wins:2}     {','.join(diff) or '-'}")


if __name__ == "__main__":
    main()
