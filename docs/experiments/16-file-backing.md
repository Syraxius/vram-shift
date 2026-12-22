# Experiment 16 · File-backed snapshots under RAM pressure

The [Windows file option](../cli.md#optional-windows-file-backing) lets a parked worker release private snapshot pages for data already present in a local model file. This targets RAM use. The model still has to travel to VRAM. File reads and comparisons cost time.

## RTX 4090 results

[Live measurements and package digests](../../evidence/windows-file-4090.json) · Windows 11 build 26300, driver 621.47, RTX 4090 24 GiB, development tree based on `2880aff`, 21 December 2026. Same [Glimmer and ComfyUI workload](15-tiles.md#measurements) and startup order. The uninterrupted control took 20.859 seconds. Each interrupted run kept both instances alive and matched the control image and three replies.

| Search and transfer settings | Backing on first Glimmer save | First save | Next three saves | Workflow |
| --- | ---: | ---: | --- | ---: |
| Single-word search, exact | 422 MiB | 9.671 s | 7.094 / 7.414 / 7.130 s | 69.375 s |
| Single-word search, combined | 244 MiB | 9.557 s | 6.239 / 5.901 / 6.075 s | 53.969 s |
| Wider search, exact | 13,578 MiB | 8.815 s | 6.408 / 6.508 / 6.567 s | 67.500 s |
| Wider search, combined | 13,238 MiB | 8.475 s | 1.132 / 1.058 / 1.056 s | 38.719 s |

The installed build uses the wider search. The exact run backed **13.26 GiB** of private snapshot data with the original Q4_K GGUF on each park. These are byte counters for released tiles. System file cache, scratch space and other processes affect free RAM. Combined mode uses the five transfer optimizations in Experiment 15 including probabilistic reuse and GPU verification. It backed 12.93–13.13 GiB. Reusing a previous match reduces repeated searches. The controller defers speculative inbound uploads for the file-backed LLM.

One run per setting, warm local file, forced threshold and no deliberate RAM exhaustion. This does not establish behavior on a thrashing system or a slower disk. On this workload the combined runs without file backing in Experiment 15 averaged 26.35 seconds. Enable this feature for memory relief, with the extra latency in mind.

## How much can fit?

On the first park in the wider-search run with exact verification, the [saved counters](../../evidence/windows-file-4090.json) show 14,237,564,928 file-backed bytes out of 18,428,015,360 logical bytes. That is **13.26 GiB of 17.16 GiB**, or **77.3%**. The remaining **3.90 GiB** of snapshot data still needed private storage. Windows can cache the model file, so the change in free physical RAM varies.

For several parked apps, add up the private portions of their snapshots, the active workload, pinned buffers and application overhead. The combined model data can exceed physical VRAM plus RAM if enough bytes are recoverable from files. This trial measured a single model's file coverage with a forced threshold. Testing that capacity limit requires a separate run with more model data than physical memory.

Two limits matter when sizing a system.

- The [Windows controller](../../runtime/src/windows.rs) budgets for a full writable snapshot before admitting a worker. The [worker](../../experiment/file_backing.h) reserves that capacity again before resuming because the app could write to every chunk on its next turn. Windows commit capacity and available physical RAM are separate checks.
- Changed and unmatched data, pinned blocks and partial chunks can all require RAM. Matching uses the selected file, so the amount reusable depends on how closely the in-memory layout matches that file. [Linux streaming storage](../linux.md#experimental-streaming-storage) is a separate experimental option.

## How a chunk qualifies

The [worker](../../experiment/file_backing.h) opens one user-selected local file with read access and only [read sharing](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew). It checks for a regular file on a fixed drive. A conflicting writer or writable mapping prevents opening it for backing. The worker keeps that handle until exit and reads by offset. It never reopens the name to restore released bytes.

The in-memory index samples four 8-byte words at different offsets every 128 KiB in full 2 MiB records. After a match it tests the next contiguous range first. The worker probes 8-byte aligned positions in the snapshot for candidate offsets. It limits the number of wasted comparisons. Index collisions, compressed weights, repeated data, transformations, offsets and record boundaries can all reduce coverage. Matching a sample never authorizes release. The final comparison covers all 2 MiB. Only then can the worker [decommit the private pages](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualfree). Small tails and pinned blocks stay in RAM. The source must be between 2 MiB and 64 GiB.

A parked row can encounter pressure after its initial save. During idle scheduling the broker periodically asks eligible parked workers to check available physical memory. The worker attempts reclamation once per park when below threshold. It keeps a small index and scratch space. A failed initial source lock or index build disables matching for the process. Existing snapshot bytes remain authoritative in RAM.

The next grant reserves enough commit for a future full save and reads source records into existing pinned transfer slots. A failed read rolls back the device mappings before admission and takes the controller's pressure retry path. Persistent I/O failure can keep a worker waiting. Storage faults and out-of-band modifications are outside the proof. The worker skips early layer admission and speculative inbound uploads for rows configured with file backing.

A fresh save invalidates file offsets for rewritten chunks. Unchanged protected blocks and optional delta matches can retain their existing offsets. File selection always requires an exact match initially. Enabling checksum-based delta reuse or verification still introduces the [assumptions of those options](15-tiles.md). Use the file option alone for exact verification.

## Verification

[Lean](../../VRAMShift/Transfer.lean) checks the generated release decision and proves reconstruction given stable file contents and truthful comparisons. Windows file sharing, physical decommit, storage integrity, the index and the CUDA implementation are outside this model.

The [three-worker fixture](../../experiment/adaptive_smoke.py) constructs a local source with one near-match differing at the final byte and another exact chunk starting 64 bytes inside a record. It requires 2 MiB of file backing, checks the entire restored allocation, attempts a conflicting write-open and rename, modifies the final byte of the matching tile on the GPU, and checks that file backing falls to zero. Only the temporary fixture attempts writes.

An earlier test timed out when the third arrival triggered a pressure check on a parked worker without an initialized transfer pool. Pool creation now binds the worker context even when initiated after parking. The corrected run passed.

## Reproduce

The synthetic fixture requires Windows, a built kit, Python and an idle supported GPU. The [stack comparison](15-tiles.md) additionally uses the local Glimmer and ComfyUI fixtures. Set the source to the actual GGUF used by the LLM. Use the printed sequential directory as the reference. The harness raises the pressure threshold to 1,048,576 MiB in disposable rows to exercise reclamation without filling the computer's RAM.

```powershell
python -B experiment/adaptive_smoke.py $kit --tiles --disk
python -B experiment/compare_stack.py --package $kit --mode sequential --steps 2 4 6
python -B experiment/compare_stack.py --package $kit --mode interrupt --steps 2 4 6 --reference "$control/report.json" --backing-file $model
python -B experiment/compare_stack.py --package $kit --mode interrupt --steps 2 4 6 --reference "$control/report.json" --backing-file $model --transfer split,zero,delta,gpu-check,overlap
```
