"""Opt-in Windows hardware fault test. Only use on an idle, single-GPU host."""
import argparse
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from recovery_smoke import interrupt_scheduler, wait


def exercise(kit, work):
    # Use a private executable and profile. Even an unrelated instance of
    # the installed controller cannot be the scheduler targeted below.
    stage = work / "kit"
    shutil.copytree(kit, stage)
    exe = stage / "vramshiftctl.exe"
    state = work / "VRAMShift/runtime.json"
    env = dict(os.environ, LOCALAPPDATA=str(work))

    def cli(*args, row=None):
        result = subprocess.run(
            [exe, *args], cwd=stage, env=env, capture_output=True, timeout=90,
            input=json.dumps(row).encode() if row else None,
        )
        if result.returncode:
            raise RuntimeError(result.stdout.decode(errors="replace"))
        return json.loads(result.stdout)["result"]

    before = cli("status")
    if len(before["device"]["cards"]) != 1:
        raise RuntimeError("This check requires a single GPU.")
    diagnostic = cli("check-gpu")
    if diagnostic["status"] != "passed":
        raise RuntimeError("Hardware check failed.")
    revision = before["revision"]
    live = {}
    try:
        for name, rank in (("video", "1"), ("image", "2"), ("chat", "3")):
            folder = work / name
            folder.mkdir()
            row = dict(Name=name, Rank=rank, File=str(exe), Adapter="cuda",
                       Folder=str(folder), Arguments=f'--worker 2 "{folder}"',
                       BudgetMiB="256", Exclusive="true")
            added = cli("add", "-", "--revision", revision, row=row)
            revision = added["revision"]
            key = added["changes"][0]["id"]
            live[key] = (cli("start", key, "--revision", revision)["instance_id"], folder)
            wait((folder/"ready").is_file)
        rows = cli("status")["rows"]
        assert sum(r["owner"] for r in rows) == 1
        assert len({r["guardian_pid"] for r in rows}) == 3
        checks = []
        for turn in range(2):
            interrupt_scheduler(exe, state)
            for _, folder in live.values():
                (folder / str(turn)).touch()
                wait((folder / f"{turn}.pass").is_file)
            current = cli("status")
            assert {r["id"]: r["instance_id"] for r in current["rows"]} == {
                k: v[0] for k, v in live.items()
            }
            assert current["scheduler"]["ready"] and current["scheduler"]["restarts"] == turn + 1
            assert sum(r["owner"] for r in current["rows"]) == 1
            checks.append(dict(restarts=current["scheduler"]["restarts"],
                               original_instances=len(live), verified_readbacks=len(live),
                               generation=current["scheduler"]["generation"]))
        return dict(test="windows-cuda-scheduler-recovery", schema=1,
                    utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    device=before["device"]["device"], driver=before["device"]["driver"],
                    revision=diagnostic["revision"], manifest_sha256=diagnostic["manifest_sha256"],
                    private_bytes_per_worker=8*1024*1024, rounds=checks)
    finally:
        for key, (instance, _) in reversed(live.items()):
            cli("stop", key, "--instance", instance)
        wait(lambda: not state.exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("--gpu", action="store_true", required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions must be enabled.")
    if os.name != "nt":
        parser.error("Run on native Windows.")
    with tempfile.TemporaryDirectory(prefix="vramshift-gpu-recovery-") as folder:
        report = exercise(args.kit.resolve(), Path(folder))
    if args.report:
        with args.report.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    print("PASS real CUDA readback after two scheduler terminations, three unchanged instances")
