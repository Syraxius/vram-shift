# Experiment 22 · When does access from RAM save time?

On this Windows RTX 4090, leaving 128 MiB of immutable weights in RAM saved about 7 ms when the next PyTorch operation skipped those weights. Reading all of them four times cost an extra 48 ms. **Reuse matters as much as the size of the allocation.** The practical candidate is a block that sees little use before the next handoff.

[Timing samples and output hashes](../../evidence/windows-host-matvec.json) · [PyTorch fixture](../../experiment/host_matvec.py) · [Correctness and rollback](21-host-residency.md) · [CPU replay tests](../../tests/test_host_matvec.py)

## PyTorch with one fixed CUDA pointer

Both paths restore the first 128 MiB of a 256 MiB matrix. Full restoration also copies the second half into VRAM. Mixed placement maps the second half directly to pinned system RAM. The PyTorch tensor keeps its original data pointer. Each matrix-vector product reads all of the first half plus the specified part of the second half.

Times are medians over 32 paired samples per case. They include creating and mapping device backing, setting and checking permissions and location, uploading, running all products and synchronizing. A win means lower total time in the same pair.

| Second half read per product | Products | Full restore | Mixed placement | Mixed wins |
| ---: | ---: | ---: | ---: | ---: |
| 0 MiB | 1 | 16.73 ms | 9.59 ms | 32/32 |
| 16 MiB | 1 | 16.70 ms | 11.40 ms | 32/32 |
| 64 MiB | 1 | 16.78 ms | 16.49 ms | 23/32 |
| 128 MiB | 1 | 16.84 ms | 23.59 ms | 0/32 |
| 16 MiB | 4 | 17.18 ms | 16.98 ms | 21/32 |
| 128 MiB | 4 | 17.72 ms | 66.08 ms | 0/32 |

The two cases with 64 MiB of cumulative remote reads were close. Treat that crossover as specific to this card and access pattern. A production policy should consider expected reads **until the next handoff**, keep heavily reused weights in VRAM and default to full restoration when reuse is uncertain.

**Scope.** This experiment isolates the cost of resuming with data already parked. Both methods have a pinned CPU source. For repeatability, a separate 128 MiB host mapping holds a copy of the second half for the mixed path. Creating it, parking, teardown, result validation and model startup are outside the measured interval. This test makes no claim about total RAM savings. The workload uses contiguous reads and a known read range. It does not measure automatic selection, concurrent requests, dirty data, or an LLM's token latency.

## Separate check with Glimmer and ComfyUI

The existing Windows package ran Muse Glimmer 1.5 30B with a 131,072-token context and ComfyUI 0.49.0 with the [Qwen Image workflow](../../workflows/qwen.json). **The package did not use the PyTorch experiment.** In each interrupted run the client asked the same short question at steps 2, 4 and 6. The reference queued replies until the render finished.

| Run order | Replies completed during render | Median time to first token | Whole job |
| --- | ---: | ---: | ---: |
| Sequential reference | 0/3 | 5.875 s | 26.235 s |
| Conservative | 3/3 | 3.781 s | 36.109 s |
| Performance | 3/3 | 1.687 s | 25.656 s |

Each row is **one run**. The medians describe three requests within that run. First-token time starts at submission, so the reference includes waiting for the render. All images and replies matched the reference hashes. Both workers kept their identities throughout each run. The harness confirmed cleanup after all three runs. These checks establish local functionality. See the [repeated comparison](19-unified-memory.md) for earlier package timings.

## Reproduction and failure history

Windows 11 build 26300, NVIDIA driver 621.47, GeForce RTX 4090, CUDA Driver API 13.5, Python 3.12.10 and PyTorch 2.11.0+cu128 on 2026-12-22. The benchmark was added on top of `12ea78c`. The evidence includes digests for the Windows controller, hook, policy and local llama.cpp server. The two application modes used the same kit, models, workflow and arguments.

Run the first command twice in fresh processes on an idle device 0. The second command replays the archived comparison without importing PyTorch or starting CUDA.

```powershell
python -B experiment/host_matvec.py --run --pairs 16
python -B experiment/host_matvec.py --replay
```

Each process warms both modes for all six cases, then alternates which goes first in each pair and rotates the case order. A separate two-pair pilot is excluded. Every measured output matched a CPU calculation exactly. The generated FP32 operands contain small integers so all dot products are exactly representable. Each stored timing pair gives microseconds through restore and microseconds through the last synchronized product, measured from the same start.

For the separate application check, use the developer [stack fixture](../../experiment/compare_stack.py) with the local paths in [the fixture catalog](../../tray/default-apps.json), a disposable catalog and an idle GPU. Run `--mode sequential --steps 2 4 6` first. Use that report for both `--mode interrupt --steps 2 4 6 --reference PATH` trials. The last trial adds `--transfer split,zero,gpu-check,delta,overlap,stream`.

The first packaged synthetic trial failed when Windows temporarily denied access to an atomically replaced command marker. The [test harness](../../experiment/adaptive_smoke.py) now retries that read up to five times with 20 ms intervals. Persistent errors still fail the trial. After the fix, ordinary handoffs, a 64 MiB mapped host buffer, joint admission and changed-tile checks all passed. The original 4 MiB mixed-write exercise also reproduced the [earlier result](21-host-residency.md).
