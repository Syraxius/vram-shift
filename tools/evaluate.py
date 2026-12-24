"""Offline evidence lookup. No network, GPU, third-party packages or app launches."""
import argparse
import hashlib
import json
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from experiment.checkpoint_report import summarize as checkpoint_summary
from experiment.interrupt_evidence import validate
from experiment.qualification import check_three_way, check_transfers, load_archive, replay
from experiment.restore_metrics import records, summarize
from tools.replay_release import load as release_results
from tools.automatic_results import replay as automatic_results
from tools.matrix_report import report as matrix_summary
from tools.replay_unified import ARCHIVE as UNIFIED, replay as unified_stats


def codex_replay(run):
    """Check the continuous recording against its public event and sampler log."""
    names = ("planned submitted alarm model_chose_wait completed verified_png reviewed_image "
             "planned_video video_submitted alarm model_chose_wait video_completed "
             "verified_frames reviewed_last_frame").split()
    events = run["agent_events"]
    times = [e["ms"] for e in events]
    frames = run["frame_rgb_sha256"]
    ids = [run[k][:8] for k in ("prompt_id", "video_prompt_id")]
    steps = run["sampler"]
    sample_times = [ms for _, _, ms in steps]
    expected = [(job, i) for job, n in zip(ids, [8, 20]) for i in range(1, n + 1)]
    if not (all(run[k] is True for k in ("passed", "interrupted", "resumed", "same_instances"))
            and run["client"] == "codex exec" and run["codex_calls"] == 4
            and run["context"] == 131072 and run["telemetry"]["restored"] > 0
            and run["telemetry"]["restarts"] == run["telemetry"]["retries"] == 0
            and run["conditioning_sha256"] == run["image_sha256"]
            and len(frames) == 33 and len(set(frames)) > 1
            and all(re.fullmatch("[a-f0-9]{64}", h) for h in
                    [*frames, run["image_sha256"], run["review_sha256"],
                     run["last_frame_review_sha256"], run["manifest_sha256"]])
            and hashlib.sha256((ROOT / "docs/media/agent-session.mp4").read_bytes()).hexdigest()
                == run["recording_sha256"]):
        raise ValueError("Changed recording, missing conditioning evidence or worker replacement")
    if (ids[0] == ids[1] or [e["event"] for e in events] != names
            or [(job, i) for job, i, _ in steps] != expected
            or times != sorted(times) or sample_times != sorted(sample_times)
            or run["reply_step"] != 5
            or not 0 < times[1] < sample_times[0] < sample_times[7] < times[4]
            or not times[8] < sample_times[8] < sample_times[12] <= times[9]
            < times[10] < sample_times[13] < sample_times[-1] < times[11]):
        raise ValueError("Expected a check-in between steps 5 and 6 of the original video")
    return dict(elapsed_ms=times[-1], checkin_ms=times[10]-times[9],
                resumed_at=6, verified_frames=len(frames))


def coding_replay(rows):
    """Compare at the time the question became due, including any queue delay."""
    ref = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
    out = {}
    if len(rows) != 4 or len({tuple(row[k] for k in ("revision", "manifest_sha256",
            "prefix_sha256", "token_digest", "reply_digest", "prompt_tokens", "generated_tokens",
            "cached")) for row in rows}) != 1:
        raise ValueError("Different kits, contexts or output tokens")
    for row in rows:
        kind, mode = row["workload"], row["coding"]
        if kind not in ("wan", "qwen") or mode not in ("defer", "interrupt") or mode in out.setdefault(kind, {}):
            raise ValueError("Unexpected comparison group")
        video = kind == "wan"
        if not (all(row[k] is True for k in ("passed","same_instances","busy_stop_refused","independent_stop",
                "followup")) and row["prompt_tokens"] >= 16000 and row["generated_tokens"] == 256
                and row["context"] == 131072 and row["cached"] >= 16000
                and row["frames"] == (33 if video else 1) and row["watch"] == ["timeout","completed"]
                and row["pixels_sha256"] == ref["video" if video else "image"]["pixels_sha256"]):
            raise ValueError("Incorrect coding control or changed pixels")
        events = row["events"]
        render = [e for e in events if e.get("prompt_id")]
        steps = [e for e in render if e["event"] == "step"]
        if (len({e["prompt_id"] for e in render}) != 1
                or [e["value"] for e in steps] != list(range(1, 21 if video else 9))
                or [e["event"] for e in render] != ["submitted","execution_start"] +
                ["step"] * len(steps) + ["execution_success"]
                or [e["event"] for e in events if not e.get("prompt_id")] !=
                ["request","sent","first_token","response","followup"]
                or any(not (0 <= a["ms"] <= b["ms"]) for a,b in zip(events,events[1:]))):
            raise ValueError("Unexpected coding trace")
        t = {e["event"]:e["ms"] for e in events}
        due, end = t["request"], t["execution_success"]
        if not (steps[1]["ms"] <= due < steps[2]["ms"] and
                (t["response"] < steps[2]["ms"] if mode == "interrupt" else end <= t["sent"])):
            raise ValueError("Wrong interruption timing")
        out[kind][mode] = dict(first_ms=t["first_token"]-due, reply_ms=t["response"]-due,
                               render_ms=end-t["submitted"], total_ms=max(end,t["response"])-t["submitted"])
    return out


