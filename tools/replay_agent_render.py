"""Recheck live Qwen and Wan responses at the same batching shape on the 4070."""
from statistics import mean

from tools.replay_arrival import ACTIVE
from tools.replay_automatic import records, require
from tools.replay_fanout import LOCAL_SERVERS, QWEN, check_reply, finish, validate_group

MODES = ("parallel", "serial", "serial", "parallel")


def calibration(rows):
    """Same four prompts, in the same slots on one server with no renderer."""
    worker = ACTIVE[4070]
    require(len(rows) == 4)
    batches = {"native": [], worker: []}
    for row, expected in zip(rows, ("native", worker, worker, "native")):
        require(row["library"] == expected and row["model_sha256"] == QWEN)
        require(row["server_sha256"] == LOCAL_SERVERS[4070])
        require(row["slots"] == 4 and row["servers"] == 1 and row["serial"] is False)
        require(row["context_pool"] == 8192 and row["slot_context"] == 2048)
        require(not row["shared_kv"] and not row["adapter"] and not row["projector"])
        require(row["repeated_wave"] == 0 and len(row["batches"]) == 12)
        require(row["history"] == ([[]] if expected == "native" else [[["active", 1]]]) * 13)
        require(row["delay_ms"] == 400 and 0 < row["launch_ms"] < 100000)
        require(len(row["warmups"]) == 1)
        check_reply(row["warmups"][0], 14)
        require(row["warmups"][0]["digest"] == rows[0]["warmups"][0]["digest"])
        for batch in row["batches"]:
            validate_group(batch, 1, False)
            batches[expected].append(batch)
    baseline = [{b[i]["digest"] for b in batches["native"]} for i in range(4)]
    return baseline, {k[:8]: (round(mean(map(finish, groups)), 2),
                             [len({b[i]["digest"] for b in groups}) for i in range(4)],
                             matches(groups, baseline)) for k, groups in batches.items()}


def matches(groups, refs):
    return sum(r["digest"] in refs[i] for group in groups for i, r in enumerate(group))


def validate_trial(row, worker, mode, controls, video, context=2048):
    direct = worker == "native"
    require(row["library"] == worker and len(row["renders"]) == 2)
    ref, job = row["renders"]
    require(ref["step"] is None and job["step"] == 6)
    require(len(row["replies"]) == 3)
    require(all(r["tokens"] == 16 and r["digest"] == video["replies"][0]["digest"]
                for r in row["replies"]))
    require(all(0 < r["ms"] < 540000 for r in row["replies"] + row["renders"]))
    require(all(r["frames"] == 9 and r["rgb"] == video["renders"][0]["rgb"]
                for r in row["renders"]))
    group = row["agents"]
    require(group["slots"] == 4 and group["mode"] == mode)
    require(group.get("slot_context", 2048) == context)
    serial = mode == "serial"
    # Check serial output exactly. Report concurrent variation separately.
    for batch in (group["reference"], group["replies"]):
        validate_group(batch, 1, serial)
        if not serial:
            continue
        for source in (controls[0], controls[6]):
            require(source["library"] == "native" and source["serial"] is serial)
            ref_batch = source["batches"][0]
            validate_group(ref_batch, 1, serial)
            require([r["digest"] for r in batch] == [r["digest"] for r in ref_batch])
    require(group["ms"] == round(finish(group["replies"]), 2))
    require(0 < group["start_ms"] < group["start_ms"] + group["ms"] <= job["ms"])
    if direct:
        require(group["before"] == group["after"] == ref["turns"] == job["turns"] == row["final"] == [])
        require(group["in_progress"] is (not serial))
    else:
        require(group.get("in_progress", True) is True)
        require(ref["turns"] == [1, 1] and group["before"] == [2, 2])
        grants = 4 if serial else 3
        require(group["after"] == [grants, grants-1])
        require(job["turns"] == [grants, grants] and row["final"] == [grants+1, grants])


def large_context(rows):
    # Two managed launches around two direct failure records. No speed ratio
    # is defined for an attempt that did not complete its first video.
    require(len(rows) == 4)
    video = records("arrival-render-4070")[0]
    live = (rows[0], rows[-1])
    for row in live:
        validate_trial(row, ACTIVE[4070], "parallel", None, video, 8192)
    for row, reason in zip(rows[1:3], ("unknown", "VRAM grow failed: 2100297728 bytes")):
        require(row["library"] == "native" and row["failed"] == "reference")
        require(row["node"] == "CLIPTextEncode" and row["error"] == "RuntimeError")
        require(row["reason"] == reason and "renders" not in row)
        group = row["agents"]
        require(group["mode"] == "parallel" and group["slot_context"] == 8192)
        require(group["slots"] == 4 and "replies" not in group)
        validate_group(group["reference"], 1, False)
    refs = [{row["agents"]["reference"][i]["digest"] for row in rows[1:3]} for i in range(4)]
    return (round(mean(row["agents"]["ms"] for row in live), 2),
            round(mean(row["renders"][1]["ms"] for row in live), 2),
            matches([r["agents"]["replies"] for r in live], refs))


