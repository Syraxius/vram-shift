"""Local, opt-in export. Do not copy raw logs, paths, row names, endpoints or commands."""
import json
import platform
from dataclasses import asdict
from pathlib import Path
import time


def redact(state):
    fields = ("epoch", "retries", "restored", "restarts", "max_wait_ms")
    return {k: v for k, v in state.get("telemetry", {}).items()
            if k in fields and type(v) is int and v >= 0}


def export(folder):
    from model_session import STATE, current
    from desktop import measure
    folder = Path(folder) / "diagnostics"
    folder.mkdir(exist_ok=True, parents=True)
    data = {"schema": 1, "os": platform.system(), "build": platform.version()}
    try:
        data["capacity_mib"] = asdict(measure())
    except Exception:
        data["capacity_mib"] = None
    try:
        data["session"] = redact(current() or {}) if STATE.exists() else {}
    except (RuntimeError, OSError, ValueError):
        data["session"] = None
    file = folder / f"report-{time.time_ns()}.json"
    file.write_text(json.dumps(data, indent=2))
    return file
