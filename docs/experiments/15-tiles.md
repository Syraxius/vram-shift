# Experiment 15 · How much really changes during a render?

On a Windows RTX 4090 we asked Muse Glimmer the same short question at steps 2, 4 and 6 of an eight-step ComfyUI Qwen Image render. The inspection run compared each complete or partial 2 MiB chunk using exact byte comparisons. **82.91 GiB of 84.19 GiB with an earlier snapshot matched** across the trial. These are cumulative counts. The three identical requests favor reuse. A longer conversation or a changing expert cache could produce very different results.

## Measurements

[Recorded events, versions and hashes](../../evidence/windows-tiles-4090.json) · Windows 11 build 26300, RTX 4090 24 GiB, driver 621.47, 21 December 2026. Development tree based on `2880aff`. Each row starts fresh instances of llama.cpp with Muse Glimmer 1.5 30B, mrfakename and 131,072 context, then ComfyUI with the [Qwen graph](../../workflows/qwen.json). The uninterrupted control served the same three requests after rendering in 20.875 seconds total. All interrupted runs completed three round trips, kept the same instances and matched the control's image pixels and replies.

| In run order | First token after each request (s) | Total (s) | Copy payload for three round trips (GiB) |
| --- | --- | ---: | ---: |
| Inspect with full readback | 4.953 / 5.000 / 4.828 | 45.047 | 301.67 |
| Default | 5.047 / 4.797 / 5.078 | 44.828 | 301.72 |
| Zero fill | 4.344 / 4.109 / 4.047 | 38.734 | 291.11 |
| GPU checks | 3.438 / 3.125 / 3.187 | 33.344 | 201.13 |
| Incremental saves | 4.406 / 3.000 / 2.859 | 32.594 | 218.14 |
| Split mappings | 4.594 / 4.297 / 4.031 | 40.172 | 299.37 |
| Overlapping transfers | 4.625 / 3.937 / 3.922 | 38.688 | 299.52 |
| Combined | 2.984 / 1.750 / 1.703 | 25.984 | 111.97 |
| Combined, repeat | 3.157 / 2.079 / 1.735 | 26.719 | 112.53 |
| Zero fill, repeat | 4.719 / 4.406 / 4.094 | 42.188 | 290.56 |
| Default, repeat | 4.390 / 4.172 / 4.125 | 39.078 | 302.00 |

The repeats used a second kit that skips staging zero chunks and counts zero fills on reused protected mappings. Both kit digests are recorded. Payload sums saves, uploads and verification readbacks, excluding the initial park, scan metadata and driver traffic. Timings include application work. The overlap counter measures the logical data restored in advance. No hardware concurrency trace was collected. Background CPU development continued.

Across the two runs each, default versus combined averaged 41.95 versus 26.35 seconds total. First-token medians over six replies were 4.59 versus 1.91 seconds. The first reply still took about three seconds. These short runs on one workload cannot establish general speedups. Combined uses both probabilistic shortcuts. Neither is enabled by default.

## How it works

- [Tile planning](../../experiment/tiles.h) runs with the submission gate closed. The [PTX scan](../../experiment/tile_scan.h) returns a full bitwise OR and two 32-bit rolling checksums per 64 KiB stripe. A nonzero final byte prevents zero fill. A delta save requires every stripe in the chunk to match a valid snapshot. Backups belong to the allocation. A permission change, remap or emergency trim invalidates the previous comparison. Untagged or small blocks use the original copies. A failed scanner setup falls back to ordinary transfers. A failed verification cannot open the gate.
- [Split allocations](../../experiment/live_windows.c) have a single client address reservation. Worker-owned physical mappings can be kept independently. Client-owned VMM handles are left whole. This can increase mapping counts. The opt-in layer API waits for a full restore when split mappings or a preloaded prefix are in use.
- [Overlap](../../experiment/duplex.h) saves and releases a prefix of up to half the outgoing backing. The parked peer receives a bounded prefix budget on its original epoch. It maps, uploads and checks that prefix while the outgoing worker finishes. A failed mapping rolls back the newly acquired backing. A stale outgoing reply discards speculative backing before another claim. Neither process may submit application work during this step.
- [Lean proofs](../../VRAMShift/TransferProofs.lean) establish exact reconstruction for strict mode and show that a mismatch accepted by either shortcut implies a specific collision in the model. A constant-tag counterexample demonstrates why full readback alone cannot correct a bad save. The reverse-order unwind proof covers pressure after a preload. This assumes faithful driver calls and complete chunk coverage. These proofs do not certify the PTX, C or Rust binaries.

## Reproduce

Use [per-row settings](../cli.md#optional-windows-transfers) to try the options. The synthetic test below uses three disposable workers, a contiguous 192 MiB allocation plus 65,539 bytes per worker and an independent CPU reference. Three one-byte writes triggered 4,259,843 bytes of save payload. The next unchanged save transferred zero payload. The test checks every byte and frees the split reservation. The stack comparison needs the local model fixtures from [Experiment 14](14-adaptive.md#reproduce). Use an idle GPU and a freshly built Windows kit.

```powershell
python -B experiment/adaptive_smoke.py $kit --tiles
python -B experiment/compare_stack.py --package $kit --mode sequential --steps 2 4 6
python -B experiment/compare_stack.py --package $kit --mode interrupt --steps 2 4 6 --reference "$control/report.json"
python -B experiment/compare_stack.py --package $kit --mode interrupt --steps 2 4 6 --reference "$control/report.json" --transfer split,zero,gpu-check,delta,overlap
```

Use the directory printed by the sequential run for `$control`. Repeat with individual flags for attribution. Keep prompt IDs, file paths and worker identifiers out of published results.
