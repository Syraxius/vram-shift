"""Replay copy counts, decode rates and worker trials. No GPU or engine required."""
import argparse
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.copy_volume import DIRECTIONS
from tools.replay_inference import check_requests, compare, metrics, profile

ARCHIVE = ROOT / "evidence/inference-scaling-4090.json"
PAIRS = {key: (key + "-4", key + "-6")
         for key in ("trace", "original", "fresh", "native", "large", "spread")}
PAIRS.update(adaptive=("fixed-9000", "adaptive-9000"),
             layout4=("original-4", "spread-4"), layout6=("original-6", "spread-6"),
             batch=("large-4", "batch"),
             fresh6=("fresh-6", "spread-fresh-6"),
             reverse6=("reverse-fresh-6", "spread-fresh-6"),
             large6=("large-6", "spread-large-6"),
             large4=("large-4", "spread-large-4"),
             auto6=("auto-first-6", "auto-spread-6"),
             combined=("original-4", "spread-6"),
             combined_fresh=("fresh-4", "spread-fresh-6"))


def validate(data):
    expected = {name for pair in PAIRS.values() for name in pair} | {"trace-9000"}
    if set(data["runs"]) != expected or sorted(data["launch_order"]) != sorted(expected):
        raise ValueError("Incomplete run matrix")
    rows = {}
    for name, run in data["runs"].items():
        large = name.endswith("-9000") or "large-" in name or name == "batch"
        mode = "native" if name.startswith("native-") else "compact"
        trace = name.startswith("trace-")
        timed = trace or name.endswith("-9000")
        fresh = "fresh-" in name
        workers = 6 if name.endswith("-6") else 4
        layout = [16, 17, 20, 21, 24, 25, 28, 29] if "spread-" in name else list(range(16, 24))
        slots, mib = ("9000", "15189") if large else ("4096", "6913")
        setting = "pref1024" if name == "batch" else "timing" if timed else "default"
        config = run["config"]
        if (run["workers"] != workers or run["mode"] != mode or run["cpu_affinity"] != layout
                or run["setting"] != setting or run["fresh"] is not fresh
                or run["adapt"] != int(name == "adaptive-9000") or run["slots"] != slots
                or config["expert_slots"] != slots or config["expert_cache_mib"] != mib
                or config["engine"] != "Basalt-RTX40-v0.3.10" or config["commit"] != "581ff0bab5"
                or config["spec"] != "8" or config["kv"] != "int8"):
            raise ValueError(f"Incorrect setup for {name}")
        check_requests(name, run)
        for r in run["rows"]:
            case = r["case"]
            if not 0 <= r["hits"] <= r["lookups"] or not r["lookups"]:
                raise ValueError("Invalid hit counts")
            if timed and (r["windows"] <= 0 or len(r["window_ms"]) != 4 or len(r["swaps_mib"]) != 2
                          or any(v < 0 or not math.isfinite(v) for v in r["window_ms"] + r["swaps_mib"])):
                raise ValueError("Invalid engine statistics")
            if mode == "compact" and not (0 <= r["tracked"] <= 20480 << 20 and r["mappings"] >= 0):
                raise ValueError("Bad worker report")
            if trace and case != "warm":
                counts = r.get("copies", {})
                if set(counts) != set(DIRECTIONS) or any(
                        len(pair) != 2 or any(type(v) is not int or v < 0 for v in pair)
                        for pair in counts.values()):
                    raise ValueError("Incomplete copy counters")
        rows[name] = run["rows"][1:]
    return rows


def tuning(rows, key):
    base, candidate = PAIRS[key]
    compare(rows, base, candidate)

    def sample(name):
        if key.startswith("combined"):
            label = "spread-6" if name == candidate else "first-4"
        elif key in ("fresh6", "layout6", "reverse6", "auto6"):
            label = "spread-6" if name == candidate else "first-6"
        elif key in ("trace", "original", "fresh", "native", "large", "spread"):
            label = "workers-" + name[-1]
        else:
            label = name
        return profile(rows[name], key, label)

    return dict(baseline=sample(base), candidates=[sample(candidate)])


def volume(rows, prefix):
    selected = [r for r in rows if r["case"].startswith(prefix)]
    hit = sum(r["hits"] for r in selected) / sum(r["lookups"] for r in selected)
    total = {k: sum(r["copies"][k][1] for r in selected) for k in DIRECTIONS}
    return hit, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tune", choices=PAIRS)
    args = parser.parse_args()
    rows = validate(json.loads(ARCHIVE.read_bytes()))
    if args.tune:
        print(json.dumps(tuning(rows, args.tune)))
        return
    print("comparison   total seconds     TTFT sum (s)    wins    differing outputs")
    for key, (base, candidate) in PAIRS.items():
        a, b = rows[base], rows[candidate]
        x, y = metrics(a), metrics(b)
        wins = sum(j["total_ms"] < i["total_ms"] for i, j in zip(a, b))
        diff = compare(rows, base, candidate)
        print(f"{key:11} {x['total_ms']/1000:6.3f} {y['total_ms']/1000:6.3f}    "
              f"{x['first_ms']/1000:5.3f} {y['first_ms']/1000:5.3f}     {wins:2}     {','.join(diff) or '-'}")
    for key in ("trace-9000", "trace-4", "trace-6"):
        for group in ("p", "d"):
            hit, total = volume(rows[key], group)
            print(f"{key} {group}   {100*hit:.2f}% GPU hits in decode   "
                  f"{total['h2d']/2**20:.2f} MiB H2D over full requests")


if __name__ == "__main__":
    main()
