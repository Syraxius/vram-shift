"""Round trip two install directories without touching the account or its launcher."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


with tempfile.TemporaryDirectory() as temp:
    data = Path(temp) / "local data"
    original = Path(sys.argv[1])
    other = Path(temp) / "fixture"
    shutil.copytree(original, other)
    file = other / "manifest.json"
    legacy = dict(json.loads(file.read_bytes()), revision="legacy")
    legacy["files"]["NVSwitchboard"] = legacy["files"].pop("VRAMShift")
    (other/"VRAMShift").rename(other/"NVSwitchboard")
    legacy["files"]["build/nvsb"] = legacy["files"].pop("build/vramshift-policy")
    (other/"build/vramshift-policy").rename(other/"build/nvsb")
    file.write_text(json.dumps(legacy))
    clean = Path(temp) / "first install"
    for action in ("install", "unlink"):
        subprocess.run([original/"install", action], check=True, env=dict(os.environ, XDG_DATA_HOME=str(clean)))
        assert (clean/"applications/io.github.syraxius.vramshift.desktop").exists() == (action == "install")
        assert (clean/"vramshift/current/VRAMShift").is_file() and not (clean/"nvsb").exists()
    (data/"nvsb").mkdir(parents=True)
    active = data / "nvsb/current"
    menu = data / "applications/io.github.syraxius.nvsb.desktop"
    for kit, action in ((other,"install"), (original,"install"), (original,"rollback"), (original,"unlink")):
        subprocess.run([kit/"install", action], check=True, env=dict(os.environ, XDG_DATA_HOME=str(data)))
        if action != "unlink":
            expected = other if action == "rollback" else kit
            assert (active/"manifest.json").read_bytes() == (expected/"manifest.json").read_bytes()
            assert ("Name=VRAMShift Unified Memory" if expected == original else "Name=NVSwitchboard") in menu.read_text().splitlines()
        else:
            assert not menu.exists() and (active/"NVSwitchboard").is_file()
