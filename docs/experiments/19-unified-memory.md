# Experiment 19 · CUDA Unified Memory and GPU handoffs

Can the driver move just the pages it needs while VRAMShift decides which app gets the GPU? On the tested Linux laptop, **yes**. This shortened the wait for a reply in both workloads. Video also finished sooner. For the image workload, the choice depends on how soon you need that reply.

[Timings, component digests and output hashes](../../evidence/unified-memory.json) · [Linux opt-in and rollback](../linux.md#cuda-unified-memory-for-llamacpp) · [Windows settings](../cli.md) · [Verification](../verification.md#what-lean-verifies)

## Before and after

Each run sent three short questions during **one** ComfyUI job. First token is the median across nine requests per configuration. Total time is the median of three runs, from job submission until the final frame and all three replies were complete. Startup, warmup and output comparison are outside the clock. All timings are seconds. Smaller is better.

| GPU and workload | First token before → after | Total before → after |
| --- | ---: | ---: |
| RTX 4090 · Windows · Qwen Image · full readback | 4.125 → 3.781 | 38.781 → 36.203 |
| RTX 4090 · Windows · Qwen Image · Performance | 1.640 → 1.547 | 25.187 → 24.063 |
| RTX 4070 Laptop · Linux · Wan video | 2.514 → 1.335 | 26.488 → 19.643 |
| RTX 4070 Laptop · Linux · Qwen Image | 2.380 → 1.154 | 47.601 → 47.622 |

The baseline was the [verified main build](https://github.com/Syraxius/vramshift-unified-memory/actions/runs/50956391106) at [a556a75](https://github.com/Syraxius/vramshift-unified-memory/commit/a556a75fd1ac89127df6d06d86d23d906a52852a). All candidates were local development builds. Windows compares the final package against the same settings in that baseline. The Windows DLL alone also ran with the original controller and policy. That isolated change took 36.282 s with full readback. The original and final integrated packages used different controller builds.

The Windows time reductions were **6.6% with full readback** and **4.5% with Performance**. The latter still uses probabilistic GPU checks. Every scheduled Windows run in the default configuration read back over 100 GiB across its handoffs.

The Linux comparison above uses the first candidate with synchronized managed allocations, an idle check, Lean authorization and confirmed driver locks. Later builds added numbered events and a stricter check for concurrent socket reads. We repeated the comparison on one package to separate the effect of the setting from changes between builds.

## Same Linux package, alternating settings

| Workload | First token, default → managed | Total, default → managed |
| --- | ---: | ---: |
| Wan video | 2.506 → 1.346 s | 26.323 → 19.641 s |
| Qwen Image | 2.411 → 1.147 s | 40.191 → 43.734 s |

**Choose for the workflow.** For this video, managed memory reduced median time to first token by 46% and total time by 25%. For this image it reduced time to first token by 52% and increased total time by 9%. Leave the default enabled when image throughput matters more than the wait for an answer.

We also tested the final idle guard with fresh sequential controls. The interrupted video took 19.886 s and the image took 45.852 s. All three replies in each run arrived before rendering finished and matched the controls.

The video rounds ran default then managed. Image rounds ran managed then default. Each pair used the same physical GPU, kit, model files, arguments, priority order, workflow bytes and request steps. The samples are small. Driver paging can change the memory available to ComfyUI when it chooses how much to offload. Comparing whole workflows captures that cost. A fast unlock alone says little about the cost of the next inference.

## When the apps can run concurrently

We tested the same graphs with both apps launched by VRAMShift in Standalone mode. In this mode there is no priority scheduling, checkpoint, sleep or forced model unload. Each app can use its own CPU offload. We tested llama.cpp with and without its own Unified Memory flag. These were separate batches of three runs each, with the same server build, inputs and question steps. All 36 replies arrived during rendering and all outputs matched.

| Workload | llama.cpp setting | First token | Total |
| --- | --- | ---: | ---: |
| Wan video | Default | 40 ms | 13.696 s |
| Wan video | Unified Memory | 36 ms | 15.449 s |
| Qwen Image | Default | 40 ms | 37.192 s |
| Qwen Image | Unified Memory | 38 ms | 36.766 s |

**Start with ordinary concurrency if it already works.** The small Qwen3 4B server and ComfyUI with dynamic offloading could coexist on this laptop. The fastest video run series used ordinary concurrent launches. The difference in total image time between the two standalone settings was small compared with run-to-run variation. The short reply times here primarily reflect avoiding a handoff. The scheduled results measure an extra capability, giving one application priority and blocking competing submissions. These real workflows do not establish that the combined resident allocations exceeded VRAM at every step. The separate pressure test below deliberately exceeds it.

## What the driver can do

[NVIDIA documents full and limited Unified Memory](https://docs.nvidia.com/cuda/cuda-programming-guide/02-basics/understanding-memory.html). On the laptop the CUDA attributes for managed memory, concurrent managed access and pageable memory access were all enabled. On Windows the RTX 4090 exposed managed memory only. Windows and WSL lack demand-paged managed oversubscription. On a discrete GPU, the two physical memory pools are still separate. [Apple silicon](https://developer.apple.com/videos/play/wwdc2020/10686/) uses a different hardware design.

**Linux.** The controller sets [llama.cpp’s existing flag](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md#unified-memory). The [worker](../../experiment/linux_managed.c) observes a successful global managed allocation of at least 1 MiB and checks for one visible GPU with concurrent managed access. It keeps no list of application pointers. A service thread synchronizes the allocating context after an idle check and closure of the socket gate. A competing receive during the probe defers the handoff.

[NVIDIA’s checkpoint utility](https://github.com/NVIDIA/cuda-checkpoint#functionality) lists Unified Memory as unsupported. The [guardian](../../runtime/src/linux.rs) uses only the [lock and unlock operations](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CHECKPOINT.html) on the managed process. It confirms the locked state before another lease and confirms running before reopening the gate. ComfyUI still uses process checkpoints. A managed lock leaves allocations alive. CUDA can reclaim eligible pages under pressure and keep hot pages where they are. Context memory and ordinary allocations can still occupy VRAM.

**Windows.** The [transfer pipeline](../../experiment/transfer.h) uses two 2 MiB slots per lane across four lanes. An upload and readback buffer per slot bring the total to the same 32 MiB of pinned staging as four pairs of 4 MiB buffers. Direct and staged saves keep separate pending state per slot. Aligned large copies use streaming stores with a store fence, then an ordinary tail copy. Full readback remains the default. Performance uses the existing [GPU checks and cached chunks](18-word-check.md). The change preserves each mode’s verification policy.

## Which ideas survived testing?

- **Let CUDA migrate on demand.** The early prototype took 19.348 and 19.579 s on Wan, and 45.217 s on Qwen Image. Forcing the managed allocations to the host and back at every handoff took 20.952 and 51.465 s respectively in single trials. We kept demand paging. [NVIDIA’s access-pattern study](https://developer.nvidia.com/blog/improving-gpu-memory-oversubscription-performance/) explains why working sets matter.
- **Overlap the Windows copies.** A synthetic 4 GiB workload with 64 blocks and three cycles per size took a median 298 ms to save and 623 ms to restore with the old 4 MiB path. A GPU readback kernel took 784 ms to restore at that size. The paired 2 MiB slots with streaming stores took 273 ms to save and 566 ms to restore. The 1 MiB option was close at 273 and 562 ms. We kept the existing 2 MiB tile boundaries. The series includes every tested size from 512 KiB to 8 MiB.
- **Check real pressure.** The laptop reported 7,807 MiB usable through CUDA. After a child wrote 5,120 MiB of managed memory and the parent confirmed a driver lock, only 2,339 MiB was free. The parent allocated and filled another 5,120 MiB of ordinary device memory in 1,193 ms. After release and unlock, every one of the child’s 5,368,709,120 bytes matched its expected pattern. This synthetic test establishes reclamation under pressure on that driver. It does not measure how many bytes migrated during a render.

## Correctness and limits

The [executable Lean guard](../../VRAMShift/Unified.lean) checks ownership, epoch, idle state, the closed gate and the synchronization acknowledgment. The release theorem also requires a confirmed lock. The probe theorem models a wrapping 32-bit receive count with one probe read and fewer than 2³² extra reads. [Trace refinement](../../VRAMShift/UnifiedProofs.lean) proves that coherent migrations interleaved with authorized writes preserve the same logical values as a flat store. Writes from a different job or lease cannot modify a parked worker in the model. Other lemmas check Windows lane reuse and bounds for the streamed prefix and tail.

These proofs assume correct driver, hardware, gate and copy behavior. The Linux pilot requires one context, an idle-capable llama.cpp server, observable dynamic CUDA runtime calls and no independent background submissions after idle. We tested one GPU and driver per OS. Use the ordinary checkpoint path for multi-card hosts. Output comparisons cover the measured inputs. They provide evidence about those runs, with no general guarantee of identical results for every model.

The final Linux desktop checkbox was added after the controller trials. We compared package manifests and confirmed identical controller, policy and CUDA library hashes. The desktop build was repeated on one CPU core following a Windows hypervisor bugcheck during compilation. The Windows GPU trials had completed and the laptop finished the remaining standalone trials independently. This event is outside the timed runs. The logs do not establish its cause.

A Linux baseline video report lost its event history after a render and was excluded. Three early launches were refused at the GPU check. All were retried in fresh profiles. The checker now compares contiguous numbered events across a sliding window, requires a surviving common event and rejects gaps. Failed or ambiguous runs contribute no timings.

## Reproduce

On 22 December 2026 we started llama.cpp first, obtained a deterministic eight-token warmup with prompt caching off, then launched ComfyUI. Both had dedicated loopback ports. For each scheduled build we collected a sequential control. The standalone runs used the matching final package’s scheduled control. The timed runs sent requests at the specified sampler steps, then checked that the same instances survived, the same prompt completed, every decoded RGBA image and every reply matched the control, and cleanup succeeded. Comparisons are within a platform and workflow. The registry records the binaries by digest because local builds can share a revision label.

| Test system | Configuration |
| --- | --- |
| Windows 11 build 26300 | RTX 4090, 24 GiB, driver 621.47, 128 GiB RAM. Muse Glimmer 1.5 30B with mrfakename adapter, llama.cpp b4db4eb, context 131072. ComfyUI 0.49.0, PyTorch 2.11.0+cu128. |
| Linux Mint 22.3, kernel 7.0.0-44-generic | RTX 4070 Laptop, 8 GiB, driver 595.112.07, 31 GiB usable RAM. Qwen3 4B, llama.cpp b13533, `-ngl 99 -c 2048 -np 1 --slots`. ComfyUI 0.49.0 at `d165b10a4d38`, PyTorch 2.11.0+cu128, dynamic VRAM with custom nodes, pinned memory and asynchronous offload disabled. |

1. Build the [desktop kits](../alpha.md#reproduce-the-desktop). Select the shared llama.cpp row at high priority and ComfyUI at normal priority. Enable Linux render interruption on ComfyUI. Use fresh test profiles and keep unrelated jobs off the card.
2. Follow the [stack test](../test-your-stack.md) with [Qwen Image 2.1](../../workflows/qwen.json) at node 14 and steps 2, 4, 6 of 8. For Linux video use [Wan 2.1 1.3B](../../workflows/wan-4070.json) at node 14 and steps 5, 20, 35 of 50, producing nine 320 × 192 frames. Repeat `--mode interrupt` with the matching sequential control three times.
3. On Windows repeat with `VRAMSHIFT_TRANSFER=split,zero,gpu-check,delta,overlap,stream` on both rows. On the Linux candidate repeat with `VRAMSHIFT_CHECKPOINT=managed` on llama.cpp only. Stop the disposable rows before changing settings.
4. For the concurrent controls, use the [standalone setup](../linux.md#when-the-apps-can-already-run-together) and `--mode concurrent` with the matching reference. Run three times per setting. In the archive `plain` means default standalone and `direct` means standalone with the llama.cpp Unified Memory setting.
5. For the separate pressure test on an idle 8 GiB native Linux GPU with sufficient RAM, run `python3 experiment/managed_pressure.py --run-mib 5120`. For Windows synthetic copies build with `bash experiment/build_restore.sh`, then run `build/restore/bench.exe prefetch 4096 64 2048 3 --cycles-only`. Use the original binary and `duplex 4096 64 4096 3 --cycles-only` for the baseline.
6. Run `python3 tools/replay_unified.py` for the archived medians and `./check.sh` for verification without a GPU.
