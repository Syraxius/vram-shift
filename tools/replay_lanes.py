"""Replay the bounded placement experiments or export a CLI study without a GPU."""
import argparse
from collections import Counter
from itertools import product
import json
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import replay_joint as joint
from tools.replay_release import ARCHIVE as RELEASE, WINDOWS, LINUX

ARCHIVE = RELEASE.with_name("lanes.json")
STUDIES = {"windows-threads": ("windows", 0), "windows-trio": ("windows", 3), "windows-solo": ("windows", 1),
           "linux-pair": ("linux", 2), "linux-solo": ("linux", 1)}
KITS = {
    "windows": (WINDOWS, "11370488909cfb3c00e114a01fe65e4010bd47085016e2c1f5090042bff39e69",
                "d0d372e4ef2c6aef945062c30cfb16e9fd4cf8a6153baf44e07be6a3503b0ee8"),
    "linux": (LINUX, "fdbed0ef33443601fc0531692ea7d003ccb609ab4d61edffbd12cb397925cf49",
              "9e2cedb0219c53096a2af7c9722334e133ced72ac2c857e5d95bbed9aece4b03"),
}


def require(valid, reason):
    if not valid:
        raise ValueError(reason)


def study(records, os_name, width):
    """Rebuild the exact tune balance request from individual timings."""
    windows = os_name == "windows"
    cpu_pool = "16,17,20,21,24,25,28,29" if windows else "12,13,14,15,16,17,18,19"
    if width == 0:
        choices = []
        for n in (2, 4, 8):
            source = records[os_name][f"threads{n}"]
            trials = [dict(case=t["case"], elapsed_us=t["elapsed_us"], output_sha256=t["digests"][0])
                      for t in source["trials"] if t["case"].startswith("0-")]
            choices.append(dict(profile=dict(name=f"threads-{n}", trials=trials), peak_mib=3550,
                                host_mib=8192, cpus=n))
        return dict(cpu_pool=cpu_pool, gpu_limit_mib=3900, apps=[choices])
    limit = {1: 3900 if windows else 3500, 2: 7100, 3: 21000}[width]
    study = dict(cpu_pool=cpu_pool, gpu_limit_mib=limit, apps=[])
    for index in range(width):
        profiles = []
        if width == 3:
            threads = "2" if index == 0 else "3"
            options = [("gpu", "gpu"+threads), ("host-kv", "cpu"+threads)]
        else:
            options = [("gpu", "full"), ("layers", "layers"), ("host-kv", "kv")]
        for name, key in options:
            run = records[os_name][key]
            timings = {t["case"]:t for t in run["trials"]}
            _, _, cpus, peak, _ = run["settings"][0].split(",")
            trials = []
            for rnd in range(2):
                for j in range(3 if width > 1 else 4):
                    t = timings[f"{rnd}-{j+index}"]
                    trials.append(dict(case=f"{rnd}-{j}", elapsed_us=t["elapsed_us"],
                                       output_sha256=t["digests"][0]))
            profiles.append(dict(profile=dict(name=name, trials=trials),
                                 cpus=int(cpus), peak_mib=int(peak), host_mib=8192))
        study["apps"].append(profiles)
    return study


def screen(request):
    # Independent oracle for these experiments. All machines had enough RAM
    # for 8 GiB per app and the supplied GPU ceilings when idle.
    options = request["apps"]
    eligible = []
    mismatches = 0
    for combo in product(*options):
        profiles = [item["profile"] for item in combo]
        cases = list(zip(*(p["trials"] for p in profiles), strict=True))
        if any(trial["output_sha256"] != options[j][0]["profile"]["trials"][i]["output_sha256"]
               for i, group in enumerate(cases) for j, trial in enumerate(group)):
            mismatches += 1
            continue
        if (sum(row["peak_mib"] for row in combo) <= request["gpu_limit_mib"]
                and sum(row["cpus"] for row in combo) <= len(request["cpu_pool"].split(","))):
            ideal = sum(max(x["elapsed_us"] for x in group) for group in cases)
            total = sum(sum(x["elapsed_us"] for x in group) for group in cases)
            eligible.append((ideal, total, [p["name"] for p in profiles]))
    ideal, total, chosen = min(eligible, key=lambda r: r[:2])
    return dict(selected=chosen, ideal_us=ideal, serial_us=total, different_outputs=mismatches)


