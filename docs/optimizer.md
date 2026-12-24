# Inference and GPU scheduling research

Updated 24 December 2026. Start with an oversized model, then measure the time to finish two jobs on the same card. The target is shorter end-to-end time on the same GPU with the same precision, inputs, output lengths and verified results. A 1.5–2× improvement is a research goal. Use measured numbers below for any performance claims.

## Evidence for the README
- [CUDA graph scheduling](experiments/51-pacing.md) is a separate experiment. Alternating the policy within the same two Windows processes cut the mean time to four queued answers by 15.6% with equal lengths and 9.7% with unequal lengths. With fresh launches, the result reversed for unequal lengths. The ordinary worker keeps native graph timing.
- [No pause between warmup and parallel requests](experiments/50-arrival.md) reduced the four-reply mean from 6.46 to 3.50 s on Linux and from 2.18 to 2.03 s on Windows against the previous paired worker. Direct llama.cpp took 3.54 and 2.13 s. The Windows tradeoff was a later first complete reply. A single shared model server remains the best starting point when all the tasks use one model.
- [One local server or several?](experiments/49-local-agents.md) A four-slot llama.cpp server batched four Qwen requests in 2.07 s on the laptop. With one slot they took 6.44 s. Direct and managed tests separate the engine's batching benefit from the scheduler's contribution.
- [Four local coding requests](experiments/48-fanout.md) completed in 1.58 s on Windows and 3.45 s on Linux with two llama.cpp servers. A bounded allowance for temporary allocations saved 31% and 47% against the previous worker. Direct inference took 1.73 and 3.56 s.
- [Joining a resident server](experiments/47-join.md) removed a second restore. Four early replies fell from 1.77 to 1.06 s on Windows and from 2.91 to 1.58 s on Linux against the idle check alone. The ordinary queue and growth checks remain in force.
- [Checking two idle readings before the first save](experiments/46-quiet.md) removed one full save and restore per Qwen server. Four early replies dropped from 3.14 to 1.75 s on Windows and 5.60 to 2.90 s on Linux. Direct CUDA was still quicker when the pair fit. Oversized workloads kept their handoffs.
- [Overlapping scheduler polls](experiments/45-polling.md) kept two resident clients active on Windows and Linux. A real third client still triggered a handoff. The paired llama.cpp tests matched all 108 native replies. Initial handoffs remain costly when both servers already fit.
- [Verifying zero fills on the GPU](experiments/44-fills.md) reduced the mean time for 12 mixed Muse Glimmer and Qwen replies from 21.61 to 20.57 seconds against the previous sparse worker. The first four replies across two Qwen servers took 23.5% less time. The scan alone showed no application gain. Both GPUs detected corruptions at every byte position of a 64 KiB segment. The Windows worker [selects the extra pass](experiments/44-fills.md#follow-up-with-a-cutoff) for restores with at least 1/64 empty bytes. Four switches with 24.5 GiB of alternating empty and occupied regions took 7.94 s versus 9.30 s. Dense data stayed within 1.3% in the same comparison.
- [Sparse snapshots](experiments/40-sparse.md) cut mean time for 12 replies across Qwen and Muse Glimmer from 28.68 to 23.57 seconds on Windows. The first server used 3.55 GiB of private commit while parked, down from 7.99 GiB. The GPU scans complete tiles after draining and verifies all bytes after restoration. This changes handoffs, with the largest savings when context windows are mostly empty.
- [Fixed input](experiments/39-fixed-input.md) reduced 12 replies from 31.44 to 26.57 seconds in two orders against the ordinary automatic worker. This Windows lab build needs an owner guarantee for a 26.87 GiB immutable view. The released and automatic builds do not assume that guarantee. With llama.cpp’s expert cache enabled the lab worker [skipped registration](experiments/39-fixed-input.md#when-the-engine-already-pins-host-weights) and all three builds finished within 1%.
- [One server](experiments/38-automatic.md#one-server-no-competing-work) compares native and automatic inference within each engine configuration. All 120 measured responses matched. Keep the Windows expert cache results separate because switching that engine setting changed two outputs.
- [Linux driver call overhead](experiments/38-automatic.md#linux-driver-call-overhead) fell from 49.09 to 20.71 ns per context query on one thread, and from 236.74 to 7.96 ns per call across four. This isolates host overhead. Kernel and end-to-end timings are separate measurements.
- [Windows transfer trials](experiments/38-automatic.md#faster-handoffs-under-memory-pressure) cover two clients with 24.5 GiB in total. Pipelining reduced the mean time for four alternating turns by 16.5% at the same 32 MiB staging budget.
- [Recovery after temporary growth](experiments/38-automatic.md#returning-to-shared-residency-after-growth) lets a pair return to shared residency after two new stable observations. Eight alternating pairs took 64.3% less time on Windows and 62.2% less on Linux than the previous worker. This buffer test isolates transfer overhead. Repeated growth stayed exclusive.
- [Qwen plus ComfyUI on Linux](experiments/38-automatic.md#a-local-llm-answers-during-a-comfyui-video-job) preserved all 32 replies and every frame through eight interrupted renders. The new worker took 2.96 s to answer and 16.91 s for the full interrupted job, compared with 2.93 s and 16.54 s previously. Keep this workload separate from cases where both servers stay resident.
- [Warm pair trials](experiments/38-automatic.md#keeping-a-warm-pair-resident) cover both cards. Avoiding redundant handoffs brought repeated requests close to native throughput. The first four requests still account for most of the extra time. Measure initial placement separately from sustained use.
- [Experiment 38](experiments/38-automatic.md) measures private commit before the first Windows handoff. Deferred snapshots remove the up-front host allocation from the automatic path. Keep process commit separate from GPU capacity and physical RAM.

- [Experiment 37](experiments/37-lanes.md) compares the released scheduler and a source build on both GPUs. The most useful change was keeping one grant live while two servers switch. For eligible profiles the planner can also find settings that avoid a transfer altogether. The fastest manual settings beat the solo-time estimate’s choice on the 4090. Preserve those direct controls. [Replay and export studies](../tools/replay_lanes.py)

### How much GPU memory can a new workload use?

[Pressure-aware cache sizing](experiments/43-pressure.md) brought two six-reply runs on Windows from 13.22 and 9.19 seconds in direct llama.cpp to 6.35 and 5.40 seconds in a lab build. Matching its settings manually took 6.14 and 5.42 seconds. The idle control showed no gain. The Linux driver already reflected the separate 1 GiB allocation. Keep application-visible sizing changes experimental.

### Integer kernels on real model weights

[Quantized block arithmetic](experiments/42-affine.md) took 8.8% less time on the 4090 and 29.6% less on the 4070 Laptop for one repeatedly used matrix, including one conversion over 128 serial calls. The original layout won when streaming eight matrices with one input. At eight ready inputs, grouping produced most of the throughput improvement. Reordering and signed digits together saved another 1.6% and 16.1% against the grouped control. These are isolated integer kernel timings. Keep them separate from application results.

### Single-model transfer research

[Pricing request splits](experiments/41-routes.md) cut the command count from 75,204 to 44,274 across 18 Qwen3.5 35B replies compared with ranking pages by bytes alone. The resulting 43.54 s was within 1% of direct pinned copies at 43.91 s. The cache needs nearly 4 GiB and an immutable input. Keep direct transfers as the default.

### What changed in the design

We followed the path from launch flags and CPU affinity through physical device selection, admission, CUDA locking, storage and restore. Three separate costs showed up. A third server could evict unrelated work, the host reserve assumed an entire card per checkpoint, and a sparse checkpoint could still transfer a dense tile. The new policy handles the first two separately from the storage change.

- [Multi-model scheduling measurements](https://arxiv.org/abs/2605.19593) and [KV offloading bottlenecks](https://arxiv.org/abs/2601.19910) motivated measuring the cost of different placements and comparing complete requests. The planner uses profile timings and output digests. It needs no model-specific layer recognition.
- [GMLake](https://arxiv.org/abs/2401.08156) explores virtual memory stitching. Here the Windows worker fills compatible gaps inside an existing mapping and leaves live addresses unchanged.
- [ChunkFlow](https://arxiv.org/abs/2605.11335) examines communication costs for chunked transfers. Our sparse restore bounds the number of uploads and falls back to a dense transfer for fragmented masks.

### Published comparisons

- [Experiment 35](experiments/35-release.md) repeats the Windows and Linux comparisons with the published alpha.4 binaries. The direct Basalt controls show what comes from tuning the CPU layout and what changes when the same profile uses the sharing DLL. The 8 GiB laptop also ran Wan with both servers in Standalone mode. Keep these controls next to the shared results.

- [Experiment 34](experiments/34-planning.md) isolates CPU placement and overlapping requests on native Linux, in both launch orders for the configurations. The 32.1% combined saving applies to CPU offload. The GPU-only control ran faster and the overlap decision was negative. The additional Windows trials retained more expert layers and did not improve the earlier eight-pair time.

- [Experiment 33](experiments/33-concurrent.md) compares sequential and concurrent requests on an RTX 4090. With CPU expert offload, answering during sampling reduced mean time to both outputs from 6.92 to 5.08 seconds over 12 matched cases. With the GPU expert cache, the same strategy took 8.9% longer across eight cases. These are within-configuration comparisons. Keep the CPU split, request trigger and warmup method with the result.

- [Experiment 32](experiments/32-inference-placement.md) contains the original CPU placement experiments. At 4,096 GPU expert slots, spreading eight efficiency cores over four L2 groups reduced wall time by 11.0% and 12.9% at seven Basalt workers. The combined change from four workers on two L2 groups reduced time by 26.7% and 31.1%. The 9,000-slot test saw only a 1.2% worker-count gain. Keep the cache budget, CPU allowance and app flags with these results.
- [Experiment 31](experiments/31-inference-scaling.md) measures CPU offload on Windows. With 4,096 GPU expert slots and eight efficiency cores, six Basalt workers plus a spread CPU layout cut time by 23.2% on the original requests and 25.3% on fresh ones. CPU placement alone saved 10.5% and 12.2% at six workers. No setting qualified at 9,000 slots. The experimental launcher is separate from the desktop and does not require interception. Replay with `python3 tools/replay_inference_scaling.py`.
- [Experiment 30](experiments/30-inference.md) checks compact mode during Basalt Qwen4 inference. It saved 208 MiB of tracked GPU memory. The 0.36% timing difference reversed in the second round. Keep standard for inference speed. Replay all 288 timed replies with `python3 tools/replay_inference.py`.
- [Experiment 29](experiments/29-compact.md) tests the CUDA allocator independently of frameworks. Compact mode reduced 192 small mappings to one on the RTX 4090. With no handoffs it beat native CUDA on 19 of 20 tiny-buffer trials. Native won the mixed and large medians. Report this as allocator overhead only. The Linux measurements isolate CPU work. Replay with `python3 tools/replay_compact.py`.

- [Experiment 28](experiments/28-optimizer.md) compares a new placement sweep, selective prefetch and projection reuse across repeated renders. Use the held-out and long controls as well as the first round. The fastest 96-token profile did not clear the total-time gate on the mixed reply lengths.
- [Experiment 27](experiments/27-single-app.md) and [recorded timings](../evidence/solo-4090.json) cover direct runs on one Windows RTX 4090. For Qwen3.5 35B A3B Q6_K, the suggested llama.cpp placement reduced reply time by 15.7% on two rounds and 16.4% on six new prompts. These numbers compare native flags with the same batch size. Header inspection automates the choice. It adds no inference kernels.
- Across those 18 pairs, time to the first token totaled 9.196 s with native placement and 6.271 s with 19 host expert layers. The rest of generation totaled 12.692 s and 12.135 s. About 84% of the 3.481 s saved preceded the first token. Keep these metrics separate when evaluating decode optimizations. The first twelve pairs repeat six prompts.
- The experimental ComfyUI node saved 7.16% on six fresh short Wan clips with reuse alone. The same method took 1.22% longer across the original short rounds. All 96 clips matched their references. [Experiment 26](experiments/26-prefetch.md) explains why even accurate prefetch can lose. Treat this as a workload-dependent development result.
- The test Wan BF16 header contains 80 cross-attention key and value matrices of 5,120 × 5,120 elements, or 4,000 MiB. The observed input snapshot and 78 cached outputs used 790 MiB. These are different measurements. Verify projection identities and physical residency before claiming any VRAM reclaimed.
- [Experiment 20](experiments/20-adaptive.md) measured two processes on a Linux RTX 4070 Laptop. Its speedup came from avoiding handoffs when both working sets fit. Keep that comparison separate from single-app tuning.
- Check [release status](release.md), [compatibility](../compatibility.json) and [proof scope](verification.md) before describing features as shipped. Cite native controls and fresh cases, distinguish an optional framework integration from CUDA interception, and report regressions with the winning cases. Paper speedups apply to their own systems.

## Research to test

| Direction | Prior work | Experiment |
| --- | --- | --- |
| Native scheduling | [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/moe-cache.md), [Basalt](https://github.com/FahadAlAlawi/basalt-RTX40/blob/main/docs/running.md) | Vary prompt batch, expert placement, pinned loads and CPU assistance independently. Preserve the user's context. |
| Heterogeneous computation | [HybriMoE](https://arxiv.org/abs/2504.05897), [adaptive expert assignment](https://arxiv.org/abs/2610.23006) | Compare the time to compute a miss on CPU with the cost of transfer and GPU execution. The engine must know the routing and actual token counts. |
| Memory value | [WiSP](https://arxiv.org/abs/2606.21868) | Estimate exposed wait avoided per retained byte. Protect live KV and scratch space. Charge speculative traffic for displacing useful data. |
| Repeated inputs | [Diffusers text KV](https://huggingface.co/docs/diffusers/main/en/optimization/cache), [group offloading](https://huggingface.co/docs/diffusers/main/en/optimization/memory) | Discover shared inputs by identity, verify exact bytes, compare temporary casts with persistent weight caching, and fall back on a miss. |
| Trace planning | [Xema](https://arxiv.org/abs/2607.11136), [SeqMoE](https://arxiv.org/abs/2609.12978) | Replay tensor lifetimes, copy stalls and deadlines. Spend memory only during profitable intervals. Keep stable addresses for [CUDA graphs](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/cuda-graphs.html). |
| Amortizing expert loads | [SpecMoEOff](https://arxiv.org/abs/2508.21706), [EcoSpec](https://arxiv.org/abs/2607.12696) | Measure accepted tokens per transferred byte. Changing draft selection needs engine support. Preserve target verification and compare actual output digests. |
| Small working sets | [Precision-preserving subtensor inference](https://arxiv.org/abs/2611.08023) | Test bounded staging within an oversized operator with a framework that exposes the partition. Inspect memory and latency separately. |

## Sequence

1. Record transfer waits, compute windows, memory peaks and actual order. Buffer addresses alone cannot identify a weight.
2. Compare keeping a weight, staging it once, retaining its output or recomputing. Avoid double counting the same saved transfer.
3. Simulate alternative schedules. Verify the best options on hardware with a native control, a reversed order, held-out workloads and exact output comparison.
4. Keep tuning opt-in. Invalidate decisions when device, engine, model, shape, memory budget or precision changes.
5. After single-app validation, explore elastic budgets, partial residency and concurrent scheduling with exclusive fallback. Measure both reply latency and total workflow duration.

These are research directions. Establish novelty separately before making a priority claim.
