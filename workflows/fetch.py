"""Opt-in, resumable download to a private model directory. Never overwrite existing models."""
import hashlib
import json
from pathlib import Path
import subprocess


def sha256(stream):
    h = hashlib.sha256()
    for chunk in iter(lambda: stream.read(4 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def fetch(folder, manifest_name="wan-models.json"):
    manifest = json.loads(Path(__file__).with_name(manifest_name).read_bytes())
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
            if path.stat().st_size != size or sha256(stream) != digest:
                raise ValueError(f"Size or SHA-256 mismatch. Inspect {path} before retrying.")
        if path != final:
            path.rename(final)
        print("Verified", name, flush=True)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--i2v", action="store_true", help="Wan 2.2 5B image-to-video weights")
    args = parser.parse_args()
    fetch(args.folder.resolve(), "i2v-models.json" if args.i2v else "wan-models.json")
