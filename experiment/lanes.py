"""Isolated real llama.cpp jobs. Requires local files and an explicit --execute."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

from oversize_probe import measure, prompts, validation_prompts


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def exercise(a, folder, record):
    windows = os.name == "nt"
    ctl = a.kit.resolve(strict=True) / ("vramshiftctl.exe" if windows else "vramshiftctl")
    env = dict(os.environ)
    require(not env.get("LLAMA_API_KEY"), "Use a clean test shell")
    env["LOCALAPPDATA" if windows else "XDG_CONFIG_HOME"] = str(folder)
    server = a.server.resolve(strict=True)
    model = a.model.resolve(strict=True)

    def call(*args, data=None):
        r = subprocess.run([ctl, *args], env=env, capture_output=True, timeout=350,
                           input=json.dumps(data).encode() if data is not None else None)
        require(not r.returncode, (r.stderr or r.stdout).decode(errors="replace")[:280])
        return json.loads(r.stdout)["result"]

    n = len(a.profiles)
    ports = [port() for _ in range(n)]
    require(len(set(ports)) == n and 1 <= n <= 3, "Use one to three distinct ports")
    initial = call("status")
    require(not initial["rows"] and initial["device"]["free"] >= a.minimum_free,
            "Need an idle GPU and an empty test catalog")
    require(call("check")["passed"], "Unverified kit")
    record["kit"] = hashlib.sha256((ctl.parent / "manifest.json").read_bytes()).hexdigest()
    record["settings"] = a.profiles
    record["layout"] = a.layout
    record["context"] = a.context
    record["baseline_free"] = initial["device"]["free"]
    definitions = []
    direct = a.layout == "direct"
    children = {}
    commands = []
    record["tokens"] = a.tokens
    record["cpu_sets"] = []
    pool = a.cpus
    if a.balance:
        plan = call("tune", "balance", str(a.balance.resolve(strict=True)))
        require(plan["preview"] and len(plan["selected"]) == n, "Unexpected balance preview")
        record["selected"] = plan["selected"]
    for i, spec in enumerate(a.profiles):
        # GPU layers, attention cache on GPU, threads, measured peak, lane.
        layers, kv, threads, peak, lane = spec.split(",")
        if a.balance:
            row = plan["selected"][i]
            name = "layers" if layers != "99" else "gpu" if kv == "1" else "host-kv"
            chosen = row["cpu_ids"].split(",")
            require(row["profile"] == name and row["working_set_mib"] == int(peak)
                    and len(chosen) == int(threads) and set(chosen) <= set(pool.split(",")),
                    "Profile differs from the measured plan")
            pool = ",".join(cpu for cpu in pool.split(",") if cpu not in chosen)
            cpus = dict(variable="VRAMSHIFT_CPUS=" + row["cpu_ids"])
        else:
            cpus = call("tune", "cpus", threads, pool)
            pool = cpus["remaining"]
        flags = ["-m", str(model), "--host", "127.0.0.1", "--port", str(ports[i]),
                 "-ngl", layers, "-c", str(a.context), "-np", "1", "--slots", "-fa", "on",
                 "-t", threads, "-tb", threads, "-b", "256", "-ub", "256",
                 "--fit", "off", "--cache-ram", "0"]
        if kv == "0":
            flags.append("--no-kv-offload")
        commands.append([str(server), *flags])
        record["cpu_sets"].append([int(c) for c in cpus["variable"].split("=")[1].split(",")])
        variables = [cpus["variable"], "VRAMSHIFT_WORKING_SET_MIB=" + peak]
        if a.layout == "lanes":
            variables.append("VRAMSHIFT_LANE=" + lane)
        if windows:
            variables.append("PATH=" + str(server.parent) + ";%PATH%")
        definitions.append(dict(Name=f"job{i}", Adapter="llama", File=str(server),
            Folder=str(folder), BudgetMiB=peak if windows else "0",
            Exclusive="true" if a.layout == "serial" else "false",
            Arguments=subprocess.list2cmdline(flags) if windows else shlex.join(flags),
            Variables="\n".join(variables), Rank="3" if not i else "2",
            Url=f"http://127.0.0.1:{ports[i]}/"))
    if not direct:
        preview = call("preview", "-", data=definitions)
        call("apply", "-", "--preview", preview["preview"], data=definitions)
    state = call("status")
    revision = state["revision"]
    ids = {r["name"]: r["id"] for r in state["rows"]}
    require(len(ids) == (0 if direct else n), "Catalog mismatch")
    active = {}

    def observe():
        state = call("status")
        if direct:
            require(not state["rows"] and all(proc.poll() is None for proc in children.values()),
                    "Direct process exited or catalog changed")
            return dict(free=state["device"]["free"], owners=[], lanes=[], adaptive=None,
                        transfers=[], sequence=0)
        live = [r for r in sorted(state["rows"], key=lambda r: r["name"]) if r["id"] in active]
        require(state["revision"] == revision and len(live) == len(active)
                and all(active[r["id"]] == (r["instance_id"], r["pid"]) for r in live),
                "A process changed during the experiment")
        return dict(free=state["device"]["free"], owners=[i for i,r in enumerate(live) if r["owner"]],
                    lanes=[r.get("lane") for r in live], adaptive=state.get("adaptive"),
                    transfers=[t.get("kind") or t["action"] for t in state["transfers"]],
                    sequence=max((t["sequence"] for t in state["transfers"]), default=0))

    try:
        record["launch"] = []
        for i in range(n):
            if direct:
                cores = record["cpu_sets"][i]
                kwargs = {} if windows else {"preexec_fn": lambda: os.sched_setaffinity(0, cores)}
                child = children[i] = subprocess.Popen(commands[i], cwd=folder, env=env,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
                if windows:
                    import psutil
                    psutil.Process(child.pid).cpu_affinity(cores)
            else:
                key = ids[f"job{i}"]
                worker = call("start", key, "--revision", revision)
                active[key] = worker["instance_id"], worker["pid"]
            for _ in range(160):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{ports[i]}/health", timeout=3) as r:
                        if r.status == 200:
                            break
                except OSError:
                    time.sleep(.25)
            else:
                raise TimeoutError("Server readiness")
            measure(ports[i], "Numbers: 1, 2,", 12)
            time.sleep(1)
            record["launch"].append(observe())
            print("ready", i, record["launch"][-1], flush=True)

        record["trials"] = []
        def trial(i, text, count):
            result = measure(ports[i], text, count)
            result["end_us"] = (time.perf_counter_ns() - start)//1000
            return result

        with ThreadPoolExecutor(max_workers=n) as executor:
            for rnd, inputs in enumerate((prompts(), validation_prompts())):
                modes = ["serial", "together"] if n > 1 and not a.together_only else ["together"]
                if rnd:
                    modes.reverse()
                for mode in modes:
                    for j in range(a.cases):
                        order = (1, 3, 4, 0, 2, 5)
                        work = [(i, inputs[order[(j+i)%len(order)]], a.tokens) for i in range(n)]
                        before = observe()
                        start = time.perf_counter_ns()
                        if mode == "serial":
                            replies = [trial(*x) for x in work]
                        else:
                            pending = [executor.submit(trial, *x) for x in work]
                            replies = [task.result() for task in pending]
                        elapsed = max(r["end_us"] for r in replies)
                        after = observe()
                        record["trials"].append(dict(case=f"{rnd}-{j}", mode=mode,
                            elapsed_us=elapsed, replies=replies, free_mib=min(before["free"], after["free"]),
                            owners=after["owners"], transfers=after["sequence"]-before["sequence"]))
                        print(mode, rnd, j, elapsed, [r["digest"][:8] for r in replies], flush=True)
        record["end"] = observe()
    finally:
        errors = []
        for child in reversed(children.values()):
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=10)
        for key, (instance, _) in reversed(active.items()):
            try:
                call("stop", key, "--instance", instance)
            except Exception as exc:
                # A peer's exit may have allowed an outstanding request to
                # finish. Never retry inference or stop a replacement process.
                try:
                    time.sleep(3)
                    call("stop", key, "--instance", instance)
                except Exception:
                    errors.append(exc)
        record["stopped"] = not errors
        if errors:
            raise RuntimeError(f"Inspect isolated profile at {folder}") from errors[0]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ["kit", "model", "server", "out"]:
        p.add_argument("--"+key, type=Path, required=True)
    p.add_argument("--profiles", nargs="+", required=True, help="layers,kv,threads,peak,slot:parked per app")
    p.add_argument("--layout", choices=["serial", "adaptive", "lanes", "direct"], required=True)
    p.add_argument("--context", type=int, default=32768)
    p.add_argument("--minimum-free", type=int, required=True)
    p.add_argument("--cpus", required=True)
    p.add_argument("--balance", type=Path, help="Check these profiles and apply the study's CPU sets")
    p.add_argument("--tokens", type=int, default=32)
    p.add_argument("--cases", type=int, choices=range(1, 7), default=3)
    p.add_argument("--together-only", action="store_true")
    p.add_argument("--execute", action="store_true", required=True)
    a = p.parse_args()
    record = {"passed": False}
    with a.out.open("x", encoding="utf-8") as f:
        try:
            directory = Path(tempfile.mkdtemp(prefix="vramshift-lanes-"))
            exercise(a, directory, record)
            record["passed"] = True
        finally:
            json.dump(record, f, indent=2)
            if record.get("stopped"):
                shutil.rmtree(directory)


if __name__ == "__main__":
    main()
