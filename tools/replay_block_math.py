"""Validate both GPUs' block receipts. Test reuse decisions on a second seed."""
import json
import math
from pathlib import Path
from statistics import mean, median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.block_math import DIGEST, K, ROWS, VARIANTS, WIDTHS


def require(valid):
    if not valid:
        raise ValueError("Invalid affine experiment")


def records():
    path = ROOT / "evidence/affine-blocks.jsonl"
    return list(map(json.loads, path.read_text().splitlines()))


def threshold(setup, direct, transformed):
    """Smallest number of calls that pays for setup at these per-call costs."""
    if min(setup, direct, transformed) < 0:
        raise ValueError("Negative cost")
    if direct <= transformed:
        return None
    return setup // (direct - transformed) + 1


def validate(rows):
    cases = {}
    profiles = [(8, 12345), (1, 12345), (1, 67890), (8, 67890), (1, 24680), (8, 24680)]
    keys = set(VARIANTS) | {"stripe"} | {
        f"separate_{v}_{n}" for n in WIDTHS[1:] for v in ("lanes8", "striped", "digits")}
    require(len(rows) == 12 and len({r["ptx"] for r in rows}) == 1)
    require(len(bytes.fromhex(rows[0]["ptx"])) == 32)
    for row in rows:
        platform, depth, seed = row["platform"], row["matrices"], row["seed"]
        require(platform in ("win32", "linux") and (depth, seed) in profiles)
        require((platform, depth, seed) not in cases)
        require(row["model"] == DIGEST and row["blocks"] == depth*K*ROWS)
        reuse = seed == 24680
        require(row["graph_repeats"] == (128 if reuse else 12))
        expected = {"lanes8", "striped", "digits"} if reuse else keys
        require(set(row["samples_us"]) == set(row["median_us"]) == expected)
        for name, times in row["samples_us"].items():
            require(len(times) == 10 and all(math.isfinite(t) and t > 0 for t in times))
            require(row["median_us"][name] == round(median(times), 3))
        digests = row["digests"]
        require(len(set(digests)) == len(digests) == 3)
        require(all(len(bytes.fromhex(s)) == 32 for s in digests))
        cases[platform, depth, seed] = row
    for depth, seed in profiles:
        digests = cases["win32", depth, seed]["digests"]
        require(digests == cases["linux", depth, seed]["digests"])
        require(digests[:2] == cases["win32", depth, 12345]["digests"][:2])
    for depth in (1, 8):
        require(len({cases["win32", depth, seed]["digests"][2]
                     for seed in (12345, 67890, 24680)}) == 3)
    return cases


def calibrate(samples, width):
    """Use integer ns. Compare against the same already-grouped work."""
    def upper(key):
        return round(max(samples[key])*1000)

    direct = round(min(samples[f"lanes8_{width}"])*1000)
    best = min(("striped", "digits"), key=lambda k: upper(f"{k}_{width}"))
    calls = threshold(upper("stripe"), direct, upper(f"{best}_{width}"))
    return best, calls


def report(cases):
    for platform in ("win32", "linux"):
        for depth in (1, 8):
            train, check = [cases[platform, depth, s] for s in (12345, 67890)]
            times = {key: mean((train["median_us"][key], check["median_us"][key]))
                     for key in train["median_us"]}
            for n in WIDTHS:
                ref = times[f"lanes8_{n}"]
                separate = ref if n == 1 else times[f"separate_lanes8_{n}"]
                name, calls = calibrate(train["samples_us"], n)
                test = check["median_us"]
                held = None
                if calls is not None:
                    held = (test["stripe"] + calls*test[f"{name}_{n}"])/(calls*test[f"lanes8_{n}"])
                reuse = cases[platform, depth, 24680]["median_us"]
                yield dict(platform=platform, matrices=depth, inputs=n, separate_us=separate,
                           grouped_us=ref, striped_us=times[f"striped_{n}"],
                           digits_us=times[f"digits_{n}"], setup_us=times["stripe"],
                           layout=name, first_use=calls, validation_ratio=held,
                           reuse_128_us=reuse if n == 1 else None)


if __name__ == "__main__":
    for row in report(validate(records())):
        print(json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in row.items()}))
