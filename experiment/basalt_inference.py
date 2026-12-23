"""Standalone local inference comparison. Starts one isolated Basalt engine over pipes."""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import threading
import time
from contextlib import ExitStack

if __package__:
    from .copy_volume import copy_intervals
    from . import thread_layout
else:
    from copy_volume import copy_intervals
    import thread_layout


def require(test, why):
    if not test:
        raise RuntimeError(why)


def fixtures(root, fresh=False):
    def ids(name):
        value = (root / "data/bench" / (name + ".ids")).read_text().strip()
        require(all(t.isascii() and t.isdigit() for line in value.splitlines()
                    for t in line.strip(",").split(",")), "Invalid fixture token")
        require(name == "prefill" or len(value.splitlines()) == 1, "Expected one line of IDs")
        return value

    head, body, tail = (s.strip(",") for s in ids("prefill").splitlines())
    tokens = body.split(",")

    def prompt(count, offset):
        n = count - len(head.split(",")) - len(tail.split(","))
        require(n > 0 and offset + n <= len(tokens), "Bad token fixture")
        return ",".join([head, *tokens[offset:offset + n], tail])

    yield "warm", 48, ids("conv")
    if fresh:
        for i, count in enumerate([32, 64, 79, 95, 98, 112, 128, 160, 192, 226, 640, 1280]):
            yield f"hold{count}", 64, prompt(count, 8250 + i * 350)
        return
    for i, count in enumerate([256, 1024, 2048, 512, 1536, 3072]):
        yield f"p{count}", 96, prompt(count, i * 613)
        yield f"d{i}", 192, ids(("conv", "struct", "prose")[i % 3])


COUNTERS = "ticks_per_second gate context snapshot map release query poll transfer submitted queries".split()


def costs(lines, samples):
    """Keep only cumulative counter endpoints, never any application log text."""
    parsed = [list(map(int, line.split()[1:])) for line in lines if line.startswith("VRAMSHIFT_COSTS ")]
    if not parsed:
        return None
    require(len(parsed) == samples and all(len(x) == len(COUNTERS) for x in parsed),
            "Incomplete profiler samples")
    return dict(fields=COUNTERS, warm=parsed[0], final=parsed[-1])


def engine_stats(lines, report):
    """Verify the effective pool and retain only numeric observations."""
    workers, hits, windows, swaps = [], [], [], []
    for line in lines:
        count = re.search(r"(\d+) expert-pool workers? \+ the host thread", line)
        if count:
            workers.append(int(count[1]))
        ratio = re.search(r"decode expert cache hit rate: .*?\((\d+) hits / (\d+) lookups\)", line)
        if ratio:
            hits.append(list(map(int, ratio.groups())))
        timing = re.search(r"decode timing: (\d+) windows, .*? ([\d.]+) ms/window: "
                           r"verify ([\d.]+), commit/emit ([\d.]+), draft ([\d.]+)", line)
        if timing:
            windows.append([int(timing[1]), *map(float, timing.groups()[1:])])
        moved = re.search(r"swaps copied ([\d.]+) MiB in, ([\d.]+) MiB out", line)
        if moved:
            swaps.append(list(map(float, moved.groups())))
    require(workers == [report["workers"]], "Unexpected expert worker count")
    rows = report["rows"]
    require(len(hits) == len(rows), "Incomplete cache statistics")
    if report["setting"] == "timing":
        require(len(windows) == len(swaps) == len(rows), "Incomplete decode statistics")
    for i, row in enumerate(rows):
        row["hits"], row["lookups"] = hits[i]
        if report["setting"] == "timing":
            row["windows"], row["window_ms"] = windows[i][0], windows[i][1:]
            row["swaps_mib"] = swaps[i]


SETTINGS = {
    "default": [],
    "timing": ["--decode-timing"],
    "pref1024": ["--prefill", "1024"],
    "direct": ["--no-capture"],
    "short0": ["--short-read", "0"],
    "short64": ["--short-read", "64"],
    "spec4": ["--spec", "4"],
    "spec6": ["--spec", "6"],
    "spec8": ["--spec", "8"],
    "spec10": ["--spec", "10"],
    "gpu": ["--prefill-cpu-share", "0"],
    "lookup": ["--suffix-draft", "0"],
    "one": [], "four": [], "wide": [],
}


