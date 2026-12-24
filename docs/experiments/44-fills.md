# Experiment 44 · Verify reconstructed zeros on the GPU

A 2 MiB tile of zeros can be restored with a CUDA fill. The [previous worker](40-sparse.md) then brought all 2 MiB back to the host for verification. The new Windows worker checks the same bytes on the GPU and reads **128 bytes of results per empty tile**. Each 32-bit result covers a separate 64 KiB segment. This reduces the verification payload by 16,384× for that tile. It says nothing about the cost of copying the rest of the model.

## Two live inference servers

On a Windows RTX 4090 we repeated the [earlier workload](40-sparse.md#reproduction) in both orders, with freshly launched servers. We used the same llama.cpp build, existing models and request histories. Each answer has 16 greedy tokens. Each timing is the mean of two launches. All 70 responses from the mixed-model trials matched the independent native references, counting warmups and references themselves.

| Qwen3 4B at 32K and Muse Glimmer 1.5 30B at 131K | Previous worker | GPU verification |
| --- | ---: | ---: |
| Six alternating requests | 14.39 s | 13.69 s |
| Three simultaneous pairs | 7.22 s | 6.88 s |
| All 12 timed replies | 21.61 s | **20.57 s** |

Both runs with GPU verification were faster than both earlier-worker runs. The mean time fell **4.8%**. The grant counts ended at six and five in every managed run. The [native control](../../evidence/auto-grid-mixed-4090.jsonl) ran each model on its own to verify output. It supplies no concurrent timing.

### Two copies of Qwen3 4B with 32K contexts

Here the two servers fit together. The [first four alternating requests](../../evidence/auto-grid-pair-4090.jsonl) took **4.05 s → 3.10 s**, a 23.5% reduction during the handoffs required for the worker to learn the pair's memory use. Direct CUDA needed 0.31 s for those requests. Once resident, the new worker took 1.03 s for the following 12 requests, close to direct CUDA at 1.05 s. One previous-worker trial needed two extra grants per client during those 12 requests. Its 4.94 s and the other trial's 1.18 s are both recorded. We cannot attribute that variation to the new check.

The [scan-only pilot](../../evidence/auto-grid-pilot-4090.jsonl) took 4.00 s versus 3.90 s for the first four requests. One later phase needed three extra grants per client. We kept this comparison separate because a faster scan alone did not make these replies faster. All 216 replies in the pilot and final Qwen pair comparisons matched, including the native controls and warmups.

## When the allocations exceed VRAM

Two ordinary CUDA processes each held 12,544 MiB, for 24.5 GiB combined. Each inverted its own data on every turn. With [alternating empty regions](../../evidence/auto-grid-sparse-4090.jsonl), four switches took **9.02 s → 8.08 s** on average. Each launch verified all 26,306,674,688 bytes. The number of grants was four per process.

In the [mostly dense control](../../evidence/auto-grid-dense-4090.jsonl) with the same sizes and order, four switches took **11.86 s → 12.41 s**. The median individual switch went from 2.88 to 2.92 s. One 3.63 s switch accounted for much of the difference. This control has a few empty tiles because the fill byte cycles through all 256 values. These runs motivated a separate admission check for the extra fill pass.

### Follow-up with a cutoff

The current worker requires one empty 2 MiB tile per 128 MiB of total live data before starting a separate fill pass. It uses the existing per-slot fill and host readback for smaller proportions. This cutoff is a heuristic. The [proof](../../VRAMShift/TransferProofs.lean) covers rounding and bounds, including the exact threshold. Adding dense bytes cannot qualify an ineligible restore.

We reversed the launch order to new, old, old, new, comparing the cutoff build (hash starting with `c375bca0`) against `19d4372`. The [dense case](../../evidence/auto-cutoff-dense-4090.jsonl) averaged 12.04 s on the earlier build and 11.88 s with the cutoff, within 1.3%. The [sparse case](../../evidence/auto-cutoff-sparse-4090.jsonl) averaged **9.30 s → 7.94 s**. The small sample cannot isolate the contribution of the threshold. Both sparse comparisons qualified for the same separate verification pass.

We checked [both model histories](../../evidence/auto-cutoff-models-4090.jsonl) again with this build. All 32 responses matched the same direct references. The mixed workload took 19.98 s. The Qwen pair took 3.13 s for priming, then needed three more grants per client during the following 12 requests. Those requests took 5.52 s. This is the second occurrence of extra handoffs on a candidate and also happened on the old worker.

## How the work is divided

On save, the GPU divides each eligible tile's 512 rows among one to 32 blocks. With eight tiles, 32 blocks share each tile. At 128 tiles or more we keep one block per tile. A tile qualifies for a zero fill only when every block has positively identified all its rows as zero.

On restore, adjacent empty tiles share one fill. A separate kernel reads the reconstructed bytes with a different layout, combining every word of each contiguous 64 KiB segment using bitwise OR. One set bit makes the result nonzero. The host expects a unique positive tag for every segment after the stream fence. Missing or incorrect results trigger a full ordinary readback path. Partial tiles and nonzero data keep their existing byte comparisons. The worker borrows one idle staging buffer before the parallel transfer workers start. It allocates no additional GPU scratch space. Both checks run only during handoffs.

The [Lean proofs](../../VRAMShift/TransferProofs.lean) cover slice coverage, tag bounds, bitwise OR, acceptance of a complete zero range and rejection of incomplete results. The [verification notes](../verification.md#sparse-snapshots-in-automatic-windows-sharing) give the assumptions and fault tests.

## Hardware checks

| Median synchronized scan | Previous | Split scan |
| --- | ---: | ---: |
| [RTX 4090 on Windows](../../evidence/auto-grid-scan-4090.json), empty 16 MiB | 87.57 µs | 16.80 µs |
| Same, dense 16 MiB | 12.07 µs | 12.23 µs |
| Same, empty 64 MiB | 92.30 µs | 28.74 µs |
| Same, dense 64 MiB | 13.65 µs | 16.08 µs |
| [RTX 4070 Laptop on Linux](../../evidence/auto-grid-scan-4070.json), empty 16 MiB | 86.00 µs | 19.11 µs |
| Same, dense 16 MiB | 6.00 µs | 6.79 µs |

Each sample is the wall time per scan over ten launches including flag clearing and synchronization. We alternated the launch order, discarded two warmup samples and took the median of the next ten. Large regions showed little difference. On the laptop, even the 64 MiB empty scan changed by less than 1%. The Linux numbers cover the same PTX running in isolation. Linux automatic sharing leaves storage to the driver. Its optional [custom storage](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CHECKPOINT.html) path needs a newer API than the laptop's CUDA 13.2 driver exposes.

On each GPU the [kernel test](../../experiment/auto_zero_test.py) checked 38,816 save votes and 67,584 restore results. It detected a single set bit at all 65,536 possible byte offsets within a segment. The [Windows scenarios](../../evidence/auto-grid-pressure-4090.jsonl) checked simultaneous growth, a third client, early exit, continuing churn, recovery and shared residency with 101 MiB per client and alternating empty regions.

A [separate disposable build](../../evidence/auto-grid-damage-4090.json) wrote a nonzero byte at the end of every filled run before checking it. Each of four restores detected an absent tag and used the ordinary path. The final 202 MiB comparison passed. To reproduce in a private test copy, enqueue a one-byte fill of 0x40 at the run's final address on the same stream immediately after the zero fill in [auto_fill.h](../../experiment/auto_fill.h). Record the first failing tag and expected tag count, and fail the test if a corrupted mapping passes. Use the 101 MiB sparse case with three request pairs.

## Reproduction

24 December 2026. Windows build 26300 on a GeForce RTX 4090 24 GiB, driver 621.47, i9-14900KF and 128 GiB RAM. Linux Mint 22.3 on a GeForce RTX 4070 Laptop 8 GiB, driver 595.112.07. Use a clean shell on an idle GPU. Compare the automatic worker from `19d4372` with the implementation in this experiment, based on `2363d3b`. The worker hashes start with `049de267` and `e906a9ef`. The scan-only pilot was `2cbe24c6`. Use `bash experiment/build_windows_tool.sh --inference` to build. Keep both DLLs separate from installed applications.

For the capacity test run `python -B experiment/auto_performance.py --library WORKER.dll --clients 2 --mib 12544 --pairs 2 --sparse` with the old, new, new and old builds. Repeat without `--sparse`. For the 101 MiB cases use `--pairs 3 --sparse` with each scenario in the recording.

Follow [experiment 40](40-sparse.md#reproduction) with those two DLLs. Test scans with `python -B experiment/auto_zero_test.py --previous prior.h`, where `prior.h` is the unmodified `experiment/auto_zero.h` at `2363d3b`. The GPU tests require existing local CUDA installations. Replay the recorded controls, token and text hashes, vote counts, timings and extra grants offline with `python3 tools/replay_automatic.py`.

[Experiment 45](45-polling.md) reproduces a separate cause of extra grants on Windows and Linux when two scheduler polls overlap.