def windows_checks():
    evidence = ROOT / "evidence"
    tray = json.loads((evidence / "tray-131k-4090.json").read_bytes())
    steps = [e for e in tray["events"] if e["event"] == "step"]
    answer, = [e["ms"] for e in tray["events"] if e["event"] == "response"]
    image = load_archive(evidence / "windows/qwen-16k")[0]
    if (not tray["passed"] or not tray["busy_stop_refused"] or
            tray["pixels_sha256"] != image["pixels_sha256"] or
            tray["prompt_tokens"] < 60000 or not 50000 <= tray["cached"] <= tray["prompt_tokens"] or
            [s["value"] for s in steps] != list(range(1,9)) or
            not steps[1]["ms"] <= answer <= steps[2]["ms"] or tray["telemetry"]["restored"] <= 0):
        raise ValueError("Incomplete tray handoff")
    verified = {}
    for profile in ("qwen", "deepseek"):
        report = json.loads((evidence / f"basalt-{profile}-4090.json").read_bytes())
        if (not report["passed"] or report["first"] != report["second"] or not report["first"] or
                report["restores"] != 2 or report["grants"] != 4 or report["status"]["saved_bytes"] <= 0 or
                report["bytes_verified"] != report["status"]["saved_bytes"] + 8 * 1024 * 1024):
            raise ValueError("Incomplete Basalt handoff")
        verified[profile] = report["status"]["saved_bytes"]
    refused = json.loads((evidence / "basalt-deepseek-refused-4090.json").read_bytes())
    if refused["passed"] or refused["failure"] != "CapacityError":
        raise ValueError("Missing negative control")
    full = json.loads((evidence / "basalt-deepseek-comfy-4090.json").read_bytes())
    check_transfers(dict(full, mode="interrupt", restored_bytes=full["bytes_verified"]))
    seq = full["events"]
    steps = [e for e in seq if e["event"] == "step"]
    response, = [e["ms"] for e in seq if e["event"] == "response"]
    prompt, = [e["prompt_id"] for e in seq if e["event"] == "submitted"]
    if (not full["passed"] or full["pixels_sha256"] != image["pixels_sha256"] or
            full["first"] != full["second"] or full["resident_gib_override"] != 24 or
            [s["value"] for s in steps] != list(range(1,9)) or
            not steps[1]["ms"] <= response <= steps[2]["ms"] or
            not any(e["event"] == "queue_check" and e["running"] == [prompt] and not e["pending"]
                    and steps[1]["ms"] <= e["ms"] <= response for e in seq)):
        raise ValueError("Incomplete Basalt and ComfyUI trial")
    return dict(tray_cached_tokens=tray["cached"], basalt_restored_bytes=verified,
                deepseek_comfy_verified_bytes=full["bytes_verified"])


def windows_development():
    from tools.replay_three import replay as performance_replay
    runs, medians = performance_replay()
    evidence = ROOT / "evidence"
    elastic = json.loads((evidence / "basalt-elastic-4090.json").read_bytes())
    rates = json.loads((evidence / "basalt-elastic-context-4090.json").read_bytes())
    check_transfers(dict(elastic, mode="interrupt", restored_bytes=elastic["bytes_verified"]))
    qwen = load_archive(evidence / "windows/qwen-16k")
    if (not elastic["passed"] or not rates["passed"] or elastic["first"] != elastic["second"]
            or elastic["pixels_sha256"] != qwen[0]["pixels_sha256"] or not elastic["reset_free_mib"]
            or elastic["elastic"]["18432"]["delta_free_mib"] <= 0
            or len(rates["rates"]) != 3 or len({r["answer"] for r in rates["rates"]}) != 1
            or not all(r["generated"] == 96 for r in rates["rates"])
            or rates["elastic"]["None"]["delta_free_mib"] >= 0
            or rates["context_test"]["prompt"] < 130000):
        raise ValueError("Invalid Basalt elastic control")
    recovery = json.loads((evidence / "windows-recovery-4090.json").read_bytes())
    checks = recovery["checks"]
    if (len(set(checks)) != 22 or not all(check.startswith("PASS ") for check in checks)
            or not recovery["upgrade_rollback_uninstall"] or
            not any("five transition stages" in check for check in checks)):
        raise ValueError("Missing hardware recovery checks")
    late = json.loads((evidence / "qwen-near-limit-late-4090/observations.jsonl").read_bytes())
    check_transfers(late)
    controls = json.loads((evidence / "qwen-near-limit-late-4090/controls.json").read_bytes())
    step3 = next(e["ms"] for e in late["events"] if e["event"] == "step" and e["value"] == 3)
    sent = next(e["ms"] for e in late["events"] if e["event"] == "sent")
    need = next(e["ms"] for e in late["events"] if e["event"] == "need" and e["job"] == "llm" and e["ms"] > sent)
    if (late["failure"] != "ValueError" or late["cached"] < 130000 or not sent < step3 < need
            or late["pixels_sha256"] != qwen[0]["pixels_sha256"] or
            any(c["reply_digest"] != late["reply_digest"] for c in controls.values())):
        raise ValueError("Expected the late request from the near-limit text control")
    prepared, = load_archive(evidence / "qwen-130k-ids-4090")
    if (prepared["cached"] != late["cached"] or prepared["prompt_tokens"] != late["prompt_tokens"] or
            prepared["pixels_sha256"] != late["pixels_sha256"] or prepared["reply_digest"] != late["reply_digest"]
            or prepared["generated_tokens"] != 24 or not prepared["token_digest"]):
        raise ValueError("Near-limit control mismatch")
    fixture = json.loads((evidence / "windows-w4-4090.json").read_bytes())
    if (not fixture["passed"] or fixture["manifest_sha256"] != recovery["manifest_sha256"]
            or fixture["result"]["restores"] != 10 or fixture["result"]["bytes"] != (80 << 20)):
        raise ValueError("Invalid Windows package fixture")
    traces = json.loads((evidence / "wan-sampler-4090.json").read_bytes())
    solo = traces["solo"]["samples"]
    if len(solo) != 20 or any(s["chunks"] != 2 for s in solo):
        raise ValueError("Unexpected baseline batches")
    for budget in ("19456", "20480"):
        samples = traces[budget]["samples"]
        if (len(samples) != 40 or any(s["chunks"] != 1 for s in samples) or
                samples[0]["latent"] != solo[0]["latent"] or samples[2]["latent"] == solo[1]["latent"]):
            raise ValueError("Unexpected Wan sampler decisions")
    rows = list(records([evidence / "windows-transfer-4090.jsonl"]))
    groups = list(summarize(rows))
    if len(groups) != 12 or len(rows) != 36 or any(t[1] != 3 or t[0][-1] for t in groups):
        raise ValueError("Incomplete save and restore sweep")
    cycles = {g[2]: round(cycle, 2) for g, _, _, _, cycle, _, _ in groups
              if g[0] == 16384 and g[3] == 4096}
    triple = json.loads((evidence / "three-way-4090.json").read_bytes())
    early = json.loads((evidence / "three-way-late-4090.json").read_bytes())
    check_transfers(early)
    if early["passed"] or early["failure"] != "ValueError":
        raise ValueError("Missing early scheduling failure")
    peak = check_three_way(triple)
    wan = next(r for r in load_archive(evidence / "wan-4090") if r["mode"] == "solo")
    if (not triple["passed"] or triple["image"]["reply_digest"] != qwen[0]["reply_digest"]
            or triple["image"]["pixels_sha256"] != qwen[0]["pixels_sha256"]
            or triple["video"]["pixels_sha256"] != wan["pixels_sha256"]):
        raise ValueError("Mismatch against archived controls")
    for job in ("image", "video"):
        inputs = triple["inputs"][job]["sha256"]
        if (inputs["nvsb.exe"] != recovery["policy_sha256"] or
                inputs["nvsb-apps.dll"] != recovery["dll_sha256"]):
            raise ValueError("Mismatched Windows build")
    timeline = {e["event"]:e["ms"] for e in triple["events"]}
    first, = replay(evidence / "windows-first-set-4090")
    if first["n"] != 1 or first["timing_pass"]:
        raise ValueError("Single comparison cannot establish timing")
    return dict(codex_session=codex_replay(json.loads((evidence / 'agent-4090/codex-session.json').read_bytes())),
                coding=coding_replay(json.loads((evidence / "coding-4090.json").read_bytes())["runs"]),
                three_performance=dict(runs=len(runs), medians=medians, samples=runs,
                                      context=16384, generated_tokens=24, outputs_matched=True),
                first_set=first, three_way=dict(parked_mib=peak >> 20, restored_bytes=triple["restored_bytes"],
                               ttft_ms=timeline["first_token"]-timeline["sent"],
                               completion_ms=timeline["response"]-timeline["sent"]),
                near_limit_token_ids=prepared["metrics"], reused=prepared["cached"],
                checks=len(checks), late_text_before_gpu_ms=need-sent, cycle_16gib_ms=cycles, basalt_lab_released_mib=elastic["elastic"]["18432"]["delta_free_mib"],
                basalt_context_after_reset=rates["context_test"]["prompt"])


