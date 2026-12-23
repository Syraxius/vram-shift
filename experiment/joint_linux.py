"""Two independent llama.cpp jobs with an isolated catalog on one Linux GPU."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import tempfile
import time
import urllib.request

from oversize_probe import measure, prompts, validation_prompts


def ensure(ok, message):
    if not ok:
        raise RuntimeError(message)


def vacant():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def exercise(args, folder):
    ctl = args.kit.resolve(strict=True) / "vramshiftctl"
    env = dict(os.environ, XDG_CONFIG_HOME=str(folder))
    ensure(not os.getenv("LLAMA_API_KEY"), "Use a clean test shell, without server credentials")

    def run(*cmd, data=None):
        proc = subprocess.run([ctl, *cmd], capture_output=True, env=env, timeout=300,
                              input=json.dumps(data).encode() if data else None)
        if proc.returncode:
            raise RuntimeError((proc.stderr or proc.stdout).decode()[:300])
        return json.loads(proc.stdout)["result"]

    ports = [vacant(), vacant()]
    ensure(ports[0] != ports[1], "Port collision")
    apps, live = [], {}
    selected = run("tune", "cpus", "4", args.cpus)
    foreground = selected["remaining"]
    background = selected["variable"].split("=")[1] if args.spread else ",".join(args.cpus.split(",")[:4])
    if not args.spread:
        foreground = ",".join(args.cpus.split(",")[4:])
    masks = [background, foreground]
    ensure(len(set(args.cpus.split(","))) == 8, "Use eight equivalent CPUs")
    for i, (name, port) in enumerate(zip(("background", "question"), ports)):
        flags = ["-m", str(args.model.resolve(strict=True)), "--host", "127.0.0.1", "--port", str(port),
                 "-ngl", str(args.layers if not i else 99), "-c", "2048", "-np", "1", "--slots",
                 "-t", "4", "-tb", "4", "-b", "256", "-ub", "256", "--cache-ram", "0"]
        apps.append(dict(Name=name, Adapter="llama", File=str(args.server.resolve(strict=True)),
                         Folder=str(folder), Arguments=shlex.join(flags), BudgetMiB="0", Rank=str(2+i),
                         Variables=f"VRAMSHIFT_WORKING_SET_MIB=3300\nVRAMSHIFT_CPUS={masks[i]}",
                         Url=f"http://127.0.0.1:{port}/"))
    preview = run("preview", "-", data=apps)
    run("apply", "-", "--preview", preview["preview"], data=apps)
    initial = run("status")
    revision = initial["revision"]
    ids = {row["name"]: row["id"] for row in initial["rows"]}
    ensure(len(ids) == 2 and initial["device"]["free"] >= 7200, "Use an idle GPU and an empty catalog")
    ensure(run("check-gpu")["status"] == "passed", "GPU check failed")
    key = run("tune", "pair-key", ids["background"], ids["question"])["key"]

    def start(i, study=None):
        ident = ids[apps[i]["Name"]]
        flags = ["--pair", "-"] if study else []
        worker = run("start", ident, "--revision", revision, *flags, data=study)
        live[ident] = worker
        if study:
            ensure(worker["pair_mode"] == "concurrent", "Study denied at launch")
        mask = set(map(int, masks[i].split(",")))
        ensure(os.sched_getaffinity(worker["pid"]) == mask, "Unexpected worker CPU allowance")
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{ports[i]}/health", timeout=5) as r:
                    if r.status == 200:
                        break
            except OSError:
                time.sleep(.2)
        else:
            raise TimeoutError("LLM did not finish loading")
        measure(ports[i], "Numbers: 1, 2,", 12)

    def stop(ident):
        run("stop", ident, "--instance", live[ident]["instance_id"])
        del live[ident]

    def check():
        state = run("status")
        ensure(state["revision"] == revision and len(state["rows"]) == 2 and
               state["adaptive"]["mode"] == "concurrent" and
               all(row["owner"] and row["instance_id"] == live[row["id"]]["instance_id"]
                   for row in state["rows"]), "Changed session or pressure handoff")
        return state["device"]["free"]

    def trial(pool, a, b, overlap):
        free = check()
        base = time.monotonic_ns()

        def now():
            return (time.monotonic_ns()-base)//1000

        def background():
            ans = measure(ports[0], a, 32)
            return ans, now()

        task = pool.submit(background)
        time.sleep(.08)
        ready = now()
        if not overlap:
            task.result()
        sent = now()
        answer = measure(ports[1], b, 64)
        reply = now()
        bg, finished = task.result()
        ensure(ready < finished and ((sent < finished) == overlap), "Incorrect trigger order")
        return dict(ready_us=ready, sent_us=sent, first_us=sent+round(1000*answer["ttft_ms"]),
                    reply_us=reply, background_us=finished, free_mib=min(free, check()),
                    outputs=[bg["digest"], answer["digest"]])

    record = dict(schema=1, spread=args.spread, cpu_sets=masks, layers=args.layers,
                  manifest_sha256=hashlib.sha256((ctl.parent / "manifest.json").read_bytes()).hexdigest(),
                  rounds=[])
    study = dict(key=key, rounds=record["rounds"])
    try:
        start(0)
        start(1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            for rnd, inputs in enumerate((prompts(), validation_prompts())):
                cases = []
                for index, j in enumerate([1, 3, 4]):
                    row = {"case": f"r{rnd}-{index}"}
                    for mode in (["concurrent", "serial"] if rnd else ["serial", "concurrent"]):
                        row[mode] = trial(pool, inputs[j], inputs[(3, 4, 1)[index]], mode == "concurrent")
                    cases.append(row)
                    print(row["case"], row["serial"]["reply_us"],
                          max(row["concurrent"]["reply_us"],row["concurrent"]["background_us"]), flush=True)
                record["rounds"].append(cases)
            record["screen"] = run("tune", "pair", "-", data=study)
            if record["screen"]["qualified"]:
                stop(ids["question"])
                start(1, study)
                record["holdout"] = {m: trial(pool, prompts()[5], validation_prompts()[0], m == "concurrent")
                                     for m in ("concurrent", "serial")}
    finally:
        failures = []
        for ident in reversed(list(live)):
            try:
                stop(ident)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise ExceptionGroup("Test cleanup failed", failures)
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("server", "model", "kit", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--spread", action="store_true")
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--cpus", required=True)
    parser.add_argument("--layers", type=int, default=18)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="vs-pair-") as temp:
        record = exercise(args, Path(temp))
    with args.out.open("x") as out:
        json.dump(record, out, indent=2)
    print(record["screen"])
