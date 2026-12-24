"""Replay the Windows sizing lab. Time only matching completed streams."""
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / "evidence"
CURRENT = "049de2677bf03a899abb902e785e65e8d5fe30120ec90902a4daee2fb7e52319"
LAB = "b2a916612613f1abdcd76ef789f680ceb06e414086d2873703c8032ce99328a4"


def read():
    return list(map(json.loads, (ROOT / "pressure-4090.jsonl").read_text().splitlines()))


def require(condition):
    if not condition:
        raise ValueError("Inconsistent launch, incomplete coverage or changed output")


def verify(rows):
    profiles = {"native": "native", "manual": "native", "worker": CURRENT, "probe": LAB}
    plans = [
        ("original", 1024, ["probe", "native", "manual", "worker"]),
        ("validation", 1024, ["worker", "probe", "manual", "native"]),
        ("original", 0, ["native", "probe"]),
    ]
    require(len(rows) == sum(len(p) for _, _, p in plans))
    timing, reference, prompts = {}, {}, set()
    remaining = iter(rows)
    for suite, pressure, plan in plans:
        batch = dict(zip(plan, (next(remaining) for _ in plan)))
        for name, r in batch.items():
            require((r["suite"], r["background_mib"], r["library"]) == (suite, pressure, profiles[name]))
            require(r["fit"] is (name != "manual") and r["registration"] is None)
            require((r["threads"], r["context"], r["cpu_experts"]) == (4, 4096, 19))
            require(type(r["refreshes"]) is int and
                    (r["refreshes"] > 0 if pressure else r["refreshes"] == 0))
            require(math.isfinite(r["ready_ms"]) and r["ready_ms"] > 0)
            header = r["headroom"]
            require((header is not None) == (name == "probe"))
            if header:
                require(0 < header["free"] <= header["capacity"])
                require(0 < header["driver"] <= header["capacity"])
                limit = min(header["driver"], header["free"])
                # This server build sizes its cache in whole MiB.
                diff = batch["native"]["cache_mib"] - r["cache_mib"]
                require(abs((diff << 20) - (header["driver"] - limit)) < (1 << 20))
            elif name == "manual":
                require(r["cache_mib"] == batch["probe"]["cache_mib"])
            else:
                require(r["cache_mib"] == 5880)
            require(len(r["samples"]) == 6)
            for i, sample in enumerate([r["warmup"], *r["samples"]]):
                require(math.isfinite(sample["total_ms"]) and 0 < sample["ttft_ms"] <= sample["total_ms"])
                require(re.fullmatch(r"[0-9a-f]{64}", sample["digest"]) and sample["prompt_tokens"] > 0)
                if i:
                    require(sample["count"] == 96 and re.fullmatch(r"[0-9a-f]{64}", sample["prompt"]))
                    prompts.add(sample["prompt"])
                key = (suite, i) if i else ("warmup", 0)
                result = (sample.get("prompt"), sample["prompt_tokens"], sample["digest"])
                require(reference.setdefault(key, result) == result)
            timing[suite, pressure, name] = round(sum(s["total_ms"] for s in r["samples"]) / 1000, 3)
    require(len(prompts) == 12)
    return timing


if __name__ == "__main__":
    for key, seconds in verify(read()).items():
        print(*key, seconds, "s")