def verify_linux_pair(normal, reverse):
    for run, order in ((normal, ["q", "img"]), (reverse, ["img", "q"])):
        if (run.get("passed") is not True or run.get("same_instances") is not True or
                run.get("order") != order or len(run.get("wan", [])) != 9 or
                len(run.get("qwen", [])) != 1 or len(run.get("replies", [])) != 5 or
                len(set(run["replies"])) != 1):
            raise ValueError("Incomplete Linux app run")
        for field in ("wan", "qwen", "replies"):
            for digest in run[field]:
                if len(digest) != 64 or len(bytes.fromhex(digest)) != 32:
                    raise ValueError("Expected SHA-256 result")
        if [e["row"] for e in run["events"] if e["action"] == "Started"] != order:
            raise ValueError("Mixed Linux session histories")
        if {e["row"] for e in run["events"] if e["action"] == "Restored"} != set(order):
            raise ValueError("Missing Linux restore")
    if any(normal[key] != reverse[key] for key in ("wan", "qwen", "replies", "revision")):
        raise ValueError("Linux pair diverged")


def verify_linux_basalt(data):
    events = [(e["row"],e["action"]) for e in data["events"]]
    if (not data.get("passed") or data.get("first") != data.get("second") or
            len(bytes.fromhex(data["first"])) != 32 or
            events != [("b","Started"), ("b","Saved"), ("q","Started"), ("q","Saved"), ("b","Restored")]):
        raise ValueError("Invalid Basalt handoff evidence")


