"""Optional maintainer test paths. Excluded from both distributable runtimes."""
import os
from pathlib import Path

TF = Path(os.environ.get("VRAMSHIFT_LLM_ROOT", Path.home() / "local-ai/llm"))
ENGINE = TF / "runtime/basalt-rtx40-v0.3.10-windows-x64"
LOCAL = Path(os.environ.get("VRAMSHIFT_COMFY_ROOT", Path.home() / "local-ai/image"))
RUNTIME = TF / "runtime"
SERVER = RUNTIME / "glimmer-b4db4eb/llama-server.exe"
TORCH = Path(os.environ.get("VRAMSHIFT_TORCH_PYTHON", LOCAL / ".venv/Scripts/python.exe"))
