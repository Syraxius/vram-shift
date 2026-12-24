"""Run a single existing model in an isolated, disposable llama.cpp process."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from auto_inference import serve
from auto_performance import environment, read_status
from oversize_probe import measure, requests_for


def run(cfg, folder):
    env, root = environment(cfg.library, folder)
    if "LLAMA_API_KEY" in os.environ:
        raise RuntimeError("Use an isolated test shell without an API key")
    options = ["--cache-ram", "0"]
    if cfg.cpu_experts is not None:
        options.extend(["--n-cpu-moe", str(cfg.cpu_experts)])
    if cfg.fit:
        options.append("--moe-cache-fit")
    library = hashlib.sha256(cfg.library.read_bytes()).hexdigest() if cfg.library else "native"
    inputs = requests_for(cfg.suite)
    clients = []
    try:
        start = time.perf_counter()
        serve(cfg, env, folder, clients, threads=cfg.threads, context=cfg.context, extra=options)
        ready = round(1000 * (time.perf_counter() - start), 2)
        process, url, log = clients[0]
        port = int(url.split(":")[-1])
        warmup = measure(port, "Write a list of five ways to sort and label photos.\n1. ", 32)
        samples = []
        for prompt, count in inputs:
            sample = measure(port, prompt, count)
            if cfg.library:
                status = read_status(root, process)
                if len(status) != 5 or status[0] != "active" or int(status[2]) != 1:
                    raise RuntimeError(f"Expected one active grant, got {status[:4]}")
            samples.append(dict(sample, count=count, prompt=hashlib.sha256(prompt.encode()).hexdigest()))
        return dict(library=library, fit=cfg.fit, suite=cfg.suite, threads=cfg.threads, context=cfg.context,
                    cpu_experts=cfg.cpu_experts, ready_ms=ready, warmup=warmup, samples=samples)
    except Exception:
        for _, _, log in clients:
            print(log.read_text(errors="replace")[-900:], file=sys.stderr)
        raise
    finally:
        for process, _, _ in clients:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--native", action="store_true")
    group.add_argument("--library", type=lambda x: Path(x).resolve(strict=True))
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--context", type=int, default=4096)
    parser.add_argument("--cpu-experts", type=int)
    parser.add_argument("--fit", action="store_true", help="Test the engine's expert cache fitter")
    parser.add_argument("--suite", choices=["original", "validation", "short", "mixed"], default="short")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        print(json.dumps(run(args, Path(temp))))
