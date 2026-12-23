# Experiment 29 · Many allocations on one GPU

**192 buffers used one 2 MiB mapping instead of 192 separate mappings.** On this RTX 4090, a resident workload that repeatedly allocated, filled, replaced and freed small buffers took 2.09 ms with compact mode, 50.77 ms with ordinary VRAMShift and 3.02 ms with the native CUDA driver. A second run gave 2.15, 52.72 and 3.00 ms respectively. The result depends strongly on allocation size.

[Experiment 30](30-inference.md) tests the same worker during Qwen4 inference. It used 208 MiB less tracked GPU memory with little change in token throughput.

[Samples](../../evidence/compact-4090.json) · [Offline replay](../../tools/replay_compact.py) · [Placement proofs](../../VRAMShift/Compact.lean) · [CUDA fixture](../../experiment/compact_bench.c)

## When to try it

For a stopped shared row on **one Windows GPU**, add `VRAMSHIFT_TRANSFER=compact` to the [environment settings](../cli.md#optional-windows-transfers) in a development build and relaunch. For an existing transfer line, append `,compact` once. Keep the row's other settings unchanged. Remove the option and restart the row to undo it.

Try this for a process that makes many small, private, synchronous `cuMemAlloc` requests. A framework that already pools allocations might expose only large requests to the driver. Leave the option off if the application exports allocations, inspects driver allocation boundaries, uses stream-ordered frees or requires separate physical mappings. Sharing a mapping changes the boundaries visible to memory queries and can hide an out-of-bounds access from the driver. Use the ordinary path for debugging. Remote placement, host extension and GPU groups remain separate. No app was added to a default profile.

The worker gives each live request a disjoint 4 KiB-aligned region. Eligible requests are at most a quarter of one mapping, up to 512 KiB on this card. The mapping stays in its original context. A free waits for the context, releases the region and returns the mapping when the last region is gone. A new request can use a gap even with zero remaining device budget. A changed layout invalidates saved descriptors. The worker reserves backing for the full mapping but copies only through the last live byte. Gaps and alignment padding can increase bytes copied, especially for sparse pages.

Compact mode retains the existing verification setting. By itself it uses full readback. For one small, plain mapping, a cold restore can bypass staging setup. Larger restores can obtain the same bounded upload and readback space in one pinned allocation. If that fails under pressure, the worker tries individual slots and then its serial fallback. Early per-layer admission is disabled for packed pages. Caller-owned VMM handles keep their own mappings.

## Resident workload

Windows 10.0.26300, RTX 4090, driver 621.47, local development tree based on `d433ab5`, 23 December 2026. One primary context, no competing workload, two CPU cores allowed for the fixture. CUDA reported a 2 MiB minimum mapping granularity. Each column gives the median of ten trials in milliseconds. The second set used a new process. The original and compact columns use the same worker binary with packing off and on. Both use pageable snapshots here. Native calls the real CUDA driver directly.

| Request mix | Native | Original | Compact | Native repeat | Original repeat | Compact repeat |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 192 tiny, up to 4 KiB | 3.023 | 50.771 | **2.092** | 2.998 | 52.721 | **2.146** |
| 192 varied, up to 149 KiB | 5.050 | 52.111 | **4.528** | 5.196 | 56.318 | **5.106** |
| 180 small and 12 near 3 MiB | **7.279** | 57.648 | 7.566 | **7.896** | 54.978 | 8.506 |
| 14 near 3 MiB | **5.378** | 6.697 | 6.292 | **5.574** | 7.219 | 6.492 |

Compact mode beat the native time on 19 of 20 tiny trials and 11 of 20 varied trials. Native had the lowest median for both mixed and large buffers. Pinned backing costs more to create. For example, in the first large-only run, pinned original took 20.59 ms and pinned compact took 21.11 ms. The replay includes all pinned results. These are allocator timings. They do not predict tokens per second, render time or application compatibility.

## Two complete save and restore cycles

This separate run includes saving, unmapping, remapping, uploading and checking memory, once before fragmentation and once after. The native control has no handoff and is excluded from this table. The MiB columns count initial physical mapping spans charged by the worker, excluding CUDA context and driver overhead.

| Mix | Original MiB | Compact MiB | Original ms | Compact ms | Pinned original ms | Pinned compact ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiny | 384 | 2 | 148.98 | 5.78 | 150.37 | 5.37 |
| Varied | 384 | 16 | 171.33 | 35.02 | 170.08 | 37.23 |
| Mixed | 408 | 54 | 212.31 | 71.58 | 207.44 | 78.69 |
| Large | 56 | 56 | 72.93 | 72.55 | 81.12 | 79.50 |

One warmup precedes ten measured rounds. Within each mix, native runs first or last on alternating rounds, and the two worker settings alternate order within each pin budget. Each round allocates and fills the buffers, frees every third one, refills holes in reverse order with different lengths and values, then frees the set in reverse. Timings include synchronization and any worker verification. Independent full byte comparisons run outside the timer. All 600 measured cases passed. The warmup forces a remap failure and retry where at least two mappings exist. Additional checks exercise full capacity, invalid frees, retained-page trimming and layout changes after a GPU scan.

A separate [packaged DLL check](../../experiment/compact_smoke.py) ran a CUDA inversion kernel on 96 live buffers over four pauses per configuration. The default, compact, and compact with stream, batch, zero, delta and GPU checks all passed. All 1,152 outputs matched, and the final report had zero live mappings and zero charge. This test drives the worker protocol with a disposable client.

## Host work

These tests ran on one CPU thread in WSL Ubuntu on the same desktop. The [retention planner](../../experiment/app_vmm.h) uses a tournament tree to update only affected candidates after a selection. An oversized candidate stays ineligible as the budget decreases. The complete table order matched the earlier greedy scan in 2,000 randomized tests. On ten additional CPU-only trials with 4,096 entries, median selection time fell from 9,863.5 to 315.5 microseconds. At 512 entries it fell from 174.5 to 35.5 microseconds.

The [Linux checkpoint matcher](../../runtime/src/checkpoint_file.rs) keeps an index with the open fs-verity file, resumes interrupted indexing and tries the last known offset before searching. An offset can release RAM only after reading and comparing the full tile again. The two readers can reuse their buffers after staging without waiting for a consumer to return one.

A 64 MiB temporary file with two 2 MiB target tiles took 5.45 ms with a fresh index and 0.35 ms with a warm index. On 32 passes over a 2 MiB zero tile, exact zero detection took 12.18 ms with a scalar loop and 0.94 ms with slice comparisons. These medians span ten rounds with a warm OS file cache. They measure the CPU routines in isolation. The file fixture bypasses the production verity requirement. Native Linux GPU testing is pending.

## Reproduce

Run `python3 tools/replay_compact.py` anywhere to validate the archived trial matrix, expected checked byte counts, mapping accounting and timings. This replays measurements without rerunning CUDA.

From a source checkout with the [build tools](../alpha.md#reproduce-the-desktop), run the following on Linux or WSL.

```sh
bash experiment/build_restore.sh
cc -O2 -Wall -Wextra -Werror experiment/retention_bench.c -o build/retention
build/retention
cargo test --release --locked --manifest-path runtime/Cargo.toml storage_costs -- --ignored --nocapture
```

On Windows, copy the built `build/restore/compact.exe` to a local development directory. Use an idle GPU. Run `.\compact.exe 10 --resident` twice and `.\compact.exe 10` once. Each invocation emits one JSON record per case. Use `python -B experiment/compact_smoke.py KIT_DIRECTORY` for the separate worker check with a trusted Windows development kit.

The Lean model proves disjoint placements, preservation of surviving slices after release, bounds on the saved prefix and coverage of every live byte if the restored prefix matches. It also proves the shrinking-budget rule. The C search, CUDA calls, Rust I/O, timings and hardware behavior are tested separately.
