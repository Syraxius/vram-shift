"""Test the desktop's exact wire format against a disposable installed controller."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


def main(kit, folder):
    env = dict(os.environ, LOCALAPPDATA=str(folder), XDG_CONFIG_HOME=str(folder))
    win = os.name == "nt"
    program = kit / ("vramshiftctl.exe" if win else "vramshiftctl")

    def action(op, ok=True, **fields):
        p = subprocess.run([program, "--desktop"], input=json.dumps(dict(op=op, **fields)).encode(),
                           env=env, timeout=15, capture_output=True, cwd=folder)
        out = json.loads(p.stdout)
        assert (p.returncode == 0) == ok and ("result" in out) == ok, (op, out.get("error"))
        return out.get("result")

    legacy = folder / ("NVSwitchboard" if win else "nvsb")
    live = action("dashboard")
    assert "rows" not in live and live["active_pids"] == {}
    assert live["automatic"]["needs_setup"] and not live["automatic"]["enabled"]
    # Neither client-supplied results nor a direct switch can bypass the check.
    action("complete_setup", False, gpu_check={"status": "passed"})
    action("auto", False, args=["enable"])
    action("auto", False, args=["enable", "--session"])
    action("auto", False, args=["rule", "python", "high"])
    assert not (folder/"vramshift-auto"/"enabled").exists()
    assert action("list")["rows"] == [] and not legacy.exists()
    app = folder / ("VRAMShift" if win else "vramshift")
    config = ET.Element("ArrayOfPreset")
    item = ET.SubElement(config, "Preset")
    values = dict(Id="demo", Name="Demo & 🪐", Rank="2", File=sys._base_executable, Folder=str(folder),
                  Adapter="cuda", Url="", Variables="", Arguments='-B -c "import time; time.sleep(45)"',
                  Standalone="true")
    for key, value in values.items():
        ET.SubElement(item, key).text = value
    ET.ElementTree(config).write(app / "apps.xml", encoding="utf-8")
    old_xml = (app / "apps.xml").read_bytes()
    board = action("list")
    assert board["rows"][0]["app"]["Name"] == values["Name"]
    revision = board["revision"]
    rows = json.loads((app / "apps.v1.json").read_bytes())["apps"]
    assert revision == hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
    assert action("save", revision=revision, app=dict(values, Name="Updated"), id="demo")
    action("start", False, id="demo", revision=revision)
    revision = action("list")["revision"]
    assert action("start", id="demo", revision=revision)
    row = action("list")["rows"][0]["instance"]
    try:
        assert row["gpu"] == "Standalone"
        assert action("dashboard")["active_pids"] == {"demo": row["pid"]}
        action("start", False, id="demo", revision=revision)
        action("stop", False, id="demo", token="a"*32)
        assert action("list")["rows"][0]["instance"]["pid"] == row["pid"]
        data = json.loads(Path(action("export")).read_bytes())
        assert "demo" not in str(data) and str(folder) not in str(data)
    finally:
        action("stop", id="demo", token=row["token"])
    assert action("list")["rows"][0]["instance"] is None
    assert action("remove", id="demo", revision=revision)
    assert (app / "apps.xml").read_bytes() == old_xml
    # A live run must block a managed launch and the hardware test before CUDA.
    lab = app / "lab"
    lab.mkdir()
    (lab / "progress.json").write_text(json.dumps(dict(run="b"*32, pid=os.getpid(), state="Running",
                                                        updated=time.time())))
    assert action("list")["lab"]["state"] == "Running"
    action("check_gpu", False)
    # Import the same XML from a legacy profile in a separate directory.
    old = folder / "upgrade"
    env.update(LOCALAPPDATA=str(old), XDG_CONFIG_HOME=str(old))
    previous = old / legacy.name
    previous.mkdir(parents=True)
    (previous / "apps.xml").write_bytes(old_xml)
    assert "rows" not in action("dashboard") and not (previous / "apps.v1.json").exists()
    assert action("list")["rows"][0]["app"]["Id"] == "demo"
    assert (previous / "apps.v1.json").is_file() and not (old / app.name).exists()
    (previous / "apps.v1.json").write_bytes(b"damaged legacy catalog")
    assert action("dashboard")["active_pids"] == {} and Path(action("export")).is_file()
    assert (previous / "apps.v1.json").read_bytes() == b"damaged legacy catalog"
    print("PASS live dashboard, first-launch gates, legacy isolation, controller operations and privacy")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="controller smoke ") as temp:
        main(Path(sys.argv[1]).resolve(), Path(temp))