def verify_wan_replay(report, runs, reference):
    """Keep the original failure separate from the two controlled reproductions."""
    if (report["original_rgba"] != {m: r["pixels_sha256"] for m, r in runs.items()} or
            {report["original_manifest"]} != {r["manifest"] for r in runs.values()} or
            report["original_restored_bytes"]["managed"] != 0 or
            reference["pixels_sha256"] != runs["managed"]["pixels_sha256"]):
        raise ValueError("Different Wan reference")
    split, pressure, reserve, interrupted = report["replays"]
    paired = [s["latent"] for s in reference["samples"]]
    changed = [s["step"] for s in split["samples"] if s["chunks"] < s["natural"]]
    affected = [s for s in pressure["samples"] if s["held_mib"]]
    if (split["probe"] != "split:3,6,15" or pressure["probe"] != "pressure:768:3,6,15" or
            changed != [3, 6, 15] or changed != [s["step"] for s in affected] or
            any(s["held_mib"] != 768 or s["free"] >= s["threshold"] for s in affected) or
            any(s["natural"] != s["chunks"] for s in pressure["samples"]) or
            any(r["mode"] != "solo" or r["reserve_gib"] != report["reserve_gib"] or
                r["pixels_sha256"] != runs["solo"]["pixels_sha256"] for r in (split, pressure)) or
            [s["latent"] for s in split["samples"]] != [s["latent"] for s in pressure["samples"]]):
        raise ValueError("Inconsistent Wan pressure replay")
    if (reserve["mode"] != "solo" or reserve["probe"] != pressure["probe"] or
            reserve["reserve_gib"] <= pressure["reserve_gib"] or
            [s["step"] for s in reserve["samples"] if s["held_mib"] == 768] != changed or
            any(s["natural"] != 2 or s["chunks"] != 2 or s["free"] <= s["threshold"] for s in reserve["samples"]) or
            [s["latent"] for s in reserve["samples"]] != paired or
            reserve["pixels_sha256"] != reference["pixels_sha256"]):
        raise ValueError("Inconsistent Wan reserve replay")
    if (interrupted["mode"] != "interrupt" or interrupted["probe"] is not None or
            interrupted["reserve_gib"] != reserve["reserve_gib"] or
            interrupted["restored_bytes"] <= 0 or interrupted["retries"] != 0 or
            any(interrupted[key] != runs["interrupt"][key]
                for key in ("pixels_sha256", "reply_digest", "token_digest"))):
        raise ValueError("Inconsistent Wan interruption at larger reserve")
    return dict(split_steps=changed, temporary_mib=768, reproduced_solo=True,
                reserve_gib=reserve["reserve_gib"], matched_paired_reference=True,
                interruption_matches=True, original_comparison_passed=False)


def verify_short_wan(data):
    solo = data["original_rgba"]["solo"]
    paired = data["original_rgba"]["managed"]
    split, pressure, reserve = data["replays"]
    if (data["context"], data["order"], data["trial"]) != (16384, "image-llm", 2):
        raise ValueError("Different failed group")
    if (solo == paired or any(data["original_rgba"][k] != paired for k in ("deferred","interrupt"))
            or data["original_restored_bytes"]["managed"] or data["difference"]["changed"] <= 0
            or split["probe"] != "split:18" or split["pixels_sha256"] != solo
            or [s["step"] for s in split["samples"] if s["chunks"] < s["natural"]] != [18]
            or pressure["probe"] != "pressure:768:18" or pressure["reserve_gib"] != 6.5
            or {s["step"] for s in pressure["samples"] if s["chunks"] == 1} != set(range(9,19))
            or pressure["pixels_sha256"] in (paired,solo) or reserve["probe"] != pressure["probe"]
            or reserve["reserve_gib"] != 8.5 or reserve["pixels_sha256"] != paired
            or any(s["chunks"] != 2 for s in reserve["samples"])
            or any({s["step"] for s in r["samples"] if s["held_mib"] == 768} != {18}
                   for r in (pressure, reserve))):
        raise ValueError("Inconsistent 16K replay")
    return dict(split_steps=[18], reproduced_solo=True, pressure_split_steps=list(range(9,19)),
                reserve_gib=8.5, matched_paired_reference=True, original_comparison_passed=False)


def repeated_windows():
    from tools.matrix_report import report
    folder = ROOT / "evidence/matrix-9486f4e"
    plan = json.loads((folder / "plan.json").read_bytes())
    data = report(folder)
    if (data["observed"] != 320 or not data["complete"] or not data["timing_pass"]
            or plan["wan_reserve"] != 8.5 or plan["pins"] != 0 or plan["repeats"] != 10
            or plan["candidate"]["revision"] != "9486f4e174c1f0a2d736bf8e38dac7441f93e9e0"):
        raise ValueError("Archived Windows comparison changed")
    return dict(data, candidate=plan["candidate"], wan_reserve_gib=plan["wan_reserve"],
                controller="development harness", wait_origin="request after sampling step 2")


def verify_agent_run():
    evidence = ROOT / "evidence/agent-4090"
    video = json.loads((evidence / "image-to-video.json").read_bytes())
    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    events = video["agent_events"]
    times = [e["ms"] for e in events]
    if (not video["passed"] or not video["same_instances"] or not video["distinct_job_ids"]
            or video["image_sha256"] != digest(ROOT / "evidence/rust-pilot/teapot.png")
            or video["conditioning_sha256"] != video["image_sha256"]
            or video["last_frame_review_sha256"] != digest(evidence / "final.txt")
            or digest(ROOT / "docs/media/teapot.mp4") != video["clip_sha256"]
            or video["verified_loadimage_frames"] != 33 or len(video["frame_rgb_sha256"]) != 33
            or len(set(video["frame_rgb_sha256"])) <= 1 or video["telemetry"]["restored"] <= 0
            or times != sorted(times) or [e["event"] for e in events] != [
                "planned","submitted","alarm","model_chose_wait","completed","verified_png",
                "reviewed_image","planned_video","video_submitted","alarm","model_chose_wait",
                "video_completed","verified_frames","reviewed_last_frame"]):
        raise ValueError("Incomplete image-to-video run")
    return dict(revision=video["revision"],elapsed_ms=times[-1],frames=33,
                input_sha256=video["image_sha256"],restored_bytes=video["telemetry"]["restored"])


