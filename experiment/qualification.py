"""Offline acceptance checks. Timing comparisons require matched workloads."""
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
import sys

MODES = ("solo", "managed", "deferred", "interrupt")


def check_transfers(row):
    """Replay native acknowledgements independently of the live supervisor."""
    expected = "restored"
    leases = {}
    epoch = verified = retries = 0
    owner = layout = None
    for event in row["events"]:
        kind = event["event"]
        if kind not in ("restored", "opened", "drained", "copied", "parked", "pressure"):
            continue
        job = event["job"]
        current = tuple(event[key] for key in ("blocks", "saved_bytes", "charge"))
        if (job not in row["pids"] or row["mode"] == "solo" or
                not 0 <= current[0] <= current[1] <= current[2] or
                (current[0] == 0) != (current[2] == 0)):
            raise ValueError("Invalid native report")
        if expected == "restored":
            owner = job
            epoch += 1
            layout = leases.get(job, (0, 0, 0))
            if kind == "pressure" and layout[0]:
                retries += 1
            elif kind == "restored":
                verified += current[1]
                expected = "opened"
            else:
                raise ValueError("Invalid restore")
        elif kind != expected:
            raise ValueError("Missing handoff stage")
        elif kind == "opened":
            expected = "drained"
        elif kind == "drained":
            layout = current  # The app can change its allocation set while resident.
            expected = "copied"
        elif kind == "copied":
            expected = "parked"
        else:
            leases[job] = current
            expected = "restored"
        if job != owner or event["epoch"] != epoch or layout != current:
            raise ValueError("Wrong worker, epoch or layout")
    if row["mode"] != "solo" and (expected != "drained" or
            verified != row["restored_bytes"] or retries != row["retries"]):
        raise ValueError("Invalid transfer total")


def load_archive(folder):
    # Original inputs were written by Python in Windows text mode.
    description = (folder / "inputs.json").read_text(encoding="utf8")
    checksum = sha256(description.replace("\n", "\r\n").encode()).hexdigest()
    inputs = json.loads(description)
    rows = [json.loads(line) for line in (folder / "observations.jsonl").read_text().splitlines()]
    if not rows or rows[0]["workload"] not in ("wan", "qwen"):
        raise ValueError("Empty or unknown workload")
    name = rows[0]["workload"]
    graphs = Path(__file__).resolve().parents[1] / "workflows"
    graph = (graphs / (name + ".json")).read_text(encoding="utf8").encode()
    pins = json.loads((graphs / (name + "-models.json")).read_bytes())
    weights = ([(item["path"], item["sha256"]) for item in pins] if name == "qwen" else
               [(path, digest) for path, size, digest in pins["files"]])
    if (sha256(graph).hexdigest() != inputs["sha256"][name + ".json"] or
            any(inputs["sha256"][Path(path).name] != digest for path, digest in weights)):
        raise ValueError("Unexpected workflow or model hashes")
    expected_steps = json.loads(graph)["14"]["inputs"]["steps"]
    controls = folder / "controls.json"
    baseline = json.loads(controls.read_bytes()) if controls.exists() else None
    if any("baseline_digest" in r for r in rows) and not baseline:
        raise ValueError("Missing LLM-only controls")
    for row in rows:
        if row["manifest"] != checksum or row["workload"] != name or row["steps"] != expected_steps:
            raise ValueError("Mismatched manifest")
        if row["context"] != int(inputs["llm_flags"][inputs["llm_flags"].index("-c")+1]):
            raise ValueError("Wrong LLM settings")
        if baseline and row["mode"] in ("interrupt", "deferred"):
            if inputs.get("return_tokens") and (not row.get("token_digest") or any(
                    baseline[mode].get("token_digest") != row["token_digest"] for mode in ("solo", "managed"))):
                raise ValueError("LLM-only token mismatch")
            if any(baseline[mode]["reply_digest"] != row["reply_digest"] for mode in ("solo", "managed")):
                raise ValueError("LLM-only controls disagree")
        if check_trial(row) != row["metrics"]:
            raise ValueError("Incorrect reported timing")
        check_transfers(row)
    return rows


def replay(folder):
    return compare(load_archive(folder))


