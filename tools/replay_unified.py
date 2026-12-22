"""Verify the archived Unified Memory comparisons and recompute the medians."""
import hashlib
import json
from pathlib import Path
import statistics

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "evidence/unified-memory.json"


def require(ok, field):
    if not ok:
        raise ValueError("Inconsistent measurement for " + field)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def replay(doc):
    require(doc["schema"] == 1, "schema")
    p = doc["pressure"]
    require(p["free_before_second_mib"] < p["each_mib"] < p["total_mib"] < 2 * p["each_mib"]
            and p["verified_bytes"] == p["each_mib"] * 1048576, "pressure")
    hashes = {}
    for name, wf in doc["workflows"].items():
        graph = name.split("_", 1)[1]
        require(graph in ("qwen", "wan-4070") and wf["node"] == "14", name)
        require(wf["graph_sha256"] == sha((ROOT / "workflows" / (graph + ".json")).read_bytes()), name)
        want = [5, 20, 35] if graph == "wan-4070" else [2, 4, 6]
        require(wf["steps"] == want and len(wf["frame_sha256"]) == (9 if graph == "wan-4070" else 1), name)
        outputs = {key: wf[key] for key in ("frame_sha256", "reply_sha256")}
        require(len(outputs["reply_sha256"]) == 3 and len(set(outputs["reply_sha256"])) == 1, name)
        hashes[name] = sha(json.dumps(outputs, sort_keys=True, separators=(",", ":")).encode())
    stats = {}
    for name, series in doc["series"].items():
        build = doc["builds"][series["build"]]
        windows = build["platform"] == "Windows"
        wf = series["workflow"]
        require(wf.startswith(build["platform"].lower() + "_"), name)
        tokens, totals = [], []
        for sample in series["trials"]:
            require(sample["output_sha256"] == hashes[wf] and sample["matches_control"] is True
                    and sample["same_instances"] is True, name)
            first = sample["first_token_ms"]
            require(len(first) == 3 and all(0 < t <= sample["total_ms"] for t in first), name)
            require(0 < sample["render_ms"] <= sample["total_ms"], name)
            if series["setting"] in ("concurrent", "concurrent_plain"):
                require(sample["before_finish"] == [True, True, True] and "handoff_ms" not in sample, name)
            else:
                require(len(sample["handoff_ms"]) == (13 if windows else 12)
                        and min(sample["handoff_ms"]) >= 0 and sample["total_ms"] == sample["render_ms"], name)
            if windows:
                if series["setting"] == "default":
                    require(sample["readback_bytes"] > 100 * 1024**3 and sample["delta_bytes"] == 0, name)
                else:
                    require(sample["gpu_checked_bytes"] > 0 and sample["delta_bytes"] > 0, name)
            tokens.extend(first)
            totals.append(sample["total_ms"])
        stats[name] = dict(runs=len(totals), first_token_ms=statistics.median(tokens),
                           total_ms=statistics.median(totals))
    for comparison in ("windows", "windows_performance", "video", "image"):
        variants = ("before", "after") if comparison.startswith("windows") else (
            "before", "managed", "plain", "direct", "paired_default", "paired_managed")
        names = [comparison + "_" + variant for variant in variants]
        require(all(stats[n]["runs"] == 3 for n in names), comparison)
        require(len({doc["series"][n]["workflow"] for n in names}) == 1, comparison)
        if not comparison.startswith("windows"):
            require(len({doc["series"][n]["build"] for n in names[-2:]}) == 1, comparison)
            require([doc["series"][n]["setting"] for n in names] == [
                "default", "managed", "concurrent_plain", "concurrent", "default", "managed"
            ], comparison)
    return stats


if __name__ == "__main__":
    print(json.dumps(replay(json.loads(ARCHIVE.read_bytes())), indent=2))
