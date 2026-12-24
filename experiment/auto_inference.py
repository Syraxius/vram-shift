"""Compare identical requests with native CUDA and isolated automatic builds."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError

from auto_performance import environment, private_bytes, read_status
from auto_servers import request


def require_cuda_offload(log):
    # CPU-only backends can also report "offloaded N/N layers to GPU".
    if not re.search(r"\boffloaded ([1-9]\d*)/\1 layers to GPU\b", log):
        raise RuntimeError("Did not confirm full layer offload")
    sizes = re.findall(r"\bCUDA\d+\s+model buffer size\s*=\s*(\d+(?:\.\d+)?)\s+MiB\b", log)
    if not any(float(size) > 0 for size in sizes):
        raise RuntimeError("No CUDA model buffer found. Check the server's CUDA runtime and cuBLAS paths.")


def serve(cfg, env, folder, clients, *, threads=3, context=2048, extra=(), slots=1):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    log = folder / f"{len(clients)}.log"
    with log.open("wb") as stream:
        proc = subprocess.Popen([cfg.server, "-m", cfg.model, "--host", "127.0.0.1", "--port", str(port),
                                 "-c", str(context), "-ngl", "999", "-t", str(threads), "--parallel", str(slots),
                                 "--no-warmup", "-lv", "4", *extra],
                                env=env, stdout=stream, stderr=stream, stdin=subprocess.DEVNULL)
    clients.append((proc, url, log))
    end = time.monotonic() + 100
    while proc.poll() is None and time.monotonic() < end:
        try:
            if request(url + "/health")["status"] == "ok":
                require_cuda_offload(log.read_text(errors="replace"))
                return
        except URLError:
            pass
        time.sleep(.1)
    raise RuntimeError("Server did not start")


def run(cfg, folder):
    env, root = environment(cfg.library, folder)
    clients = []
    profile = hashlib.sha256(cfg.library.read_bytes()).hexdigest() if cfg.library else "native"
    samples = []

    def infer(who, number):
        start = time.perf_counter()
        body = request(clients[who][1] + "/completion", {
            "prompt": f"List the next twelve integers starting at {number}. Answer with digits only.",
            "temperature": 0, "seed": 17, "n_predict": 16, "ignore_eos": True, "cache_prompt": False,
            "return_tokens": True})
        ms = round(1000 * (time.perf_counter()-start), 3)
        if body["tokens_predicted"] != 16 or not body["content"] or len(body.get("tokens", [])) != 16:
            raise RuntimeError("Missing full 16-token reply")
        digest = hashlib.sha256(json.dumps([body["content"], body["tokens"]]).encode()).hexdigest()
        return dict(client=who, prompt=number, ms=ms, digest=digest)

    def turns():
        if not cfg.library:
            return []
        states = [read_status(root, p) for p, _, _ in clients]
        if any(len(state) < 3 for state in states):
            raise RuntimeError("Missing automatic sharing status for a CUDA server")
        return [int(state[2]) for state in states]

    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    details = {}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            contexts = [cfg.context, cfg.other_context or cfg.context]
            warmups, reference = [], []
            for i in range(2):
                options = argparse.Namespace(**vars(cfg))
                if i and cfg.other_model:
                    options.model = cfg.other_model
                serve(options, env, folder, clients, context=contexts[i])
                warmups.append(infer(i, 20+i))
                if cfg.reference_only:
                    # Verify each server's identical prompt history using
                    # native CUDA. No cross-process timing is meaningful here.
                    reference.extend(infer(i, 10+2*k+i) for k in range(cfg.prime))
                    for first in (31, 51):
                        reference.extend(infer(i, first+2*k+i) for k in range(cfg.pairs))
                    stop(clients[i][0])
            if cfg.reference_only:
                return dict(library=profile, contexts=contexts, mixed=bool(cfg.other_model),
                            warmups=warmups, independent=reference)
            if cfg.context != 2048 or cfg.other_context or cfg.other_model:
                details.update(contexts=contexts, mixed=bool(cfg.other_model), warmups=warmups)
                if cfg.library and sys.platform == "win32":
                    first = clients[0][0]
                    if read_status(root, first)[0] != "parked":
                        raise RuntimeError("First server was not parked at memory sample")
                    details["parked_commit"] = private_bytes(int(first._handle))
            initial = turns()
            prime = []
            for i in range(cfg.prime * 2):
                prime.append(infer(i % 2, 10+i))
            before = turns()
            for scenario in ("alternating", "simultaneous"):
                for pair in range(cfg.pairs):
                    number = 31 + 2*pair + (20 if scenario == "simultaneous" else 0)
                    start = time.perf_counter()
                    if scenario == "alternating":
                        rows = [infer(i, number+i) for i in range(2)]
                    else:
                        futures = [pool.submit(infer, i, number+i) for i in range(2)]
                        rows = [future.result() for future in futures]
                    samples.append(dict(scenario=scenario, elapsed_ms=round(1000*(time.perf_counter()-start), 3),
                                        replies=rows))
            after = turns()
            if any(p.poll() is not None for p, _, _ in clients):
                raise RuntimeError("A server exited")
            if cfg.library and after in ([2, 1], [2, 2]) and initial == [1, 1]:
                states = [read_status(root, p)[0] for p, _, _ in clients]
                if states != ["active", "active"]:
                    raise RuntimeError(f"Missing simultaneous residency {states}")
                details["resident"] = states
            elif cfg.library and (len(after) != 2 or any(b-a < min(2, cfg.pairs) for a, b in zip(initial, after))):
                raise RuntimeError(f"Missing real handoffs {before} -> {after}")
        return dict(library=profile, initial=initial, prime=prime, before=before, final=after, samples=samples, **details)
    except Exception:
        for _, _, log in clients:
            print([line[-130:] for line in log.read_text(errors="replace").splitlines() if "offload" in line][-4:], file=sys.stderr)
            print(log.read_text(errors="replace")[-1100:], file=sys.stderr)
        raise
    finally:
        for p, _, _ in reversed(clients):
            stop(p)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--native", action="store_true")
    group.add_argument("--library", type=lambda x: Path(x).resolve(strict=True))
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--context", type=int, default=2048)
    parser.add_argument("--other-context", type=int)
    parser.add_argument("--other-model", type=Path)
    parser.add_argument("--reference-only", action="store_true",
                        help="Check outputs with one native CUDA process at a time")
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--prime", type=int, choices=range(5), default=0)
    args = parser.parse_args()
    if args.reference_only and not args.native:
        parser.error("--reference-only requires --native")
    if args.context <= 0 or (args.other_context is not None and args.other_context <= 0):
        parser.error("Expected a positive context size")
    if args.pairs < 1:
        parser.error("Expected at least one pair")
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(args, Path(tmp))))
