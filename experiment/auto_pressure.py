"""Windows lab. Run one private inference server under bounded external CUDA pressure.

Use on an idle, single-card machine with an existing model. Start in a test
shell without automatic injection. The helper process owns only its own buffer.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from auto_solo import run
from pressure_driver import pressure


def collect(log, manual):
    headers = re.findall(r"^VRAMSHIFT_HEADROOM (\d+) (\d+) (\d+)$", log, re.M)
    sizes = re.findall(r"same as: --moe-cache-mib (\d+)\b", log)
    if len(headers) > 1 or len(sizes) != int(manual is None):
        raise ValueError("Ambiguous cache size or hardware sample")
    if manual is not None and "CUDA0 MoE cache size" not in log:
        raise ValueError("Missing active cache")
    sample = None
    if headers:
        driver, free, capacity = map(int, headers[0])
        if not 0 < free <= capacity or not 0 < driver <= capacity:
            raise ValueError("Invalid pressure sample")
        sample = dict(driver=driver, free=free, capacity=capacity)
    return dict(headroom=sample, cache_mib=manual or int(sizes[0]))


def trial(args):
    extra = []
    if args.cache_mib is not None:
        # The fitter selects these together on this build. Match all of them.
        extra = ["--moe-cache-mib", str(args.cache_mib), "--moe-cache-cpu-share", "0.00",
                 "-lm", "none", "-tb", "4", "-ub", "4096", "-b", "4096"]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        result = run(args, folder, extra)
        result.update(collect((folder / "0.log").read_text(errors="replace"), args.cache_mib))
        return result


def benchmark(mib):
    with tempfile.TemporaryFile() as output:
        child = None
        try:
            with pressure(mib) as touch:
                start = time.monotonic()
                cmd = [sys.executable, "-B", __file__, "--trial", *sys.argv[1:]]
                child = subprocess.Popen(cmd, stdout=output)
                rounds = 0
                while child.poll() is None:
                    if touch:
                        if time.monotonic() - start >= 52:
                            raise TimeoutError("Pressure limit reached. Discard this trial.")
                        rounds += 1
                        touch(rounds & 255)
                    time.sleep(.1)
                if child.returncode:
                    raise RuntimeError(f"Trial exited with code {child.returncode}")
        finally:
            # Release pressure first. The trial retires its server on exit.
            if child is not None:
                child.wait()
        output.seek(0)
        return dict(json.load(output), background_mib=mib, refreshes=rounds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--native", action="store_true")
    group.add_argument("--library", type=lambda x: Path(x).resolve(strict=True))
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--pressure-mib", type=int, required=True)
    parser.add_argument("--cache-mib", type=int, help="Replay an observed setting directly")
    parser.add_argument("--suite", choices=("original", "validation"), required=True)
    parser.add_argument("--trial", action="store_true", help=argparse.SUPPRESS)
    parser.set_defaults(threads=4, context=4096, cpu_experts=19, fixed_input=False)
    cfg = parser.parse_args()
    if os.name != "nt":
        parser.error("The cache sizing trial uses a Windows server build")
    if cfg.cache_mib is not None and (not cfg.native or cfg.cache_mib <= 0):
        parser.error("Use a positive --cache-mib with --native")
    cfg.fit = cfg.cache_mib is None
    print(json.dumps(trial(cfg) if cfg.trial else benchmark(cfg.pressure_mib)))
