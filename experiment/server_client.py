"""Local server readiness and idle checks for user-configured CUDA rows."""
import http.client
import json
from pathlib import Path
import re
import time

from live import Agent
from recipes import custom_command, port_of
from residency import require


def listener(port):
    import psutil
    return next((c.pid for c in psutil.net_connections(kind="tcp4")
                 if c.status == "LISTEN" and c.laddr.port == port
                 and c.laddr.ip in ("127.0.0.1", "0.0.0.0")), None)


class Server(Agent):
    def __init__(self, stack, broker, job, preset, logs, env):
        self.mode = preset["Adapter"]
        self.port = port_of(preset)
        self.context = 0
        self.arguments = preset["Arguments"]
        self.key = env.get("LLAMA_API_KEY", "")
        super().__init__(stack, job, custom_command(preset), broker, inference_cwd=preset["Folder"],
                         target=preset["File"], extra_env=env, log_dir=logs)

    def get(self, path):
        self.alive()
        require(listener(self.port) == self.proc.pid, "Server listener changed")
        headers = {"Authorization": "Bearer " + self.key} if self.key else {}
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            if response.status == 503:
                raise ConnectionError("Server warming up")
            require(response.status == 200, f"Server returned HTTP {response.status} for {path}")
            return json.loads(response.read())
        finally:
            conn.close()

    def verify_llama(self):
        self.get("/health")
        props = self.get("/props")
        self.context = props["default_generation_settings"]["n_ctx"]
        length = re.search(r"(?:^|\s)(?:-c|--ctx-size)(?:=|\s+)(\d+)", self.arguments)
        if length and int(length[1]):
            require(self.context == int(length[1]), "The server did not grant the configured context")
        if "--mmproj" in self.arguments:
            require(props["modalities"]["vision"], "Vision is unavailable")
        lora = re.search(r'(?:^|\s)--lora\s+(?:"([^"]+)"|(\S+))', self.arguments)
        if lora:
            adapters = self.get("/lora-adapters")
            expected = Path(lora[1] or lora[2]).name
            scale = int("--lora-init-without-apply" not in self.arguments)
            require(any(Path(row["path"]).name == expected and row["scale"] == scale for row in adapters),
                    "The server did not load the requested adapter settings")

    def ready(self):
        for _ in range(1500):
            self.alive()
            try:
                if listener(self.port) == self.proc.pid:
                    if self.mode == "llama":
                        self.verify_llama()
                    else:
                        stats = self.get("/system_stats")
                        require(any(d["type"] == "cuda" for d in stats["devices"]), "Expected CUDA ComfyUI")
                    return True
            except (ConnectionError, TimeoutError):
                pass
            time.sleep(.1)
        raise TimeoutError("Server did not start")

    def idle(self):
        if self.mode == "llama":
            slots = self.get("/slots")
            return bool(slots) and all(slot["is_processing"] is False for slot in slots)
        queue = self.get("/queue")
        return not queue["queue_running"] and not queue["queue_pending"]