def comparison(runs, segmented, reference_run=None):
    control = runs["native"] if reference_run is None else reference_run
    reference = ("hardware", "graph_sha256", "steps", "node", "frame_sha256", "reply_sha256", "warmup_sha256")
    results = {}
    for name,r in runs.items():
        if (r["mode"] != name or r["steps"] != [2,4,6] or not r["passed"] or r["cache_prompt"]
                or len(r["frame_sha256"]) != 1 or r["reply_sha256"] != [r["warmup_sha256"]]*3
                or any(r[k] != control[k] for k in reference)
                or (name != "llama-swap" and (not r["same_instances"] or not r["cleanup_complete"]
                    or r["revision"] != control["revision"]))
                or (name == "llama-swap" and (r["same_instances"] or r["version"] != "v285"))
                or (name == "interrupt" and r["round_trips"] != 3)):
            raise ValueError("Inconsistent stack comparison")
        if segmented:
            stages = r["segments"]
            if (r["protocol"] != "checkpoint-v1" or [s["step"] for s in stages] != [2,4,6,8]
                    or r["total_ms"] != stages[-1]["ready_ms"]
                    or [s["graph_sha256"] for s in stages] != [s["graph_sha256"] for s in control["segments"]]
                    or any(s["submitted_ms"] >= s["ready_ms"] for s in stages)
                    or any(not 0 < s["first_token_ms"] <= s["completion_ms"] <= t["submitted_ms"]-s["ready_ms"]
                           for s,t in zip(stages,stages[1:]))):
                raise ValueError("Missing reply between segments")
            results[name] = dict(total_ms=r["total_ms"], wait_ms=[s["first_token_ms"] for s in stages[:-1]])
        else:
            req = r["requests"]
            if ([e["step"] for e in req] != [2,4,6]
                    or any(not 0 < e["first_token_ms"] <= e["completion_ms"]
                        or e["before_finish"] != (name == "interrupt")
                        or (e["sent_ms"] + e["completion_ms"] < r["render_ms"]) != e["before_finish"]
                        for e in req)):
                raise ValueError("Inconsistent interruption timing")
            results[name] = dict(render_ms=r["render_ms"], wait_ms=[e["first_token_ms"] for e in req],
                    total_ms=max(r["render_ms"],max(e["sent_ms"]+e["completion_ms"] for e in req)))
    return results


def stream_results(archive):
    """Replay the paired Windows measurements, keeping the two workflows separate."""
    runs = archive["runs"]
    groups = {"control": 1, "strict": 1, "disk": 1, "before": 2, "stream": 2,
              "staged-native": 2, "staged-proxy": 2, "staged-strict": 2,
              "staged-before": 1, "staged-stream": 2}
    expected = {name + (str(i) if i > 1 else "") for name, n in groups.items() for i in range(1, n + 1)}
    if (archive["schema"] != 1 or set(runs) != expected or archive["order"] != list(runs)
            or not re.fullmatch("[0-9a-f]{64}", archive["manifest_sha256"])):
        raise ValueError("Incomplete streaming comparison")
    proxy = json.loads((ROOT / "evidence/agent-4090/staged-llama-swap.json").read_bytes())
    times = {name: [] for name in groups}
    for key, r in runs.items():
        group = key.removesuffix("2")
        segmented = group.startswith("staged-")
        ref = runs["staged-native" if segmented else "control"]
        variant = group.removeprefix("staged-")
        mode = {"proxy": "llama-swap", "native": "native", "control": "sequential"}.get(variant, "interrupt")
        if (r["mode"] != mode or r["hardware"] != proxy["hardware"]
                or r["graph_sha256"] != proxy["graph_sha256"]
                or (mode == "llama-swap" and r["binary_sha256"] != proxy["binary_sha256"])
                or (mode != "llama-swap" and (r["revision"] != "2880aff-stream" or r["gpu_check"] != "passed"))
                or (mode in ("interrupt", "llama-swap") and not r["matches_control"])):
            raise ValueError("Mismatched streaming comparison")
        stats = comparison({mode: r}, segmented, reference_run=ref)[mode]
        if stats["total_ms"] != r["total_ms"]:
            raise ValueError("Unaccounted response time")
        if mode == "interrupt":
            flags = "zero,split,overlap,stream" if variant == "strict" else "split,zero,gpu-check,delta,overlap"
            if variant in ("stream", "disk"):
                flags += ",stream"
            if r["transfer"] != flags or r["file_backing"] != (variant == "disk"):
                raise ValueError("Unexpected transfer settings")
            if not segmented:
                events = r["transfer_bytes"]
                turn = [("renderer", "copied"), ("llm", "restored"), ("llm", "copied"), ("renderer", "restored")]
                if [(t["role"], t["kind"]) for t in events] != [("llm", "copied")] + turn * 3:
                    raise ValueError("Incomplete handoff")
                for t in events[2::2]:
                    if (t["readback_bytes"] + t["gpu_checked_bytes"] != t["logical_bytes"]
                            or (t["gpu_checked_bytes"] == 0) != (variant == "strict")
                            or (t.get("file_bytes", 0) > 0) != (variant == "disk" and t["role"] == "llm")):
                        raise ValueError("Inconsistent restore counters")
        times[group].append(stats["total_ms"])
    return {name: dict(samples_ms=values, mean_ms=sum(values)/len(values)) for name, values in times.items()}


