"""Build a Windows ZIP with portable member paths and verify the staged bytes."""
import hashlib
import json
from pathlib import Path
import sys
import zipfile

stage, archive = map(Path, sys.argv[1:])
manifest = json.loads((stage / "manifest.json").read_bytes())
files = manifest["files"]
members = sorted([*files, "manifest.json", "Setup.exe"])
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
    for name in members:
        output.write(stage / name, name)
with zipfile.ZipFile(archive) as check:
    if check.namelist() != members or check.testzip() is not None:
        raise ValueError("Archive inventory mismatch")
    for name, digest in files.items():
        if hashlib.sha256(check.read(name)).hexdigest() != digest:
            raise ValueError("Archive differs from the staged kit")
