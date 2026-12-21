"""Opt-in, resumable download to a private model directory. Never overwrite existing models."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def fetch(folder):
    manifest = json.loads(Path(__file__).with_name("wan-models.json").read_bytes())
    for name, size, digest in manifest["files"]:
        final = folder / name
        final.parent.mkdir(parents=True, exist_ok=True)
        path = final if final.exists() else final.with_suffix(".part")
        if path != final and (not path.exists() or path.stat().st_size < size):
            print("Downloading", name, flush=True)
            url = f"https://huggingface.co/{manifest['repo']}/resolve/{manifest['revision']}/split_files/{name}"
            subprocess.run(["curl", "-q", "--proto", "=https", "-fsSL", "-C", "-", "--retry", "4",
                            "--speed-time", "90", "--speed-limit", "1024", "-o", str(path), url], check=True)
        with path.open("rb") as stream:
            if path.stat().st_size != size or hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Size or SHA-256 mismatch. Inspect {path} before retrying.")
        if path != final:
            path.rename(final)
        print("Verified", name, flush=True)


if __name__ == "__main__":
    fetch(Path(sys.argv[1]).resolve())
