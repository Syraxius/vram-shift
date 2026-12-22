"""A bounded local status file shared with the tray. Only the current run's stop file is honored."""
import json
import os
from pathlib import Path
import subprocess
import time
import uuid


class StopRequested(Exception):
    """The operator asked to stop after the current job."""


class Lab:
    def __init__(self, name, total, root=None):
        self.name, self.total = name, total
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        self.root = root or base / ("NVSwitchboard" if (base / "NVSwitchboard").exists() else "VRAMShift") / "lab"
        self.root.mkdir(exist_ok=True, parents=True)
        self.run = uuid.uuid4().hex
        self.stop = self.root / (self.run + ".stop")
        self.done = self.failed = 0
        self.status = self.root / "progress.json"

    def update(self, state, label=None):
        info = dict(run=self.run, pid=os.getpid(), state=state, label=label or self.name,
                    total=self.total, done=self.done, failed=self.failed, updated=time.time())
        tmp = self.root / (self.run + ".tmp")
        tmp.write_text(json.dumps(info), encoding="utf8")
        for attempt in range(10):
            try:
                tmp.replace(self.status)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.05)

    def ready(self, label, minimum=21000, busy=None):
        while not self.stop.exists():
            line = subprocess.check_output(["nvidia-smi", "-i", "0",
                "--query-gpu=memory.free,utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits"], timeout=10, text=True)
            free, utilization, temperature = map(float, line.split(","))
            if free >= minimum and utilization <= 20 and temperature < 78 and not (busy and busy(self.root)):
                self.update("Running", label)
                return True
            self.update("Waiting for GPU", label)
            time.sleep(3)
        self.update("Stopped", label)
        return False
