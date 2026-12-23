"""Hash the exact staged runtime, independent of build paths."""
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
files = {file.relative_to(root).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
         for file in sorted(root.rglob("*")) if file.is_file() and file.name != "manifest.json"}
(root / "manifest.json").write_text(json.dumps(
    dict(schema=1, controller="rust-v1", version="0.1.0-alpha.4", revision=sys.argv[2], files=files), indent=2) + "\n", encoding="utf8")
