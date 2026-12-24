"""Validate the matched automatic-sharing runs and report average pair totals."""
import json
import math
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1] / "evidence"


def require(condition):
    if not condition:
        raise ValueError("Invalid automatic sharing comparison")


def validate(runs, buffers):
    require(len(runs) == 6 and len(buffers) == 8)
    old, new = (r["library"] for r in runs[1:3])
    require(len(bytes.fromhex(old)) == len(bytes.fromhex(new)) == 32 and new != old)
    require([r["library"] for r in runs] == ["native", old, new, new, old, "native"])
    reference = {}
    totals = {}
    for r in runs:
        key = r["library"]
        require(len(r["samples"]) == 6)
        if key == "native":
            require(r["initial"] == r["final"] == [])
        else:
            require(r["initial"] == [1, 1] and len(r["final"]) == 2 and min(r["final"]) >= 4)
        for idx, sample in enumerate(r["samples"]):
            scenario = "alternating" if idx < 3 else "simultaneous"
            require(sample["scenario"] == scenario and len(sample["replies"]) == 2)
            elapsed = sample["elapsed_ms"]
            require(math.isfinite(elapsed) and elapsed > 0)
            for who, reply in enumerate(sample["replies"]):
                prompt = (31 if idx < 3 else 51) + 2 * (idx % 3) + who
                require(reply["client"] == who and reply["prompt"] == prompt)
                require(0 < reply["ms"] <= elapsed + .001)
                digest = reply["digest"]
                require(len(bytes.fromhex(digest)) == 32 and reference.setdefault(prompt, digest) == digest)
            totals[key, scenario] = totals.get((key, scenario), 0) + elapsed / 2
    for i, row in enumerate(buffers):
        mib = 16 if i < 4 else 512
        require(row["mib"] == mib and row["verified_bytes"] == 2 * mib * 2**20)
        require(row["turns"] == [7, 7] and row["library"] == [old, new, new, old][i % 4])
        require(len(row["step_ms"]) == 10 and all(math.isfinite(t) and t > 0 for t in row["step_ms"]))
    for key in ("native", old, new):
        yield key[:8], [round(totals[key, s], 2) for s in ("alternating", "simultaneous")], [
            round(statistics.median(t for r in buffers if r["mib"] == mib and r["library"] == key
                                    for t in r["step_ms"]), 2) for mib in (16, 512) if key != "native"]


def read(gpu):
    return [list(map(json.loads, (ROOT / f"auto-{label}-{gpu}.jsonl").read_text().splitlines()))
            for label in ("inference", "turns")]


if __name__ == "__main__":
    for gpu in (4090, 4070):
        for name, times, steps in validate(*read(gpu)):
            print(gpu, name, "mean set ms", times, "median step ms", steps)
