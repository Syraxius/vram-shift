"""Run native and two isolated Linux gates in both orders on an idle GPU."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from auto_performance import environment


def run(binary, lib):
    with tempfile.TemporaryDirectory() as folder:
        env, _ = environment(lib, Path(folder))
        raw = subprocess.check_output([binary], env=env, text=True, timeout=45)
    samples = list(map(json.loads, raw.splitlines()))
    if len(samples) != 5 or any(r["increments"] != 20000 for r in samples):
        raise RuntimeError("Incomplete CUDA dispatch trial")
    return dict(library=hashlib.sha256(lib.read_bytes()).hexdigest() if lib else "native",
                samples=samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    cfg = parser.parse_args()
    old, new = cfg.before.resolve(strict=True), cfg.after.resolve(strict=True)
    if old == new or old.name != "libcuda.so.1" or new.name != old.name:
        parser.error("provide two separate libcuda.so.1 files")
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "dispatch"
        subprocess.run(["cc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror",
                        Path(__file__).with_suffix(".c"), "-ldl", "-pthread", "-o", binary], check=True)
        for library in (None, old, new, new, old, None):
            print(json.dumps(run(binary, library)), flush=True)
