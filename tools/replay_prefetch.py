"""Validate recorded clips and emit a paired input for vramshiftctl tune compare."""
import argparse
import hashlib
import json
from pathlib import Path
import re


ARCHIVE = Path(__file__).resolve().parents[1] / "evidence" / "prefetch-4090.json"


def verify(data):
    if data["schema"] != 1:
        raise ValueError("Unknown trace format")
    if data["short"]["output_sha256"] != data["reverse"]["output_sha256"]:
        raise ValueError("Reversed run differs from the first run")
    shared = {"native", "child-inspect", "child-learned"}
    main = shared | {"inspect", "learned", "demand"}
    required = {"short": main | {"hybrid", "miss-test"}, "reverse": shared, "long": main}
    for key in ("short", "reverse", "long"):
        suite = data[key]
        if set(suite["profiles"]) != required[key] or suite["steps"] != (8 if key == "long" else 5):
            raise ValueError("Missing control or inconsistent step count")
        outputs = suite["output_sha256"]
        expected_seeds = list(range(301, 305) if key == "long" else range(191, 196))
        if (suite["seeds"] != expected_seeds or len(outputs) != len(expected_seeds)
                or not all(re.fullmatch("[a-f0-9]{64}", h) for h in outputs)):
            raise ValueError("Incomplete seed sequence")
        digest = hashlib.sha256(json.dumps(outputs).encode()).hexdigest()
        for name, measured in suite["profiles"].items():
            times = measured["elapsed_us"]
            if measured["digest_sequence_sha256"] != digest:
                raise ValueError("Output digest mismatch")
            if len(times) != len(outputs) or not all(type(t) is int and t > 0 for t in times):
                raise ValueError("Incomplete sample")
            if name == "native":
                continue
            warm = measured["warm"]
            passes = (len(outputs) - 1) * suite["steps"]
            if (warm["calls"] != passes * (160 if name.startswith("child-") else 40)
                    or warm["stages"] != warm["calls"] + warm["misses"]
                    or not 0 <= warm["streamed"] <= warm["stages"]
                    or not 0 <= warm["hits"] <= warm["calls"]
                    or warm["misses"] != (passes if name == "miss-test" else 0)):
                raise ValueError("Inconsistent prefetch counters")
    if set(data["trace"]) != {"llama", "comfy"}:
        raise ValueError("Expected both process traces")
    for entry in data["trace"].values():
        if not 0 <= entry["matches"] <= entry["predictions"] <= entry["transitions"] == entry["uploads"] - 1:
            raise ValueError("Inconsistent copy trace")


def paired(data, workload):
    verify(data)
    if workload not in ("short", "long"):
        raise ValueError("Unknown workload")
    rounds = ("short", "reverse") if workload == "short" else ("long",)

    def profile(name):
        trials = []
        for key in rounds:
            suite = data[key]
            times = suite["profiles"][name]["elapsed_us"]
            for seed, us, digest in zip(suite["seeds"][1:], times[1:], suite["output_sha256"][1:]):
                trials.append(dict(case=f"{key}-{seed}", elapsed_us=us, output_sha256=digest))
        return dict(name=name, trials=trials)

    return dict(baseline=profile("native"),
                candidates=[profile("child-inspect"), profile("child-learned")])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workload", choices=("short", "long"))
    args = parser.parse_args()
    print(json.dumps(paired(json.loads(ARCHIVE.read_bytes()), args.workload)))