def word_results(archive, previous):
    """Validate the strengthened check against its controls and the earlier benchmark inputs."""
    runs = archive["runs"]
    expected = {"control", "staged-native"}
    for version in ("old", "new"):
        expected.update(f"{version}{i}" for i in range(1, 3))
        expected.update(f"staged-{version}{i}" for i in range(1, 5))
    if (archive["schema"] != 1 or set(runs) != expected or list(runs) != archive["order"]
            or archive["transfer"] != "split,zero,gpu-check,delta,overlap,stream"
            or archive["old"]["vramshiftctl.exe"] != archive["new"]["vramshiftctl.exe"]
            or archive["old"]["build/nvsb-apps.dll"] == archive["new"]["build/nvsb-apps.dll"]):
        raise ValueError("Incomplete word check comparison")

    def sample(run, mode, staged, control):
        row = comparison({mode: run}, staged, control)[mode]
        if (row["total_ms"] != run["total_ms"] or run["gpu_check"] != "passed"
                or (mode == "interrupt" and not run["matches_control"])):
            raise ValueError("Inconsistent word check result")
        if not staged and mode == "interrupt":
            restores = [e for e in run["transfer_bytes"] if e["kind"] == "restored"]
            if len(restores) != 6 or any(e["gpu_checked_bytes"] <= 0 or
                    e["readback_bytes"] + e["gpu_checked_bytes"] != e["logical_bytes"] for e in restores):
                raise ValueError("Incomplete GPU verification")
        return row

    results = {}
    for prefix, ref, mode, n in (("staged-", "staged-native", "native", 4), ("", "control", "sequential", 2)):
        before, current = previous[ref], runs[ref]
        for key in ("hardware", "graph_sha256", "warmup_sha256", "frame_sha256", "reply_sha256"):
            if before[key] != current[key]:
                raise ValueError("Different benchmark inputs or outputs")
        if prefix and [s["graph_sha256"] for s in before["segments"]] != [s["graph_sha256"] for s in current["segments"]]:
            raise ValueError("Different benchmark stages")
        results[ref] = sample(current, mode, bool(prefix), current)
        if not prefix:
            events = current["transfer_bytes"]
            expected_handoff = [("llm", "copied"), ("renderer", "copied"), ("llm", "restored")]
            if ([(e["role"], e["kind"]) for e in events] != expected_handoff
                    or events[-1]["readback_bytes"] != events[-1]["logical_bytes"] or events[-1]["gpu_checked_bytes"] != 0):
                raise ValueError("Expected a single handoff with full readback in the queued control")
            remaining = [current["render_ms"] - q["sent_ms"] for q in current["requests"]]
            if any(not 0 < delay < wait for delay, wait in zip(remaining, results[ref]["wait_ms"])):
                raise ValueError("Expected questions during rendering and first tokens after it")
            results[ref]["remaining_render_ms"] = remaining
        for version, control in (("old", before), ("new", current)):
            name = prefix + version
            rows = [sample(runs[f"{name}{i}"], "interrupt", bool(prefix), control) for i in range(1, n+1)]
            times = [row["total_ms"] for row in rows]
            results[name] = dict(samples_ms=times, mean_ms=sum(times)/n,
                                 mean_wait_ms=[sum(values)/n for values in zip(*(row["wait_ms"] for row in rows))])
    return results


def stack_results():
    folder = ROOT / "evidence/agent-4090"
    def load(prefix, names):
        return {n:json.loads((folder/(prefix+n+".json")).read_bytes()) for n in names}
    names = ["native","llama-swap","interrupt"]
    direct = load("",names+["sequential"])
    staged = load("staged-",names)
    streaming = json.loads((ROOT / "evidence/windows-stream-4090.json").read_bytes())
    word_check = json.loads((ROOT / "evidence/windows-word-check-4090.json").read_bytes())
    return dict(samples_per_mode=1, uninterrupted_or_preempted=comparison(direct,False),
                streaming=stream_results(streaming), word_check=word_results(word_check, streaming["runs"]),
                answer_required=comparison(staged,True),
                segmented_pixels_match_original=staged["native"]["frame_sha256"]==direct["native"]["frame_sha256"])


def linux_interrupt(runs, workflow, steps, frames, pressure=None):
    """Replay fresh checkpoint sequences and step-relative response times on native Linux."""
    digest = hashlib.sha256((ROOT / "workflows" / workflow).read_bytes()).hexdigest()
    turn = [("renderer", "Saved"), ("llm", "Restored"),
            ("llm", "Saved"), ("renderer", "Restored")]
    if len(runs) != 3 or runs[1] == runs[2]:
        raise ValueError("Expected a control and two separate interrupt trials")
    control = runs[0]
    summary = []
    if pressure is not None:
        check = pressure["pressure"]
        if (check["sentinel"] is not True or check["held_mib"] != 256
                or not 0 < check["free"] <= check["initial"] - check["held_mib"]
                or check["stop"] != "An interrupted render is waiting to resume."):
            raise ValueError("Missing Linux memory or stop check")
        runs = [*runs, pressure]
    for i, run in enumerate(runs):
        active = i > 0
        expected = turn * len(steps) if active else turn[:2]
        events = run["checkpoints"]
        if (run["mode"] != ("interrupt" if active else "sequential")
                or run["round_trips"] != (len(steps) if active else 0)
                or [(e["role"], e["action"]) for e in events] != expected
                or any(type(e["ms"]) is not int or e["ms"] <= 0 for e in events)):
            raise ValueError("Missing or reordered Linux checkpoint")
        if (run["schema"] != 1 or run["preview"] or run["cache_prompt"] or run["gpu_check"] != "passed"
                or any(run[k] is not True for k in ("passed","same_instances","cleanup_complete","matches_warmup"))
                or (active and run["matches_control"] is not True)
                or run["revision"] != "2b5ef678610e7c5659ba7909e950a7371379b6ee"
                or run["hardware"] != dict(platform="Linux", gpu="NVIDIA GeForce RTX 4070 Laptop GPU",
                                          driver="595.112.07", total_mib=8188)
                or run["steps"] != steps or run["node"] != "14" or run["graph_sha256"] != digest
                or len(run["frame_sha256"]) != frames or run["frame_sha256"] != control["frame_sha256"]
                or run["warmup_sha256"] != control["warmup_sha256"]
                or run["reply_sha256"] != [control["warmup_sha256"]] * len(steps)
                or any(not re.fullmatch("[0-9a-f]{64}", h) for h in run["frame_sha256"] + run["reply_sha256"])):
            raise ValueError("Inconsistent Linux run or output")
        requests, finish = run["requests"], run["render_ms"]
        if [r["step"] for r in requests] != steps:
            raise ValueError("Incorrect Linux milestones")
        last, end = 0, 0
        for r in requests:
            sent = r["sent_ms"]
            first = sent + r["first_token_ms"]
            done = sent + r["completion_ms"]
            if (not last < sent < finish or not sent < first <= done or r["before_finish"] is not active
                    or (active and not end < sent < done < finish)
                    or (not active and first < max(finish, end))):
                raise ValueError("Inconsistent Linux reply timing")
            last, end = sent, done
        if run["total_ms"] != max(finish, end):
            raise ValueError("Incomplete Linux elapsed time")
        summary.append(dict(render_ms=finish, total_ms=run["total_ms"],
                            first_token_ms=[r["first_token_ms"] for r in requests]))
    results = dict(frames=frames, steps=steps, round_trips=2 * len(steps),
                   sequential=summary[0], interrupt=summary[1:3])
    if pressure is not None:
        results["pressure"] = dict(summary[3], held_mib=check["held_mib"], stop_refused=True,
                                   round_trips=len(steps))
    return results


