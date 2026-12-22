"""Check the nested Windows workflow independently of the live driver."""
import json
import hashlib
import math
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
PERFORMANCE = "split,zero,gpu-check,delta,overlap,stream"


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def measure(row, reference):
    check(row["same_instances"] and row["context"] == 16384 and row["transfer"] == PERFORMANCE,
          "Invalid launch or transfer policy")
    check(row["auto_pin"] is True and row["budget_mib"] == 19456 and row["wan_reserve_gib"] == 6.5,
          "Launch settings changed")
    for job, fields in (("video", ("pixels_sha256",)), ("image", ("pixels_sha256", "reply_digest", "generated_tokens", "prompt_tokens"))):
        for field in fields:
            check(row[job][field] == reference[job][field], f"{job} {field} mismatch")
    events = row["events"]
    check(all(math.isfinite(e["ms"]) and e["ms"] >= 0 for e in events)
          and events == sorted(events, key=lambda e: e["ms"]), "Invalid clock")
    prompts = [e["prompt_id"] for e in events if e["event"] == "submitted"]
    check(len(prompts) == len(set(prompts)) == 2, "Unexpected prompt count")
    check(all(e["prompt_id"] in prompts for e in events if "prompt_id" in e), "Foreign render event")
    times = {}
    for (name, steps), pid in zip((("video", 20), ("image", 8)), prompts):
        seq = [e for e in events if e.get("prompt_id") == pid]
        check([e["event"] for e in seq] == ["submitted", "execution_start"] + ["step"] * steps + ["execution_success"]
              and [e["value"] for e in seq[2:-1]] == list(range(1, steps + 1)), f"{name} job changed")
        times[name] = [seq[k]["ms"] for k in (0, 3, 4, -1)]
    edges = [e for e in events if "prompt_id" not in e]
    check([e["event"] for e in edges] == ["request", "sent", "first_token", "response", "followup"],
          "Unexpected LLM sequence")
    request, sent, first, response, followup = (e["ms"] for e in edges)
    v, a = times["video"], times["image"]
    check(v[1] <= a[0] <= v[2] and a[1] <= request <= sent < first <= response < a[2] and a[3] < v[-1],
          "Missed mid-render reply or nested render")
    check(followup >= a[3] and followup < v[-1], "Missing followup")
    moves = row["transfers"]
    check(all(e["app"] in ("video", "image", "llm") for e in moves), "Foreign transfer")
    check(moves and [e["sequence"] for e in moves] ==
          list(range(moves[0]["sequence"], moves[0]["sequence"] + len(moves))), "Transfer gap")
    restores = [e for e in moves if e["kind"] == "restored"]
    check(all(0 < e["logical_bytes"] == e["gpu_checked_bytes"] + e["readback_bytes"] for e in restores),
          "Unchecked restore")
    for job in ("llm", "image", "video"):
        check(any(e["app"] == job and e["gpu_checked_bytes"] > 0 for e in restores), f"No GPU check for {job}")
        parked = None
        for e in moves:
            if e["app"] != job:
                continue
            if e["kind"] == "copied":
                check(parked is None, "Repeated park")
                parked = e["logical_bytes"]
            else:
                check(e["kind"] == "restored" and e["logical_bytes"] == parked, "Restore size mismatch")
                parked = None
    check(any(e["preloaded_bytes"] for e in restores), "No overlap recorded")
    return dict(first_ms=round(first - sent, 3), reply_ms=round(response - sent, 3),
                resume_ms=round(a[2] - sent, 3), video_ms=round(v[-1] - v[0], 3))


def replay():
    reference = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
    archive = json.loads((ROOT / "evidence/three-performance.json").read_bytes())
    metadata = archive["kit"]
    prior = json.loads((ROOT / "evidence/windows-host-extension.json").read_bytes())["package"]
    for component in ("cli", "hook", "policy", "llama_server"):
        key = component + "_sha256"
        check(metadata[key] == prior[key], "Different runtime binary")
    for kind, name in (("image", "qwen.json"), ("video", "wan.json")):
        digest = hashlib.sha256((ROOT / "workflows" / name).read_bytes()).hexdigest()
        check(digest == metadata[kind + "_graph_sha256"] == reference["inputs"][kind]["sha256"][name],
              "Different graph")
    rows = archive["runs"]
    check(rows and all(r["passed"] and r["matched"] and r["cleanup_complete"] for r in rows), "Unfinished runs")
    check(len({e["prompt_id"] for r in rows for e in r["events"] if e["event"] == "submitted"})
          == 2 * len(rows), "Duplicate job")
    check(len({r["image"]["token_digest"] for r in rows}) == 1, "Generated tokens changed")
    stats = [measure(r, reference) for r in rows]
    return stats, {k: median(s[k] for s in stats) for k in stats[0]}


if __name__ == "__main__":
    print(json.dumps(replay(), indent=2))
