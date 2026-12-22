"""Exercise a packaged CLI in a private catalog with a disposable CPU process."""
import json
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def check(kit, folder):
    windows = os.name == "nt"
    program = kit / ("vramshiftctl.exe" if windows else "vramshiftctl")
    python = Path(sys._base_executable) if windows else Path("/usr/bin/python3")
    env = dict(os.environ, LOCALAPPDATA=str(folder), XDG_CONFIG_HOME=str(folder))

    def call(*args, document=None, ok=True):
        p = subprocess.run([program, *args], env=env, cwd=folder, timeout=45, capture_output=True,
                           input=json.dumps(document).encode() if document is not None else None)
        reply = json.loads(p.stdout)
        assert (p.returncode == 0) == ok and ("result" in reply) == ok, (args[0], reply.get("error"))
        return reply.get("result")

    data = call("status")
    assert data["rows"] == []
    row = dict(Name="Disposable worker", File=str(python), Folder=str(folder), Standalone="true",
               Arguments='-B -c "import time; time.sleep(120)"')
    created = call("add", "-", "--revision", data["revision"], document=row)
    app = created["changes"][0]["id"]
    patch = folder / "new priority.json"
    patch.write_text('{"Rank":"3"}')
    call("update", app, patch.name, "--revision", data["revision"], ok=False)
    call("update", app, patch.name, "--revision", created["revision"])
    saved = call("get", app)
    assert saved["row"]["rank"] == 3 and saved["row"]["status"] == "Stopped"
    revision = saved["revision"]
    first = call("start", app, "--revision", revision)
    try:
        live = call("status")["rows"][0]
        assert live["pid"] == first["pid"] and live["instance_id"] == first["instance_id"]
        assert first["token"] not in json.dumps(live)
        call("remove", app, "--revision", revision, ok=False)
    finally:
        call("stop", app, "--instance", first["instance_id"])
    second = call("start", app, "--revision", revision)
    try:
        call("stop", app, "--instance", first["instance_id"], ok=False)
        assert call("get", app)["row"]["pid"] == second["pid"]
    finally:
        call("stop", app, "--token", second["token"])
    call("remove", app, "--revision", revision)
    assert call("status")["rows"] == []

    # Cross-check preview tokens with the previous controller. Use private
    # synthetic data and ensure a preview never reads credential files.
    server = dict(row, Name="Café 🪐", Adapter="llama", Standalone="false",
                  Arguments="--port 28453", Variables="LLAMA_API_KEY=@file:" + str(folder/"private"))
    for change in (dict(Id="forced"), dict(File="relative"), dict(Variables="API_KEY=secret"),
                   dict(Arguments="--port 9 --port 10"), dict(Arguments="--api-key abc --port 9"),
                   dict(Arguments=""), dict(Variables="LD_PRELOAD=x")):
        call("preview", "-", document=[dict(server, **change)], ok=False)
    batch = [server, dict(server, Name="Another model")]
    plan = call("preview", "-", document=batch)
    reference = Path(__file__).resolve().parents[1] / "experiment/agent.py"
    before = subprocess.run([sys.executable, "-EsB", reference, "preview", "-"], env=env, cwd=folder,
                            input=json.dumps(batch).encode(), capture_output=True, timeout=30, check=True)
    assert json.loads(before.stdout)["result"] == plan
    assert plan["changes"][1]["same_port"] == [server["Name"]] and "private" not in json.dumps(plan)
    call("apply", "-", "--preview", plan["preview"], document=batch[:1], ok=False)
    assert call("status")["rows"] == []
    added = call("apply", "-", "--preview", plan["preview"], document=batch)
    call("apply", "-", "--preview", plan["preview"], document=batch, ok=False)
    assert [c["action"] for c in call("preview", "-", document=batch)["changes"]] == ["keep", "keep"]
    first_id = added["changes"][0]["id"]
    export = folder/"definition.json"
    summary = call("get", first_id, "--output", export.name)
    assert "private" not in json.dumps(summary)
    assert json.loads(export.read_bytes())["Variables"] == server["Variables"]
    call("get", first_id, "--output", export.name, ok=False)

    # Both updates see the same revision. Only one transaction may commit.
    def race(name):
        p = subprocess.run([program, "update", first_id, "-", "--revision", added["revision"]],
                           env=env, cwd=folder, timeout=30, input=json.dumps({"Name":name}).encode(),
                           capture_output=True)
        return p.returncode
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(race, ["one", "two"])) == [0, 1]
    assert call("get", first_id)["row"]["name"] in {"one", "two"}
    print("PASS headless CRUD, isolated lifecycle, stale guards, preview parity, privacy and concurrent edits")


def lost_guardian(kit, folder):
    """Terminate only the guardian created by this fixture, never a discovered PID."""
    import time
    windows = os.name == "nt"
    cli = kit / ("vramshiftctl.exe" if windows else "vramshiftctl")
    env = dict(os.environ, LOCALAPPDATA=str(folder), XDG_CONFIG_HOME=str(folder))
    state = folder / ("VRAMShift" if windows else "vramshift") / "runtime.json"

    def request(*args, row=None, success=True):
        p = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True,
                           timeout=30, input=json.dumps(row).encode() if row else None)
        data = json.loads(p.stdout)
        assert (p.returncode == 0) == success, (args[0], data.get("error"))
        return data.get("result")

    def until(probe):
        for _ in range(200):
            if probe():
                return
            time.sleep(.05)
        raise RuntimeError("Fixture state did not settle")

    stub = folder / "fixture.py"
    stub.write_text("import time, pathlib\nfor i in range(600):\n"
                    "    if pathlib.Path('finish').exists(): break\n    time.sleep(.05)\n")
    row = dict(Name="Fixture", File=sys._base_executable, Folder=str(folder),
               Standalone="true", Arguments="-B fixture.py")
    revision = request("status")["revision"]
    saved = request("add", "-", "--revision", revision, row=row)
    ident, revision = saved["changes"][0]["id"], saved["revision"]
    guardian = subprocess.Popen([cli, "--guardian"], cwd=folder, env=env, stdout=subprocess.DEVNULL)
    try:
        until(state.exists)
        assert json.loads(state.read_bytes())["pid"] == guardian.pid
        first = request("start", ident, "--revision", revision)
        guardian.kill()
        guardian.wait(timeout=10)
        snapshot = request("status")
        assert snapshot["recovery"]["live_pids"] == [first["pid"]]
        assert snapshot["recovery"]["blocked"] and first["token"] not in json.dumps(snapshot)
        request("start", ident, "--revision", revision, success=False)
    finally:
        (folder/"finish").touch()
        if guardian.poll() is None:
            guardian.kill()
            guardian.wait(timeout=10)
    until(lambda: not request("status")["recovery"]["blocked"])
    (folder/"finish").unlink()
    second = request("start", ident, "--revision", revision)
    try:
        assert second["instance_id"] != first["instance_id"]
        request("stop", ident, "--instance", first["instance_id"], success=False)
        assert request("status")["rows"][0]["pid"] == second["pid"]
    finally:
        request("stop", ident, "--instance", second["instance_id"])
    until(lambda: not state.exists())
    print("PASS lost supervisor, surviving worker quarantine and explicit fresh launch")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="lost guardian ") as temp:
        lost_guardian(Path(sys.argv[1]).resolve(), Path(temp))
    with tempfile.TemporaryDirectory(prefix="agent smoke ") as temp:
        check(Path(sys.argv[1]).resolve(), Path(temp))
