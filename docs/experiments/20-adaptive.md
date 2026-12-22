# Experiment 20 · Avoiding unnecessary GPU handoffs

An LLM and a video model sometimes fit on the same GPU for a particular workflow. Can we answer during a render, skip the checkpoint when there is room and recover priority scheduling when memory gets tight?

**Yes, for this pair on native Linux.** We saw both paths on an 8 GiB RTX 4070 Laptop. Enabling the setting requires two explicit memory estimates. Standalone remains the simplest choice for apps that always fit.

[Timing samples and hashes](../../evidence/adaptive.json) · [CLI settings](../cli.md) · [Lean policy](../../VRAMShift/Adaptive.lean) · [Verification scope](../verification.md)

## Three questions during one video

We ran llama.cpp first, warmed it up, then started ComfyUI. Each job generated nine frames with the [Wan workflow](../../workflows/wan-4070.json). The client sent the same short question at sampler steps 5, 20 and 35. Prompt caching was disabled. All nine frames and three responses per completed comparison matched the sequential controls. Both workers kept their process identities.

| ComfyUI reserve | VRAMShift setting | First token | Job complete | GPU round trips per render |
| --- | --- | ---: | ---: | ---: |
| 2 GiB | Previous scheduler | 2,269 ms | 27.510 s | 3, 3, 3 |
| 2 GiB | Adaptive pair | 38 ms | 13.084 s | 0, 0, 0 |
| Default | Previous scheduler | 2,648 ms | 32.434 s | 3, 3, 3 |
| Default | Adaptive pair | 2,034 ms | 25.002 s | 3, 0, 3 |

The first column is ComfyUI's `--reserve-vram` setting. Both builds used the same arguments in each comparison. First token is the median of nine requests. Job complete is the median of three intervals from submission through the last frame and response. Setup, warmup and the output comparison are outside that interval. The previous build ran first. The new build in exclusive mode also took 28.042 s in a separate repeat with the 2 GiB reserve.

With the default reserve, two of the three adaptive runs returned to exclusive access under pressure. They took 27.172 and 25.002 seconds and each completed three checkpoint round trips. The run that stayed concurrent took 16.389 seconds. All three passed the same output checks. For these default-reserve runs the LLM and renderer working set estimates were 3,200 and 3,800 MiB. Compare within each reserve setting.

The fast runs skipped checkpointing because both workers stayed resident. This measures the benefit of avoiding a handoff. The performance of an actual handoff is a [separate measurement](19-unified-memory.md). The generic allocation shim was disabled in the video tests.

**Headroom varies.** The external sampler saw as little as 14 MiB free even with a 2 GiB reserve. Treat the figures as observations on a small test workload. The estimates are admission hints. A large allocation can arrive between samples. Keep the default exclusive policy for unpredictable peaks or apps that must never overlap.

During development, five exploratory runs failed their expected scheduling pattern. One expected handoffs during a concurrent control, three expected uninterrupted co-residency and saw fallback, and one required pressure but stayed concurrent. Those tests stopped before output comparison. They are excluded from the paired measurements. The final test checks both valid paths and records which occurred.

## Reproduce the comparison

- Linux Mint 22.3, kernel 7.0.0-44-generic, NVIDIA 595.112.07, RTX 4070 Laptop with 8,188 MiB reported.
- llama.cpp b13533, Qwen 4B, `-ngl 99 -c 2048 -np 1 --slots`, high priority. ComfyUI 0.49.0 at `d165b10a4d38`, PyTorch 2.11.0+cu128, normal priority. ComfyUI used `--disable-all-custom-nodes --disable-async-offload --disable-pinned-memory --preview-method none` and the shared row had Linux interruption enabled.
- The previous kit was built during development of `f3f32d36c8f4`. The new kit was built from that base with this experiment's changes. The archive identifies the exact binaries by digest. Use isolated catalogs. Run the [stack test](../test-your-stack.md) with `--steps 5 20 35` and a fresh sequential reference for each kit and reserve setting.
- Test the original shared rows with `--mode interrupt`. Then add `VRAMSHIFT_WORKING_SET_MIB=3150` to the stopped LLM row and `VRAMSHIFT_WORKING_SET_MIB=3980` to the stopped renderer for the 2 GiB comparison. The probe used `--mode adaptive`. Check the per-run mode and round trips before interpreting the timings. `--mode pressure` explicitly requires a Linux pressure event followed by a valid transfer history.

