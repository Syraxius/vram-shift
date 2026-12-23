"""Validate the allocation trials and report medians. No GPU or models needed."""
import json
from pathlib import Path
from statistics import median

ARCHIVE = Path(__file__).resolve().parents[1] / "evidence" / "compact-4090.json"
CASES = ("tiny", "varied", "mixed", "large")
MODES = ("native", "original", "compact")
MIB = 1 << 20


def length(case, i, run):
    if case == "tiny":
        return 1 + (i * 79 + run) % 4096
    if case == "varied":
        return 3 + (i * 13291 + run) % 152113
    if case == "mixed" and i % 16:
        return 8192 + i * 179
    return 3 * MIB - i - (11 if case == "mixed" else 1)


def cost(row):
    return sum(row[k + "_us"] for k in ("create", "reuse", "free", "cycle1", "cycle2"))


def validate(rows, handoff):
    expected = {(r, c, m, p) for r in range(1, 11) for c in CASES for m in MODES
                for p in range(1 if m == "native" else 2)}
    for row in rows:
        r, c, m, p = key = tuple(row[k] for k in ("run", "case", "mode", "pinned"))
        if key not in expected:
            raise ValueError("Unexpected or duplicate trial")
        expected.remove(key)
        count = 14 if c == "large" else 192
        start = [length(c, i, r) for i in range(count)]
        replaced = [n if i % 3 else length(c, count - 1 - i, r + 97)
                    for i, n in enumerate(start)]
        cycles = handoff and m != "native"
        if row["verified"] != (sum(start) + sum(replaced)) * (2 if cycles else 1):
            raise ValueError("Output coverage changed")
        for field in ("create_us", "reuse_us", "free_us", "cycle1_us", "cycle2_us"):
            value = row[field]
            timed = not field.startswith("cycle") or cycles
            if type(value) is not int or (value <= 0 if timed else value != 0):
                raise ValueError("Invalid timing")
        if m == "native":
            if row["charge"] or row["mappings"] or row["snapshot"]:
                raise ValueError("Native CUDA has no worker counters")
            continue
        full = sum(((n + 2*MIB-1) // (2*MIB)) * 2*MIB for n in start)
        if not (0 < row["mappings"] <= count and
                sum(start) <= row["snapshot"] <= row["charge"] <= full):
            raise ValueError("Invalid allocation accounting")
        if (m == "original" or c == "large") and (
                row["mappings"] != count or row["charge"] != full or row["snapshot"] != sum(start)):
            raise ValueError("Unexpected packing")
    if expected:
        raise ValueError("Missing trials")


def replay(data):
    if set(data["trials"]) != {"resident", "repeat", "handoff"}:
        raise ValueError("Incomplete comparison")
    print("Windows medians in ms. Native has no pause or restore.")
    for suite, rows in data["trials"].items():
        handoff = suite == "handoff"
        validate(rows, handoff)
        for case in CASES:
            for pin in (0, 1):
                print(suite, case, "pinned" if pin else "pageable", end="")
                for mode in MODES:
                    if mode == "native" and (pin or handoff):
                        continue
                    matched = [r for r in rows if r["case"] == case and
                               r["mode"] == mode and r["pinned"] == pin]
                    print(f"  {mode} {median(map(cost, matched))/1000:.3f}", end="")
                print()
    print("WSL host medians in microseconds")
    for cold in (True, False):
        pairs = [(x, y) for _, flag, x, y in data["storage"] if flag == cold]
        print("fresh / scalar" if cold else "cached / slice", *map(median, zip(*pairs)))
    for size in (64, 512, 4096):
        pairs = [(x, y) for n, _, x, y in data["planner"] if n == size]
        print("planner", size, *map(median, zip(*pairs)))


if __name__ == "__main__":
    replay(json.loads(ARCHIVE.read_text()))
