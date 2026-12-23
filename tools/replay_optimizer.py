"""Build paired comparisons or simulate one-step prefetch on a recorded trace."""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.vramshift_prefetch.schedule import compile_plan

ARCHIVE = ROOT / "evidence" / "optimizer-4090.json"
# A profile name must always denote the same engine options within a confirmation.
SUITES = {
    "llama": ("lwave1", "native", range(12)),
    "mixed": ("lwave2", "auto", range(18)),
    "short-text": ("lwave2", "auto", range(12)),
    "decode": ("lwave2", "auto", range(12, 18)),
    "temporary": ("vwave1", "native", range(1, 5)),
    "prompt-change": ("vwave2", "native", range(1, 8)),
    "repeated": ("vwave2", "native", range(1, 5)),
    "fresh": ("vwave3", "native", range(1, 7)),
    "long": ("vwave4-long", "native", range(1, 4)),
}
COUNTS = dict(zip(("lwave1", "lwave2", "vwave1", "vwave2", "vwave3", "vwave4-long"),
                  (12, 18, 5, 8, 7, 4)))


def paired(data, suite):
    key, base, indices = SUITES[suite]
    runs = data["runs"][key]
    n = COUNTS[key]
    text = key.startswith("l")
    field = "prompt_tokens" if text else "seeds"

    def profile(name):
        run = runs[name]
        if (len(run[field]) != n or run[field] != runs[base][field]
                or len(run["output_sha256"]) != n or len(run["elapsed_us"]) != n
                or text and len(run["first_token_us"]) != n):
            raise ValueError("Incomplete or misaligned inputs")
        trials = []
        for i in range(n):
            elapsed = run["elapsed_us"][i]
            digest = run["output_sha256"][i]
            if type(elapsed) is not int or elapsed <= 0 or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("Invalid timing or digest")
            if not text and digest != runs[base]["output_sha256"][i]:
                raise ValueError("A clip differed from its native control")
            trial = dict(case=f"{key}-{i}", elapsed_us=elapsed, output_sha256=digest)
            if text:
                first = run["first_token_us"][i]
                if type(first) is not int or not 0 < first <= elapsed:
                    raise ValueError("Invalid first token measurement")
                trial["first_token_us"] = first
            if i in indices:
                trials.append(trial)
        return dict(name=name, trials=trials)

    return dict(baseline=profile(base), candidates=[profile(c) for c in runs if c != base])


def simulate(data):
    rows = data["runs"]["vwave2"]["child-plan"]["example_trace"]
    for mib in range(0, 513, 16):
        for overhead in (0, 10, 20, 30, 50, 75, 100, 150):
            indices, benefit = compile_plan(rows, mib << 20, overhead)
            yield dict(budget_mib=mib, hook_us=overhead, groups=len(indices),
                       predicted_overlap_us=benefit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=[*SUITES, "simulate"])
    args = parser.parse_args()
    data = json.loads(ARCHIVE.read_bytes())
    if data["schema"] != 1:
        raise SystemExit("Unsupported recording")
    print(json.dumps(list(simulate(data)) if args.suite == "simulate" else paired(data, args.suite)))
