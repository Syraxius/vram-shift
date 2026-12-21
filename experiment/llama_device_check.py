"""Native Windows diagnostic. Only launches fresh --list-devices processes."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess

TOOL = Path(__file__).resolve().parents[1] / "build/nvsb-test.dll"
MIB = 1024 * 1024
CAP = 4096


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(2**20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_devices(server, base_env, managed):
    env = base_env.copy()
    if managed:
        env.update(CUDA_INJECTION64_PATH=str(TOOL), NVSB_TEST="devices")
    result = subprocess.run([str(server), "--list-devices"], cwd=server.parent,
                            env=env, stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, timeout=20, check=True)
    output = result.stdout + result.stderr
    device = re.search(r"CUDA0: (.+?) \((\d+) MiB, (\d+) MiB free\)", output)
    require(device is not None, "No CUDA0 device. Check --cuda-bin.\n" + output)
    gpu, total, free = device[1], int(device[2]), int(device[3])
    print(f"{'managed' if managed else 'normal'} {gpu} | {total} MiB total | {free} MiB free")
    trace = re.findall(r"nvsb devices (\d+) (\d+) (\d+)", result.stderr)
    if managed:
        require(trace and free == CAP, "device diagnostic missed the CUDA call")
        actual, shown, capacity = map(int, trace[-1])
        require(actual > CAP * MIB and shown == CAP * MIB and capacity // MIB == total,
                "expected a reduced memory estimate with unchanged capacity")
        print(f"Driver returned {actual / MIB:.1f} MiB free inside the managed process")
    else:
        require(not trace and free > CAP, "need an unmodified baseline above the test cap")
    return gpu, total


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("server", type=Path, help="path to llama-server.exe")
    parser.add_argument("--cuda-bin", type=Path, help="directory containing the cuBLAS DLLs")
    args = parser.parse_args()
    require(os.name == "nt" and TOOL.is_file(), "Build the test tool and use Windows Python")
    server = args.server.resolve(strict=True)
    require(server.name.lower() == "llama-server.exe", "expected llama-server.exe")
    env = os.environ.copy()
    require("CUDA_INJECTION64_PATH" not in env and "NVSB_TEST" not in env,
            "refusing to override an existing CUDA tool")
    if args.cuda_bin:
        env["PATH"] = str(args.cuda_bin.resolve(strict=True)) + os.pathsep + env["PATH"]
    files = [server, server.with_name("ggml-cuda.dll")]
    before = [fingerprint(path) for path in files if path.exists()]
    baseline = read_devices(server, env, False)
    changed = read_devices(server, env, True)
    restored = read_devices(server, env, False)
    require(baseline == changed == restored, "device or total capacity changed")
    require(before == [fingerprint(path) for path in files if path.exists()],
            "llama.cpp files changed during the check")
    print("PASS process-local CUDA memory query | unchanged files | normal view restored")


if __name__ == "__main__":
    main()