def measure(os_name, run):
    width = len(run["settings"])
    trials = run["trials"]
    require(run["passed"] and run["stopped"] and run["kit"] in KITS[os_name], "kit or cleanup")
    require(run["tokens"] == 32 and 1 <= width <= 3, "job size")
    count = len(trials) // (4 if width > 1 else 2)
    require((count == 3 if width > 1 else 4 <= count <= 6), "case count")
    phases = (("serial", "together"), ("together", "serial")) if width > 1 else (("together",),)*2
    expected = [(f"{rnd}-{i}", mode) for rnd, modes in enumerate(phases)
                for mode in modes for i in range(count)]
    require([(r["case"], r["mode"]) for r in trials] == expected, "missing or reordered cases")
    require(sum(t["transfers"] for t in trials) == run["event_count"], "event accounting")
    lanes = run["launch"]["lanes"]
    if run["layout"] == "lanes":
        bound = 0
        require(len(lanes) == width and all(1 <= x <= 32 for x in lanes), "lane count")
        for lane in set(lanes):
            bounds = [s.split(",") for i, s in enumerate(run["settings"]) if lanes[i] == lane]
            parked = [int(b[4].split(":")[1]) for b in bounds]
            bound += sum(parked) + max(int(b[3])-p for b, p in zip(bounds, parked))
        require(bound == run["launch"]["adaptive"]["reserved_mib"]
                and bound + 512 <= run["baseline_free"]
                and bound + 1024 <= (24564 if os_name == "windows" else 8188), "reserve")
    outputs = {}
    for t in trials:
        require(t["elapsed_us"] == max(t["finish_us"]) and len(t["finish_us"]) == width
                and min(t["finish_us"]) > 0 and t["free_mib"] > 0 and t["transfers"] >= 0,
                "incomplete response")
        require(len(t["digests"]) == width and all(re.fullmatch("[0-9a-f]{64}", s) for s in t["digests"]),
                "missing digest")
        require(outputs.setdefault(t["case"], t["digests"]) == t["digests"], "serial output mismatch")
        if run["layout"] == "lanes":
            require(len(t["owners"]) == len(set(lanes)) and
                    {lanes[i] for i in t["owners"] if 0 <= i < width} == set(lanes), "owner mismatch")
        elif run["layout"] == "direct":
            require(t["owners"] == [] and t["transfers"] == 0, "managed direct control")
    def group(mode):
        return [r for r in trials if r["mode"] == mode]
    return dict(serial_us=sum(t["elapsed_us"] for t in group("serial")),
                together_us=sum(t["elapsed_us"] for t in group("together")),
                events=sum(t["transfers"] for t in group("together")),
                min_free_mib=min(t["free_mib"] for t in trials)), outputs


def memory(records):
    out = {}
    for resident in ("complement", "resident"):
        for version, mappings in [("prior", 192), ("compact", 96)]:
            group = [r for r in records["allocations"] if r["suite"] == resident and r["version"] == version]
            blocks = (0, 3) if version == "prior" else (1, 2)
            require(Counter((r["block"], r["pinned"], r["run"]) for r in group)
                    == Counter(product(blocks, (0, 1), (1, 2, 3))), "compact blocks")
            require(all(r["mappings"] == mappings and r["charge"] == mappings*2**21
                        and r["verified"] == (805291726 if resident == "complement" else 402645863)
                        and r["case"] == "complementary" and r["mode"] == "compact" for r in group),
                    "unverified allocation layout")
            out[resident+"_"+version] = dict(mib=mappings*2,
                cycle_us=median(r["cycle1_us"] + r["cycle2_us"] for r in group),
                reuse_us=median(r["reuse_us"] for r in group))
    masks = [1, 0x80000007, 0x55555555]
    rows = records["restore"]
    require([(m, i, d) for m, i, d, _ in rows] ==
            [(m, i, (i+j) % 2 == 0) for m in masks for i in range(9) for j in range(2)]
            and all(t > 0 for *_, t in rows), "checkpoint controls")
    for mask in masks:
        out[hex(mask)] = [median(t for m, i, d, t in rows if i and m == mask and d == dense)
                          for dense in [True, False]]
    return out