def compare(rows, worker, refs):
    controls = records("fanout-shared-4070")
    video = records("arrival-render-4070")[0]
    require(len(rows) == len(MODES))
    for row, mode in zip(rows, MODES):
        validate_trial(row, worker, mode, controls, video)
    results = {}
    for mode in ("serial", "parallel"):
        trials = [r for r in rows if r["agents"]["mode"] == mode]
        groups = [r["agents"] for r in trials]
        results[mode] = tuple(round(mean(values), 2) for values in (
            [finish(g["reference"]) for g in groups],
            [min(r["offset"] + r["ttft_ms"] for r in g["replies"]) for g in groups],
            [min(r["offset"] + r["total_ms"] for r in g["replies"]) for g in groups],
            [g["ms"] for g in groups],
            [r["renders"][0]["ms"] for r in trials],
            [r["renders"][1]["ms"] for r in trials]))
    live = [r["agents"] for r in rows if r["agents"]["mode"] == "parallel"]
    same = sum(a["digest"] == b["digest"] for g in live
               for a, b in zip(g["reference"], g["replies"]))
    return results, (same, matches([g["replies"] for g in live], refs))


def windows_followup(rows):
    """Check the whole six-launch comparison before aggregating either side."""
    from statistics import median

    worker = ACTIVE[4090]
    order = (worker, "native", "native", worker, worker, "native")
    require(len(rows) == len(order))
    direct = rows[1]
    rgb = direct["renders"][0]["rgb"]
    control = direct["replies"][0]["digest"]
    output = direct["agents"]["reference"][0]["digest"]
    for digest in (rgb, control, output):
        require(len(digest) == 64 and bytes.fromhex(digest).hex() == digest)
    groups = {"direct": [], "automatic": []}
    for r, expected in zip(rows, order):
        native = expected == "native"
        require(r["library"] == expected and r["windows_static"] is True)
        require(r["priority"] == ("direct" if native else "high"))
        require(len(r["renders"]) == 2 and len(r["replies"]) == 3)
        ref, job = r["renders"]
        require(ref["step"] is None and job["step"] == 6)
        require(all(t["frames"] == 9 and t["rgb"] == rgb for t in r["renders"]))
        require(all(t["tokens"] == 16 and t["digest"] == control for t in r["replies"]))
        require(all(0 < t["ms"] < 540000 for t in r["renders"] + r["replies"]))
        task = r["agents"]
        require(task["mode"] == "single" and task["slots"] == 1 and task["slot_context"] == 131072)
        for key in ("reference", "replies"):
            require(len(task[key]) == 1)
            answer = task[key][0]
            check_reply(answer, 197)
            require(answer["task"] == answer["server"] == answer["offset"] == 0)
            require(answer["digest"] == output)
        live = task["replies"][0]
        require(task["in_progress"] is True and task["ms"] == live["total_ms"])
        require(0 < task["start_ms"] < task["start_ms"] + task["ms"] < job["ms"])
        if native:
            require(ref["turns"] == task["before"] == task["after"] == job["turns"] == r["final"] == [])
        else:
            require(ref["turns"] == [1, 1] and task["before"] == [2, 2])
            llm, video = task["after"]
            require(llm > 2 and video >= 2 and job["turns"][1] > 2)
            require(job["turns"][0] >= llm and job["turns"][1] >= video)
            require(r["final"][0] > job["turns"][0] and r["final"][1] == job["turns"][1])
        groups["direct" if native else "automatic"].append((live["ttft_ms"], task["ms"], job["ms"]))
    metrics = ("first_token_ms", "answer_ms", "both_ms")
    return {"launches_per_method": len(rows) // 2,
            "method": "docs/experiments/53-windows-followup.md",
            "scope": "Development worker, Muse Glimmer 1.5 30B, 131072 context, Wan 2.1 14B, 9 frames",
            "median": {name: dict(zip(metrics, map(median, zip(*times)))) for name, times in groups.items()}}


if __name__ == "__main__":
    print("Means in ms · solo group, first token, first reply, all replies, initial render, both jobs")
    refs, solo = calibration(records("agent-repeat-4070"))
    print("Solo group ms, distinct per task, direct matches /96", solo)
    print("Parallel answers matching own reference, matching direct solo /8")
    print("Automatic", compare(records("agent-render-4070"), ACTIVE[4070], refs))
    print("Direct", compare(records("agent-direct-4070"), "native", refs))
    print("8192 per slot, managed group, both jobs, direct reference matches /8",
          large_context(records("agent-wide-4070")))
