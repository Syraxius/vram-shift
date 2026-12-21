# Experiment 18 · Detecting paired memory changes

**One or two changed 32-bit words in a 64 KiB region are now always detectable in the arithmetic model.** Both Windows options, `delta` for saving and `gpu-check` for restoring, use the strengthened comparison. Exact verification remains the default. Linux checkpoint storage already performs full readback.

## What changed

The [GPU scan](../../experiment/tile_scan.h) used two rolling 32-bit checksums and a bitwise OR for each 64 KiB region. Some paired changes cancelled out in both checksums and preserved the OR. A matching saved snapshot could then contain stale bytes. Checking the same fingerprint again on restore would accept those bytes.

The new scan keeps all three fields and adds two unsigned 64-bit sums in the same memory pass. For each little-endian word it adds the value and the value times its byte offset within the region. A partial final word is zero-padded. Every term is nonnegative. Even a region of all ones fits both accumulators. The reduction writes each upper lane's partial result once and keeps the other partials in registers.

If one word changes, the plain sum changes. Two changes can cancel in the plain sum only if one adds exactly what the other subtracts. Their byte offsets differ, so the weighted sum must change. This also covers single- and double-bit changes anywhere in the compared data. A 2 MiB tile requires matching results for every region.

[Lean checks](../../VRAMShift/TransferProofs.lean) cover the bounds, order of addition, one- and two-word cases and preservation of prior checks. They assume the same positions and length, accurate scans and intact metadata. A region with three or more changed words can still match. The two handoff phases use the same comparison. For workloads requiring full readback without probabilistic reuse, leave both options off. See [the transfer settings](../cli.md#optional-windows-transfers).

## Replaying accidental changes

The [CPU replay](../../experiment/scan_faults.cpp) uses 10,240 synthetic regions of 64 KiB each. It resets the data between tests. For each region it tries 1,024 changes per pattern. A possible match in the old rolling sums triggers a [full scalar scan](../../tests/scan_reference.h) of all fields. The new comparison retains the old fields, so any old mismatch still fails.

| Injected change | Cases | Old misses | New misses |
| --- | ---: | ---: | ---: |
| Single bit | 10,485,760 | 0 | 0 |
| Two distinct random bits | 10,485,760 | 0 | 0 |
| Two consecutive bits | 10,485,760 | 0 | 0 |
| Same bit position in adjacent words | 10,485,760 | 1,529 | 0 |
| Two adjacent words exchanged | 10,485,760 | 0 | 0 |
| Two adjacent words replaced | 10,485,760 | 0 | 0 |

The miss count is conditional on these synthetic changes. It cannot estimate how often they occur in actual model data or the overall risk per GPU handoff.

The Windows CUDA worker reproduced the old failure on a synthetic sign-bit move. The revised worker saved the one changed 2 MiB tile and restored the complete allocation byte for byte, both with RAM storage and with file backing. The [fixture](../../experiment/adaptive_smoke.py) also checks zero tiles, a partial last word and stable GPU addresses. A transient denial of access while reading the test's status file interrupted an earlier disk test. The fixture now retries that read for up to 100 ms.

On the same RTX 4090 under WSL2 the production CUDA scan agreed with the scalar calculation on **6,140 stripe comparisons**. These include both versions of all 1,529 previous misses, a second stripe per launch, and boundary cases with all-zero and maximum-value words. The 62.9 million cases above ran on the CPU.

## Cost on one RTX 4090

The check adds 16 bytes per 64 KiB, or 256 KiB per GiB scanned. At the 20 GiB worker limit the GPU result buffer grows by 5 MiB. Its host scratch buffer grows by the same amount. The extra metadata in each stored snapshot depends on the number of tagged regions.

We repeated the [Glimmer and ComfyUI comparison](17-stream.md) with the same three short questions at steps 2, 4 and 6. A staged render needs each reply before continuing. The continuous workflow uses one ComfyUI job and handles the three interruptions during sampling. Both builds kept both processes alive. Every decoded image and reply matched its control within each workflow.

| Workflow | Original times (s) | Strengthened times (s) | Mean change |
| --- | --- | --- | ---: |
| Staged | 26.125, 28.938, 29.141, 27.938 | 29.922, 28.703, 29.734, 28.344 | 28.036 → 29.176 s (+4.1%) |
| Continuous | 27.625, 28.594 | 28.157, 28.719 | 28.110 → 28.438 s (+1.2%) |

The staged median went from 28.438 to 29.219 seconds. We alternated which build ran first and kept every timed run. The sample is small and individual times overlap. In two separate checks of a 1 GiB buffer under WSL2, median GPU scan plus tag readback increased by 0.02–0.06 ms per GiB (one launch, six warmups and 40 samples per version per check). Those timings do not isolate the cause of the end-to-end difference on Windows.

[Windows runs and package digests](../../evidence/windows-word-check-4090.json) · 22 December 2026 · Windows 11 build 26300 · RTX 4090 24 GiB · driver 621.47 · development builds of the previous worker and the updated worker based on `c0995e6`. Both used the same Rust controller and transfer settings. The Lean executable was rebuilt from the same runtime policy source. Before timing, one attempt rejected a mismatched control revision and two stopped at the GPU idle check. All were retried with matching controls on an idle GPU. Each build used its own matching control. Results were also checked across builds.

## Reproduce

Run the [ordinary tests](../verification.md#run-the-checks) for the persistent paired-change regression in both the save planner and the restore verifier. For the longer replay use GCC with libstdc++ on x86-64. The random workload uses `std::mt19937` seeds 500–509. Distribution implementations may vary.

```sh
mkdir -p build
g++ -O3 -std=c++17 experiment/scan_faults.cpp -o build/scan-faults
build/scan-faults
```

To check the production kernel on an idle GPU, compile with the CUDA 12.3 headers and the driver's `libcuda` on the linker and loader paths. This test can run under WSL2 on the same GPU. It needs no process checkpoint support.

```sh
g++ -O3 -std=c++17 -DSCAN_CUDA -I"$CUDA_INCLUDE" experiment/scan_faults.cpp -lcuda -o build/gpu-faults
build/gpu-faults
```

For a packaged Windows kit, run `python -B experiment/adaptive_smoke.py KIT --tiles` and repeat with `--disk` on an idle GPU. The fixture moves one sign bit between adjacent words, which changes only the high half of the position-weighted sum. It checks that the save transferred the changed tile and compares every restored byte. For the real-model trials repeat the [Experiment 17 procedure](17-stream.md#reproduce) with `split,zero,gpu-check,delta,overlap,stream`. The earlier controls are in [the original archive](../../evidence/windows-stream-4090.json).