def check_trial(row):
    events = row["events"]
    def one(name):
        hits = [e for e in events if e["event"] == name]
        if len(hits) != 1:
            raise ValueError(f"Expected exactly one {name}")
        return hits[0]
    if any(not math.isfinite(e["ms"]) or e["ms"] < 0 for e in events):
        raise ValueError("Bad clock")
    if events != sorted(events, key=lambda e: e["ms"]):
        raise ValueError("Invalid event order")
    mode = row["mode"]
    if (mode not in MODES or row["pids"] != row["final_pids"] or not row["pids"]
            or row["order"] not in ("llm-image", "image-llm") or not row.get("pixels_sha256")):
        raise ValueError("Unknown mode or process changed")
    if isinstance(row["pids"], dict):
        jobs = {"image", "llm"} if mode in ("interrupt", "deferred") else {"image"}
        if (set(row["pids"]) != jobs or len(set(row["pids"].values())) != len(jobs)
                or any(pid <= 0 for pid in row["pids"].values())):
            raise ValueError("Unexpected worker identities")
    pid = one("submitted")["prompt_id"]
    for event in events:
        if "prompt_id" in event and event["prompt_id"] != pid:
            raise ValueError("Different prompt")
    start, done = one("execution_start")["ms"], one("execution_success")["ms"]
    steps = [e for e in events if e["event"] == "step"]
    if [e["value"] for e in steps] != list(range(1, row["steps"] + 1)) or len(steps) < 3:
        raise ValueError("Missing or duplicate sampler step")
    if not one("submitted")["ms"] <= start <= steps[0]["ms"] <= steps[-1]["ms"] <= done or done <= start:
        raise ValueError("Invalid sampler timing")
    stats = dict(render_ms=done - start)
    if mode in ("interrupt", "deferred"):
        request, sent, first, last = [one(name)["ms"] for name in
                                      ("request", "sent", "first_token", "response")]
        if not (steps[1]["ms"] <= request <= steps[2]["ms"] and request <= sent <= first <= last):
            raise ValueError("Invalid inference timing")
        if mode == "deferred" and sent < done:
            raise ValueError("Request was not deferred")
        if mode == "interrupt":
            if last > steps[2]["ms"]:
                raise ValueError("Answer missed interruption window")
            window = [e for e in events if request <= e["ms"] <= steps[2]["ms"]]
            grants = [(e["job"], e["epoch"]) for e in window if e["event"] == "opened"]
            if ([job for job, epoch in grants] != ["llm", "image"]
                    or grants[1][1] != grants[0][1] + 1):
                raise ValueError("Missing round trip")
            opened = [e["ms"] for e in window if e["event"] == "opened"]
            if not sent <= opened[0] <= first <= last <= opened[1]:
                raise ValueError("Inference outside LLM lease")
            for job, epoch in grants:
                restored = [e for e in window if e["event"] == "restored" and
                            e["job"] == job and e["epoch"] == epoch and e["saved_bytes"] > 0]
                if len(restored) != 1 or restored[0]["ms"] > opened[int(job == "image")]:
                    raise ValueError("No verified restore")
            if not any(e["event"] == "queue_check" and e["running"] == [pid] and
                       not e["pending"] and e["ms"] <= opened[0] for e in window):
                raise ValueError("Prompt was not active while parked")
        if one("followup")["ms"] < max(done, last) or not row["reply_digest"]:
            raise ValueError("No second completion")
        if "baseline_tokens" in row and row["baseline_tokens"] != row.get("token_digest"):
            raise ValueError("Standalone token mismatch")
        if row.get("baseline_digest", row["reply_digest"]) != row["reply_digest"]:
            raise ValueError("Standalone answer mismatch")
        if row["context"] == 131072 and (row["prompt_tokens"] < 60000 or
                                         not 50000 <= row["cached"] <= row["prompt_tokens"]):
            raise ValueError("Long context or KV reuse unconfirmed")
        stats.update(ttft_ms=first-request, completion_ms=last-request)
    return stats


