"""One JSON input and output per local desktop operation. No command shell."""
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time

import catalog
from recipes import binding, config_path, port_of

WIN = os.name == "nt"
DATA = config_path().parent


def lab_progress():
    if WIN:
        try:
            lab = DATA / "lab"
            file = lab / "progress.json"
            if file.stat().st_size > 16384:
                return None
            info = json.loads(file.read_bytes())
            if re.fullmatch("[0-9a-f]{32}", info["run"]):
                info["stopping"] = (lab / (info["run"] + ".stop")).exists()
                return info
        except (OSError, KeyError, TypeError, ValueError):
            pass
    return None


def state(apps):
    if WIN:
        import model_session
        return model_session.rows()
    import psutil
    from linux_session import snapshots, available, gpu
    data = snapshots()
    data["device"] = {}
    try:
        info = gpu()
        data["device"] = dict(total=info["vram_mib"], free=info["free_mib"], ram=available())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    wanted = {port_of(row) for row in apps}
    busy = {f"port{c.laddr.port}" for c in psutil.net_connections("tcp") if c.status == "LISTEN"
            and c.laddr.port in wanted}
    data["outside"] = sorted(busy - set(data["instances"]))
    return data


def snapshot(rows, data):
    live = {x["row"]: x for x in data["instances"].values()}
    busy = set(data["instances"]) | set(data.get("outside", []))
    result = []
    for row in rows:
        item = live.get(row["Id"])
        status = "Port in use" if binding(row) in busy else "Stopped"
        if item:
            status = item.get("gpu") or "Running"
        result.append(dict(app=row, status=status, instance=item, port=port_of(row),
                           owner=bool(item and item.get("binding", binding(row)) == data.get("owner"))))
    return dict(rows=result, lab=lab_progress(), device=data.get("device", {}), events=data.get("transfers", [])[-32:],
                warning=data.get("warning", ""), revision=catalog.revision(rows), platform=platform.system(),
                basaltHost=str(Path(__file__).with_name("basalt_host.py").resolve()) if WIN else None)


def check_gpu(data):
    lab = lab_progress()
    if data["instances"] or (lab and lab.get("state") in ("Running", "Waiting for GPU")):
        raise ValueError("Finish the active session or test before checking the GPU.")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "report.json"
        process = subprocess.run([sys.executable, "-EsB", str(Path(__file__).with_name("kit.py")),
                                  "--gpu", "--report", str(path)], capture_output=True, timeout=180,
                                 creationflags=subprocess.CREATE_NO_WINDOW if WIN else 0)
        if process.returncode:
            if b"GPU is busy" in process.stderr:
                raise ValueError("GPU busy. Retry below 20% load with at least 1500 MiB free.")
            raise RuntimeError("GPU check failed. Check the driver and run the kit check for details.")
        report = json.loads(path.read_bytes())
        result = report["result"]
        if report["passed"] is not True or min(result["switches"], result["bytes"]) <= 0:
            raise RuntimeError("GPU check did not verify a handoff.")
        return dict(switches=result["switches"], bytes=result["bytes"], test=report["test"],
                    revision=report["revision"], manifest_sha256=report["manifest_sha256"])


def dispatch(command):
    op = command["op"]
    with catalog.exclusive(DATA):
        path = catalog.migrate(config_path())
        apps = catalog.read(path)
        data = state(apps)
        if op == "check_gpu":
            return check_gpu(data)
        if op == "list":
            return snapshot(apps, data)
        if op == "stop_trial":
            info = lab_progress()
            if not info or info["run"] != command["run"] or info["state"] not in ("Running", "Waiting for GPU"):
                raise ValueError("This test has ended or changed.")
            (DATA / "lab" / (info["run"] + ".stop")).touch()
            return True
        if op == "export":
            if WIN:
                from diagnostics import export
                return str(export(DATA))
            report = DATA / f"report-{time.time_ns()}.json"
            report.write_text(json.dumps(dict(schema=1, os=platform.system(), capacity_mib=data["device"],
                                               switches=len(data["transfers"])), indent=2))
            return str(report)
        live = {x["row"]: x for x in data["instances"].values()}
        if op in ("save", "remove"):
            catalog.change(path, command, live)
            return True
        row = command["id"]
        entry = next((r for r in apps if r["Id"] == row), None)
        if not entry or op not in ("start", "stop"):
            raise ValueError("Unknown app or action.")
        if op == "stop":
            instance = live.get(row)
            if not instance or not command.get("token") or command["token"] != instance["token"]:
                raise ValueError("This instance changed. Refresh before stopping it.")
            direct = instance.get("adapter") == "standalone"
            action = ("terminate-" if direct else "close-") + row + "-" + instance["token"]
        else:
            if command.get("revision") != catalog.revision(apps):
                raise ValueError("Configuration changed. Refresh and try again.")
            if row in live or binding(entry) in set(data["instances"]) | set(data["outside"]):
                raise ValueError("App or port already in use.")
            action = ("direct-" if entry["Standalone"] == "true" else "open-") + row
    if WIN:
        result = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name("model_session.py")), action],
                                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=780)
        if result.returncode:
            raise RuntimeError(result.stderr.decode(errors="replace").strip().splitlines()[-1][:400]
                               if result.stderr.strip() else "Controller failed. Check the local log.")
    else:
        from linux_session import request
        request(dict(op=op, id=row, token=command.get("token", "")))
    return True


if __name__ == "__main__":
    try:
        command = json.loads(sys.stdin.buffer.read(catalog.LIMIT + 1))
        print(json.dumps({"result": dispatch(command)}))
    except Exception as exc:
        print(json.dumps({"error": str(exc)[:512]}))
