"""Recompute results from immutable observations, including partial and failed runs."""
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.matrix import GROUPS, ORDERS, schedule
from experiment.qualification import MODES, compare, load_archive


def report(root):
    plan = json.loads((root / "plan.json").read_bytes())
    repeat = plan["repeats"]
    if type(repeat) is not int or not 1 <= repeat <= 100 or plan.get("protocol") != 1:
        raise ValueError("Unknown trial plan")
    expected = set(schedule(repeat))
    total = len(expected)
    groups, errors = [], {}
    for workload, context in GROUPS:
        name = f"{workload}-{context}"
        folder = root / name
        if (folder / "failure.json").exists():
            errors[name] = "recorded failure"
        file = folder / "observations.jsonl"
        if not file.exists():
            continue
        rows = [json.loads(line) for line in file.read_bytes().splitlines()]
        for r in rows:
            key = (workload, context, r["order"], r["trial"], r["mode"])
            if key not in expected or r["context"] != context or r["workload"] != workload:
                raise ValueError("Unscheduled or duplicate row in " + name)
            expected.remove(key)
        if any("failure" in r for r in rows):
            errors[name] = "failed trial"
            continue
        inputs = json.loads((folder / "inputs.json").read_bytes())
        if (inputs.get("runner") != plan["code"] or inputs["pins_mib"] != plan["pins"] or
                inputs["partial"] != plan["partial"] or inputs["save_lanes"] != (plan["save"] or plan["partial"])
                or not inputs["return_tokens"] or not (folder / "controls.json").is_file()):
            raise ValueError("Mismatched controls or plan in " + name)
        reserve = plan["wan_reserve"] if workload == "wan" else None
        flags = inputs["comfy_flags"]
        if (flags[flags.index("--reserve-vram")+1] if "--reserve-vram" in flags else None) != (
                str(reserve) if reserve is not None else None):
            raise ValueError("Different VRAM reserve in " + name)
        verified = load_archive(folder)
        # The writer may have finished another trial between the two reads.
        if verified[:len(rows)] != rows:
            raise ValueError("Trial history changed")
        for order in ORDERS:
            selected = [r for r in rows if r["order"] == order]
            counts = Counter(r["trial"] for r in selected)
            pairs = [r for r in selected if counts[r["trial"]] == len(MODES)]
            if not pairs:
                continue
            try:
                groups.extend(compare(pairs))
            except ValueError as exc:
                errors[name] = str(exc)
    complete = not errors and not expected and len(groups) == len(GROUPS) * len(ORDERS)
    return dict(total=total, observed=total-len(expected), missing=len(expected), failures=errors,
                complete=complete, timing_pass=complete and all(g["timing_pass"] for g in groups),
                groups=groups)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Supply the local matrix run directory")
    result = report(Path(sys.argv[1]))
    print(json.dumps(result, indent=2))
    sys.exit(1 if result["failures"] else 0)
