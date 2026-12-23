"""Windows CPU fixture. Real packaged controller, pipes and Lean, simulated CUDA events."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import socket
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time


A="GPU-00000000-0000-0000-0000-000000000001"
B="GPU-00000000-0000-0000-0000-000000000002"


def consume_request(marker):
    # Windows can expose the new name before Path.touch closes its handle.
    # A sharing violation leaves the marker intact for the next poll.
    try:
        marker.unlink()
    except (FileNotFoundError, PermissionError):
        return False
    return True


def gate():
    import msvcrt
    source = msvcrt.open_osfhandle(int(os.environ["NVSB_READ"]), os.O_RDONLY | os.O_BINARY)
    sink = msvcrt.open_osfhandle(int(os.environ["NVSB_WRITE"]), os.O_WRONLY | os.O_BINARY)
    ids = os.environ["NVSB_GPU_IDS"]
    if Path("mask").is_file():
        assert ids == Path("mask").read_text() == os.environ["CUDA_VISIBLE_DEVICES"]
    else:
        assert "CUDA_VISIBLE_DEVICES" not in os.environ
    width = len(ids.split(","))
    assert os.environ["NVSB_GPU_CAPS"] == ",".join(["256"] * width)
    assert int(os.environ["NVSB_CAP_MIB"]) == 256 * width and os.environ["NVSB_REPORT_V2"] == "1"
    assert Path(os.environ["NVSB_APP_TARGET"]).samefile(sys.executable)

    def send(line):
        os.write(sink, (line + "\n").encode("ascii"))

    def demand():
        marker = Path("request")
        while True:
            if consume_request(marker):
                send("need")
            else:
                time.sleep(.02)

    if "--port" in sys.argv:
        class Probe(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path in ("/system_stats", "/queue"):
                    body = json.dumps({"devices": [{"type": "cuda"}], "queue_running": [],
                                       "queue_pending": []}).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.headers.get("Authorization") != "Bearer fixture":
                    self.send_error(401)
                    return
                result = {"/health": {"status": "ok"},
                          "/props": {"default_generation_settings": {"n_ctx": 131072},
                                     "modalities": {"vision": True}},
                          "/slots": [{"is_processing": Path("busy").exists()}]}[self.path]
                body = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("--port") + 1])), Probe)
        threading.Thread(target=server.serve_forever, daemon=True).start()
    send("ready")
    send("need")
    threading.Thread(target=demand, daemon=True).start()
    unit = 64 << 20
    size = tracked = prefix = 0
    for line in os.fdopen(source):
        action, epoch, *extra = line.split()
        if action == "spill":
            assert size == 2 * unit and os.environ["NVSB_TILES"] == "32"
            send(f"spilled {epoch} {unit}")
            continue
        if action == "preload":
            assert extra == ["64"] and not prefix
            prefix = unit
            send(f"preloaded {epoch} {prefix}")
            continue
        if action == "discard":
            assert prefix == unit
            prefix = 0
            Path("discarded").touch()
        if action == "prepare":
            assert size >= unit
            send(f"prepared {epoch} {16 << 20}")
            continue
        if action == "keep":
            assert extra == ["64"] and size == tracked == 2 * unit
            size -= unit
        if action == "trim":
            assert size == unit and tracked == 2 * unit
            size = tracked
        answer = {"restore":"restored", "open":"opened", "status":"status", "pause":"drained",
                  "copy":"copied", "unmap":"parked", "discard":"discarded", "keep":"kept", "trim":"trimmed"}[action]
        if action == "restore" and size and Path("pressure").exists():
            if Path("duplex").exists():
                assert prefix == unit
                prefix = 0
                Path("rolled-back").touch()
            Path("pressure").unlink()
            answer = "pressure"
        if action == "copy" and Path("stale").exists():
            epoch = "0"
        room = " 1728 8192" if action == "pause" and not Path("duplex").exists() else ""
        if answer == "restored":
            if Path("repair").exists():
                Path("repair").unlink()
                send(f"repaired {epoch}")
            room = f" 0 {prefix} 0"
            prefix = 0
        idle = 0 if Path("active").exists() else 5000
        send(f"{answer} {epoch} {size // unit} {size} {size} 1 1 {idle} 0 {tracked} 0 {size if action == 'copy' else 0}{room}")
        if action == "open":
            size = tracked = 2 * unit


def read_snapshot(state):
    # Windows can briefly deny reads while the supervisor replaces runtime.json.
    for attempt in range(6):
        try:
            return json.loads(state.read_bytes())
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.02)


def exercise(kit, folder, groups=False, adaptive=False, compare=False, automatic=False, measured=False, lanes=False):
    import _winapi

    cli = folder / "vramshiftctl.exe"
    shutil.copy2(kit / cli.name, cli)
    shutil.copytree(kit / 'build', folder / 'build')
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    # A private search path keeps this independent of drivers and GPU load.
    source = folder / "fixture.cs"
    lines = f'System.Console.WriteLine("{A},CPU fixture,0,8192,8192,0");'
    if groups:
        lines += f'System.Console.WriteLine("{B},CPU fixture,0,4096,4096,0");'
    if adaptive:
        lines = (f'if(System.IO.File.Exists(@"{folder / "low"}"))'
                 f'System.Console.WriteLine("{A},CPU fixture,0,8192,90,0");else ' + lines)
    source.write_text("class Probe{static void Main(){" + lines + "}}")
    subprocess.run([compiler, "/nologo", "/out:"+str(folder/"nvidia-smi.exe"), source], check=True)
    env = dict(os.environ, LOCALAPPDATA=str(folder), PATH=str(folder)+os.pathsep+os.environ["PATH"])
    env.pop("CUDA_VISIBLE_DEVICES", None)
    state = folder / "VRAMShift/runtime.json"

    def cmd(ok=True, **request):
        p = subprocess.run([cli, "--desktop"], cwd=folder, env=env, timeout=20,
                           input=json.dumps(request).encode(), capture_output=True)
        reply = json.loads(p.stdout)
        assert (p.returncode == 0) == ok, reply.get("error")
        if not ok:
            return reply["error"]
        return reply["result"]

    def wait(predicate):
        for _ in range(250):
            snapshot = read_snapshot(state)
            if predicate(snapshot):
                return snapshot
            time.sleep(.05)
        raise AssertionError({"warning": snapshot.get("warning"), "owners": snapshot.get("owners"),
                              "pending_markers": [p.parent.name for p in folder.glob("*/request")],
                              "gpu": {k: v.get("gpu") for k, v in snapshot["instances"].items()},
                              "events": [r["kind"] for r in snapshot.get("transfers", [])][-8:]})

    assert cmd(op="list")["device"]["device"] == "CPU fixture"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        with socket.socket() as peer:
            peer.bind(("127.0.0.1", 0))
            render_port = peer.getsockname()[1]
    (folder / "access").write_text("fixture")
    entries = [("first", "2"), ("second", "3")]
    masks = {"first": A, "second": B, "split": B + "," + A, "bad": A + "," + A}
    if lanes:
        entries += [("third", "1"), ("fourth", "1")]
    if groups:
        entries += [("split", "3"), ("bad", "3")]
    for name, rank in entries:
        path = folder/name
        path.mkdir()
        app = dict(Name=name, Rank=rank, File=sys._base_executable, Adapter="cuda",
                   Folder=str(path), Arguments=f'-B "{Path(__file__).resolve()}" --gate', BudgetMiB="256")
        if groups:
            app["Variables"] = "CUDA_VISIBLE_DEVICES=" + masks[name]
            (path / "mask").write_text(masks[name])
        elif name == "second":
            app.update(Adapter="llama", Variables="LLAMA_API_KEY=@file:" + str(folder/"access"))
            app["Arguments"] += f" --port {port} --ctx-size 131072 --mmproj file"
        elif automatic:
            app.update(Adapter="comfy")
            app["Arguments"] += f" --port {render_port}"
        if not automatic:
            app["Variables"] = (app.get("Variables", "") + "\nVRAMSHIFT_TRANSFER=overlap").strip()
        if adaptive and not automatic:
            app["Variables"] += "\nVRAMSHIFT_WORKING_SET_MIB=256"
        if lanes:
            slot = "3" if name == "fourth" else "auto"
            app["Variables"] += f"\nVRAMSHIFT_LANE={slot}:32"
        cmd(op="save", app=app, revision=cmd(op="list")["revision"])
    board = cmd(op="list")
    ids = [row["app"]["Id"] for row in board["rows"]]
    a, b = (f"port{render_port}" if automatic else ids[0]), f"port{port}"
    try:
        if lanes:
            by_name = {row["app"]["Name"]: row["app"]["Id"] for row in board["rows"]}
            for name, _ in entries:
                cmd(op="start", id=by_name[name], revision=board["revision"])
            owners = {by_name["first"], b, by_name["fourth"]}
            shared = wait(lambda s: set(s["owners"]) == owners)
            assert shared["adaptive"]["lanes"] == 3
            assert shared["adaptive"]["reserved_mib"] == 3 * 256 + 32
            assert shared["instances"][by_name["third"]]["lane"] == 3
            (folder / "low").touch()
            single = wait(lambda s: s["owners"] == [b] and s["adaptive"]["mode"] == "exclusive")
            assert len(single["instances"]) == 4
            assert all(i["pid"] == single["instances"][k]["pid"] for k, i in shared["instances"].items())
            print("PASS four workers, three lanes, bounded sharing and multi-step emergency drain")
            return
        if compare:
            for row in ids:
                cmd(op="start", id=row, revision=board["revision"])
            first = wait(lambda s: b in s["owners"])
            initial = len(first.get("transfers", []))
            for key, name in [(a, "first"), (b, "second")] * 3:
                if key not in read_snapshot(state)["owners"]:
                    (folder / name / "request").touch()
                snapshot = wait(lambda s: key in s["owners"])
                assert all(snapshot["instances"][k]["pid"] == first["instances"][k]["pid"] for k in (a,b))
            ops = [r["kind"] for r in snapshot.get("transfers", [])[initial:]]
            assert ops == ([] if adaptive else ["copied", "restored"] * 6), ops
            print("PASS simulated Windows alternating requests", len(ops), "transfer events")
            return
        if adaptive:
            cmd(op="start", id=ids[0], revision=board["revision"])
            if measured:
                def call(*args, study=None, ok=True):
                    p = subprocess.run([cli, *args], cwd=folder, env=env, timeout=25, capture_output=True,
                                       input=json.dumps(study).encode() if study else None)
                    response = json.loads(p.stdout)
                    assert (p.returncode == 0) == ok, response.get("error")
                    return response.get("result")

                wait(lambda s: a in s["owners"])
                outputs = ["1"*64, "2"*64]
                serial = dict(ready_us=10, sent_us=60, first_us=65, reply_us=100,
                              background_us=60, free_mib=700, outputs=outputs)
                overlap = dict(serial, sent_us=12, first_us=18, reply_us=52)
                inputs = [[dict(case=str(3*i+j), serial=serial, concurrent=overlap)
                           for j in range(3)] for i in range(2)]
                request = ["start", ids[1], "--revision", board["revision"], "--pair", "-"]
                wrong = call("tune", "pair-key", *reversed(ids))["key"]
                call(*request, study=dict(key=wrong, rounds=inputs), ok=False)
                assert list(read_snapshot(state)["instances"]) == [a]
                key = call("tune", "pair-key", *ids)["key"]
                evidence = dict(key=key, rounds=inputs)
                assert call("tune", "pair", "-", study=evidence)["qualified"]
                assert call(*request, study=evidence)["pair_mode"] == "concurrent"
                print("PASS measured pair admission and swapped identity rejection")
            else:
                cmd(op="start", id=ids[1], revision=board["revision"])
            pair = wait(lambda s: set(s["owners"]) == {a, b})
            assert pair["adaptive"]["mode"] == "concurrent"
            if automatic:
                assert [pair["instances"][k]["admission_mib"] for k in (a,b)] == [2304,2304]
            (folder / "low").touch()
            single = wait(lambda s: s["owner"] == b and s["adaptive"]["mode"] == "exclusive")
            assert single["adaptive"]["low_samples"] == 2
            assert all(single["instances"][k]["pid"] == pair["instances"][k]["pid"] for k in (a,b))
            print("PASS Windows joint admission, emergency pressure handoff and stable processes")
            if measured:
                # The next launch sees a single resident owner again, but this time
                # a mismatch in the second round must veto the same pair.
                cmd(op="stop", id=ids[1], token=single["instances"][b]["token"])
                (folder/"low").unlink()
                (folder/"first/request").touch()
                wait(lambda s: s["owner"] == a)
                inputs[1][-1]["concurrent"] = dict(overlap, outputs=["2"*64, "3"*64])
                assert not call("tune", "pair", "-", study=evidence)["qualified"]
                assert call(*request, study=evidence)["pair_mode"] == "priority"
                wait(lambda s: s["owner"] == b and s["adaptive"]["mode"] == "exclusive")
                print("PASS failed confirmation keeps priority scheduling")
            return
        if groups:
            a, b, split, invalid = ids
            def start(row, ok=True):
                return cmd(ok, op="start", id=row, revision=board["revision"])
            start(a)
            start(b)
            before = wait(lambda s: set(s["owners"]) == {a, b})
            assert "Repeated GPU" in start(invalid, False)
            assert {r["app"]["Id"] for r in cmd(op="list")["rows"] if r["owner"]} == {a,b}
            start(split)
            both = wait(lambda s: s["owners"] == [split])
            assert both["instances"][split]["gpu_uuids"] == [B,A]
            assert all(both["instances"][k]["snapshot"] == 128 for k in (a,b))
            # A fresh low-priority request cannot displace a busy split owner.
            (folder / "split/active").touch()
            (folder / "first/request").touch()
            pending = wait(lambda s: s["instances"][a]["gpu"]=="Waiting")
            assert pending["owners"] == [split]
            time.sleep(.35)
            assert read_snapshot(state)["owners"] == [split]
            (folder / "split/active").unlink()
            (folder / "second/request").touch()
            restored = wait(lambda s: set(s["owners"]) == {a,b})
            assert all(restored["instances"][k]["pid"] == before["instances"][k]["pid"] for k in (a,b))
            (folder / "split/request").touch()
            joined = wait(lambda s: s["owners"] == [split])
            assert both["instances"][split]["pid"] == joined["instances"][split]["pid"]
            print("PASS simulated Windows independent GPUs, atomic join, reverse order, same-PID split and rejoin")
            return
        for row, key in zip(ids, (a,b)):
            cmd(op="start", id=row, revision=board["revision"])
            wait(lambda s: s["owner"] == key)
        both = wait(lambda s: s["instances"][a]["snapshot"] == 64)
        from recovery_smoke import interrupt_scheduler
        assert len({both["instances"][k]["guardian_pid"] for k in (a, b)}) == 2
        interrupt_scheduler(cli, state)
        assert both["instances"][a]["kept_bytes"] == 64 << 20
        (folder/"second/busy").touch()
        assert "busy" in cmd(False, op="stop", id=ids[1], token=both["instances"][b]["token"])
        (folder/"second/busy").unlink()
        (folder/"first/repair").touch()
        (folder/"first/pressure").touch()
        (folder/"first/request").touch()
        trimmed = wait(lambda s: s["telemetry"]["retries"] == 1 and s["owner"] is None)
        assert all(trimmed["instances"][key]["snapshot"] == 128 and
                   not trimmed["instances"][key]["kept_bytes"] for key in (a,b))
        assert trimmed["recovery"]["active"]["app:"+ids[0]]["code"] == "memory_pressure"
        assert trimmed["instances"][a]["prepared_bytes"] == 16 << 20
        after = wait(lambda s: s["owner"] == a and s["telemetry"]["restored"] == 128 << 20)
        assert all(after["instances"][k]["pid"] == both["instances"][k]["pid"] for k in (a,b))
        assert any(e["code"] == "verification_repaired" for e in after["recovery"]["events"])
        for name in ("first","second"):
            (folder/name/"duplex").touch()
        # Roll back a preloaded prefix when mapping the suffix fails.
        (folder/"second/pressure").touch()
        (folder/"second/request").touch()
        wait(lambda s: s["telemetry"]["retries"] == 2 and s["owner"] is None)
        assert (folder/"second/rolled-back").exists()
        wait(lambda s: s["owner"] == b)
        (folder/"first/request").touch()
        finished = wait(lambda s: s["owner"] == a)
        assert finished["transfers"][-1]["preloaded_bytes"] == 64 << 20
        # A bad epoch during copy must retire only the failing instance.
        (folder/"first/stale").touch()
        (folder/"second/request").touch()
        final = wait(lambda s: s["owner"] == b and a not in s["instances"])
        assert final["instances"][b]["pid"] == both["instances"][b]["pid"]
        assert final["recovery"]["active"]["app:"+ids[0]]["code"] == "transfer_failed"
        assert (folder/"second/discarded").exists()
        print("PASS simulated Windows handoff, authenticated readiness, busy stop, preparation, retention, pressure rollback, trim, stale reply isolation and same-PID resume")
    finally:
        # runtime.json disappears before the supervisor reaps its Lean child.
        # Wait on the actual process before removing either executable on Windows.
        rows = cmd(op="list")["rows"]
        pid = read_snapshot(state)["pid"] if state.exists() else None
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid) if pid else None
        try:
            for row in rows:
                if row["instance"]:
                    cmd(op="stop", id=row["app"]["Id"], token=row["instance"]["token"])
            if handle and _winapi.WaitForSingleObject(handle, 15000) != _winapi.WAIT_OBJECT_0:
                raise TimeoutError("Fixture supervisor did not exit after stopping all workers")
            assert not state.exists(), "Fixture supervisor left stale state"
        finally:
            if handle:
                _winapi.CloseHandle(handle)


if __name__ == "__main__":
    if sys.argv[1] == "--gate":
        gate()
    else:
        for adaptive in (False, True):
            with tempfile.TemporaryDirectory(prefix="pair smoke ") as path:
                exercise(Path(sys.argv[1]).resolve(), Path(path), adaptive=adaptive, compare=True)
        with tempfile.TemporaryDirectory(prefix="lane smoke ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path), adaptive=True, lanes=True)
        with tempfile.TemporaryDirectory(prefix="adaptive smoke ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path), adaptive=True)
        with tempfile.TemporaryDirectory(prefix="measured pairing ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path), adaptive=True, measured=True)
        with tempfile.TemporaryDirectory(prefix="auto pairing ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path), adaptive=True, automatic=True)
        with tempfile.TemporaryDirectory(prefix="gate smoke ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path))
        with tempfile.TemporaryDirectory(prefix="group smoke ") as path:
            exercise(Path(sys.argv[1]).resolve(), Path(path), True)
