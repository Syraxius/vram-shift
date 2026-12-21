"""Print medians in milliseconds from one or more restore_bench JSONL runs."""
from collections import defaultdict
import json
from pathlib import Path
from statistics import median
import sys


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        # A pin allocation may have failed. Never pool different realized
        # memory budgets or mix fallback data with the intended fast path.
        key = tuple(row[name] for name in ("mib", "blocks", "mode", "chunk_kib", "bytes",
                                           "pinned_bytes", "pool_bytes", "fallback"))
        groups[key].append(row)
    for key, trials in sorted(groups.items()):
        wakes = [r["mapping_ms"] + r["upload_ms"] for r in trials if r["upload_ms"] > 0]
        parks = [r["save_ms"] + r["unmap_ms"] for r in trials]
        restores = [r["restore_ms"] for r in trials]
        yield (key, len(trials), median(parks), median(restores),
               median(p + r for p, r in zip(parks, restores)),
               len(wakes), median(wakes) if wakes else None)


def records(paths):
    for path in paths:
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                yield json.loads(line)


if __name__ == "__main__":
    paths = [Path(p) for p in sys.argv[1:]] or [Path(__file__).resolve().parents[1] /
                                                "evidence/restore-4090.jsonl"]
    print("MiB blocks mode chunk_KiB bytes pinned_B scratch_B fallback n park_ms restore_ms cycle_ms n_wake wake_ms")
    for key, n, park, restore, cycle, nw, wake in summarize(records(paths)):
        print(*key, n, f"{park:.2f}", f"{restore:.2f}", f"{cycle:.2f}", nw,
              "-" if wake is None else f"{wake:.2f}")
