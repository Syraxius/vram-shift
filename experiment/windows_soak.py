"""Opt-in maintainer test. Keep three packaged workers alive across image and video jobs."""
import argparse
import asyncio
import http.client
import json
from pathlib import Path
import shutil
import time


DAY = 86400
COUNT = 400


def workload(index):
    # The short probe returns to the first graph after a video.
    return "wan" if index % 4 == 1 else "qwen"


def verify_turn(events, transfers, cursor, llm_id, comfy_id, count):
    """Count only restored model data. A new owner or grant alone does not count."""
    jobs = [e.get("prompt_id") for e in events
            if e["event"] in ("submitted", "execution_start", "step", "execution_success")]
    if any(a["ms"] > b["ms"] for a, b in zip(events, events[1:])):
        raise ValueError("Mixed workload timestamps went backwards")
    if not all(jobs) or len(set(jobs)) != 1 or len(jobs) != count + 3:
        raise ValueError("Changed job or missing render events")
    if [e["value"] for e in events if e["event"] == "step"] != list(range(1, count+1)):
        raise ValueError("Missing or repeated sampler step")
    # CUDA may complete a submitted step while the LLM is acquiring the GPU.
    # Measure that case separately. Require a full step after the reply and
    # reject progress during token generation or a second step while waiting.
    kinds = [e["event"] for e in events]
    prefix = ["submitted", "execution_start", "step", "step", "request", "sent"]
    pending = int(kinds[len(prefix):len(prefix)+1] == ["step"])
    resume_step = 3 + pending
    expected = (prefix + ["step"] * pending + ["first_token", "response"]
                + ["step"] * (count - resume_step + 1) + ["execution_success", "followup"])
    if resume_step > count or kinds != expected:
        raise ValueError("Unexpected interruption order")
    new = [t for t in transfers if t["sequence"] > cursor]
    if [t["sequence"] for t in new] != list(range(cursor+1, cursor+1+len(new))):
        raise ValueError("Lost transfer records")
    returns = [t["row"] for t in new if t["kind"] == "restored" and t["bytes"] >= 1 << 30]
    if returns[-3:] != [llm_id, comfy_id, llm_id]:
        raise ValueError("Expected model restores for the reply, resume and follow-up")
    # Count only the three required restores. Background cleanup by the
    # previous renderer may also produce transfer events.
    return new[-1]["sequence"], 3, resume_step


def qualified(turns, restored, elapsed):
    return turns == COUNT and restored >= 1000 and elapsed >= DAY