## How scheduling changes

The opt-in path handles one pair on one physical GPU. The declared peaks together must leave 1,024 MiB of total capacity and 512 MiB of the initially free memory. The second peak must also leave 512 MiB of currently free memory. Windows checks each worker's explicit budget and host capacity separately. Each worker retains its own lease and safe-point checks.

The controller samples free memory about every 750 ms during concurrent execution. Two readings below 256 MiB, one below 96 MiB, loss of telemetry or another shared launch end concurrent admission. The scheduler asks the lower priority worker to yield first. When a safe point is unavailable it can release an idle peer, or wait. Once exclusive, the pair stays exclusive until a worker leaves. Rapid grants can also defer fresh, equal or lower priority demands during the first 650 ms of a slice. Higher priority requests and requests already waiting 1.5 s bypass this extra delay.

The [formal model](../../VRAMShift/Adaptive.lean) proves inequalities on the supplied bounds, the pressure rule and cooldown limits. It assumes accurate measurements. Native CUDA behavior and timing remain empirical.

## Linux managed allocations

The [standalone option](../linux.md#experimental-managed-allocation-for-standalone-apps) can make an existing dynamic CUDA client use driver-managed memory. The [runtime probe](../../experiment/allocator_probe.c) used ordinary `cudaMalloc`. The smaller allocation stayed on device. A 128 MiB allocation changed from pointer type 2 (device) to 3 (managed). We checked all bytes after 16 GPU writes. The CLI launch also produced types 2 and 3.

The [PyTorch probe](../../experiment/torch_allocator_probe.py) used two 64 MiB tensors and 32 additions, then compared all 16,777,216 output elements to a CPU reference. Both pointers changed from type 2 to 3. Median elapsed time across three runs was 19.029 ms with device memory and 19.026 ms with managed memory. The smaller CUDA benchmark took 9.747 and 9.798 ms respectively. These warm, resident workloads show compatibility. They do not measure oversubscription or a speed increase from managed allocation.

## Windows transfer work

- The retention calculation credits only whole MiB from acknowledged, still-mapped spans. It keeps a 256 MiB minimum incoming reservation and the existing safety margins.
- With streaming and delta tracking, a decaying score favors mappings with recent dirty traffic. This only influences which whole eligible mappings stay resident. All required verification still runs.
- A caller of `VRAMShiftLaunchLayerV1` can prioritize another declared set while uploads continue. The gate publishes verified dependencies in order and only reorders the untouched suffix. Opaque launches wait for the full restore. This is demand **ordering** with background completion.
- A cooperating caller can use `VRAMShiftColdV1(&ptr, source, bytes)` for a read-only weight. It copies the bytes once to pinned host storage and returns a device-visible address. Total cold data is capped at 256 MiB within the pin budget. Use a single device and context, stop all readers and call `VRAMShiftFreeColdV1(ptr)` for release. Check every API result. Repeated GPU reads travel over the host link. General CUDA buffers stay on the ordinary path.

The Windows comparison used **simulated CUDA workers**. Six alternating demands generated 12 transfer events on the previous kit and on the new default path, and zero on the admitted pair. A separate simulated low-memory report triggered an exclusive release. CPU tests exercise pin limits, stale releases, errors, dependency ordering and output protection. Physical Windows timing for this experiment remains pending. On an idle card run `experiment/adaptive_smoke.py KIT` on both packages, then repeat on the candidate with `--fit`, `--cold` and `--tiles` separately.
