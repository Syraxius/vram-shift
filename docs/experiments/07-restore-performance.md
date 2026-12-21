# Experiment 07 · Faster restores on demand

On a Windows RTX 4090 with driver 621.47 we reduced the median time to **restore and check 16 GiB from 8.81 s to 2.60 s**. Allowing the complete snapshot to stay pinned reduced it to **1.87 s**. The broker still waits for demand. No workload prediction or early GPU reservation is involved.

## Where the time went

The serial control spent a median 1.88 s mapping and uploading the 16 GiB snapshot in an independent one-way test. Its subsequent synchronous 1 MiB readbacks and comparisons took 7.38 s. Those measurements come from a separate pass. They explain why optimizing only the upload would leave most of the delay in place.

The [Windows interposer](../../experiment/live_windows.c) maps all tracked blocks before starting a copy. Pressure during mapping unmaps the partial result, retains the snapshots and leaves the gate closed for a retry. The [transfer code](../../experiment/transfer.h) then assigns successive 4 MiB chunks to four nonblocking CUDA streams. Each stream orders its own upload before its readback. The CPU waits for that stream and compares the entire slice before it reuses either buffer. The comparator uses SSE2 and handles the remaining bytes exactly.

For at least 16 MiB of tracked data, the control thread and three Windows thread-pool callbacks can run those streams in parallel. Each callback binds the worker context. Smaller restores and worker creation failures use one CPU thread with four streams. The control thread waits for all workers and synchronizes CUDA before reporting success. Only the broker can then open the submission gate. A comparison failure still terminates the affected experimental worker.

## Measured effect

Warm medians in seconds from [35 measured cycles](../../evidence/restore-4090.jsonl). Every cycle saves the live contents to host RAM, unmaps the device backing, maps new backing at the same addresses, uploads the data, reads it all back and checks every byte. The park column includes save and unmap. Cycle times use paired samples, so their median can differ from the sum of two column medians.

| 16,384 MiB across 10 allocations, three runs each | Park | Restore with check | Cycle | Restore speedup |
|---|---:|---:|---:|---:|
| Serial control, ordinary RAM | 1.57 | 8.81 | 10.20 | 1.00× |
| Four streams, one CPU thread, ordinary RAM | 1.51 | 4.85 | 6.36 | 1.81× |
| Four streams, one CPU thread, pinned snapshot | 0.70 | 2.77 | 3.53 | 3.18× |
| **Default**, four CPU threads, ordinary RAM | **1.48** | **2.60** | **4.14** | **3.38×** |
| Optional four CPU threads, pinned snapshot | 0.70 | 1.87 | 2.56 | 4.71× |

The control uses synchronous upload and 1 MiB readback with the runtime's byte comparison. All modes use the same map-first retry logic. This is a controlled comparison of transfer strategies. The serial control does not reproduce every instruction in the older interposer.

| Additional synthetic cases | Blocks | Trials | Park | Restore with check | Cycle |
|---|---:|---:|---:|---:|---:|
| 16,544 MiB, default | 341 | 3 | 1.63 | 2.67 | 4.27 |
| 16,544 MiB, pinned | 341 | 3 | 0.74 | 1.88 | 2.61 |
| 18,556 MiB, default | 15 | 3 | 1.79 | 2.92 | 4.71 |
| 18,884 MiB, default | 15 | 3 | 1.75 | 3.05 | 4.73 |
| 18,884 MiB, pinned | 15 | 8 | 0.81 | 2.11 | 2.95 |

The first two allocation counts approximate observed ComfyUI and Glimmer workloads. The benchmark creates synthetic data and distributes sizes nearly evenly, varying the tails. The largest case contains 19,801,296,674 requested bytes. The pinned restore median combines five cycles timed alone and three cycles interleaved with a separate one-way measurement. Individual results ranged from 2.05 to 2.22 s.

Timings exclude initial allocations, first touch, warm-up, application quiescence, broker messages and resumed inference. The first save can be much slower with ordinary RAM. Pinning shifts some of that cost to allocation. The cycle column describes a single snapshot going out and back. A live switch saves one worker and restores a different one.

