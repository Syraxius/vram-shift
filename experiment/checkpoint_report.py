"""Offline consistency checks for the Linux PyTorch fixture and its per-grant log."""
import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median


def check(condition, message):
    if not condition:
        raise ValueError(message)


def validate(report, data):
    check(report["test"] == "linux-checkpoint" and report["passed"] is True,
          "Missing successful checkpoint report")
    check(hashlib.sha256(data).hexdigest() == report["progress_sha256"], "Progress log changed")
    rows = [json.loads(line) for line in data.splitlines()]
    mib, rounds, duration = report["mib"], report["rounds"], report["duration_s"]
    total = report["hardware"]["vram_mib"]
    check(0 < mib < total and mib % 64 == 0 and 1 <= rounds <= 10000 and duration >= 0,
          "Invalid workload")
    check(len(rows) == 2 * (rounds + 1), "Incomplete rounds")
    last = 0
    for i, row in enumerate(rows):
        turn = i // 2
        check((row["round"], row["epoch"], row["job"]) == (turn, i+1, ("llm", "image")[i%2]),
              "Unexpected lease order")
        check(mib <= row["freed_mib"] <= row["free_mib"] <= total and
              0 < row["temperature_c"] < 80 and 0 < row["save_ms"] < 90000 and
              min(row["fds"], row["rss"], row["available_mib"]) > 0, "Missing resource evidence")
        if turn:
            target = duration * (turn - 1) / max(rounds - 1, 1)
            t = row["elapsed_s"]
            check(0 < row["restore_ms"] < 90000 and math.isfinite(t) and last < t and
                  t >= target - 0.001, "Invalid restore timing")
            last = t
    result = report["result"]
    active = rows[2:]
    times = [r["restore_ms"] for r in active]
    check(result["grants"] == len(rows) and result["switches"] == len(rows)-1 and
          result["restores"] == len(active) and result["bytes"] == len(active) * (mib << 20) and
          result["min_restore_ms"] == min(times) and result["max_restore_ms"] == max(times) and
          duration <= result["elapsed_s"] and last <= result["elapsed_s"] <= last + 1,
          "Inconsistent checkpoint totals")
    return dict(working_sets_mib=[mib, mib], device_mib=total, restores=len(times),
                bytes=result["bytes"], elapsed_s=result["elapsed_s"], switches=result["switches"],
                median_restore_ms=round(median(times), 3),
                median_save_ms=round(median(r["save_ms"] for r in active), 3),
                min_freed_mib=min(r["freed_mib"] for r in active),
                peak_sampled_c=max(r["temperature_c"] for r in rows),
                fds_range=[min(r["fds"] for r in active), max(r["fds"] for r in active)],
                rss_delta_after_first_pair=rows[-1]["rss"] - rows[3]["rss"],
                completed_24h=duration >= 86400 and result["switches"] >= 1000)


def summarize(path):
    return validate(json.loads(path.read_bytes()), path.with_suffix(".progress.jsonl").read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    print(json.dumps(summarize(parser.parse_args().report), indent=2))
