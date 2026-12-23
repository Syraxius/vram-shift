"""Convert matched single-app measurements to vramshiftctl tune compare input."""
import argparse
import hashlib
import json
from pathlib import Path
import re


ARCHIVE = Path(__file__).resolve().parents[1] / "evidence" / "solo-4090.json"
SUITES = {
    "placement": (["placement", "placement-reverse"], ["host-19"]),
    "sweep": (["placement"], ["host-19", "host-14", "host-12", "host-16", "host-11", "host-23"]),
    "fresh-text": (["fresh-text"], ["host-19"]),
    "pilot": (["pilot", "pilot-reverse"], ["reuse"]),
    "pilot-long": (["pilot-long"], ["reuse"]),
    "short": (["short", "short-reverse"], ["child-reuse", "reuse-wide"]),
    "long": (["long"], ["child-reuse", "reuse-wide"]),
    "fresh-video": (["fresh-video"], ["child-reuse", "reuse-wide"]),
}


def paired(data, suite):
    if data["schema"] != 1 or suite not in SUITES:
        raise ValueError("Unknown recording or suite")
    rounds, candidates = SUITES[suite]
    text = suite in ("placement", "sweep", "fresh-text")
    n = 6 if text else 4 if suite.endswith("long") else 7 if suite == "fresh-video" else 5
    samples = {name: [] for name in ["native", *candidates]}
    reference = None
    for name in rounds:
        run = data["runs"][name]
        outputs = run["output_sha256"]
        cases = run["prompt_tokens" if text else "seeds"]
        if (len(outputs) != n or len(cases) != n
                or not all(re.fullmatch("[0-9a-f]{64}", h) for h in outputs)
                or not all(type(case) is int and case > 0 for case in cases)):
            raise ValueError("Missing inputs or digests")
        if not text:
            seed = 301 if n == 4 else 601 if n == 7 else 191
            if cases != list(range(seed, seed + n)):
                raise ValueError("Unexpected seed sequence")
        if reference is not None and (cases, outputs) != reference:
            raise ValueError("Reversed order differs from first run")
        reference = cases, outputs
        digest = hashlib.sha256(json.dumps(outputs).encode()).hexdigest()
        profiles = run["profiles"]
        if sorted(profiles) != sorted(run["order"]) or not samples.keys() <= profiles.keys():
            raise ValueError("Missing profile or launch order")
        for mode, p in profiles.items():
            timings = p["elapsed_us"]
            if (len(timings) != n or not all(type(t) is int and t > 0 for t in timings)
                    or p["digest_sequence_sha256"] != digest):
                raise ValueError("Invalid timing or output mismatch")
            if text and (len(p["first_token_us"]) != n or any(
                    not 0 < t <= total for t, total in zip(p["first_token_us"], timings))):
                raise ValueError("Invalid first token time")
            if mode not in samples:
                continue
            # Each video process includes a cold first clip. The text probe warms up separately.
            for i in range(0 if text else 1, n):
                samples[mode].append(dict(case=f"{name}-{i}", elapsed_us=timings[i],
                                          output_sha256=outputs[i]))
    return dict(baseline=dict(name="native", trials=samples["native"]),
                candidates=[dict(name=k, trials=samples[k]) for k in candidates])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=SUITES)
    args = parser.parse_args()
    print(json.dumps(paired(json.loads(ARCHIVE.read_bytes()), args.suite)))
