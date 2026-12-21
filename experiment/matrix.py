"""Restartable Windows matched trials. A completed or failed observation is never overwritten."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import traceback
from types import SimpleNamespace
import uuid

if __package__:
    from .lab import Lab
    from .qualification import MODES, compare, load_archive
else:
    from lab import Lab
    from qualification import MODES, compare, load_archive

ORDERS = ("llm-image", "image-llm")
GROUPS = [(workload, ctx) for workload in ("qwen", "wan") for ctx in (16384, 131072)]


def schedule(repeats):
    for n in range(repeats):
        for workload, context in GROUPS:
            for order in ORDERS:
                for mode in MODES if n % 2 == 0 else reversed(MODES):
                    yield (workload, context, order, n, mode)


def write(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def record(path, data):
    write(path, (json.dumps(data, indent=2) + "\n").encode())


def bind(folder, manifest):
    path = folder / "inputs.json"
    data = json.dumps(manifest, indent=2).replace("\n", "\r\n").encode()
    if path.exists():
        if path.read_bytes() != data:
            raise ValueError("Inputs changed since checkpoint. Start a new run.")
    elif any(folder.iterdir()):
        raise ValueError("Missing manifest in a nonempty trial directory")
    else:
        write(path, data)
    return hashlib.sha256(data).hexdigest()


def checkpoint(folder, row):
    path = folder / "observations.jsonl"
    old = path.read_bytes() if path.exists() else b""
    for line in old.splitlines():
        other = json.loads(line)
        if all(row[k] == other[k] for k in ("trial", "order", "mode")):
            raise ValueError("Observation is already final")
    write(path, old + json.dumps(row).encode() + b"\n")


def desktop_busy(root):
    import psutil
    runtime = root.parent / "runtime.json"
    if runtime.is_file():
        try:
            if psutil.pid_exists(int(json.loads(runtime.read_bytes())["pid"])):
                return True
        except (ValueError, TypeError, OSError, KeyError):
            return True
    state = root.parent / "logs/nvsb-session.json"
    if state.is_file():
        try:
            session = json.loads(state.read_bytes())
            if psutil.Process(session["broker"]).create_time() == session["created"]:
                return True
        except psutil.NoSuchProcess:
            pass
        except (ValueError, OSError, KeyError, psutil.AccessDenied):
            return True
    return False


@contextmanager
def exclusive(root):
    import msvcrt
    with (root / "benchmark.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def run(lab, args):
    import pilot
    root = lab.root / (args.resume or lab.run)
    if args.resume and not root.is_dir():
        raise ValueError("Unknown matrix run")
    root.mkdir(exist_ok=bool(args.resume))
    runner_id = Path(__file__).resolve().parents[1].name.removeprefix("qualify-")
    if re.fullmatch("[a-f0-9]{32}", runner_id) and not args.resume:
        write(root / "runner.txt", runner_id.encode())
    print("Results", root, flush=True)
    configs, rows, failed, controls, summary = {}, {}, {}, {}, {}
    source = Path(__file__).resolve().parent
    code = {p.name: pilot.digest(p) for p in sorted(source.glob("*.py"))}
    plan = dict(repeats=args.repeat, code=code, wan_reserve=args.wan_reserve, pins=args.pins,
                partial=args.partial, save=args.parallel_save, protocol=1)
    kit = source.parent / "candidate.json"
    if kit.exists():
        plan["candidate"] = json.loads(kit.read_bytes())
    if args.resume:
        if json.loads((root / "plan.json").read_bytes()) != plan:
            raise ValueError("Plan or runner changed")
    else:
        record(root / "plan.json", plan)
    for variable in ("NVSB_LAB_SAVE", "NVSB_LAB_DELTA"):
        os.environ.pop(variable, None)
    if args.parallel_save or args.partial:
        os.environ["NVSB_LAB_SAVE"] = "1"
    if args.partial:
        os.environ["NVSB_LAB_DELTA"] = "1"
    for workload, context in GROUPS:
        name = f"{workload}-{context}"
        folder = root / name
        folder.mkdir(exist_ok=True)
        opts = SimpleNamespace(workload=workload, context=context, budget=19456, pins=args.pins,
                               partial=args.partial, wan=pilot.WAN, cpu_check=False, lean=args.lean,
                               solo_hold_mib=0, reserve_vram=args.wan_reserve if workload == "wan" else None)
        if not lab.ready(f"Checking {name}", busy=desktop_busy):
            return
        key = bind(folder, dict(pilot.manifest(opts), runner=code))
        configs[name] = (opts, folder, key)
        path = folder / "observations.jsonl"
        saved = [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []
        rows[name] = {(r["order"], r["trial"], r["mode"]): r for r in saved}
        if len(rows[name]) != len(saved) or any(r["manifest"] != key for r in saved):
            raise ValueError("Checkpoint mismatch")
        lab.done += len(saved)
        if (folder / "failure.json").exists() or any("failure" in r for r in saved):
            failed[name] = "Preserved failure"
        elif saved:
            load_archive(folder)
        if (folder / "controls.json").exists():
            controls[name] = json.loads((folder / "controls.json").read_bytes())
        if saved and name not in controls and name not in failed:
            raise ValueError("Checkpoint missing LLM controls")
    lab.failed = len(failed)
    for workload, context, order, n, mode in schedule(args.repeat):
        name = f"{workload}-{context}"
        opts, folder, key = configs[name]
        if name in failed:
            continue
        index = order, n, mode
        group = rows[name]
        label = f"{name} / {order} / {mode} / {n+1} of {args.repeat}"
        row = dict(workload=workload, context=context, order=order, trial=n, mode=mode, manifest=key)
        try:
            if index not in group:
                if name not in controls:
                    result = {}
                    for kind in ("solo", "managed"):
                        if not lab.ready(f"{name} / LLM control / {kind}", busy=desktop_busy):
                            return
                        control = folder / ("control-" + uuid.uuid4().hex)
                        control.mkdir()
                        result[kind] = pilot.control(opts, control, kind == "managed")
                    if any(result["solo"][k] != result["managed"][k] for k in ("token_digest", "reply_digest")):
                        raise ValueError("LLM-only controls disagree")
                    record(folder / "controls.json", result)
                    controls[name] = result
                if not lab.ready(label, busy=desktop_busy):
                    return
                if shutil.disk_usage(folder).free < (4 << 30):
                    raise RuntimeError("Less than 4 GiB of free space")
                if mode in ("deferred", "interrupt"):
                    row["baseline_digest"] = controls[name]["solo"]["reply_digest"]
                    row["baseline_tokens"] = controls[name]["solo"]["token_digest"]
                out = folder / f"{order}-{n}-{mode}-{uuid.uuid4().hex[:8]}"
                out.mkdir()
                print(label, flush=True)
                try:
                    pilot.trial(row, opts, out)
                except Exception as exc:
                    row["failure"] = type(exc).__name__
                    raise
                finally:
                    checkpoint(folder, row)
                    lab.done += 1
                group[index] = row
            last = MODES[-1] if n % 2 == 0 else MODES[0]
            if mode == last:
                compare([group[order, n, kind] for kind in MODES])
                if order == ORDERS[-1]:
                    summary[name] = compare([r for r in load_archive(folder) if r["trial"] <= n])
        except Exception as exc:
            traceback.print_exc()
            failed[name] = type(exc).__name__
            record(folder / "failure.json", dict(trial=label, error=type(exc).__name__))
            lab.failed += 1
        record(root / "summary.json", dict(done=lab.done, total=lab.total, failed=failed, groups=summary))
        lab.update("Running", label)
    lab.update("Failed" if failed or lab.done != lab.total else "Completed")


def main():
    import pilot
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--lean", type=Path, default=pilot.BUILD / "vramshift-policy.exe")
    parser.add_argument("--repeat", type=int, choices=range(1, 101), default=10)
    parser.add_argument("--resume")
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--parallel-save", action="store_true")
    parser.add_argument("--pins", type=lambda x: None if x == "auto" else int(x), default=0)
    parser.add_argument("--wan-reserve", type=float)
    args = parser.parse_args()
    if args.resume and not re.fullmatch("[a-f0-9]{32}", args.resume):
        parser.error("Invalid run ID")
    lab = Lab("Windows matched trials", sum(1 for _ in schedule(args.repeat)))
    with exclusive(lab.root):
        try:
            run(lab, args)
        except BaseException:
            lab.update("Failed")
            raise


if __name__ == "__main__":
    main()
