"""One launch catalog for all Windows apps. Only the first run reads the example rows."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

if Path(__file__).with_name("local_fixtures.py").is_file():
    if __package__:
        from .local_fixtures import ENGINE, TF
    else:
        from local_fixtures import ENGINE, TF
HERE = Path(__file__).resolve().parent
PORT_OPTION = r"(?:^|\s)--port(?:=|\s+)\"?([0-9]{1,5})\"?(?:\s|$)"


def defaults():
    data = json.loads((HERE.parent / "tray/default-apps.json").read_text(encoding="utf8"))
    for item in data:
        for key in ("File", "Folder", "Arguments"):
            item[key] = os.path.expandvars(item[key].replace("%PYTHON%", sys._base_executable)
                                          .replace("%EXPERIMENT%", str(HERE)))
    return data


def config_path():
    if os.name == "posix":
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
        return base / ("nvsb" if (base / "nvsb").exists() else "vramshift") / "apps.xml"
    base = Path(os.environ["LOCALAPPDATA"])
    return base / ("NVSwitchboard" if (base / "NVSwitchboard").exists() else "VRAMShift") / "apps.xml"


def entries(path=None):
    if path is None and (current := config_path().with_name("apps.v1.json")).exists():
        from catalog import read
        return read(current)
    path = path or config_path()
    if not path.exists():
        return []
    if path.stat().st_size > 1048576:
        raise ValueError("Preset file is too large")
    return [{e.tag: e.text or "" for e in item} for item in ET.parse(path).getroot().findall("Preset")]


def port_of(item):
    match = re.search(PORT_OPTION, item["Arguments"])
    if not match:
        return 0
    port = int(match.group(1))
    if not 0 < port <= 65535:
        raise ValueError("Invalid --port")
    return port


def binding(item):
    port = port_of(item)
    return f"port{port}" if port else item["Id"]


def lookup(row, path=None):
    if not re.fullmatch("[a-z0-9_]{1,64}", row):
        raise ValueError("Invalid app ID")
    matches = [item for item in entries(path) if item["Id"] == row]
    if len(matches) != 1:
        raise ValueError("App was removed or duplicated. Reopen VRAMShift.")
    return matches[0]


def resolve(row, path=None):
    data = lookup(row, path)
    data["Rank"] = int(data["Rank"])
    if data["Rank"] not in (1, 2, 3):
        raise ValueError("Invalid priority")
    exe, folder = Path(data["File"]), Path(data["Folder"])
    if not (exe.is_absolute() and (os.access(exe, os.X_OK) if os.name == "posix" else exe.suffix.lower() == ".exe") and exe.is_file()
            and folder.is_absolute() and folder.is_dir()):
        raise ValueError("Check the executable and working folder in Edit.")
    mode = data.setdefault("Adapter", "cuda")
    if mode not in ("llama", "comfy", "basalt", "cuda"):
        raise ValueError("Unknown server integration")
    if mode != "cuda" and data.get("Standalone") != "true" and not port_of(data):
        raise ValueError("Specify the local server port with --port.")
    return data


def pin_limit(preset):
    default = "auto" if str(preset.get("AutoPin", "")).lower() == "true" else "0"
    value = environment(preset).get("NVSB_PINNED_MIB", default)
    return None if value.lower() == "auto" else int(value)


def environment(preset):
    result = {}
    for line in preset.get("Variables", "").splitlines():
        if not line.strip():
            continue
        key, sep, value = line.partition("=")
        key = key.strip().upper()
        if key == "NVSB_PINNED_MIB":
            if value.lower() == "auto":
                result[key] = "auto"
                continue
            if not sep or not re.fullmatch("[0-9]{1,5}", value) or int(value) > 20480:
                raise ValueError("NVSB_PINNED_MIB must be auto or between 0 and 20480")
            result[key] = value
            continue
        if not sep or not re.fullmatch("[A-Z_][A-Z0-9_]*", key) or key.startswith(("NVSB_", "CUDA_INJECTION")):
            raise ValueError("Use one NAME=value per line. CUDA tooling settings belong to VRAMShift.")
        value = os.path.expandvars(value)
        if value.startswith("@file:"):
            value = Path(value[6:]).read_text(encoding="utf8").strip()
            if not value:
                raise ValueError(f"Empty value file for {key}")
        result[key] = value
    return result


def custom_command(preset):
    return subprocess.list2cmdline([preset["File"]]) + " " + preset["Arguments"]


def start_configured(stack, broker, job, preset, logs):
    from live import Agent
    mode = preset["Adapter"]
    if mode == "basalt":
        from basalt_client import Basalt
        return Basalt(stack, broker, job, preset, logs)
    env = environment(preset)
    if mode in ("llama", "comfy"):
        from server_client import Server
        return Server(stack, broker, job, preset, logs, env)
    return Agent(stack, job, custom_command(preset), broker, inference_cwd=preset["Folder"],
                 target=preset["File"], extra_env=env, log_dir=logs)


def basalt_address(root):
    import psutil
    import socket
    server = json.loads((root / "models/basalt_config.json").read_text())["server"]
    host = server["host"]
    if ((root / "config/lan-client").is_file() or server["port"] != 8090 or
            host not in {a.address for items in psutil.net_if_addrs().values()
                         for a in items if a.family == socket.AF_INET}):
        raise RuntimeError("Basalt must be configured for this PC on port 8090.")
    return host
