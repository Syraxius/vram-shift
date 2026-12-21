"""Benchmark adapter for the app-owned Basalt server."""
import http.client
import re
import json
import os
from pathlib import Path
import time

from live import Agent
from recipes import basalt_address, custom_command, environment, port_of
from residency import require


class Basalt(Agent):
    def __init__(self, stack, broker, job, preset, logs):
        ENGINE = Path(preset["Folder"]).resolve()
        TF = ENGINE.parent.parent
        local_only = re.search(r"(?:^|\s)--loopback(?:\s|$)", preset["Arguments"])
        self.host = "127.0.0.1" if local_only else basalt_address(TF)
        self.port = port_of(preset)
        match = re.search(r"(?:^|\s)--model\s+([a-zA-Z0-9_.-]+)(?:\s|$)", preset["Arguments"])
        require(match and self.port == 8090, "Use the local Basalt host with its configured port and model.")
        self.alias = match.group(1)
        self.key = (Path(os.environ["LOCALAPPDATA"]) / "Qwen4-Basalt/basalt.key").read_text().strip()
        require(self.key, "Missing Basalt API key")
        packages = ENGINE / ".venv/Lib/site-packages"
        if (TF / "runtime/python312/.ready").is_file():
            packages = TF / "runtime/python312/packages"
        env = dict(PYTHONPATH=str(packages), PYTHONNOUSERSITE="1", PYTHONUTF8="1",
                   PATH=str(TF / "runtime/cuda13") + os.pathsep + os.environ["PATH"])
        env.update(environment(preset))
        super().__init__(stack, job, custom_command(preset), broker, inference_cwd=ENGINE,
                         target=ENGINE / "bin/basalt.exe", extra_env=env, forward=True, log_dir=logs)

    def api(self, path, data=None):
        from model_session import listeners
        require(listeners().get("basalt") == self.proc.pid, "Basalt listener changed")
        conn = http.client.HTTPConnection(self.host, 8090, timeout=300 if data else 5)
        try:
            conn.request("POST" if data else "GET", path, json.dumps(data) if data else None,
                         {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
            response = conn.getresponse()
            require(response.status == 200, f"Basalt {path} returned HTTP {response.status}")
            return json.loads(response.read())
        finally:
            conn.close()

    def ready(self):
        from model_session import listeners
        for _ in range(600):
            self.alive()
            if listeners().get("basalt") == self.proc.pid:
                self.api("/v1/load", {"model": self.alias})
                break
            time.sleep(.1)
        for _ in range(2400):
            self.alive()
            info = self.api("/health")
            if info.get("loaded") and info.get("model") == self.alias:
                return True
            time.sleep(.1)
        raise RuntimeError("Basalt model did not load")