def images(records):
    totals, hashes = {}, {}
    for name in ("reference", "fast"):
        rows = records["images"][name]["rounds"]
        require(len(rows) == 16 and Counter((r["mode"], r["seed"]) for r in rows)
                == Counter(product(("serial", "concurrent"), [*range(710,714), *range(720,724)])),
                "image workload")
        for row in rows:
            joint.validate_row(row, True, 64)
            require(joint.matching(hashes.setdefault(row["seed"], row), row), "image or text changed")
        totals[name] = joint.summary(rows)
    return totals


def replay(records):
    report = {"memory":memory(records), "images":images(records)}
    for os_name in ("windows", "linux"):
        runs = records[os_name]
        require(runs["release"]["kit"] == KITS[os_name][0] != runs["lanes"]["kit"], "release control")
        require(runs["release"]["settings"] == runs["lanes"]["settings"] and
                runs["release"]["context"] == runs["lanes"]["context"] ==
                (32768 if os_name == "windows" else 24576), "unmatched launches")
        require(runs["lanes"]["launch"]["lanes"] == [1, 2, 2], "unexpected sharing")
        timings = report[os_name] = {}
        hashes = {}
        for key, run in runs.items():
            if key == "timeout":
                require(not run["passed"] and not run["trials"] and run["kit"] == LINUX,
                        "timeout cannot have a timing")
                continue
            timings[key], hashes[key] = measure(os_name, run)
        groups = ([
            ["release","lanes","mixed","direct","balanced","repeat","direct_plan","all24"],
            ["threads2","threads4","threads8","threads2b","threads4b","threads8b","native2","native8"],
            ["gpu2","cpu2","gpu3","cpu3"]
        ] if os_name == "windows" else [
            ["release","lanes","guard","early32","lanes32"],
            ["pair_kv","balanced","direct_plan"]
        ])
        for reference, *other in groups + [["full","kv"]]:
            require(all(hashes[k] == hashes[reference] for k in other), "different output across controls")
        require(runs["balanced"]["settings"] == runs["direct_plan"]["settings"]
                and runs["balanced"]["cpu_sets"] == runs["direct_plan"]["cpu_sets"]
                and runs["direct_plan"]["layout"] == "direct", "direct comparison")
    # The initial training suite and the reverse-order launch use disjoint
    # prompts for selection and confirmation.
    report["confirmation_us"] = {k:sum(t["elapsed_us"] for t in records["windows"][k]["trials"]
                                       if t["case"].startswith("1-"))
                                 for k in ("threads2b", "threads4b", "threads8b", "native2", "native8")}
    report["studies"] = {}
    for key, (os_name, count) in STUDIES.items():
        result = screen(study(records, os_name, count))
        if count > 1:
            run = records[os_name]["balanced"]
            require(result["selected"] == [s["profile"] for s in run["selected"]]
                    and run["kit"] == KITS[os_name][2], "balance result")
        report["studies"][key] = result
    return report


def load():
    return replay(json.loads(ARCHIVE.read_text()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", choices=STUDIES)
    args = parser.parse_args()
    data = json.loads(ARCHIVE.read_text())
    result = replay(data)
    print(json.dumps(study(data, *STUDIES[args.study]) if args.study else result, indent=2))
