# Experiment 14 · Transferring fewer bytes

The Windows controller can keep whole allocations in VRAM, stage the incoming app's data and skip saves of continuously protected memory. Apps launched from the tray or CLI use these paths automatically. Layer streaming is a separate opt-in interface for a cooperating kernel launcher.

## How a turn works

- **Keep what fits.** After the [safe point](13-safe-handoff.md), the outgoing worker measures physical memory through the original CUDA call. The controller reserves the incoming app's full cap, 1,024 MiB and the larger of 512 MiB or 1/32 of device capacity. [Lean](../../VRAMShift/Desktop.lean) bounds the remaining allowance by the reclaimable size. The worker keeps the largest whole mappings that fit. Live VMM handles stay separate. The optional optimization requires two workers, at least 64 MiB of reclaimable space, a usable sample and no outstanding pressure retry. Retained blocks still have host backup space reserved.
- **Return the space.** When a third worker needs a turn or a restore rolls back under pressure, the broker can request a trim between leases. It binds the request to the worker pipe and its last epoch. The worker saves the optional blocks, synchronizes, unmaps and returns the updated snapshot layout. The broker checks the change against the earlier retention decision. Third and later workers use full handoffs.
- **Prepare the selected app.** While the outgoing app saves, the incoming parked process can fill the first four upload slots of its existing pinned pool. The maximum is 16 MiB. Pinned snapshots already have a direct path. Reordered layers must match the original source address and byte count. Preparation is discarded on trim or restore, including a failed restore. A fresh readback still compares against the authoritative snapshot.
- **Reuse only protected snapshots.** The desktop skips saving a block only when a valid backup exists and a tracked direct mapping stayed read-only. A permission change or remap invalidates it. Ordinary buffers, KV data and replaceable expert slots remain mutable unless the application proves otherwise through the mapping. Unchanged samples and model filenames provide no such guarantee.

In `vramshiftctl status`, Windows rows report optional bytes currently kept (`kept_bytes`), kept through the last return (`last_kept_bytes`), cumulative host staging (`prepared_bytes`) and cumulative save copies avoided by protection (`reused_bytes`). These counts describe different operations and should be read separately. The [Rust controller](../../runtime/src/windows.rs) and [CUDA worker](../../experiment/live_windows.c) implement the protocol.

## Layer streaming contract

A cooperating Windows launcher can resolve `VRAMShiftLaunchLayerV1` from the already injected `nvsb-apps.dll`. The [declaration and implementation](../../experiment/layer_restore.h) take the driver kernel launch arguments through `kernelParams`, followed by a list of 1–64 tracked device allocation base addresses, its length and an optional pointer to the number of allocations still awaiting verification. The [live example](../../experiment/adaptive_smoke.py) uses a chain of four additions with independent read-only weights and a shared output.

The caller must declare **all** memory the kernel can touch, including indirect references, and supply an explicit nonblocking stream. Use standalone kernels without hidden CPU dependencies, capture, cross-stream assumptions or external side effects. The API trusts the dependency list. An omitted address can break correctness. The caller must tolerate a failed restore terminating the worker after an early kernel has started.

If a declared layer wakes the parked app, the worker prioritizes those allocations. It maps the entire missing set first so an allocation failure can still roll back cleanly. After it uploads, checks and restores permissions on the first group, it can admit layers whose dependencies are all ready while later transfers proceed. This overlaps execution and transfer. It does **not** reduce the total mapping requirement. Unknown addresses wait for ordinary reopening. Unmodified launchers, including captured graphs, wait for full verification. The Lean proof covers the dependency decision assuming complete declarations, correct address tracking and accurate verification.

## RTX 4090 results

[Recorded runs and hashes](../../evidence/windows-adaptive-4090.json) from 21 December 2026, Windows 11 build 26300, 24 GiB RTX 4090, driver 621.47. These are short development checks on one machine.

### Glimmer and ComfyUI

We launched llama.cpp with Muse Glimmer 1.5 30B, the mrfakename adapter and a 131,072-token context, then ComfyUI with the [Qwen Image workflow](../../workflows/qwen.json). The client requested a reply at sampler steps 2, 4 and 6. The deferred control waited for the image before serving the same three requests. Each interrupted run completed three round trips before the image finished. All runs matched the control frame, warmup and replies, kept the same instances within each run and completed cleanup.

