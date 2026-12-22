"""Time a PyTorch matvec after restoring immutable weights on one idle GPU."""
import argparse
from contextlib import ExitStack
import ctypes as c
import hashlib
import json
from pathlib import Path
from statistics import median
from time import perf_counter_ns

if __package__:
    from .host_residency import Cuda, DEVICE, HOST_NUMA
else:
    from host_residency import Cuda, DEVICE, HOST_NUMA


HALF = 128 << 20
COLUMNS = 2048
ROWS = HALF // (4 * COLUMNS)
# Fraction of the second half read, and number of consecutive matvecs.
CASES = ((0, 1), (1, 1), (4, 1), (8, 1), (1, 4), (8, 4))


class Matrix:
    def __init__(self, address):
        self.__cuda_array_interface__ = {
            "version": 3, "shape": (2 * ROWS, COLUMNS), "typestr": "<f4",
            "data": (address, False), "strides": None,
        }


def place(api, stack, i, host=None):
    tier = DEVICE if host is None else HOST_NUMA
    handle = host
    if handle is None:
        handle = api.create(DEVICE)
        stack.callback(api.release, handle)
    api.map(i, handle, tier)
    stack.callback(api.unmap, i)


def schedule(pairs):
    # Reverse the policy order within each case on every other pair.
    for pair in range(pairs):
        for j in range(len(CASES)):
            case = (j + pair) % len(CASES)
            first = (pair + case) % 2
            for mixed in (first, 1 - first):
                yield pair, case, bool(mixed)


def digest(tensors):
    h = hashlib.sha256()
    for t in tensors:
        h.update(c.string_at(t.data_ptr(), t.numel() * t.element_size()))
    return h.hexdigest()


def run(torch, api, stack, pairs):
    rng = torch.Generator().manual_seed(319)
    # Small integers keep every dot product exactly representable in FP32.
    cpu = torch.empty((ROWS * 2, COLUMNS), pin_memory=True).random_(-8, 9, generator=rng)
    vectors = torch.empty((4, COLUMNS)).random_(-8, 9, generator=rng)
    reference = [torch.mv(cpu, v) for v in vectors]
    inputs = list(vectors.cuda().unbind())
    cold = api.create(HOST_NUMA)
    stack.callback(api.release, cold)
    # Create one ordinary tensor while fully device-backed. Hold it and its
    # virtual addresses across all turns. No PyTorch work during remapping.
    with ExitStack() as start:
        place(api, start, 0)
        place(api, start, 1)
        matrix = torch.as_tensor(Matrix(api.base.value), device="cuda:0")
        if matrix.data_ptr() != api.base.value or not matrix.is_contiguous():
            raise RuntimeError("PyTorch did not retain the original pointer")
        matrix.copy_(cpu)
        place(api, start, 2, cold)
        api.copy(2, 1)

    def trial(case, mixed):
        eighths, count = CASES[case]
        n = ROWS + (ROWS * eighths // 8)
        outputs = [torch.full((n,), float("nan"), device="cuda") for _ in range(count)]
        wanted = [v[:n] for v in reference[:count]]
        api.drain()
        with ExitStack() as turn:
            begin = perf_counter_ns()
            place(api, turn, 0)
            place(api, turn, 1, cold if mixed else None)
            # Each control uses the same pinned source. Only the length differs.
            end = ROWS if mixed else 2 * ROWS
            matrix[:end].copy_(cpu[:end], non_blocking=True)
            api.drain()
            ready = perf_counter_ns()
            for out, vec in zip(outputs, inputs):
                torch.mv(matrix[:n], vec, out=out)
            api.drain()
            done = perf_counter_ns()
            actual = [out.cpu() for out in outputs]
            if any(not torch.equal(x, y) for x, y in zip(actual, wanted)):
                raise RuntimeError(f"output mismatch, case={case}, mixed={mixed}")
            if matrix.data_ptr() != api.base.value:
                raise RuntimeError("matrix address changed")
        return (ready - begin) // 1000, (done - begin) // 1000, digest(actual)

    results = []
    for index, (eighths, count) in enumerate(CASES):
        _, _, expected = trial(index, False)
        if trial(index, True)[2] != expected:
            raise RuntimeError("warmup mismatch")
        results.append({"remote_mib_per_mv": eighths * 16, "matvecs": count, "sha256": expected,
                        "full_us": [], "mixed_us": []})
    for pair, case, mixed in schedule(pairs):
        restore, total, sha = trial(case, mixed)
        if sha != results[case]["sha256"]:
            raise RuntimeError(f"unstable output in pair {pair}")
        results[case]["mixed_us" if mixed else "full_us"].append([restore, total])
    return {**api.device(), "torch": str(torch.__version__), "torch_cuda": torch.version.cuda,
            "half_bytes": HALF, "columns": COLUMNS, "pairs": pairs, "cases": results}


def summary(records):
    """Pool paired trials from both fresh processes per access pattern."""
    for index, (eighths, count) in enumerate(CASES):
        rows = [run["cases"][index] for run in records]
        if any((row["remote_mib_per_mv"], row["matvecs"]) != (16 * eighths, count)
               or row["sha256"] != rows[0]["sha256"] for row in rows):
            raise ValueError("inconsistent workloads")
        full, mixed = [[t[1] for row in rows for t in row[key]] for key in ("full_us", "mixed_us")]
        wins = sum(y < x for x, y in zip(full, mixed, strict=True))
        yield 16 * eighths, count, median(full), median(mixed), wins, len(full)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--replay", action="store_true", help="summarize the archived samples without CUDA")
    parser.add_argument("--pairs", type=int, choices=(2, 8, 16), default=8)
    args = parser.parse_args()
    if args.run:
        import torch
        torch.set_num_threads(1)
        torch.cuda.set_device(0)
        with ExitStack() as resources:
            result = run(torch, Cuda(resources, HALF), resources, args.pairs)
        print(json.dumps(result))
    elif args.replay:
        archive = Path(__file__).resolve().parents[1] / "evidence/windows-host-matvec.json"
        runs = json.loads(archive.read_bytes())["matvec_runs"]
        print("RAM MiB/pass | passes | full ms | mixed ms | mixed wins")
        for mib, count, full, mixed, wins, pairs in summary(runs):
            print(f"{mib:12} | {count:6} | {full/1000:7.3f} | {mixed/1000:8.3f} | {wins}/{pairs}")
    else:
        parser.print_help()
