# Experiment 55 · Glimmer answers while ComfyUI renders

**Glimmer reviewed three Python files during a Qwen Image render in 5.76 seconds with VRAMShift and 20.16 seconds directly on Windows.** The job finished sooner in both orders. The [earlier candidate](#alpha6-candidate) sometimes stalled on this prompt. We investigated the stall, [reserved more room for the desktop](#extra-space-for-the-desktop) and repeated the comparison.

## Alpha.6 source build

We started fresh processes for [ten pairs of runs](../../evidence/auto-alpha6-final-4090.jsonl) on an RTX 4090. The [README chart](../media/alpha6-review.svg) uses all ten pairs. VRAMShift improved all five timing measures in every pair in this series. Each cell gives the median **direct Windows → VRAMShift** for one workload.

| Task during render | Pairs | First token | Longest pause | Full reply | Both outputs | Including reference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Glimmer · Qwen Image | 2 | 1.72 s → 1.42 s | 3.28 s → 24 ms | 10.60 s → 3.77 s | 27.83 s → 22.04 s | 51.29 s → 42.58 s |
| Glimmer · Wan video | 3 | 2.09 s → 1.62 s | 4.24 s → 21 ms | 12.89 s → 3.93 s | 37.50 s → 27.17 s | 66.54 s → 50.28 s |
| Qwen 35B · Qwen Image | 3 | 3.15 s → 2.83 s | 4.72 s → 17 ms | 11.21 s → 4.28 s | 31.00 s → 24.19 s | 50.80 s → 45.60 s |
| Glimmer · three files during Qwen Image | 2 | 10.26 s → 3.30 s | 3.00 s → 23 ms | 20.16 s → 5.76 s | 35.49 s → 24.74 s | 55.62 s → 45.95 s |

- **First token and full reply** start at the question. Longest pause measures the biggest gap between consecutive tokens in each reply. The three-file review used 7,223 input tokens. The shorter questions used 139 or 197. All replies were 128 tokens.
- **Both outputs** starts at submission of the timed render and stops when both outputs are ready. The final column starts one render earlier and includes the reference download and control request. Neither includes server startup.
- **Outputs and isolation.** We compared every timed reply and decoded frame with its own uninterrupted reference, then with the earlier builds. All matched. We recorded 4,308 observations across the CUDA workers, including the actual Python interpreter. Direct controls loaded the system driver without the VRAMShift worker. All questions finished during the original render.
- **Build.** We cross-compiled the Windows worker from [`156d410`](https://github.com/Syraxius/vramshift-unified-memory/commit/156d41070f15c6dc4a3feec405a2ce7eb27c7e3e) and used the same controller and apps as in the earlier tests. Local DLL SHA-256 `5e037b2b723b407af95123143506c5c953dfca344bce1f649cbbb3f6c085b9bb`. GitHub builds the [release packages](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.6) separately. See [models, priorities and memory settings](#what-we-measured).

**How sensitive was the result?** The first direct 35B run overlapped a low-priority CPU test suite. We retained it and added a third pair. Across the two pairs without that overlap, median reply time was 11.60 s → 4.33 s and time to both outputs was 31.63 s → 24.62 s. The video controls varied too. Direct replies ranged from 12.42 to 16.55 seconds, so the chart uses the median of three pairs.

**What the speedup covers.** The medians above describe two apps contending for memory. With Glimmer running alone, the three-file reply took 4.44 s directly and 4.52 s with VRAMShift. The initial handoff after the reference render took longer with sharing. For the larger Qwen model, the initial 16-token control took 1.23 s → 3.33 s across the two pairs without the CPU test suite. Check [all launches](../../evidence/auto-alpha6-final-4090.jsonl) before applying the result to another workflow.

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

## Alpha.6 candidate

We repeated the comparison with the [Windows worker source at `3f2013a`](https://github.com/Syraxius/vramshift-unified-memory/commit/3f2013ad820e4afc72a9b441eed382fc4c6edd7c). This local cross-build used the same controller as the previous measurements. The worker SHA-256 was `cf47493cc7dfb3b24bdad94c4f603779d9c6811b025f149437e7c3511efeb272`. The installer is built separately on GitHub. The [12 fresh launches](../../evidence/auto-alpha6-return-4090.jsonl) include six direct controls. Across 2,527 observations of the CUDA processes, the direct controls used the Windows driver without the VRAMShift worker.

| Direct Windows → alpha.6 | Pairs | First token | Longest pause | Full reply | Both outputs | Including reference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Glimmer · Qwen Image | 1 | 1.28 s → 1.20 s | 3.09 s → 21 ms | 9.74 s → 3.52 s | 26.05 s → 20.83 s | 44.10 s → 40.05 s |
| Glimmer · Wan video | 1 | 1.96 s → 1.45 s | 4.07 s → 21 ms | 12.34 s → 3.76 s | 33.55 s → 24.72 s | 58.49 s → 50.64 s |
| Qwen 35B · Qwen Image | 2 | 3.23 s → 2.86 s | 4.73 s → 19 ms | 9.40 s → 4.28 s | 28.27 s → 23.37 s | 48.48 s → 43.62 s |
| Glimmer · three files during Qwen Image | 2 | 12.41 s → 13.71 s | 3.02 s → 21 ms | 23.78 s → 16.10 s | 36.40 s → 31.48 s | 54.58 s → 50.85 s |

Each cell shows the median for each method. Reply times start at the question. The clock for both outputs starts when the client submits the timed render. The last column starts one render earlier and includes an additional control request and download. Every reply arrived while its original render was still running. All answer and RGB hashes matched the earlier references. The short questions used 139 or 197 input tokens. The three-file review tests a longer input.

**What changed for the 35B model?** Preparing host memory on the first large save let the LLM start streaming earlier in both pairs. Including the first render and control, the median fell by 4.86 s. In that series the initial control alone still took longer with sharing (3.15 s versus 1.20 s). Standalone generation showed little benefit. For example, Glimmer's short review alone took 2.43 s with sharing and 2.44 s directly.

**Where did direct Windows win?** On the first long review, Glimmer answered in 5.50 s with sharing and 22.12 s directly. On the second, the managed answer took 26.70 s versus 25.45 s directly. Both outputs took 40.11 s versus 37.02 s. The second managed run regained the GPU after 1.20 s, then spent about 13.5 s in its first active turn and switched twice more before emitting the first token. Its longest pause *after* that token was only 21 ms. Process counters showed 192 MiB less dedicated GPU memory for Glimmer during this stall than during the first run. The counters alone cannot establish the cause.

## Extra space for the desktop

The first candidate used the full space left after subtracting the device reserve and the returning worker's request. To probe the slow first token we repeated the same multi-file question with an independent CUDA process holding a 384 MiB allocation. A second worker set aside an extra one eighth of the *remaining space*, rounded up to whole MiB. This reduces how much a suspended process keeps on the card. The returning process still has its entire original allowance.

| Launch order | First token | Reply | Both outputs |
| --- | ---: | ---: | ---: |
| Extra margin | 3.55 s | 5.95 s | 23.03 s |
| First candidate | 10.59 s | 18.64 s | 31.44 s |
| First candidate | 9.67 s | 12.68 s | 27.65 s |
| Extra margin | 3.27 s | 5.67 s | 23.10 s |

These [four exploratory runs](../../evidence/auto-alpha6-pressure-4090.jsonl) compare two policies within VRAMShift. The short-question chart uses direct Windows controls separately. All four timed replies and images matched their references. The third process verified its buffer after each launch. These launches recorded loaded modules at launch and completion, with no separate polling process. The extra margin helped in both orders under this load. It cannot guarantee a specific latency.

The released policy uses this extra margin on automatic Windows handoffs. It does not reserve memory from the driver. It only reduces the number of bytes that the inactive app is allowed to retain. The [Lean bound](../../VRAMShift/ReturnWindow.lean) and [native policy checks](../../tests/auto_window_stub.c) cover the rounding and total reservation. Whether Windows keeps the active allocations resident still depends on other GPU use.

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
2. **Keep what fits.** Reserve the larger of 1 GiB or 10% of the card as headroom. On an eligible exclusive handoff, keep whole mappings within seven eighths of the remaining budget after the incoming request in the final build. The worker splits large ordinary allocations into 256 MiB mappings at allocation time, preserving the application's address range. Application-owned CUDA handles remain whole. The existing shared path for small clients stays separate.
3. **Prepare transfers.** An allocator that has released most of its earlier peak can reserve page-locked host storage after yielding. A high-priority client can reserve storage for the dense part of its save. At most two workers per session may hold these buffers. Each allocation is capped at 14 GiB and one sixth of both available RAM and remaining commit at reservation time. A failed reservation leaves the pageable path available. Each restored range still gets exact readback.
4. **Handle pressure.** A third arrival, larger allocation or failed restore can trigger recall. The owner saves and unmaps its own remaining ranges before releasing its reservation. A timeout grants no fast-path credit. The driver still decides whether mappings fit. Unused staging buffers are eligible for retirement after 30 seconds. A parked process keeps the copy needed to restore.
5. **Protect the start of a reply.** A returning high-priority client gets a 280 ms startup guard against an idle yield and a 150 ms quiet interval, so a gap between requests to CUDA is less likely to trigger another switch. The follow-up and alpha.6 builds also extend busy high-priority turns.

These rules use allocation history, priority, session locks and the existing CUDA completion checks. They contain no executable names, tensor layouts, model IDs or framework callbacks. The Windows worker requires one visible GPU. Alpha.6 enables partial parking in the installer. It also lets an eligible large, exclusive writer prepare transfer storage on its first save, even before a peer has advertised its size. This can move some setup time to the first handoff. It does not grant permission to keep any additional VRAM. The Linux scheduling path is unchanged.

## What we measured

On 25 December 2026 we used a GeForce RTX 4090, Windows 11 build 26300, NVIDIA 621.47, a Core i9-14900KF and 128 GiB of system memory. We used llama-server.exe 1.2.0-dev (build 13468). Its SHA-256 was `878a29c04350baa0b5df0d6908173527c234df1002ee368098e1a8497ff10081`. We used the alpha.5 Rust controller and built the experimental worker on top of `f456105ff6a2231efd25cd208bdd0a284ee173e9`. The initial DLL SHA-256 was `cd86b97578170a2f0fafd98cc9cdcbb8113753171e39f1ad2c8d58f18408b786`. The revised DLL SHA-256 was `6eea388810c9350c30ab754801e45f581f677b78c7dca47d0a1ec9ddc89a8f85`.

Each launch started fresh processes in a private profile. We started llama.cpp, recorded a standalone response, started ComfyUI 0.49.0, ran an uninterrupted render, sent a control request and submitted a second render with the same seed. We used the progress event for that job to trigger the question. Both processes stayed up for another control request after completion. Decoding used 128 output tokens, greedy sampling, seed 42, prompt caching disabled and EOS ignored. We compared hashes of token IDs and text, all decoded RGB frames and the three 16-token control replies within each launch.

- **Glimmer** used Muse Glimmer 1.5 30B INT4 Q4_K, a 131,072-token context, one slot, three CPU threads and `-ngl 999`. The [short review](../../experiment/auto_fanout.py) used 197 input tokens. The [longer review](../../experiment/source_review.py) used three complete files.
- **Qwen** used a 26.87 GiB Qwen3.5 35B A3B Q6_K file with one 8,192-token slot, four CPU threads and `--cache-ram 0`. We let llama.cpp choose the offload split. All sixteen paired Qwen 35B launches logged a 21,315.24 MiB CUDA model buffer. The user asked for a new shot of the same scene in a 139-token prompt.
- **ComfyUI** ran the [Qwen Image 2.1 workflow](../../workflows/qwen.json) at 1024 × 1024 with an eight-step LoRA or the [Wan 2.1 workflow](../../workflows/wan.json) at 320 × 192 for nine frames and 24 steps. The question arrived at step 2 or 6 respectively. Both sides used the native PyTorch allocator and disabled dynamic VRAM, async offload, pinned memory, custom nodes, previews and graph caching. The test compares identical engine settings. Changing ComfyUI memory options can change the image and the timings.
- **Controls** used the same Windows CUDA driver. We cleared inherited injection in both launch environments. Only managed workers received the test DLL, with high priority for llama.cpp and normal for ComfyUI. We checked loaded modules by process ID and sampled both processes independently throughout the run.

## Recheck the experiment

[Replay the paired evidence](../../evidence/auto-return-4090.jsonl) on any CPU. The [validator](../../tools/replay_return_window.py) checks launch order, input size, output comparisons, driver observations, GPU returns, individual token arrivals and timing arithmetic. The raw timed series is separate from the exploratory runs used to choose the policy.

```sh
python3 tools/replay_return_window.py
python3 tools/benchmark_charts.py --check
```

### Run it with your own models

The [render test](../../experiment/auto_render.py) supports the Glimmer image and video cases on Windows. It starts private, temporary copies of both servers on free ports. Use an idle GPU, an existing installation of each app, and ComfyUI's Python environment with `psutil`, `aiohttp` and Pillow. Set the paths below to the local server executable, GGUF, ComfyUI folder, model path YAML and VRAMShift controller. Keep your usual account preferences in place.

```powershell
$inputs = @('--server', $server, '--model', $gguf, '--comfy', $comfy, '--paths', $paths,
            '--slot-context', '131072', '--agents', 'single', '--windows-static')
$task = @('--qwen-image', '--review-sources')
python -B experiment/auto_render.py @inputs @task --native-driver "$env:WINDIR\System32\nvcuda.dll" --result direct.json
if ($LASTEXITCODE) { throw 'Check the direct control before continuing' }
python -B experiment/auto_render.py @inputs @task --controller $controller --result shared.json
```

For a short image question, omit `--review-sources`. For the nine-frame Wan question, omit both task flags. Use new output paths for each experiment. The client verifies the loaded driver and worker, tracks the same two processes and checks the timed outputs against the uninterrupted references. Compare `agents.replies[0].digest` and `renders[1].rgb` across the two files before comparing the timings. For an image run, `token_events_ms` records arrival times at the client. An event can include more than one token.

To repeat the desktop pressure test, add `--pressure-mib 384` to **both** launches. Run from a temporary PowerShell session with `$env:CUDA_INJECTION64_PATH = $null`. This changes only the test shell. The controller still supplies the managed worker to the selected child processes. The test client holds a separate CUDA allocation, plus the overhead of its own context, until both servers exit.

### Check memory under pressure

The optional [Windows pressure fixture](../../experiment/auto_return_check.py) needs an idle 24 GiB GPU. Build the packaged worker in WSL with CUDA headers and Zig, then run the fixture in a Windows Python environment. The dense idle-expiry test also needs 64 GiB of free RAM and commit.

```sh
bash experiment/build_windows_tool.sh --inference
```

```powershell
python -B experiment/auto_return_check.py --library build/nvsb-apps.dll --expire
```

The [Lean model](../../VRAMShift/ReturnWindow.lean) proves the arithmetic bounds on headroom, allocation partitioning, host slices and growth conditional on successful reservations. The hardware checks exercise driver behavior and data preservation. Only measurements establish timing.