| Run in order | First token after each request (ms) | Total (s) |
| --- | --- | ---: |
| Adaptive, deferred control | 7,562 / 7,156 / 6,703 | 20.515 |
| Adaptive, interrupt | 5,281 / 4,765 / 4,610 | 44.078 |
| Previous, interrupt | 4,703 / 4,172 / 4,484 | 41.157 |
| Previous, interrupt | 4,984 / 4,859 / 4,312 | 43.047 |
| Adaptive, interrupt | 5,312 / 4,297 / 4,140 | 42.078 |

The adaptive runs averaged 43.078 s versus 42.102 s previously, about 2.3% slower in this sample. Median first-token latency across six interrupted replies was 4.688 s versus 4.594 s. **No end-to-end speedup demonstrated.** Only 420 MiB of Glimmer's tracked mappings stayed in VRAM during the first adaptive run. Most data still crossed PCIe. The two real applications used the ordinary gate. The earlier [partial transfer microbenchmark](13-safe-handoff.md) had much more spare capacity relative to payload size.

### Basalt Qwen and a small tensor worker

Basalt RTX40 v0.3.10 answered a short request, gave the GPU to a tensor worker, answered again with an identical digest and let the worker check its tensor again. All 3,701,473,280 bytes of eligible rounded Basalt mappings stayed backed on its return. Only the tensor required a restore, with 66 MiB verified. Four grants, zero pressure retries. Basalt's cache settings were unchanged. This covers a between-request handoff with a small peer. Interruption during active Basalt decoding remains unqualified.

### Opt-in layers and pressure recovery

The packaged controller kept five 64 MiB allocations when a small second app started, then reclaimed all 320 MiB when the third arrived. The worker verified each returned payload. The test independently compared every byte of each 64 MiB output. Changing a weight through a write-enabled mapping reduced reuse from 256 to 192 MiB on the next save. The model worker prepared 144 MiB in total across repeated turns. A separate [simulated pressure test](../../packaging/gate_smoke.py) forced rollback, checked that both parked snapshots expanded and retried before admitting a new owner.

After warmup and the permission change, each of two test runs used four ordinary and four declared turns in balanced order. Time to the first synchronized layer includes scheduling, restore and computation. Median times fell from 264.90 to 251.32 ms and from 266.35 to 252.07 ms. In both runs the first layer entered with three allocations still pending. Subsequent layers entered after the remaining transfers. The pending count measures host admission, without proving simultaneous hardware execution. These pointwise additions are a synthetic dependency test. No inference throughput claim follows.

## Reproduce

The previous package was the [safe handoff](13-safe-handoff.md) build with worker SHA-256 `0d9752aa37f6da620abc239fbfef5f63d47100c4e7c2190fa78954d361d96c29`. Adaptive builds used the working tree based on `2880aff`. The control, first interrupted run, Basalt and first layer run used worker `3c1c80630b93481243ec40258bf65cb6d0f3758506adb5ab9230c03749c7f2e0`. The final interrupted and layer runs added rejection of uninitialized and implicit-stream calls in the layer API, worker `aca738fb23365b1244dd926d22c333a38198b117372631acd3da2d67cda1856c`. Builds share the local revision label. The old package and the first adaptive build are historical. Timing includes run-to-run variation and the machine also performed CPU development work.

Run `python3 -B -m unittest discover -s tests -p test_qualification.py` for offline evidence checks. Build the [Windows kit](../alpha.md#reproduce-the-desktop) and point `$kit` at the extracted directory. On an idle Windows GPU, the layer test only needs Python and the kit. The remaining commands require the maintainer's local [inference fixtures](../../experiment/local_fixtures.py), models and Python dependencies. Use the sequential run's printed result directory for `$control`.

```powershell
python -B experiment/adaptive_smoke.py $kit
python -B experiment/packaged_basalt.py --package $kit --alias unbound --out basalt-check.json
python -B experiment/compare_stack.py --package $kit --mode sequential --steps 2 4 6
python -B experiment/compare_stack.py --package $kit --mode interrupt --steps 2 4 6 --reference "$control\report.json"
```

Run the previous kit separately without `--reference` because the live checker requires matching build labels. Compare the saved workflow, hardware, settings and output hashes offline. The archive excludes prompt IDs and local paths.