def clear_job(server, job):
    # Only forget a completed prompt from this fixture's private ComfyUI.
    conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=15)
    try:
        conn.request("POST", "/history", json.dumps({"delete": [job]}),
                     {"Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("Failed to retire completed job")
        response.read()
    finally:
        conn.close()


def exercise(lab, servers, llm, state, a, result):
    import psutil
    from pilot import GRAPHS, Timeline, render
    from desktop import measure
    from lab import StopRequested

    def snapshot():
        return json.loads(state.read_bytes())

    def identity(raw):
        return (raw["pid"], raw["session"], sorted(
            (i["row"], i["token"], i["pid"]) for i in raw["instances"].values()))

    raw = snapshot()
    roles = {a: "llm"}
    roles.update({ident: name for name, (ident, _) in servers.items()})
    original = identity(raw)
    procs = {"supervisor": psutil.Process(raw["pid"])}
    procs.update({roles[row]: psutil.Process(pid) for row, _, pid in original[2]})
    cursor = max((t["sequence"] for t in raw["transfers"]), default=0)
    home = GRAPHS.parent / "evidence"
    pixels = json.loads((home / "three-way-4090.json").read_bytes())
    control = json.loads((home / "pageable-wan/controls.json").read_bytes())["solo"]
    result.update(workload="mixed", worker_count=len(original[2]))
    if len(original[2]) != 3:
        raise ValueError("Expected three original workers")
    started = time.monotonic()
    transitions = 0
    replies_before_step_3 = 0
    full = lab.total == COUNT
    report = state.parent.parent / "turns.jsonl"
    seen = set()
    with report.open("x", encoding="utf8") as trace:
        for turn in range(lab.total):
            target = started + (turn * DAY / (COUNT - 1) if full else 0)
            while time.monotonic() < target and not lab.stop.exists():
                time.sleep(min(2, max(0, target - time.monotonic())))
            if lab.stop.exists():
                raise StopRequested("Stop after current job")
            if full and time.monotonic() - target > 600:
                raise RuntimeError("Missed scheduled window")
            if shutil.disk_usage(report.parent).free < 12 << 30 or measure().available < 4096:
                raise RuntimeError("Low disk space or free RAM")
            name = workload(turn)
            b, server = servers[name]
            lab.update("Running", f"Mixed GPU test / {name} / {transitions} model restores")
            graph = json.loads((GRAPHS / (name + ".json")).read_bytes())
            if turn:
                llm.stream(Timeline(), True)
            timeline = Timeline()
            # Keep the rejected trace in the private report. Only verified jobs
            # belong in turns.jsonl, even when every output digest matches.
            result["failed_turn"] = dict(turn=turn, workload=name, events=timeline.events)
            data = asyncio.run(render(server, graph, llm, "interrupt", timeline))
            raw = snapshot()
            if (identity(raw) != original or raw["telemetry"]["restarts"] or raw["telemetry"]["retries"]
                    or not all(p.is_running() for p in procs.values())):
                raise ValueError("Worker changed, restarted or retried")
            expected = pixels["video" if name == "wan" else "image"]["pixels_sha256"]
            if (data["pixels_sha256"] != expected or data["cached"] < 50000 or
                    any(data[k] != control[k] for k in ("token_digest","reply_digest","generated_tokens"))):
                result["failed_output"] = dict(workload=name, **data)
                raise ValueError("Changed output or lost context")
            new = [dict(sequence=t["sequence"], role=roles[t["row"]], kind=t["kind"],
                        size=t["bytes"]) for t in raw["transfers"] if t["sequence"] > cursor]
            result["failed_turn"]["transfers"] = new
            cursor, n, resume_step = verify_turn(
                timeline.events, raw["transfers"], cursor, a, b, graph["14"]["inputs"]["steps"])
            job = timeline.events[0]["prompt_id"]
            if job in seen:
                raise ValueError("Duplicate job")
            seen.add(job)
            clear_job(server, job)
            del result["failed_turn"]
            transitions += n
            replies_before_step_3 += int(resume_step == 3)
            sample = dict(turn=turn, workload=name, resume_step=resume_step, elapsed_s=time.monotonic()-started, restores=n,
                          rss={k:p.memory_info().rss for k,p in procs.items()},
                          handles={k:p.num_handles() for k,p in procs.items()}, transfers=new,
                          free_disk=shutil.disk_usage(report.parent).free, telemetry=raw["telemetry"],
                          events=timeline.events, **data)
            trace.write(json.dumps(sample)+"\n")
            trace.flush()
            lab.done += 1
            lab.update("Running", f"Mixed GPU test / {transitions} model restores")
            result.update(turns=lab.done, model_restores=transitions, elapsed_s=sample["elapsed_s"],
                          replies_before_step_3=replies_before_step_3,
                          replies_before_step_4_only=lab.done - replies_before_step_3)
    result["duration_pass"] = qualified(lab.done, transitions, result["elapsed_s"])
    if full and not result["duration_pass"]:
        raise RuntimeError("Insufficient time or model transfers")
    result.update(same_instances=True)


if __name__ == "__main__":
    from lab import Lab, StopRequested
    from matrix import desktop_busy, exclusive
    from tray_check import main
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package", required=True, type=Path)
    ap.add_argument("--day", action="store_true", help="400 jobs over 24 hours. Default is a short probe.")
    ap.add_argument("--execute", action="store_true", required=True)
    args = ap.parse_args()
    lab = Lab("Windows mixed workloads", COUNT if args.day else 3)
    with exclusive(lab.root):
        try:
            if lab.ready("Checking three workers", busy=desktop_busy):
                main(args.package.resolve(), "wan", soak=lab)
                lab.update("Completed")
        except (StopRequested, KeyboardInterrupt):
            lab.update("Stopped")
        except Exception:
            lab.failed = 1
            lab.update("Failed")
            raise
