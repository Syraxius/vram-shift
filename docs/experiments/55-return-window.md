# Experiment 55 · Glimmer answers while ComfyUI renders

On the [revised worker](#follow-up-measurements) Glimmer reviewed three files during an image render in **5.71 seconds**, down from **22.43 seconds** directly. The first experiment below explains the change and why we ran fresh controls.

## Initial measurements

**A short code review took 3.61 seconds with the experimental worker and 10.52 seconds directly on Windows.** In each of four pairs, Glimmer began streaming sooner, had a shorter pause between tokens, finished its reply sooner and reduced the time to get both outputs. The median time to finish both fell from 28.19 to 23.22 seconds.

![All eight token streams during image generation, shown on a shared time axis](../media/return-window.svg)

Each stripe marks client arrivals for the same 128-token reply. Time zero is when the client sent the question at sampling step two. On the direct path, the answer arrived in bursts separated by multi-second pauses. With this worker, ComfyUI paused for one Glimmer turn, then continued the same job.

### Other inputs and prompts

All rows below compare the same two servers with the same settings and a fresh process pair in each launch. We changed the language model, render or prompt, one at a time, without changing the worker. The [released alpha.5 worker](54-alpha5.md) is a separate experiment.

| Question during render | Pairs | First token | Longest pause | Full reply | Both outputs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Glimmer · Qwen Image | 4 | 1.73 → 1.25 s | 3.28 s → 22 ms | 10.52 → 3.61 s | 28.19 → 23.22 s |
| Glimmer · Wan video | 2 | 2.27 → 1.57 s | 4.75 s → 21 ms | 13.85 → 3.89 s | 37.63 → 28.63 s |
| Qwen 35B · Qwen Image | 2 | 2.94 → 2.93 s | 4.66 s → 20 ms | 9.01 → 4.36 s | 28.59 → 26.41 s |
| Glimmer · three files during Qwen Image | 2 | 10.23 → 3.41 s | 3.00 → 4.43 s | 20.13 → 10.22 s | 33.95 → 27.47 s |

Values are medians from **direct Windows → experimental VRAMShift**. First token and full reply start at the question. The pause is the longest gap between consecutive tokens in each response, summarized across launches. The clock for both outputs starts when the timed render is submitted and ends when both outputs finish. It excludes server startup, reference work and file download. We reversed which mode ran first across pairs.

The clearest result is sustained delivery. The 35B model had a first-token difference of just 12 ms. Each mode won one pair on that metric. Both VRAMShift replies finished more than four seconds earlier. These small samples describe this machine.

**Where did the cost go?** The first 16-token control call after the uninterrupted Glimmer image render took 2.83 seconds with VRAMShift and 0.73 seconds directly. The first handoff has much less history to use. Starting the clock at the reference render includes that control call, the reference image download and the timed test. That sequence went from 47.93 to 44.76 seconds, a 6.6% reduction. For the Wan job it went from 66.77 to 53.06 seconds. Qwen 35B changed from 49.86 to 49.07 seconds.

## A long prompt exposed a second bottleneck

Both 7,223-token reviews hit the four-second turn limit during decoding. The first Glimmer stream paused after token 88. ComfyUI got a turn, then Glimmer needed another restore. Answering sooner and streaming smoothly are separate goals.

The follow-up allows a busy high-priority writer to keep the GPU for up to twice its measured restore time beyond the usual four seconds, capped at two additional seconds. The worker fixes this allowance once on entry. An idle app can still yield early. A waiting renderer can wait longer before the next yield attempt. The limit controls when the scheduler tries to pause. A safe CUDA boundary is still required.

## Follow-up measurements

**On the revised build, both long replies finished in one GPU turn.** The longest streaming gap fell from 3.09 seconds directly to 22 ms with VRAMShift. As a control, llama.cpp by itself took 4.43 s directly and 4.41 s with VRAMShift. The improvement here comes from how the two processes share memory.

![Long code review with and without the revised worker](../media/return-review.svg)

We kept the original 20 launches above and made [12 new launches](../../evidence/auto-return-followup-4090.jsonl) with fresh direct controls. The two builds have separate measurements. All values below use the same clocks as the first experiment.

| Direct Windows → revised worker | Pairs | First token | Longest pause | Full reply | Both outputs |
| --- | ---: | ---: | ---: | ---: | ---: |
| Glimmer · three files during Qwen Image | 2 | 10.48 → 3.31 s | 3.09 s → 22 ms | 22.43 → 5.71 s | 37.24 → 24.09 s |
| Glimmer · Wan video | 1 | 1.87 → 1.49 s | 4.06 s → 21 ms | 12.08 → 3.80 s | 32.37 → 26.06 s |
| Qwen 35B · Qwen Image | 1 | 2.60 → 3.07 s | 4.86 s → 21 ms | 8.93 → 4.50 s | 28.09 → 26.69 s |
| Glimmer · Qwen Image | 2 | 1.73 → 1.24 s | 3.28 s → 21 ms | 10.54 → 3.55 s | 28.73 → 23.35 s |

Glimmer improved on all four measures in each of its five pairs. Across all six pairs, including Qwen 35B, the full reply and both outputs finished sooner.

The clock including the reference render and control improved from 55.29 to 43.96 s for the three-file review. Qwen 35B took longer on this clock (47.13 → 49.23 s). Direct Windows also produced its first token 0.47 s earlier in this follow-up. Its CUDA model buffer alone was about 20.8 GiB, leaving little room to retain the renderer.

All 32 launches across both builds and their controls produced the same token IDs, text and RGB hashes as their corresponding references. In each of those launches the timed reply finished before the original render ended. An independent observer recorded 6,601 process module samples. The worker was absent on both direct CUDA processes in every control. These results apply to the measured memory settings and do not establish a general speedup for a model running alone.

## Choosing priority and transfer size

Before packaging alpha.6 we tried preparing host memory earlier. We used the same machine and workloads in separate tuning runs. The 35B model left about 236 MiB of the worker's device budget for the renderer. The first high-priority handoff now prepares host memory even when the worker cannot keep a single mapping on the GPU.

| 35B tuning run | First token | Reply | Both outputs | With reference and control |
| --- | ---: | ---: | ---: | ---: |
| Prepare on partial save | 3.07 s | 4.50 s | 26.69 s | 49.23 s |
| Prepare on first large save | 2.80 s | 4.19 s | 23.34 s | 43.74 s |
| Allow one fifth of available host memory | 2.80 s | 4.29 s | 23.37 s | 43.95 s |

Each row is one observation. These exploratory runs informed the policy. They are separate from the paired evidence. Reserving more memory bought no clear improvement, so alpha.6 keeps the one-sixth cap. The clock including the reference still excludes app startup. The first save can shift work into startup.

A separate priority check on the three-file Glimmer review took 19.24 s with both processes at Normal, including a 4.67 s streaming gap. Giving the LLM High priority took 5.52 s with a 22 ms gap. Normal lets another waiting app get a turn earlier. To reproduce the interactive setting, [set the server priority](../automatic.md#prioritize-an-interactive-app) before launching. The paired measurements above all used High for the LLM.

## How the worker makes room

At step two the Glimmer process reported about 16 GiB of tracked allocations and ComfyUI about 13 GiB. The 24 GiB card could keep some of both. Moving the entire inactive process on every switch would copy the same bytes twice before completing the image.

1. **Measure demand.** Each process remembers the largest rounded allocation total it has held. An eligible returning process advertises its demand with a byte-range lock. When a process has released temporary buffers, its last observed size can be much smaller than the next peak. Requests above one third of the budget get a floor of five eighths for growth.
2. **Keep what fits.** Reserve the larger of 1 GiB or 10% of the card as headroom. On an eligible exclusive handoff, keep whole mappings up to the remaining budget after the incoming request. The worker splits large ordinary allocations into 256 MiB mappings at allocation time, preserving the application's address range. Application-owned CUDA handles remain whole. The existing shared path for small clients stays separate.
3. **Prepare transfers.** An allocator that has released most of its earlier peak can reserve page-locked host storage after yielding. A high-priority client can reserve storage for the dense part of its save. At most two workers per session may hold these buffers. Each allocation is capped at 14 GiB and one sixth of both available RAM and remaining commit at reservation time. A failed reservation leaves the pageable path available. Each restored range still gets exact readback.
4. **Handle pressure.** A third arrival, larger allocation or failed restore can trigger recall. The owner saves and unmaps its own remaining ranges before releasing its reservation. A timeout grants no fast-path credit. The driver still decides whether mappings fit. Unused staging buffers are eligible for retirement after 30 seconds. A parked process keeps the copy needed to restore.
5. **Protect the start of a reply.** A returning high-priority client gets a 280 ms startup guard against an idle yield and a 150 ms quiet interval, so a gap between requests to CUDA is less likely to trigger another switch. Only the follow-up build changes the time limit for busy high-priority writers.

These rules use allocation history, priority, session locks and the existing CUDA completion checks. They contain no executable names, tensor layouts, model IDs or framework callbacks. The Windows worker requires one visible GPU. Alpha.6 enables partial parking in the installer. It also lets an eligible large, exclusive writer prepare transfer storage on its first save, even before a peer has advertised its size. This can move some setup time to the first handoff. It does not grant permission to keep any additional VRAM. The Linux scheduling path is unchanged.

## What we measured

On 25 December 2026 we used a GeForce RTX 4090, Windows 11 build 26300, NVIDIA 621.47, a Core i9-14900KF and 128 GiB of system memory. We used llama-server.exe 1.2.0-dev (build 13468). Its SHA-256 was `878a29c04350baa0b5df0d6908173527c234df1002ee368098e1a8497ff10081`. We used the alpha.5 Rust controller and built the experimental worker on top of `f456105ff6a2231efd25cd208bdd0a284ee173e9`. The initial DLL SHA-256 was `cd86b97578170a2f0fafd98cc9cdcbb8113753171e39f1ad2c8d58f18408b786`. The revised DLL SHA-256 was `6eea388810c9350c30ab754801e45f581f677b78c7dca47d0a1ec9ddc89a8f85`.

Each launch started fresh processes in a private profile. We started llama.cpp, recorded a standalone response, started ComfyUI 0.49.0, ran an uninterrupted render, sent a control request and submitted a second render with the same seed. We used the progress event for that job to trigger the question. Both processes stayed up for another control request after completion. Decoding used 128 output tokens, greedy sampling, seed 42, prompt caching disabled and EOS ignored. We compared hashes of token IDs and text, all decoded RGB frames and the three 16-token control replies within each launch.

- **Glimmer** used Muse Glimmer 1.5 30B INT4 Q4_K, a 131,072-token context, one slot, three CPU threads and `-ngl 999`. The [short review](../../experiment/auto_fanout.py) used 197 input tokens. The [longer review](../../experiment/source_review.py) used three complete files.
- **Qwen** used a 26.87 GiB Qwen3.5 35B A3B Q6_K file with one 8,192-token slot, four CPU threads and `--cache-ram 0`. We let llama.cpp choose the offload split. All six paired Qwen 35B launches logged a 21,315.24 MiB CUDA model buffer. The user asked for a new shot of the same scene in a 139-token prompt.
- **ComfyUI** ran the [Qwen Image 2.1 workflow](../../workflows/qwen.json) at 1024 × 1024 with an eight-step LoRA or the [Wan 2.1 workflow](../../workflows/wan.json) at 320 × 192 for nine frames and 24 steps. The question arrived at step 2 or 6 respectively. Both sides used the native PyTorch allocator and disabled dynamic VRAM, async offload, pinned memory, custom nodes, previews and graph caching. The test compares identical engine settings. Changing ComfyUI memory options can change the image and the timings.
- **Controls** used the same Windows CUDA driver. We cleared inherited injection in both launch environments. Only managed workers received the test DLL, with high priority for llama.cpp and normal for ComfyUI. We checked loaded modules by process ID and sampled both processes independently throughout the run.

## Recheck the experiment

[Replay the paired evidence](../../evidence/auto-return-4090.jsonl) on any CPU. The [validator](../../tools/replay_return_window.py) checks launch order, input size, output comparisons, driver observations, GPU returns, individual token arrivals and timing arithmetic. The raw timed series is separate from the exploratory runs used to choose the policy.

```sh
python3 tools/replay_return_window.py
python3 tools/benchmark_charts.py --check
```

The optional [Windows pressure fixture](../../experiment/auto_return_check.py) needs an idle 24 GiB GPU. Build the packaged worker in WSL with CUDA headers and Zig, then run the fixture in a Windows Python environment. The dense idle-expiry test also needs 64 GiB of free RAM and commit.

```sh
bash experiment/build_windows_tool.sh --inference
```

```powershell
python -B experiment/auto_return_check.py --library build/nvsb-apps.dll --expire
```

The [Lean model](../../VRAMShift/ReturnWindow.lean) proves the arithmetic bounds on headroom, allocation partitioning, host slices and growth conditional on successful reservations. The hardware checks exercise driver behavior and data preservation. Only measurements establish timing.
