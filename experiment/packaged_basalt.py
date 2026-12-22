"""Real Windows Basalt -> tensor -> Basalt -> tensor via the packaged Rust controller."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

from basalt_check import completion
from basalt_client import Basalt
from local_fixtures import ENGINE, LOCAL
from residency import require
from server_client import listener


def exercise(package, alias, folder, report, require_restore=False):
    require(not listener(8090), "Leave the existing Basalt server alone")
    env = dict(os.environ, LOCALAPPDATA=str(folder), TEMP=str(folder), TMP=str(folder))
    key = secrets.token_hex(32)
    (folder / "Qwen4-Basalt").mkdir()
    (folder / "Qwen4-Basalt/basalt.key").write_text(key, encoding="ascii")

    def op(name, **fields):
        p = subprocess.run([package / "vramshiftctl.exe", "--desktop"], env=env,
                           input=json.dumps(dict(op=name, **fields)).encode(),
                           capture_output=True, timeout=600)
        reply = json.loads(p.stdout)
        if p.returncode:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def snapshot():
        return json.loads((folder / "VRAMShift/runtime.json").read_bytes())

    def instances():
        return {r["row"]: r for r in snapshot()["instances"].values()}

    resident = 24 if alias == "deepseek" else None
    args = ["-B", "-u", str(package / "experiment/basalt_host.py"),
            "--model", alias, "--port", "8090", "--loopback"]
    if resident:
        args.extend(["--resident-gib", str(resident)])
    apps = [dict(Id="model", Name="Basalt", File=sys._base_executable, Folder=str(ENGINE),
                 Rank="3", Adapter="basalt", BudgetMiB="19456", Arguments=subprocess.list2cmdline(args)),
            dict(Id="tensor", Name="Tensor", File=sys._base_executable, Folder=str(folder),
                 Rank="2", Adapter="cuda", BudgetMiB="512", Arguments=subprocess.list2cmdline(
                     ["-B", str(Path(__file__).with_name("row_smoke.py").resolve()), "--worker",
                      str(LOCAL / ".venv/Lib/site-packages")]))]
    if require_restore:
        # Reserve the available GPU budget in both directions. Otherwise a
        # small tensor peer can leave all of Basalt resident on a 24 GiB card.
        for app in apps:
            app["BudgetMiB"] = "0"
        apps[1]["Arguments"] += " --large-tensor"
        report.update(budget_mode="automatic", tensor_mib=2048)
    data = folder / "VRAMShift"
    data.mkdir()
    (data / "apps.v1.json").write_text(json.dumps(dict(schema=1, apps=apps)))
    raw = (package / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    require(manifest.get("controller") == "rust-v1", "Expected a Rust kit")
    report.update(revision=manifest["revision"], manifest_sha256=sha256(raw).hexdigest(),
                  controller="rust-v1", model=alias, resident_gib_override=resident,
                  engine_sha256=sha256((ENGINE / "bin/basalt.exe").read_bytes()).hexdigest(),
                  dll_sha256=sha256((package / "build/nvsb-apps.dll").read_bytes()).hexdigest())
    started = {}

    def start(row):
        op("start", id=row, revision=op("list")["revision"])
        item = instances()[row]
        started[row] = (item["pid"], item["token"])

    def read():
        signal = folder / "read"
        signal.touch()
        for _ in range(900):
            if not signal.exists():
                return
            time.sleep(.1)
        raise TimeoutError("Tensor validation failed")

    try:
        start("model")
        client = Basalt.__new__(Basalt)
        client.proc = SimpleNamespace(pid=started["model"][0])
        client.alias, client.key, client.host = alias, key, "127.0.0.1"
        report["first"] = completion(client)
        start("tensor")
        read()
        report["second"] = completion(client)
        read()
        # A worker can finish the sum before the broker persists its next snapshot.
        for _ in range(100):
            state = snapshot()
            if state["telemetry"]["epoch"] >= 4:
                break
            time.sleep(.1)
        end = instances()
        require(started == {r: (i["pid"], i["token"]) for r, i in end.items()}, "Worker changed")
        restored = [e for e in state["transfers"] if e["kind"] == "restored"]
        telemetry = state["telemetry"]
        report.update(grants=telemetry["epoch"], retries=telemetry["retries"],
                      bytes_verified=telemetry["restored"], restores=len(restored),
                      restored_rows=[e["row"] for e in restored], same_instances=True,
                      restored_mib=[e["mib"] for e in restored])
        # A full resident return has no restore copy. Keep that distinct from
        # verified transfer evidence and still require both turns, in order.
        kept = {r: end[r].get("last_kept_bytes", 0) for r in ("model", "tensor")}
        report["kept_bytes_on_return"] = kept
        rows = report["restored_rows"]
        if require_restore:
            require(rows == ["model", "tensor"], "Both workers must restore for qualification")
        require(report["first"] == report["second"] and report["grants"] == 4 and not report["retries"]
                and rows == [r for r in ("model", "tensor") if r in rows]
                and all(size > 0 for size in report["restored_mib"])
                and all(r in rows or n > 0 for r, n in kept.items()), "Incomplete or mismatched handoff")
    finally:
        for row, (_, token) in reversed(started.items()):
            op("stop", id=row, token=token)
    require(not any(r["instance"] for r in op("list")["rows"]), "Worker left running")
    report["passed"] = True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--alias", choices=("unbound", "deepseek"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-restore", action="store_true",
                        help="Use full automatic budgets and require two physical restores")
    args = parser.parse_args()
    result = dict(passed=False)
    with args.out.open("x") as target:
        try:
            with tempfile.TemporaryDirectory(prefix="vramshift-basalt-") as temp:
                exercise(args.package.resolve(), args.alias, Path(temp), result, args.require_restore)
        finally:
            json.dump(result, target, indent=2)
