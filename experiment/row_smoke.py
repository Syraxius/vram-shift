"""Windows-only opt-in GPU smoke test. Uses two tiny tensor workers and an isolated app catalog."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET


def worker():
    sys.path.insert(0, sys.argv[2])
    import torch
    # A larger peer tests physical returns when a 64 MiB tensor can stay resident.
    size = (256 if "--large-tensor" in sys.argv[3:] else 8) << 20
    value = torch.arange(size, device="cuda", dtype=torch.int64)
    for _ in range(3600):
        if Path("read").exists():
            assert int(value.sum().item()) == size * (size - 1) // 2
            Path("read").unlink()
        time.sleep(.05)


def forwarded_child():
    # Use Basalt's real Windows lifetime manager with a tiny Python worker
    # substituted for the large-model engine. Never start its API or load weights.
    from types import SimpleNamespace
    from basalt_host import forward_engine
    from local_fixtures import ENGINE
    sys.path.insert(0, str(ENGINE))
    from serve.engine import lifeline
    target = Path(os.environ.pop("NVSB_APP_TARGET"))
    handles = [int(os.environ.pop(x)) for x in ("NVSB_READ", "NVSB_WRITE")]
    for handle in handles:
        os.set_handle_inheritable(handle, False)
    def launch(args, **kw):
        return lifeline.popen([args[0], "-B", __file__, "--worker", sys.argv[2]], **kw)
    adapter = SimpleNamespace(popen=launch)
    forward_engine(adapter, handles, os.environ.pop("NVSB_TOOL"), target)
    child = adapter.popen([str(target), "--serve"], env=os.environ.copy())
    raise SystemExit(child.wait())


def check_forwarding(folder, controller):
    from contextlib import ExitStack
    from live import Agent, policy_process
    from residency import Broker
    distro, lean, _ = controller.preflight()
    with ExitStack() as stack:
        broker = Broker(policy_process(stack, lean, distro), inference=True)
        broker.classes["basalt"] = "llm"
        Agent(stack, "basalt", [sys._base_executable, "-B", __file__, "--forward",
                               str(__import__("local_fixtures").LOCAL / ".venv/Lib/site-packages")],
              broker, target=sys._base_executable, forward=True, inference_cwd=folder, log_dir=folder)
        signal = folder / "read"
        signal.touch()
        broker.wait(lambda: not signal.exists(), timeout=30)
        assert broker.owner == "basalt" and broker.park_ready().blocks
    print("PASS Basalt lifetime manager and CUDA pipe forwarding with a tensor fixture")


def main():
    with tempfile.TemporaryDirectory() as temp:
        os.environ["LOCALAPPDATA"] = temp
        if len(sys.argv) != 3 or sys.argv[1] != "--package":
            raise ValueError("Pass --package and an extracted Windows kit")
        kit = Path(sys.argv[2]).resolve()
        runtime = kit / "vramshiftctl.exe"
        assert runtime.is_file()
        root = Path(temp)
        config = root / "VRAMShift/apps.xml"
        config.parent.mkdir(exist_ok=True)
        rows = [uuid.uuid4().hex for _ in range(2)]
        catalog = ET.Element("ArrayOfPreset")
        for row, rank in zip(rows, (3, 2)):
            (root / row).mkdir()
            item = ET.SubElement(catalog, "Preset")
            args = subprocess.list2cmdline(["-B", str(Path(__file__).resolve()), "--worker",
                                           str(__import__("local_fixtures").LOCAL / ".venv/Lib/site-packages")])
            for k, v in dict(Id=row, Name=row, Rank=rank, Folder=root / row, Arguments=args,
                             Variables="NVSB_PINNED_MIB=128" if rank == 3 else "",
                             File=sys._base_executable).items():
                ET.SubElement(item, k).text = str(v)
        ET.ElementTree(catalog).write(config, encoding="utf-8")

        def command(op, **fields):
            process = subprocess.run([runtime, "--desktop"], capture_output=True, timeout=180,
                                     input=json.dumps(dict(op=op, **fields)).encode())
            reply = json.loads(process.stdout)
            if process.returncode:
                raise RuntimeError(reply["error"])
            return reply["result"]

        def instances():
            return {r["app"]["Id"]: r["instance"] for r in command("list")["rows"] if r["instance"]}

        def start(row):
            command("start", id=row, revision=command("list")["revision"])

        def stop(row):
            item = instances().get(row)
            if item:
                command("stop", id=row, token=item["token"])

        def read(row):
            signal = root / row / "read"
            signal.touch()
            for _ in range(300):
                if not signal.exists():
                    return
                time.sleep(.1)
            raise RuntimeError("Tensor check timed out")
        a, b = rows
        try:
            start(a)
            read(a)
            start(b)
            read(b)
            other = instances()[b]
            read(a)
            stop(a)
            only = instances()
            assert list(only) == [b] and only[b]["token"] == other["token"]
            read(b)
            start(a)
            read(a)
            first = instances()[a]
            stop(b)
            only = instances()
            assert list(only) == [a] and only[a]["token"] == first["token"]
            read(a)
            print("PASS tensor handoff, both individual stops and restart")
        finally:
            stop(b)
            stop(a)


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1] == "--worker":
        worker()
    elif sys.argv[1:] == ["--check-forwarding"]:
        import model_session
        with tempfile.TemporaryDirectory() as folder:
            check_forwarding(Path(folder), model_session)
    elif sys.argv[1:] and sys.argv[1] == "--forward":
        forwarded_child()
    else:
        main()