def check_three_way(row):
    check_transfers(row)
    workers = row["pids"]
    if (set(workers) != {"image", "video", "llm"} or workers != row["final_pids"]
            or len(set(workers.values())) != 3 or min(workers.values()) <= 0):
        raise ValueError("Unexpected three-way worker identities")
    events = row["events"]
    if any(not math.isfinite(e["ms"]) or e["ms"] < 0 for e in events) or events != sorted(events, key=lambda e: e["ms"]):
        raise ValueError("Invalid clock")
    prompts = [e["prompt_id"] for e in events if e["event"] == "submitted"]
    if len(prompts) != 2 or len(set(prompts)) != 2:
        raise ValueError("Expected two distinct prompts")
    for job, pid, steps, peer in (("video", prompts[0], 20, "image"), ("image", prompts[1], 8, "llm")):
        sequence = [e for e in events if e.get("prompt_id") == pid]
        if ([e["event"] for e in sequence] != ["submitted", "execution_start"] + ["step"]*steps +
                ["execution_success"] or [e["value"] for e in sequence[2:-1]] != list(range(1, steps+1))):
            raise ValueError("Invalid sampler history")
        start = sequence[3]["ms"]
        end = sequence[-1]["ms"] if job == "video" else sequence[4]["ms"]
        window = [e for e in events if start <= e["ms"] <= end]
        if not any(e["event"] == "queue_check" and e["job"] == job and
                   e["running"] == [pid] and not e["pending"] for e in window):
            raise ValueError("No active parked prompt")
        opened = [e["job"] for e in window if e["event"] == "opened"]
        if peer not in opened or job not in opened[opened.index(peer)+1:]:
            raise ValueError("Missing three-way return")
        if job == "image":
            if opened != ["llm", "image"]:
                raise ValueError("Answer missed sampler window")
            edges = [e["event"] for e in window if e["event"] in
                     {"request", "sent", "opened", "first_token", "response"}]
            if edges != ["request", "sent", "opened", "first_token", "response", "opened"]:
                raise ValueError("LLM response outside grant")
        elif not any(e["event"] == "execution_success" and e["prompt_id"] == prompts[1] for e in window):
            raise ValueError("No nested image render")
    # At each parked acknowledgement the gate is closed on every worker.
    # Do not add unrelated per-process peaks from different points in time.
    parked, peak = {}, 0
    for e in events:
        if e["event"] == "parked":
            parked[e["job"]] = e["charge"]
            if len(parked) == len(workers):
                peak = max(peak, sum(parked.values()))
        if e["event"] == "opened":
            parked.pop(e["job"], None)
    capacity = int(row["inputs"]["video"]["gpu"].split(",")[2])
    if peak <= capacity << 20:
        raise ValueError("Working sets did not exceed device capacity")
    return peak


def compare(rows, minimum=10):
    groups = defaultdict(dict)
    for row in rows:
        if "failure" in row:
            raise ValueError("A trial failed. Preserve the failure in the report.")
        key = tuple(row[k] for k in ("manifest", "workload", "context", "order", "trial"))
        if row["mode"] in groups[key]:
            raise ValueError("Duplicate observation")
        groups[key][row["mode"]] = row
    summaries = defaultdict(list)
    for key, pair in groups.items():
        if set(pair) != set(MODES):
            raise ValueError("Incomplete comparison")
        if len({r["pixels_sha256"] for r in pair.values()}) != 1:
            raise ValueError("Different pixels")
        if pair["deferred"].get("token_digest") != pair["interrupt"].get("token_digest"):
            raise ValueError("Token mismatch")
        if pair["deferred"]["reply_digest"] != pair["interrupt"]["reply_digest"]:
            raise ValueError("Answer mismatch")
        summaries[key[:-1]].append({mode: check_trial(row) for mode, row in pair.items()})
    if not summaries:
        raise ValueError("No observations")
    result = []
    for key, samples in summaries.items():
        def med(mode, metric):
            return median(s[mode][metric] for s in samples)
        overhead = med("managed", "render_ms") / med("solo", "render_ms") - 1
        delta = med("deferred", "ttft_ms") - med("interrupt", "ttft_ms")
        result.append(dict(group=key, n=len(samples), solo_overhead=overhead, ttft_saved_ms=delta,
            render_vs_deferred_ms=med("interrupt", "render_ms") - med("deferred", "render_ms"),
            render_cost_ms=med("interrupt", "render_ms") - med("solo", "render_ms"),
            timing_pass=len(samples) >= minimum and overhead < .05 and delta > 0))
    return result


if __name__ == "__main__":
    print(json.dumps(compare([json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()]), indent=2))
