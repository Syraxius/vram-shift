"""Replay the alpha.4 README comparisons from checked samples, with no GPU."""
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import replay_inference as cpu, replay_joint as joint, replay_planning as planning
from tools.replay_three import measure

ARCHIVE = ROOT / "evidence/alpha4.json"
FIRST_RUN = ROOT / "evidence/first-run-windows.json"
LAPTOP = ROOT / "evidence/windows-4070.json"
REVISION = "75f6cc34b185b1cacffe9bb5ed85ebb5e250ca35"
LINUX = "00d5905f4a5e876e4b541b43b56c3cfaa8959a938471d59431f2f14b157fcdea"
WINDOWS = "8347e88c49671502a2e116fb33ae8b916bdb73bbe7403884464958075f5ca51b"
GROUPED = list(range(16, 24))
SPREAD = [16, 17, 20, 21, 24, 25, 28, 29]


def require(value, where):
    if not value:
        raise ValueError(f"Invalid alpha.4 measurement in {where}")


def digest(s):
    return isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)


def graph(name):
    return hashlib.sha256((ROOT / "workflows" / name).read_bytes()).hexdigest()


def first_run(rows):
    """Check the empty-profile diagnostics and replay the offline expert split."""
    require(len(rows) == 3 and len({r["gpu"]["checked_at"] for r in rows}) == 3, "fresh checks")
    for r in rows:
        g, h, p = r["gpu"], r["inspect"], r["plan"]
        require(r["package"] == g["manifest_sha256"] == WINDOWS
                and r["source"] == g["revision"] == REVISION
                and r["apps_before"] == r["apps_after"] == 0 and r["catalog_changed"] is False
                and r["checks_ms"] > 0 and g["test"] == "windows-live" and g["status"] == "passed"
                and (g["workers"], g["completed"], g["switches"], g["bytes"]) == (3, 5, 11, 72*2**20),
                "Windows first run")
        experts = h["uniform_experts"]
        require(h["format"] == "gguf" and h["tensors"] == 733 and h["longest_indexed_stack"] == 40
                and experts == dict(layers=40, per_layer=256, active_per_token=8, storage_bytes=26424115200),
                "Qwen header")
        unit = experts["storage_bytes"] // (2**20 * experts["layers"])
        capacity = min(20480, min(p["total_mib"] - 1024, p["free_mib"] - 512) - p["peer_mib"])
        resident = min(experts["layers"], (capacity - p["fixed_mib"]) // unit)
        planned = p["fixed_mib"] + resident * unit
        require((p["fixed_mib"], p["peer_mib"], p["unit_mib"]) == (4000, 15360, unit)
                and p["capacity_mib"] == capacity and p["resident"] == resident == 3
                and p["host"] == experts["layers"] - resident and p["planned_mib"] == planned
                and p["slack_mib"] == capacity - planned, "Windows capacity plan")
    return dict(profiles=len(rows), median_ms=median(r["checks_ms"] for r in rows),
                verified_mib=72, switches=11, resident=resident, host=experts["layers"] - resident)


def images(runs):
    """One paired comparison for each trigger. The two memory splits stay separate."""
    repeats = ("both", "direct", "direct2", "shared2")
    require(set(runs) == {*repeats, "trigger", "more"}, "image tests")
    result = {}
    for name, run in runs.items():
        early, more = name in repeats, name == "more"
        standalone = name in ("direct", "direct2")
        require(run.get("standalone", False) is standalone, name)
        require(run["passed"] and run["cleanup_complete"] and run["build"] == REVISION
                and run["cpus"] == SPREAD and run["preload"] and run["llm"] == "qwen"
                and run["independent"] is early and run["layers"] == 99
                and run["image_mib"] == 15360 and run["affinity"]["comfy"] is None
                and run["affinity"]["llama"] == ("16,20,24,28,17,21,25,29" if more else None)
                and (run["threads"], run["host_experts"], run["llm_mib"]) ==
                ((7, 37, 5850) if more else (6, 39, 5120)), name)
        rows = run["rounds"]
        suites = [("original", 710), ("fresh", 720)]
        if not early:
            suites.append(("holdout", 730))
            require(run["screen"]["qualified"] and run["pair_mode"] == "concurrent"
                    and joint.matching(run["warm"], run["second_warm"]), name)
            for (suite, _), decision in zip(suites[:2], run["screen"]["rounds"], strict=True):
                for mode in planning.MODES:
                    items = [r for r in rows if r["suite"] == suite and r["mode"] == mode]
                    require(decision["qualified"] and decision["changed"] == 0
                            and decision["cases"] == len(items) == 4
                            and decision[mode + "_us"] == sum(map(joint.finish, items))
                            and decision[mode + "_wait_us"] == sum(map(joint.wait, items)), name)
        expected = [(suite, seed+i, mode) for suite, seed in suites
                    for mode in (planning.MODES if seed == 710 else planning.MODES[::-1])
                    for i in range(4)]
        require([(r["suite"], r["seed"], r["mode"]) for r in rows] == expected, name)
        for row in rows:
            joint.validate_row(row, early, 64, standalone=standalone)
            ref = next(r for r in rows if r["mode"] == "serial" and r["seed"] == row["seed"])
            require(joint.matching(row, ref), name)
        if early:
            reference = runs["both"]
            require(joint.matching(run["warm"], reference["warm"])
                    and all(joint.matching(a, b) for a, b in zip(rows, reference["rounds"], strict=True)),
                    "direct vs shared outputs")
        result[name] = joint.summary(rows)
    return result


def headroom(runs):
    """Combine two launches per setting and use physical GPU readings, outside the workers."""
    out = {}
    for mode, names in [("shared", ("both", "shared2")), ("standalone", ("direct", "direct2"))]:
        rows = [r for name in names for r in runs[name]["rounds"] if r["mode"] == "concurrent"]
        out[mode] = joint.summary(rows)["concurrent"]
    return out


def servers(runs):
    common = {}
    groups = {"grouped": ("grouped", "grouped2"), "spread": ("spread", "spread2"), "gpu": ("gpu",)}
    require(set(runs) == set(sum(groups.values(), ())), "llama.cpp runs")
    for name, run in runs.items():
        spread = not name.startswith("grouped")
        require(run["manifest_sha256"] == LINUX and run["spread"] is spread
                and run["layers"] == (99 if name == "gpu" else 18)
                and run["cpu_sets"] == (["12,16,13,17", "14,18,15,19"] if spread else
                                        ["12,13,14,15", "16,17,18,19"]), name)
        require([[r["case"] for r in part] for part in run["rounds"]] ==
                [[f"r{i}-{j}" for j in range(3)] for i in range(2)], name)
        planning.compare(planning.cases(run), common if name != "gpu" else {})
        for part, decision in zip(run["rounds"], run["screen"]["rounds"], strict=True):
            for mode in planning.MODES:
                require(decision[mode + "_us"] == sum(planning.finish(p[mode]) for p in part)
                        and decision["changed"] == 0, name)
        require(("holdout" in run) == run["screen"]["qualified"] ==
                all(d["qualified"] for d in run["screen"]["rounds"]), name)
        if "holdout" in run:
            planning.compare([dict(run["holdout"], case="extra")], common)
    out = {}
    for key, names in groups.items():
        part = [p for name in names for p in planning.cases(runs[name])]
        out[key] = dict(pairs=len(part),
                        solo_s=sum(p["serial"]["background_us"] for p in part)/1e6,
                        serial_s=planning.total(runs, names, "serial")/1e6,
                        concurrent_s=planning.total(runs, names, "concurrent")/1e6,
                        approved=sum(runs[n]["screen"]["qualified"] for n in names))
    return out

def basalt(runs):
    """Include unmanaged controls at both ends, holding model, cache and core count fixed."""
    result, cases = {}, {}
    require(set(runs) == {prefix+n for prefix in ("", "fresh-") for n in
            ("native4", "group4", "group7", "split7", "direct7")} | {f"{kind}{n}" for kind in ("full", "wide", "repeat", "std") for n in (4, 7)}, "Basalt runs")
    for name, run in runs.items():
        kind = name.removeprefix("fresh-")
        large = kind.startswith(("full", "wide", "repeat", "std"))
        count = "9000" if large else "4096"
        direct = kind in ("native4", "direct7", "full4", "wide7", "repeat4")
        first = kind in ("native4", "group4", "group7", "full4", "wide4", "repeat4", "std4")
        cfg = run["config"]
        require(run["workers"] == int(name[-1]) and run["slots"] == cfg["expert_slots"] == count
                and run["setting"] == "default" and run["adapt"] == 0
                and run["fresh"] == name.startswith("fresh-")
                and run["cpu_affinity"] == (GROUPED if first else SPREAD)
                and run["mode"] == ("native" if direct else "original" if kind.startswith("std") else "compact")
                and cfg["engine"] == "Basalt-RTX40-v0.3.10" and cfg["commit"] == "581ff0bab5"
                and cfg["spec"] == "8" and cfg["kv"] == "int8"
                and cfg["expert_cache_mib"] == ("15189" if large else "6913"), name)
        cpu.check_requests(name, run)
        cases[name] = run["rows"][1:]
        require(all(("mappings" not in row if direct else row["mappings"] > 0 and row["tracked"] > 0)
                    for row in cases[name]), name)
        if not large:
            result[name] = cpu.metrics(cases[name])
    for name in cases:
        if name.startswith(("full", "wide", "repeat", "std")):
            continue
        before = "fresh-native4" if name.startswith("fresh-") else "native4"
        require(not cpu.compare(cases, before, name), name)
    # Different expert cache sizes are separate experiments. Never present the
    # higher-cache results as speedups when generated token sequences change.
    controls = (
        ("full4", "full7"), ("full4", "wide7"), ("full4", "wide4"), ("wide7", "full7"),
        ("full4", "repeat4"), ("full7", "repeat7"), ("std4", "wide4"), ("std7", "full7"),
        ("full4", "std4"), ("wide7", "std7"))
    result["large_changes"] = {f"{a}_vs_{b}": cpu.compare(cases, a, b) for a, b in controls}
    return result


def videos(runs):
    """Use whole render times, and request-relative waits, including any queuing."""
    profiles = {"s": "sequential", "i": "interrupt", "m": "managed", "a": "adaptive", "d": "concurrent"}
    require(set(runs) == {prefix + n for prefix in profiles for n in "123"}, "Wan runs")
    base = runs["s1"]
    require(len(base["frame_sha256"]) == 9 and all(map(digest, base["frame_sha256"]))
            and digest(base["warmup_sha256"]) and base["reply_sha256"] == [base["warmup_sha256"]]*3,
            "Wan control")
    result = {}
    for prefix, label in profiles.items():
        group = [runs[prefix+n] for n in "123"]
        for run in group:
            require(run["revision"] == REVISION and run["graph_sha256"] == graph("wan-4070.json")
                    and run["mode"] == ("interrupt" if prefix == "m" else label)
                    and run["gpu_check"] == "passed" and run["passed"] and run["same_instances"]
                    and run["cleanup_complete"] and run["matches_warmup"] and not run["cache_prompt"]
                    and run["reply_sha256"] == base["reply_sha256"]
                    and run["frame_sha256"] == base["frame_sha256"] and run["node"] == "14"
                    and run["hardware"] == base["hardware"] and run["hardware"]["platform"] == "Linux"
                    and run["hardware"]["total_mib"] == 8188, label)
            trip = 3 if prefix in ("i", "m") else 0
            if prefix == "d":
                require(not run.get("checkpoints") and "adaptive" not in run and "round_trips" not in run, label)
            else:
                require(run["round_trips"] == trip, label)
            if prefix == "a":
                require(run["adaptive"]["mode"] == "concurrent" and not run.get("checkpoints"), label)
            elif prefix != "d":
                order = [("renderer", "Saved"), ("llm", "Restored")]
                if trip:
                    order = (order + [("llm", "Saved"), ("renderer", "Restored")])*3
                events = run["checkpoints"]
                require([(e["role"], e["action"]) for e in events] == order
                        and all(e["ms"] >= 0 and bool(e.get("managed_memory")) ==
                                (prefix == "m" and e["role"] == "llm") for e in events), label)
            req = run["requests"]
            require(run["steps"] == [r["step"] for r in req] == [5, 20, 35], label)
            require(all(r["sent_ms"] < s["sent_ms"] for r, s in zip(req, req[1:])), label)
            ends = [r["sent_ms"]+r["completion_ms"] for r in req]
            require(run["total_ms"] == max(run["render_ms"], *ends), label)
            for r, end in zip(req, ends):
                require(0 < r["sent_ms"] < run["render_ms"] and 0 < r["first_token_ms"] <= r["completion_ms"]
                        and (end < run["render_ms"]) == r["before_finish"] == (prefix != "s"), label)
        result[label] = dict(first_ms=median(r["first_token_ms"] for v in group for r in v["requests"]),
                             total_ms=median(v["total_ms"] for v in group),
                             render_ms=median(v["render_ms"] for v in group))
    return result


def laptop_video(doc):
    """Replay both orders of the Windows laptop test. Keep setup failures out of timing samples."""
    from tools.check_stack import Refused
    from tools.hardware_report import public_pair

    check = doc["diagnostics"]
    gpu = check["gpu"]
    require(doc["schema"] == 1 and doc["origin"] == "project" and doc["system_ram_mib"] == 32387
            and doc["page_file"] is False and check["apps_before"] == check["apps_after"] == 0
            and check["catalog_changed"] is False and gpu["test"] == "windows-live" and gpu["status"] == "passed"
            and gpu["manifest_sha256"] == WINDOWS and gpu["revision"] == REVISION
            and (gpu["workers"], gpu["completed"], gpu["switches"], gpu["bytes"]) == (3, 5, 11, 72 << 20),
            "laptop kit")
    initial = doc["initial"]
    require(set(initial) == {"standard", "split", "unload", "idle_check"}
            and all(row["passed"] is False and row["failure"] for row in initial.values())
            and not initial["idle_check"]["requests"], "laptop initial outcomes")
    setup, reserve = doc["configuration"], doc["reserve_study"]
    require(setup["working_set_mib"] == {"llama": 3136, "comfy": 3980}
            and setup["reserve_mib"] == 2048 and setup["clock_resolution_ns"] == 15625000
            and reserve["reserve_mib"] == 256 and reserve["clock_resolution_ns"] == 100,
            "laptop reserve and clock")
    modes = ("sequential", "interrupt", "native", "concurrent", "adaptive")
    rounds, reduced = doc["rounds"], reserve["rounds"]
    require(len(reduced) == 2 and all(set(r) == {"concurrent", "adaptive"} for r in reduced),
            "laptop reserve runs")
    require(len(rounds) == 2 and all(set(r) == set(modes) for r in rounds), "laptop runs")
    base = rounds[0]["sequential"]
    require(base["hardware"] == dict(platform="Windows", gpu="NVIDIA GeForce RTX 4070 Laptop GPU",
                                     driver="621.40", total_mib=8188)
            and base["revision"] == REVISION and base["graph_sha256"] == graph("wan-4070.json")
            and base["node"] == "14" and base["steps"] == [5, 20, 35] and base["cache_prompt"] is False,
            "laptop workload")
    identity = ("hardware", "revision", "graph_sha256", "node", "steps", "cache_prompt")
    for group in [initial, *rounds, *reduced]:
        for run in group.values():
            require(run["gpu_check"] == "passed" and all(run[k] == base[k] for k in identity), "laptop setup")
    for group in rounds:
        try:
            pair = public_pair(group["sequential"], group["interrupt"])
        except Refused as exc:
            raise ValueError("Invalid laptop control pair") from exc
        require(pair["frames"] == 9 and pair["verified_interruptions"] == 3, "laptop frame count")
    for group in rounds + reduced:
        for mode, run in group.items():
            req = run["requests"]
            render = run["render_ms"]
            require(run["mode"] == mode and run["schema"] == 1 and run["preview"] is False
                    and all(run[k] is True for k in ("passed", "same_instances", "cleanup_complete", "matches_warmup"))
                    and (mode == "sequential" or run["matches_control"] is True)
                    and run["frame_sha256"] == base["frame_sha256"]
                    and run["reply_sha256"] == base["reply_sha256"] == [run["warmup_sha256"]] * 3
                    and [r["step"] for r in req] == run["steps"], mode)
            free = run["sampled_min_mib"]["free_vram"]
            require(type(free) is int and 0 <= free <= base["hardware"]["total_mib"], "laptop VRAM")
            ends = [r["sent_ms"] + r["completion_ms"] for r in req]
            require(run["total_ms"] == max(render, *ends)
                    and all(0 < r["sent_ms"] < render and 0 < r["first_token_ms"] <= r["completion_ms"]
                            and (end < render) == r["before_finish"] for r, end in zip(req, ends))
                    and all(a["sent_ms"] < b["sent_ms"] for a, b in zip(req, req[1:])), mode)
            if mode == "native":
                require(all(q["sent_ms"] + q["first_token_ms"] >= render for q in req), "native unload")
            if mode in ("sequential", "interrupt"):
                events = run["transfer_bytes"]
                require(all(e["logical_bytes"] > 0 and e["ms"] >= 0 for e in events), "laptop transfers")
                sequence = [(e["role"], e["kind"]) for e in events]
                switch = [("renderer", "copied"), ("llm", "restored")]
                if mode == "interrupt":
                    switch = (switch + [("llm", "copied"), ("renderer", "restored")]) * 3
                require(sequence == [("llm", "copied")] + switch, "laptop transfer order")
            elif mode == "adaptive":
                require(run["adaptive"]["mode"] == "concurrent" and run["joint_owner_step"] == 1
                        and run["round_trips"] == 0 and not run.get("transfer_bytes"), "laptop overlap")
            else:
                require("round_trips" not in run and "transfer_bytes" not in run, "standalone control")
    return {"reserve_2048_mib": laptop_medians(rounds), "reserve_256_mib": laptop_medians(reduced)}


def laptop_medians(rounds):
    result = {}
    for mode in rounds[0]:
        runs = [r[mode] for r in rounds]
        requests = [q for r in runs for q in r["requests"]]
        result[mode] = dict(first_ms=median(q["first_token_ms"] for q in requests),
                            total_ms=median(r["total_ms"] for r in runs),
                            early=sum(q["before_finish"] for q in requests),
                            min_free_mib=min(r["sampled_min_mib"]["free_vram"] for r in runs))
    return result


def replay(doc):
    require(doc["schema"] == 1 and doc["revision"] == REVISION and doc["windows_manifest"] == WINDOWS
            and doc["linux_manifest"] == LINUX and doc["qwen_graph"] == graph("qwen.json")
            and doc["wan_graph"] == graph("wan.json"), "release")
    big = doc["allocation"]
    require(big == dict(device_mib=16384, prefix_mib=16384, ram_mib=9216, checked_mib=25600), "allocation")
    b = doc["basalt_linux"]
    require(b["passed"] and b["revision"] == REVISION and b["manifest_sha256"] == LINUX
            and digest(b["first"]) and b["first"] == b["second"]
            and [(e["row"], e["action"]) for e in b["events"]] == [
                ("b", "Started"), ("b", "Saved"), ("q", "Started"), ("q", "Saved"), ("b", "Restored")],
            "Basalt handoff")
    triple = doc["three"]
    require(triple["matched"] and triple["passed"] and triple["cleanup_complete"], "three apps")
    previous = json.loads((ROOT / "evidence/three-performance.json").read_bytes())["runs"][0]
    require(triple["image"]["token_digest"] == previous["image"]["token_digest"], "reply tokens")
    reference = json.loads((ROOT / "evidence/three-way-4090.json").read_bytes())
    return dict(windows=dict(images=images(doc["images"]), headroom=headroom(doc["images"]),
                             basalt=basalt(doc["basalt"]),
                             allocation=big, three=measure(triple, reference)),
                linux=dict(servers=servers(doc["servers"]), wan=videos(doc["videos"]),
                           basalt_same_reply=True))


def load():
    result = replay(json.loads(ARCHIVE.read_bytes()))
    result["windows"]["first_run"] = first_run(json.loads(FIRST_RUN.read_bytes()))
    result["windows"]["laptop_video"] = laptop_video(json.loads(LAPTOP.read_bytes()))
    return result


if __name__ == "__main__":
    print(json.dumps(load(), indent=2))