def linux_interrupt_results():
    folder = ROOT / "evidence/linux-interrupt-4070"
    results = {}
    for key, workflow, steps, frames in (("wan","wan-4070.json",[5,20,35],9),
                                          ("qwen","qwen.json",[2,4,6],1)):
        runs = [json.loads((folder / f"{key}-{i}.json").read_bytes()) for i in range(3)]
        pressure = json.loads((folder / "wan-pressure.json").read_bytes()) if key == "wan" else None
        results[key] = linux_interrupt(runs, workflow, steps, frames, pressure)
    return results


def verify():
    verify_linux_basalt(json.loads((ROOT / "evidence/linux-basalt-4070.json").read_bytes()))
    verify_linux_pair(*(json.loads((ROOT / f"evidence/linux-pair-{order}-4070.json").read_bytes())
                        for order in ("normal", "reverse")))
    overlap = json.loads((ROOT / "evidence/linux-overlap-4070.json").read_bytes())
    reference = json.loads((ROOT / "evidence/linux-pair-normal-4070.json").read_bytes())
    solo = json.loads((ROOT / "evidence/linux-solo-4070.json").read_bytes())
    if (solo["mode"] != "standalone" or solo["reply"] != reference["replies"][0] or
            any(solo[key] != reference[key] for key in ("revision", "qwen", "wan"))):
        raise ValueError("Standalone Linux results differ from shared runs")
    if (overlap["passed"] is not True or overlap["same_instances"] is not True or
            overlap["revision"] != reference["revision"] or
            overlap["frames"] != reference["wan"] or overlap["reply"] != reference["replies"][0] or
            not 1000 <= overlap["request_ms"] < overlap["answer_ms"] or
            not any(e["action"] == "Restored" and e["row"] == "q" for e in overlap["events"])):
        raise ValueError("Invalid overlapping request on Linux")
    recent = json.loads((ROOT / "evidence/windows-wan-131k-mismatch.json").read_bytes())
    runs = {r["mode"]:r for r in recent["runs"]}
    if (recent.get("passed") is not False or len(runs) != 4 or
            len({runs[m]["pixels_sha256"] for m in ("managed", "interrupt", "deferred")}) != 1 or
            runs["solo"]["pixels_sha256"] == runs["managed"]["pixels_sha256"] or
            runs["deferred"]["token_digest"] != runs["interrupt"]["token_digest"] or
            runs["solo"]["loads"][1]["offloaded_mib"] != 0 or
            runs["managed"]["loads"][1]["offloaded_mib"] <= 0):
        raise ValueError("Inconsistent 131K mismatch report")
    diagnostic = verify_wan_replay(json.loads((ROOT / "evidence/windows-wan-replay.json").read_bytes()),
                                   runs, json.loads((ROOT / "evidence/wan-sampler-4090.json").read_bytes())["solo"])
    short = verify_short_wan(json.loads((ROOT / "evidence/windows-wan-16k-replay.json").read_bytes()))
    solo, interrupted = load_archive(ROOT / "evidence/pageable-wan")
    if (solo["mode"] != "solo" or interrupted["mode"] != "interrupt"
            or solo["pixels_sha256"] != interrupted["pixels_sha256"]
            or interrupted["pixels_sha256"] != runs["managed"]["pixels_sha256"]):
        raise ValueError("Incorrect pageable comparison")
    support = json.loads((ROOT / "compatibility.json").read_bytes())
    seen = set()
    for item in support["profiles"]:
        if item["id"] in seen or item["status"] not in {"historical-trial","fixture-tested","pilot","pending","blocked"}:
            raise ValueError("Invalid compatibility profile")
        seen.add(item["id"])
        if item["status"] == "pending" and item["supports"]:
            raise ValueError("Unobserved capability")
        for name in item["evidence"]:
            file = (ROOT / name).resolve()
            if not file.is_relative_to(ROOT) or not file.is_file():
                raise ValueError(f"Missing evidence {name}")
    pair = json.loads((ROOT / "evidence/interruption-4090.json").read_bytes())
    times = {}
    for key in ("solo", "managed"):
        trial = pair[key]
        validate(trial, managed=key == "managed")
        events = {e["event"]:e["ms"] for e in trial["events"]}
        times[key] = round((events["execution_success"]-events["execution_start"]) / 1000, 3)
    if (pair["managed"]["rgba_sha256"] != pair["solo"]["rgba_sha256"]
            or pair["comparison"]["changed_pixels"] != 0):
        raise ValueError("Mismatched archived render")
    rows = records([ROOT / "evidence/restore-4090.jsonl"])
    transfers = {key[2]:dict(n=n, seconds=round(restore / 1000, 4))
                 for key,n,park,restore,*rest in summarize(rows)
                 if key[:2] == (16384,10) and not key[-1]}
    kits = {}
    for name, kind, card in (("windows","windows-live","4090"),("wsl2","linux-arena","4090"),
                             ("linux","linux-arena","4070")):
        doc = json.loads((ROOT / f"evidence/{name}-{card}.json").read_bytes())
        result = doc["result"]
        if (not doc["passed"] or doc["test"] != kind or result["switches"] < 1000 or
                result["bytes"] != result.get("restores", result.get("checkpoints")) * (8 << 20)):
            raise ValueError("Hardware smoke evidence incomplete")
        if kind == "linux-arena" and (doc["os"] != "Linux" or
                ("microsoft" in doc["kernel"].lower()) != (name == "wsl2") or
                result["grants"] != result["switches"] + 1 or
                result["grants"] != result["checkpoints"] + 3):
            raise ValueError("Inconsistent Linux arena report")
        kits[name] = result["switches"]
    paired = [result for folder in sorted((ROOT / "evidence/windows").iterdir()) if folder.is_dir()
              for result in replay(folder)]
    video = {r["mode"]: r for r in load_archive(ROOT / "evidence/wan-4090")}
    frames = {name: r["pixels_sha256"] for name, r in video.items()}
    if (len(video) != 4 or len({frames[m] for m in ("managed","interrupt","deferred")}) != 1 or
            video["interrupt"]["reply_digest"] != video["deferred"]["reply_digest"]):
        raise ValueError("Inconsistent managed Wan controls")
    pressure, = load_archive(ROOT / "evidence/wan-pressure-4090")
    if pressure["mode"] != "solo" or pressure["held_mib"] != 3328:
        raise ValueError("Missing independent VRAM control")
    long_video, = load_archive(ROOT / "evidence/wan-131k-4090")
    controls = json.loads((ROOT / "evidence/windows/qwen-131k/controls.json").read_bytes())
    if (long_video["context"] != 131072 or long_video["order"] != "image-llm" or
            long_video["mode"] != "interrupt" or long_video["pixels_sha256"] != frames["managed"] or
            long_video["reply_digest"] != controls["solo"]["reply_digest"]):
        raise ValueError("Long video interruption mismatch")
    if set(support["platforms"]) != set(kits):
        raise ValueError("Missing platform guidance")
    return dict(windows_image_to_video=verify_agent_run(), windows_stack=stack_results(),
                alpha4=release_results(), automatic=automatic_results(),
                windows_matrix_d433ab5=matrix_summary(ROOT / "evidence/matrix-d433ab5"),
                platforms=support["platforms"], device_scope=support["device_scope"],
                unsupported=support["unsupported"], design=support["design"],
                evidence_scope="archived observations, not a local hardware or release check",
                schema=1, name=support["name"], repository=support["repository"], license=support["license"],
                agent_setup=support["agent_setup"], channel=support["channel"], production_ready=support["production_ready"],
                unified_memory=unified_stats(json.loads(UNIFIED.read_bytes())),
                linux_interrupt=linux_interrupt_results(),
                linux_checkpoint=checkpoint_summary(ROOT / "evidence/linux-checkpoint-4070.json"),
                windows_repeated=repeated_windows(), windows_pilot=paired, windows_checks=windows_checks(), windows_development=windows_development(),
                wan=dict(scope="historical 6.5 GiB reserve", managed_pixels_match=True, solo_pixels_match=frames["solo"] == frames["interrupt"],
                         external_pressure_match=pressure["pixels_sha256"] == frames["interrupt"],
                         standalone_replay=diagnostic, short_context_replay=short,
                         pageable_131k=interrupted["metrics"],
                         long_context_interruption=long_video["metrics"],
                         timing_pass=False, observations={m:r["metrics"] for m,r in video.items()}),
                archived_render_seconds=times, verified_fixture_switches=kits,
                synthetic_restore_16gib=transfers, profiles=support["profiles"])


