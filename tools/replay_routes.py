"""Replay the two page planners on recorded ranges and check model receipts."""
import csv
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.route_plan import PAGE, compile_pages, compile_runs, coverage

DATA = ROOT / "evidence"
LENGTH = 28_852_861_568
BUDGET = 4096 * PAGE


def require(check):
    if not check:
        raise ValueError("Invalid range experiment")


def ranges():
    samples = [], []
    with (DATA / "auto-ranges-4090.csv").open(newline="") as f:
        records = csv.reader(f)
        require(next(records) == ["sample", "offset_128b", "length_128b", "uses"])
        for record in records:
            batch, start, size, uses = map(int, record)
            require(batch in (0, 1) and 0 < uses <= 23949 - len(samples[batch]))
            samples[batch].extend([(start*128, size*128)] * uses)
    require(tuple(map(len, samples)) == (23949, 14031))
    return samples


def plan():
    train, held = ranges()
    rank = compile_pages(train, LENGTH, BUDGET)
    priced, value, bound = compile_runs(train, LENGTH, BUDGET, PAGE)
    metrics = coverage(train, priced)
    require(value == metrics["covered_bytes"] - PAGE * (metrics["runs"] - len(train)))
    require(0 < value <= bound and (bound - value) * 500 < bound)
    require(len(rank) == 4096 and len(priced) == 4089)
    return {"rank": (rank, coverage(held, rank)), "boundary": (priced, coverage(held, priced)),
            "score": value, "bound": bound}


def records():
    return list(map(json.loads, (DATA / "auto-routes-4090.jsonl").read_text().splitlines()))


def compare(sample, expected):
    require(0 < sample["ttft_ms"] <= sample["total_ms"] and math.isfinite(sample["total_ms"]))
    for field in ("prompt_tokens", "digest", "prompt", "count"):
        require(sample.get(field) == expected.get(field))


def validate(rows, plans):
    native = json.loads((DATA / "auto-fixed-4090.jsonl").read_text().splitlines()[0])
    require(native["library"] == "native" and len(native["samples"]) == 12)
    require([r["mode"] for r in rows] ==
            ["rank", "direct", "gather", "direct", "gather", "rank", "boundary", "direct"])
    split, gather = (rows[i]["library"] for i in (0, 2))
    require(split != gather and all(len(bytes.fromhex(k)) == 32 for k in (split, gather)))
    results = []
    for i, row in enumerate(rows):
        mode = row["mode"]
        times = 1 if i < 3 else 3
        require(row["library"] == (gather if i in (2, 3, 4) else split))
        require(row["suite"] == "validation" and row["fit"] is False)
        for key in ("threads", "context", "cpu_experts"):
            require(row[key] == native[key])
        require(row["registration"] == dict(bytes=LENGTH, extent=(LENGTH + 4095)//4096*4096,
                                             released=True))
        compare(row["warmup"], native["warmup"])
        require(len(row["samples"]) == times*6)
        for sample, ref in zip(row["samples"], native["samples"][6:]*times):
            compare(sample, ref)
        c = row["counters"]
        if mode == "direct":
            require(c == dict.fromkeys(("cache_bytes", "fill_ms", "requests", "commands",
                                        "device_bytes", "host_bytes"), 0))
        else:
            selected, trace = plans["rank" if mode == "gather" else mode]
            require(c["cache_bytes"] == len(selected)*PAGE <= BUDGET and c["fill_ms"] > 0)
            require(c["requests"] == times * trace["requests"])
            require(c["commands"] == times * trace["requests" if mode == "gather" else "runs"])
            require(c["device_bytes"] == times * trace["covered_bytes"])
            require(c["host_bytes"] + c["device_bytes"] == times * trace["requested_bytes"])
        results.append((mode, times*6, round(sum(x["total_ms"] for x in row["samples"]), 2)))
    return results


if __name__ == "__main__":
    plans = plan()
    print("Training score", plans["score"], "upper bound", plans["bound"])
    for name in ("rank", "boundary"):
        selected, metrics = plans[name]
        print(name, len(selected), "pages", metrics)
    for name, n, total in validate(records(), plans):
        print(name, n, "replies", total, "ms")
