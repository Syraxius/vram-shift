"""Replay the Linux and Windows code review and video trials."""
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


ALPHA5_WINDOWS = "c38fe27d6228f54bca5505a47a716ec7c65df72b0cc3b68916ff837eb8c419d8"
SOURCE_DIGEST = "6395ace849ed6d52ebb023a4f850223335b758263697e9b355f123b09643532f"


def windows_followup(rows, *, release=False, sources=False, full_size=False):
    """Check every launch in a fixed sequence before comparing timings."""
    from statistics import median

    worker = ALPHA5_WINDOWS if release else ACTIVE[4090]
    order = (worker, "native", "native", worker, worker, "native")
    if full_size:
        require(release and sources)
        order = (worker,)  # Direct run hit the progress timeout. No paired speed comparison.
    elif sources:
        require(release)
        order = order[::-1]
    require(len(rows) == len(order))
    baseline = rows[0] if full_size else rows[order.index("native")]
    rgb = baseline["renders"][0]["rgb"]
    control = baseline["replies"][0]["digest"]
    output = baseline["agents"]["reference"][0]["digest"]
    tokens = baseline["agents"]["reference"][0]["prompt_tokens"]
    require(tokens == (7223 if sources else 197))
    frames = 33 if full_size else 9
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
        if full_size:
            require(r["video"] == {"width": 832, "height": 480, "length": frames, "steps": 20})
        else:
            require("video" not in r)
        require(all(t["frames"] == frames and t["rgb"] == rgb for t in r["renders"]))
        require(all(t["tokens"] == 16 and t["digest"] == control for t in r["replies"]))
        require(all(0 < t["ms"] < (1500000 if full_size else 540000) for t in r["renders"] + r["replies"]))
        task = r["agents"]
        if sources:
            require(task.get("input_sha256") == SOURCE_DIGEST)
        else:
            require("input_sha256" not in task)
        require(task["mode"] == "single" and task["slots"] == 1 and task["slot_context"] == 131072)
        for key in ("reference", "replies"):
            require(len(task[key]) == 1)
            answer = task[key][0]
            check_reply(answer, tokens)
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
        values = live["ttft_ms"], task["ms"], job["ms"], task["reference"][0]["total_ms"]
        groups["direct" if native else "automatic"].append(values)
    metrics = ("first_token_ms", "answer_ms", "both_ms", "solo_ms")
    if full_size:
        return {"observations": 1, "worker_sha256": worker, "input_tokens": tokens,
                "scope": "480p capacity and continuity only. Direct run timed out.",
                "rgb_sha256": rgb, "method": "docs/experiments/54-alpha5.md",
                "timing_ms": dict(zip(metrics, groups["automatic"][0]))}
    build = "v0.1.0-alpha.5" if release else "Development worker"
    return {"launches_per_method": len(rows) // 2, "worker_sha256": worker,
            "input_tokens": tokens,
            "method": ("docs/experiments/54-alpha5.md" if release
                       else "docs/experiments/53-windows-followup.md"),
            "scope": f"{build}, Muse Glimmer 1.5 30B, 131072 context, Wan 2.1 14B, {frames} frames",
            "median": {name: dict(zip(metrics, map(median, zip(*times)))) for name, times in groups.items()}}


def repeated_reviews():
    """Compare the two repeated trials and their shared video fixture."""
    short, long = (records("alpha5-" + kind + "-4090") for kind in ("queue", "source"))
    result = {"queue": windows_followup(short, release=True),
              "source": windows_followup(long, release=True, sources=True)}
    require(short[0]["renders"][0]["rgb"] == long[0]["renders"][0]["rgb"])
    require(short[0]["replies"][0]["digest"] == long[0]["replies"][0]["digest"])
    require(short[0]["agents"]["reference"][0]["digest"] != long[0]["agents"]["reference"][0]["digest"])
    return result


def capture_480p(samples, trial):
    """Pick a renderer, reviewer and resumed renderer from one process pair."""
    task = trial["agents"]
    require(trial["library"] == ALPHA5_WINDOWS and trial["video"] == {
        "width": 832, "height": 480, "length": 33, "steps": 20})
    require(task.get("input_sha256") == SOURCE_DIGEST and task["in_progress"] is True)
    active_llm, active_video = task["after"]
    last_video = trial["renders"][1]["turns"][1]
    require(active_llm > 2 and last_video > active_video >= 2)
    previous = [-1, 0, 0]
    phases = []
    for row in samples:
        require(set(row) == {"elapsed_ms", "llm", "video"})
        llm, video = row["llm"], row["video"]
        ms = row["elapsed_ms"]
        require(type(ms) is int and ms > previous[0])
        for current, old, bound in zip((llm, video), previous[1:], trial["final"]):
            state, count, size = current
            require(state in {"active", "saving", "parked", "waiting", "restoring"})
            require(type(count) is int and old <= count <= bound)
            require(type(size) is int and 0 < size <= 24564)
        previous = [ms, llm[1], video[1]]
        if llm[0] == "parked" and video[0] == "active":
            if len(phases) <= 1 and [llm[1], video[1]] == task["before"]:
                phases = [row]
            elif len(phases) == 2 and llm[1] == active_llm and video[1] == last_video:
                phases.append(row)
        elif len(phases) == 1 and llm[0] == "active" and video[0] in {"waiting", "parked"}:
            if 2 < llm[1] <= active_llm and 2 <= video[1] <= active_video:
                phases.append(row)
    require(len(phases) == 3)
    require(all(len({r[role][2] for r in phases}) == 1 for role in ("llm", "video")))
    return phases