def for_platform(report, platform):
    """Keep evidence from distinct driver paths out of each other's results."""
    common = ("schema", "name", "license", "repository", "agent_setup", "channel",
              "production_ready", "unsupported", "evidence_scope")
    result = {k:report[k] for k in common}
    result["os"] = platform
    result["platform"] = report["platforms"][platform]
    result["device_scope"] = {k:v for k,v in report["device_scope"].items() if k != "vmm_required"}
    result["design"] = {k:report["design"][k] for k in
                        ("proxy_required","client_endpoints","resident_workers","backing","process_attach")}
    result["profiles"] = [p for p in report["profiles"] if p["os"] == platform]
    result["verified_fixture_switches"] = {platform:report["verified_fixture_switches"][platform]}
    if platform in ("windows", "linux"):
        result["alpha4"] = report["alpha4"][platform]
        result["automatic"] = report["automatic"][platform]
        result["unified_memory"] = {
            k: v for k, v in report["unified_memory"].items()
            if k.startswith("windows_") == (platform == "windows")
        }
    if platform == "windows":
        for key in ("windows_matrix_d433ab5", "windows_image_to_video", "windows_stack", "windows_repeated", "windows_pilot", "windows_checks", "windows_development",
                    "wan", "archived_render_seconds", "synthetic_restore_16gib"):
            result[key] = report[key]
    if platform == "linux":
        result["linux_checkpoint"] = report["linux_checkpoint"]
        result["linux_interrupt"] = report["linux_interrupt"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--os", choices=("windows", "wsl2", "linux"))
    args = parser.parse_args()
    result = verify()
    if args.os:
        result = for_platform(result, args.os)
    print(json.dumps(result, indent=2))