## How this compares

[cuda-vmm-swap](https://github.com/bjivanovich/cuda-vmm-swap#verified-wake-times-ram--vram-across-quantizations) reports a 2.210–2.215 s wake for 19.8 GB model footprints on an RTX 3090. Its table describes a RAM-to-VRAM transfer. The closest measurement here is the independent map and upload pass. Across three 19.8 GB trials we measured **1.19 s pinned** and **1.96 s pageable**. This diagnostic times a synchronous upload per block, then verifies separately. The live path always waits for verification.

Different GPUs, drivers, data and workloads prevent a head-to-head conclusion. The next comparison should use identical models and hardware, measuring from a real request through the first correct output, including eviction and checking tail latency over repeated handoffs. The full Glimmer and ComfyUI workflow from [Experiment 06](06-interrupt-image.md) still needs that run with the new implementation.

## Memory choices

Each worker normally keeps its snapshots in ordinary RAM. The shared scratch pool within that worker pins 32 MiB, with 4 MiB each for upload and readback per stream. It is allocated on first restore and freed when the last tracked allocation is released. If the driver cannot allocate the pool due to memory pressure, the worker falls back to synchronous upload and a serial check.

An app can opt in to pinning complete snapshot allocations through the [tray editor](../../tray/README.md#restore-memory). Pinning keeps pages resident for the lifetime of the allocation even when another app owns the GPU. A block that exceeds the remaining allowance or encounters host allocation pressure uses ordinary RAM. The cap applies per process, in addition to scratch space. There is no global pinned-RAM admission controller. [NVIDIA's guidance on pinned memory](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/index.html#pinned-memory) describes the bandwidth benefit and the system cost of excessive pinning.

## Checks and reproduction

- [Lean](../../VRAMShift/Transfer.lean) proves chunk bounds, ring assignment, unique lane ownership, rejection of a failed comparison and per-block byte coverage given successful lane checks. The proof assumes the native comparison, CUDA synchronization and worker completion events are truthful.
- [CPU tests](../../tests/transfer_stub.c) delay transfers until synchronization, exercise partial rings and mixed host allocations, return invalid output pointers on allocation failure and corrupt the final byte. Run `./check.sh` for these tests, the Lean audit, the policy checks and the reporting tests.
- [Windows row tests](../../experiment/row_smoke.py) passed handoff, individual stops and restart with two 64 MiB PyTorch tensors. One row requested a 128 MiB pin allowance. A separate tensor fixture tested the Basalt lifetime manager.
- The [small llama.cpp and PyTorch fixture](../../experiment/live.py) passed both startup orders with five rounds and forced partial-remap failures. It verified 25 restores covering 1,416,395,776 bytes and checked tokens, tensor values, virtual addresses, memory budgets, CUDA Graph replay and priority interruption. Use `./check.sh --live --rounds 5 --test-pressure` in WSL and repeat with `--image-first`.

Print the medians with `python3 experiment/restore_metrics.py` or pass one or more JSONL paths. Build the isolated benchmark in WSL with Zig 0.14.1 and the CUDA headers using `bash experiment/build_restore.sh`. On an idle Windows GPU with sufficient free VRAM, RAM and commit headroom, run from the project root in PowerShell.

```powershell
foreach ($mode in 'serial','staged','direct','bounded','parallel') {
    & .\build\restore\bench.exe $mode 16384 10 4096 3 --cycles-only
    if ($LASTEXITCODE) { throw "Benchmark failed or skipped for $mode" }
}
& .\build\restore\bench.exe parallel 18884 15 4096 3
```

Arguments are mode, MiB, block count, chunk KiB and rounds. `staged` and `direct` use a single CPU thread with pageable and pinned snapshots respectively. `bounded` and `parallel` are their multithreaded counterparts. `vector` is a serial control with the SSE2 comparator. The two serial controls use 1 MiB verification buffers regardless of chunk size. Each invocation first forces pressure on the second mapping, rolls back and retries. The optional `--cycles-only` skips the extra one-way pass and records its fields as zero. The reporter excludes those zeros and separates different realized pin budgets and fallback modes.