def sampler_diagnostics(probes):
    """Read natural ComfyUI choices. Diagnostic launches are never timed samples."""
    from itertools import groupby

    require(len(probes) == 2)
    steps = list(range(1, 21))
    reports, inputs = {}, []
    for trace, worker, name in zip(probes, (ALPHA5_WINDOWS, "native"), ("automatic", "direct")):
        require(trace["library"] == worker and trace["frames"] == 33)
        require(not trace.get("split_steps"))
        rgb = trace["rgb"]
        require(len(rgb) == 64 and bytes.fromhex(rgb).hex() == rgb)
        split, latents, thresholds = [], {}, set()
        for step, entries in groupby(trace["batches"], key=lambda sample: sample["step"]):
            rows = list(entries)
            first = rows[0]
            require(step not in latents)
            require([sample["chunks"] for sample in rows] in ([2], [1, 1]))
            require(all(s["held_mib"] == 0 and s["natural"] == s["chunks"]
                        and s["latent"] == first["latent"] for s in rows))
            require(0 < first["threshold"] and first["free"] >= 0)
            require((first["free"] > first["threshold"]) == (len(rows) == 1))
            if len(rows) == 2:
                split.append(step)
            thresholds.add(first["threshold"])
            digest = first["latent"]
            require(len(digest) == 64 and bytes.fromhex(digest).hex() == digest)
            latents[step] = digest
        require(list(latents) == steps and len(thresholds) == 1)
        inputs.append(latents)
        reports[name] = {"rgb_sha256": rgb, "split_steps": split, "pair_threshold": thresholds.pop()}
    require(reports["automatic"]["pair_threshold"] == reports["direct"]["pair_threshold"])
    require(inputs[0][1] == inputs[1][1])
    reports["first_different_input"] = next((i for i in steps if inputs[0][i] != inputs[1][i]), None)
    return reports


def compare_split_control(probe, direct):
    """Compare observed direct inputs with an explicit split in the managed diagnostic."""
    require(probe["library"] == ALPHA5_WINDOWS and probe["frames"] == 33)
    require(direct["library"] == "native" and not direct.get("split_steps"))
    forced, observed = probe["batches"], direct["batches"]
    split_steps = sorted({s["step"] for s in observed if s["chunks"] == 1})
    require(split_steps and probe["split_steps"] == split_steps)
    require(len(forced) == len(observed) == 20 + len(split_steps))
    for sample, control in zip(forced, observed):
        require(sample["step"] == control["step"])
        require(sample["held_mib"] == 0 and sample["chunks"] == control["chunks"])
        require(sample["chunks"] <= sample["natural"] <= 2)
        require(sample["threshold"] == control["threshold"] and sample["latent"] == control["latent"])
    require(any(s["natural"] > s["chunks"] for s in forced))
    require(probe["rgb"] == direct["rgb"])
    return {"matching_inputs": len(forced), "matching_frames": probe["frames"]}


def release_reviews():
    """Keep the single 480p handoff out of the repeated comparison."""
    result = repeated_reviews()
    full, long = records("alpha5-full-4090"), records("alpha5-source-4090")
    result["full_size"] = windows_followup(full, release=True, sources=True, full_size=True)
    require(full[0]["agents"]["reference"][0]["digest"] == long[0]["agents"]["reference"][0]["digest"])
    require(full[0]["replies"][0]["digest"] == long[0]["replies"][0]["digest"])
    samples = capture_480p(records("alpha5-memory-4090"), full[0])
    probes = records("alpha5-sampler-4090")
    diagnostics = sampler_diagnostics(probes)
    split, = records("alpha5-split-4090")
    diagnostics["split_control"] = compare_split_control(split, probes[1])
    require(diagnostics["automatic"]["rgb_sha256"] == result["full_size"]["rgb_sha256"])
    result["full_size"]["diagnostics"] = diagnostics
    result["full_size"]["handoff_samples"] = samples
    result["full_size"]["tracked_mib_before"] = samples[0]["llm"][2] + samples[0]["video"][2]
    return result


if __name__ == "__main__":
    print("Means in ms · solo group, first token, first reply, all replies, initial render, both jobs")
    refs, solo = calibration(records("agent-repeat-4070"))
    print("Solo group ms, distinct per task, direct matches /96", solo)
    print("Parallel answers matching own reference, matching direct solo /8")
    print("Automatic", compare(records("agent-render-4070"), ACTIVE[4070], refs))
    print("Direct", compare(records("agent-direct-4070"), "native", refs))
    print("8192 per slot, managed group, both jobs, direct reference matches /8",
          large_context(records("agent-wide-4070")))