def run(root, model, dll, mode, slots, output, setting, fresh, workers, adapt, placement=None):
    import msvcrt
    exe = (root / "bin/basalt.exe").resolve(strict=True)
    cmd = [str(exe), "--serve", "--model", str(model), "--kv", "int8", "--max-context", "8192",
           "--max-running", "1", "--vram-reserve-mib", "1536", "--gpu", "0", "--adapt-every", str(adapt),
           "--prompt-cache", "0", "--pool-workers", str(workers), "--ple-io", "ram", "--expert-cache", slots]
    cmd.extend(SETTINGS[setting])
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("NVSB_", "CUDA_INJECTION"))}
    for k in ("CUDA_DEVICE_MAX_CONNECTIONS", "CUDA_DEVICE_MAX_COPY_CONNECTIONS", "CUDA_SCALE_LAUNCH_QUEUES"):
        env.pop(k, None)
    if setting == "wide":
        env.update(CUDA_DEVICE_MAX_CONNECTIONS="16", CUDA_SCALE_LAUNCH_QUEUES="2x")
    elif setting in ("one", "four"):
        env["CUDA_DEVICE_MAX_CONNECTIONS"] = "1" if setting == "one" else "4"
    env["CUDA_VISIBLE_DEVICES"] = "0"
    started = time.perf_counter()
    with ExitStack() as stack:
        options = subprocess.STARTUPINFO()
        with ExitStack() as temp:
            if mode != "native":
                read, write = os.pipe()
                replies, send = os.pipe()
                writer = stack.enter_context(os.fdopen(write, "wb", 0))
                reader = stack.enter_context(os.fdopen(replies, "rb", 0))
                temp.enter_context(os.fdopen(read, "rb"))
                temp.enter_context(os.fdopen(send, "wb"))
                handles = [msvcrt.get_osfhandle(fd) for fd in (read, send)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                options.lpAttributeList = {"handle_list": handles}
                env.update(NVSB_READ=str(handles[0]), NVSB_WRITE=str(handles[1]),
                           NVSB_CAP_MIB="20480", NVSB_PINNED_MIB="0",
                           NVSB_REPORT_V2="1", NVSB_ADAPTIVE="1", NVSB_LAB_SAVE="1",
                           NVSB_TILES="512" if mode == "compact" else "0",
                           CUDA_INJECTION64_PATH=str(dll.resolve(strict=True)), NVSB_APP_TARGET=str(exe))
            log = stack.enter_context(output.with_suffix(".log").open("xb"))
            child = stack.enter_context(subprocess.Popen(cmd, cwd=root, startupinfo=options, env=env,
                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True,
                  creationflags=subprocess.CREATE_NO_WINDOW))
        timer = threading.Timer(240, child.kill)
        timer.start()
        stack.callback(timer.cancel)
        stack.callback(lambda: child.kill() if child.poll() is None else None)

        def message(kind, command=None):
            if command:
                writer.write((command + "\n").encode())
            line = reader.readline().decode().strip()
            require(line.split()[:1] == [kind], f"expected {kind}, got {line!r}")
            return list(map(int, line.split()[1:]))

        if mode != "native":
            message("ready")
            message("need")
            message("restored", "restore 1")
            message("opened", "open 1")
        info = {}
        for line in child.stdout:
            if line.startswith("INFO "):
                info.update(x.split("=", 1) for x in line.split() if "=" in x)
            if line.startswith("READY "):
                break
        else:
            raise RuntimeError("Engine failed to load")
        config = {k: info[k] for k in ("engine", "commit", "expert_slots", "expert_cache_mib", "spec", "kv")}
        require(slots == "auto" or config["expert_slots"] == slots, "Engine changed the requested budget")
        report = dict(mode=mode, slots=slots, setting=setting, fresh=fresh, config=config, workers=workers, adapt=adapt,
                      load_s=round(time.perf_counter() - started, 3), rows=[])
        print(config, flush=True)
        for name, maximum, data in fixtures(root, fresh):
            ids, reused, first = [], None, None
            if placement and name == "warm":
                before = thread_layout.snapshot(child)
            start = time.perf_counter()
            child.stdin.write(f"GEN {maximum} {data}\n")
            child.stdin.flush()
            for line in child.stdout:
                if line.startswith("T "):
                    if first is None:
                        first = time.perf_counter()
                    ids.append(int(line.split()[1]))
                if line.startswith("ERR"):
                    raise RuntimeError(line)
                if line.startswith("REUSED "):
                    reused = int(line.split()[1])
                if line.startswith("DONE "):
                    end = time.perf_counter()
                    break
            else:
                raise RuntimeError("Engine stopped during inference")
            fields = line.split()
            require(len(ids) == int(fields[1]) and first and reused == 0 and
                    len(ids) <= maximum and int(fields[2]) == len(data.split(",")),
                    "Partial or cached response")
            digest = hashlib.sha256(",".join(map(str, ids)).encode()).hexdigest()
            row = dict(case=name, prompt=int(fields[2]), generated=len(ids), pp_ms=float(fields[3]),
                       decode_ms=float(fields[4]), first_ms=round(1000*(first-start),3),
                       total_ms=round(1000*(end-start),3), sha256=digest)
            if mode != "native":
                status = message("status", "status 1")
                row.update(mappings=status[1], tracked=status[8], submits=status[4], graphs=status[7])
            if placement and name == "warm":
                report["placement"] = thread_layout.place(child, before, end - start, placement)
                print(report["placement"], flush=True)
            report["rows"].append(row)
            print(name, len(ids), round(row["total_ms"]), row["sha256"][:9], row.get("mappings"), flush=True)
        child.stdin.close()
        require(child.wait(timeout=20) == 0, "Engine exit")
        with output.with_suffix(".log").open(errors="replace", encoding="utf-8") as private_log:
            engine_stats(private_log, report)
            private_log.seek(0)
            counters = costs(private_log, len(report["rows"]))
            private_log.seek(0)
            volume = copy_intervals(private_log, len(report["rows"]) - 1)
        if volume:
            for row, delta in zip(report["rows"][1:], volume):
                row["copies"] = delta
        if counters:
            report["profile_counters"] = counters
        with output.open("x") as f:
            json.dump(report, f, indent=2)
            f.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--root", type=Path, required=True, help="Basalt v0.3.10 directory")
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--dll", type=Path, help="Trusted Windows nvsb-apps.dll for managed runs")
    parser.add_argument("--out", type=Path, required=True, help="New private results JSON")
    parser.add_argument("--mode", choices=("native", "original", "compact"), required=True)
    parser.add_argument("--slots", choices=("auto", "2048", "4096", "9000"), default="9000")
    parser.add_argument("--setting", choices=SETTINGS, default="default")
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    parser.add_argument("--adapt", type=int, choices=(0, 1), default=0)
    parser.add_argument("--placement", choices=("fixed", "hint", "isolate", "split"))
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()
    require(os.name == "nt" and args.out.suffix == ".json" and not args.out.exists(), "Use a fresh .json on Windows")
    require(args.mode == "native" or args.dll, "Missing trusted worker DLL")
    import psutil
    require(psutil.virtual_memory().available > 48 << 30, "Insufficient free system memory")
    require(not any(p.name().lower() == "basalt.exe" for p in psutil.process_iter()), "Basalt running")
    free = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"])
    require(len(free.splitlines()) == 1 and int(free) > 20480, "Use one idle GPU with over 20 GiB free")
    run(args.root.resolve(strict=True), args.model.resolve(strict=True), args.dll,
        args.mode, args.slots, args.out, args.setting, args.fresh, args.workers, args.adapt, args.placement)


if __name__ == "__main__":
    main()
