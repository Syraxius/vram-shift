"""Exercise the CLI in an isolated profile. No models, driver or admin rights."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def wait(probe):
    for _ in range(240):
        if probe():
            return
        time.sleep(.05)
    raise AssertionError("Recovery did not settle")


def interrupt_scheduler(exe, state, suspend=False):
    """Terminate only this fixture's scheduler, pinned by an OS handle."""
    before = json.loads(state.read_bytes())
    pid = before["scheduler"]["pid"]
    assert exe.parent != Path(sys.executable).parent and pid > 1
    if os.name == "nt":
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "$ErrorActionPreference='Stop'; $p=Get-Process -Id $env:TEST_SCHEDULER; "
                        "$null=$p.Handle; if ($p.Path -ne $env:TEST_EXE) { throw 'Wrong scheduler' }; "
                        "$p.Kill(); $p.WaitForExit()"],
                       env=dict(os.environ, TEST_EXE=str(exe), TEST_SCHEDULER=str(pid)),
                       check=True, timeout=15)
    else:
        fd = os.pidfd_open(pid)
        try:
            if (not os.path.samefile(f"/proc/{pid}/exe", exe)
                    or b"--scheduler" not in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")):
                raise AssertionError("Wrong scheduler")
            signal.pidfd_send_signal(fd, signal.SIGSTOP if suspend else signal.SIGKILL)
        finally:
            os.close(fd)
    wait(lambda: json.loads(state.read_bytes())["scheduler"]["restarts"] > before["scheduler"]["restarts"])
    after = json.loads(state.read_bytes())
    assert after["scheduler"]["generation"] > before["scheduler"]["generation"]
    assert after["session"] == before["session"] and after["pid"] == before["pid"]
    for key, instance in before["instances"].items():
        for field in ("token", "pid", "worker_created"):
            assert after["instances"][key][field] == instance[field]
    assert any(e["code"] == "scheduler_restarted" for e in after["recovery"]["events"])


def test(kit, work):
    win = os.name == "nt"
    exe = work / ("vramshiftctl.exe" if win else "vramshiftctl")
    shutil.copy2(kit / exe.name, exe)
    home = work / ("VRAMShift" if win else "vramshift")
    env = dict(os.environ, LOCALAPPDATA=str(work), XDG_CONFIG_HOME=str(work))
    state, request, reply = (home / (name + ".json") for name in ("runtime", "request", "reply"))

    def call(*args, row=None):
        p = subprocess.run([exe, *args], cwd=work, env=env, timeout=15,
                           input=json.dumps(row).encode() if row else None, capture_output=True)
        assert p.returncode == 0, p.stdout
        return json.loads(p.stdout)["result"]

    def post(message):
        tmp = work / "input"
        tmp.write_bytes(message)
        tmp.replace(request)
        wait(lambda: not request.exists())

    def snapshot():
        return json.loads(state.read_bytes())

    rev = call("status")["revision"]
    ids = []
    (work / "app.py").write_text(
        "from pathlib import Path\nimport time,sys,os,hashlib\n"
        "if os.getenv('VRAMSHIFT_RESUME_FILE'):\n"
        "    data=Path(os.environ['VRAMSHIFT_RESUME_FILE']).read_bytes()\n"
        "    assert hashlib.sha256(data).hexdigest()==os.environ['VRAMSHIFT_RESUME_SHA256']\n"
        "    Path('result').write_text(str(int(data)+1))\n"
        "p=Path(sys.argv[1])\nfor _ in range(1200):\n"
        "    if Path('finish').exists(): break\n"
        "    with p.open('ab') as f: f.write(b'x')\n    time.sleep(.05)\n")
    for i in ("first", "second"):
        row = dict(Name=i, File=sys._base_executable, Folder=str(work), Standalone="true",
                   Variables="VRAMSHIFT_ACCEPT_CHECKPOINT=1" if i=="first" else "",
                   Arguments="-B app.py " + i)
        saved = call("add", "-", "--revision", rev, row=row)
        ids.append(saved["changes"][0]["id"])
        rev = saved["revision"]
    guardian = subprocess.Popen([exe, "--guardian"], env=env, cwd=work, stdout=subprocess.DEVNULL)
    try:
        wait(state.is_file)
        assert snapshot()["pid"] == guardian.pid
        workers = [call("start", i, "--revision", rev) for i in ids]
        beats = [work / i for i in ("first", "second")]
        wait(lambda: all(p.exists() for p in beats))

        def alive():
            assert guardian.poll() is None
            sizes = [p.stat().st_size for p in beats]
            wait(lambda: all(p.stat().st_size > size for p, size in zip(beats, sizes)))
            assert [r["instance_id"] for r in call("status")["rows"]] == [w["instance_id"] for w in workers]

        def stale(ticket):
            s = snapshot()
            return json.dumps(dict(op="stop", id=ids[0], ticket=ticket, session=s["session"],
                                   permit=s["permit"], token="intentionally stale")).encode()
        first = stale("control")
        post(first)
        wait(lambda: json.loads(reply.read_bytes())["ticket"] == "control")
        assert "Stale stop" in json.loads(reply.read_bytes())["error"]
        alive()
        reply.unlink()
        reply.mkdir()
        post(stale("blocked"))
        wait(lambda: (snapshot().get("recovery") or {}).get("active", {}).get("mailbox"))
        alive()
        reply.rmdir()
        post(b"{")
        wait(lambda: any(e["code"] == "invalid_request" for e in snapshot()["recovery"]["events"]))
        alive()
        # An old ticket with the original permit cannot stop a live instance.
        post(json.dumps({**json.loads(first), "token": workers[0]["token"]}).encode())
        wait(reply.is_file)
        assert "Stale command" in json.loads(reply.read_bytes())["error"]
        alive()
        interrupt_scheduler(exe, state)
        alive()
        if not win:
            interrupt_scheduler(exe, state, suspend=True)
            alive()
        # Simulate a profile that cannot accept atomic status updates.
        # The active supervisor still owns both workers while it retries.
        sequence = snapshot()["recovery"]["sequence"]
        state.rename(work / "previous")
        state.mkdir()
        post(b"{")
        # On Windows atomic replacement retries permission errors ten times.
        # A 20 ms sleep can span two scheduler ticks. Keep the directory in
        # place beyond the whole retry window, including on busy CI runners.
        time.sleep(1.25 if win else .30)
        assert guardian.poll() is None
        state.rmdir()
        wait(state.is_file)
        def storage_recovered():
            events = [e["code"] for e in snapshot()["recovery"]["events"]
                      if e["sequence"] > sequence and e["scope"] == "storage"]
            return events[-2:] == ["status_unavailable", "status_recovered"]

        wait(storage_recovered)
        alive()
        # A committed action returns its original result even with no reply file.
        reply.unlink()
        reply.mkdir()
        call("stop", ids[0], "--instance", workers[0]["instance_id"])
        reply.rmdir()
        call("stop", ids[1], "--instance", workers[1]["instance_id"])
        file = work/"progress file"
        file.write_bytes(b"53")
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        options = ["--revision", rev, "--checkpoint", str(file), "--sha256"]
        for row, checksum, reason in [(ids[0], "0"*64, b"SHA-256"), (ids[1], digest, b"ACCEPT_CHECKPOINT")]:
            refused = subprocess.run([exe,"resume",row,*options,checksum], env=env,
                                     timeout=10,capture_output=True)
            assert refused.returncode and reason in refused.stdout, refused
        assert not (work/"result").exists()
        fresh = call("resume",ids[0],*options,digest)
        wait(lambda: (work/"result").exists() and (work/"result").read_text()=="54")
        assert fresh["instance_id"]!=workers[0]["instance_id"]
        assert str(file) not in json.dumps(call("status"))
        # An unexpected exit stays visible even after idle shutdown.
        (work/"finish").touch()
        wait(lambda: any(e["code"]=="worker_exited" for e in snapshot()["recovery"]["events"]))
        assert guardian.wait(timeout=10) == 0
        assert any(e["code"]=="scheduler_restarted" for e in call("status")["recovery"]["events"])
        assert call("status")["recovery"]["active"]["app:"+ids[0]]["phase"]=="intervention"
        print("PASS status storage outage, explicit checkpoint continuation, opt-in, digest and exit history")
        print("PASS two workers, blocked reply, malformed input, stale command, scheduler loss and command receipt")
    finally:
        (work / "finish").touch()
        if guardian.poll() is None:
            guardian.kill()
            guardian.wait(timeout=10)
            time.sleep(.25)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="vramshift-recovery-") as folder:
        test(Path(sys.argv[1]).resolve(), Path(folder))
