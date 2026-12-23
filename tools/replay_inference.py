"""Recompute the Windows Basalt comparison or emit VRAMShift tuning inputs."""
import argparse
import json
import math
from pathlib import Path
import re

ARCHIVE = Path(__file__).resolve().parents[1] / "evidence/inference-4090.json"
OPTIONS = "wide four one spec4 spec6 short0 gpu lookup short64 spec8 spec10".split()
CONTROL = "native-a original-a compact-a compact-b original-b native-b".split()
AUTO = {"auto-compact": "9178", "auto-original": "9091", "auto-native": "10240"}


def cases(fresh):
    yield "warm", 38, 48
    if fresh:
        for count in (32, 64, 79, 95, 98, 112, 128, 160, 192, 226, 640, 1280):
            yield f"hold{count}", count, 64
    else:
        for i, count in enumerate((256, 1024, 2048, 512, 1536, 3072)):
            yield f"p{count}", count, 96
            yield f"d{i}", (38, 98, 19)[i % 3], 192


def check_requests(name, run):
    requests = list(cases(run["fresh"]))
    if len(run["rows"]) != len(requests):
        raise ValueError(f"Incomplete requests in {name}")
    for row, (case, count, limit) in zip(run["rows"], requests):
        if (row["case"] != case or row["prompt"] != count
                or type(row["generated"]) is not int or not 0 < row["generated"] <= limit
                or case.startswith("d") and row["generated"] != limit
                or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
            raise ValueError(f"Bad reply in {name} {case}")
        for field in ("first_ms", "total_ms", "pp_ms", "decode_ms"):
            t = row[field]
            if type(t) not in (int, float) or not math.isfinite(t) or t <= 0:
                raise ValueError(f"Bad timing in {name} {case}")
        if row["first_ms"] > row["total_ms"]:
            raise ValueError("First token arrived after the reply")


def validate(data):
    runs = data["runs"]
    expected = set(AUTO) | set(OPTIONS + CONTROL + ["fresh", "fresh64", "profile", "profile-check"])
    if set(runs) != expected or sorted(data["launch_order"]) != sorted(expected):
        raise ValueError("Incomplete inference archive")
    if [n for n in data["launch_order"] if n in CONTROL] != CONTROL:
        raise ValueError("Expected reversed control order")
    for name, run in runs.items():
        fresh = name in ("fresh", "fresh64")
        mode = next((m for m in ("native", "original") if m in name), "compact")
        setting = name if name in OPTIONS else "short64" if name == "fresh64" else "default"
        config = run["config"]
        if (run["mode"] != mode or run["fresh"] is not fresh or run["setting"] != setting
                or run["slots"] != ("auto" if name in AUTO else "9000")
                or config["expert_slots"] != AUTO.get(name, "9000")
                or config["kv"] != "int8" or config["commit"] != "581ff0bab5"
                or config["engine"] != "Basalt-RTX40-v0.3.10"
                or config["spec"] != ("6" if setting == "spec4" else "8")
                or name not in AUTO and config["expert_cache_mib"] != "15189"):
            raise ValueError(f"Unexpected engine configuration in {name}")
        check_requests(name, run)
        for row in run["rows"]:
            if mode != "native" and not (0 < row["tracked"] <= 20480 << 20 and row["mappings"] > 0):
                raise ValueError("Missing worker counters")
    for k in ("profile", "profile-check"):
        profile_ms(runs[k])
    return {k: v["rows"][1:] for k, v in runs.items()}


def profile_ms(run):
    counters = run["profile_counters"]
    keys = "ticks_per_second gate context snapshot map release query poll transfer submitted queries".split()
    start, end = counters["warm"], counters["final"]
    if (counters["fields"] != keys or len(start) != len(keys) or len(end) != len(keys)
            or start[0] <= 0 or end[0] != start[0] or any(b < a for a, b in zip(start, end))
            or start[-2] != run["rows"][0]["submits"] or end[-2] != run["rows"][-1]["submits"]):
        raise ValueError("Bad profiler interval")
    return {k: (b - a) * 1000 / start[0] for k, a, b in zip(keys[1:-2], start[1:], end[1:])}


def compare(rows, base, name):
    a, b = rows[base], rows[name]
    if [(r["case"], r["prompt"]) for r in a] != [(r["case"], r["prompt"]) for r in b]:
        raise ValueError("Different prompt suites")
    return [x["case"] for x, y in zip(a, b)
            if (x["sha256"], x["generated"]) != (y["sha256"], y["generated"])]


def metrics(rows):
    decode = [r for r in rows if r["case"].startswith("d")]
    return dict(total_ms=sum(r["total_ms"] for r in rows),
                first_ms=sum(r["first_ms"] for r in rows),
                decode_tps=(1000 * sum(r["generated"] for r in decode)
                            / sum(r["decode_ms"] for r in decode)) if decode else None)


def profile(samples, suite, label):
    return dict(name=label, trials=[
        dict(case=f"{suite}-{r['case']}", elapsed_us=round(r["total_ms"] * 1000),
             first_token_us=round(r["first_ms"] * 1000), output_sha256=r["sha256"])
        for r in samples])


def tuning(rows, suite):
    if suite == "settings":
        return dict(baseline=profile(rows["compact-a"], suite, "default"),
                    candidates=[profile(rows[k], suite, k) for k in OPTIONS])
    if suite not in ("a", "b"):
        raise ValueError("Unknown comparison")
    return dict(baseline=profile(rows["original-" + suite], suite, "standard"),
                candidates=[profile(rows["compact-" + suite], suite, "compact")])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tune", choices=("a", "b", "settings"))
    args = parser.parse_args()
    data = json.loads(ARCHIVE.read_bytes())
    rows = validate(data)
    if args.tune:
        print(json.dumps(tuning(rows, args.tune)))
        return
    print("run             wall ms   first ms   reference      different replies")
    for name in data["launch_order"]:
        base = ("auto-native" if name in AUTO else "fresh" if name.startswith("fresh")
                else "original-" + name[-1] if name in CONTROL else "compact-a")
        m = metrics(rows[name])
        diff = compare(rows, base, name)
        print(f"{name:15} {m['total_ms']:7.1f}  {m['first_ms']:8.1f}   {base:14} {','.join(diff) or '-'}")
    for mode in ("native", "original", "compact"):
        trials = rows[mode + "-a"] + rows[mode + "-b"]
        m = metrics(trials)
        print(f"{mode:10} mean suite {m['total_ms']/2:.2f} ms, 192-token decode {m['decode_tps']:.2f} tok/s")
    for name in ("profile", "profile-check"):
        times = profile_ms(data["runs"][name])
        print(f"{name} sampled CPU time {sum(times.values()):.2f} ms")
    saved = [a["tracked"] - b["tracked"] for s in ("a", "b")
             for a, b in zip(rows["original-" + s], rows["compact-" + s])]
    print(f"Tracked memory saved per reply {min(saved)/2**20:g} to {max(saved)/2**20:g} MiB")


if __name__ == "__main__":
    main()
