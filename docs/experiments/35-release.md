# Experiment 35 · What stacks with the framework?

**A 27 GiB language model in llama.cpp and a ComfyUI render shared a 24 GiB RTX 4090.** The model used llama.cpp’s CPU expert offload. VRAMShift checked whether the two workers could stay resident. Overlapping independent requests saved **35.0%** compared with sending them one at a time to the same warm servers.

[Measurements](../../evidence/alpha4.json) · [Offline replay](../../tools/replay_release.py) · [Release](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4) · [Plan a launch](../cli.md#plan-a-shared-launch)

## What we ran

Tests on 23 December 2026 used published **alpha.4** components from [75f6cc3](https://github.com/Syraxius/vramshift-unified-memory/commit/75f6cc34b185b1cacffe9bb5ed85ebb5e250ca35). We verified the Windows ZIP and Linux tarball against their GitHub attestations. The archive records manifest hashes. Application timings run from request submission on loaded servers to completion, except separately identified first tokens, engine decode rates and model loads. These measurements address three different decisions.

| Decision | Comparison | What stayed fixed |
| --- | --- | --- |
| Can both jobs finish sooner? | Serial and overlapping requests | Same engines, same input pairs, same GPU budgets within each configuration |
| Can I speed up CPU offload? | Basalt worker count, core placement and sharing on or off | Same eight-core allowance, model and cache within each comparison |
| Can an agent get an answer while a render continues? | Wait, pause or keep both apps resident | Same prompts, workflows, hardware and output checks within each platform |

- **Windows 11 build 26300**, RTX 4090 24 GiB, driver 621.47, i9-14900KF, 128 GiB RAM. Test workers ran at below-normal priority on eight efficiency cores. llama.cpp `b4db4eb`, ComfyUI `d165b10a4d38dd71a2e3202429fe8ce187b2cfb5` and Basalt RTX40 v0.3.10. Model settings match the linked fixtures below.
- **Linux Mint 22.3**, RTX 4070 Laptop 8 GiB, driver 595.112.07, i9-13900H, AC power, llama.cpp `1e74fb875`. We used the same local models and workflows as [the Linux planning study](34-planning.md) and [video tests](20-adaptive.md). The host must expose the CUDA runtime and cuBLAS versions required by its llama.cpp build.

These are observations on two machines. Differences in launch flags, GPU reserve, system load and precision can change the result. A faster workflow does not establish simultaneous CUDA kernel execution. A successful comparison does not establish that VRAMShift alone caused a gain that also involved framework tuning.

## Before adding any apps

We extracted the verified **Windows alpha.4 ZIP** (6,855,327 bytes) and used three separate, empty VRAMShift profiles on the RTX 4090. Each had its own local app data directory. The executable search path contained only the Windows and System32 directories. From the extracted folder, with the GPU idle, we ran the following in PowerShell.

```powershell
.\vramshiftctl.exe check
.\vramshiftctl.exe check-gpu
```

The two commands together took **6.864, 6.867 and 6.914 seconds** of wall time including process startup. The first checks the package and local policy. The second used three CUDA workers and verified 72 MiB across 11 switches. All three runs passed. We timed just these checks, excluding download, extraction, the two catalog queries and the planning steps below. This tests GPU sharing on the machine. [Test a real app pair](../test-your-stack.md) separately.

We then used an existing Qwen3.5-35B-A3B Q6_K file without starting llama.cpp. `tune inspect` found 733 tensors and 40 expert layers of 630 MiB each. Given example reserves of 4,000 MiB for the rest of the LLM and 15,360 MiB for a second app, [`tune capacity`](../cli.md#plan-a-shared-launch) suggested **3 expert layers on the GPU and 37 on the host**. The planned 5,890 MiB includes the LLM reserve. Measure your own peaks before applying the split.

All three profiles had zero apps and the same catalog revision before and after testing. [Recorded checks and plans](../../evidence/first-run-windows.json) · [Replay the samples](../../tools/replay_release.py)

## llama.cpp and ComfyUI

Qwen3.5-35B-A3B Q6_K and [Qwen Image 2.1](../../workflows/qwen.json) ran on the 4090. Each image used eight sampling steps at 640 × 512. The LLM produced 64 tokens per question. For each pair we measured from submitting the image until the later of the full reply and the saved image. The serial client waited for the image before asking. The overlap client asked at execution start or after the second sampler step. Both used VRAMShift. These trials measure the value of overlap when admission succeeds.

| Trigger | Pairs | Serial total | Overlap total | Saved | Median wait for first token |
| --- | ---: | ---: | ---: | ---: | ---: |
| Image starts | 8 | 54.78 s | 35.62 s | 35.0% | 3.68 s → 0.74 s |
| Step 2 | 12 | 81.33 s | 62.38 s | 23.3% | 2.64 s → 0.66 s |
| Step 2, more layers in VRAM | 12 | 78.77 s | 66.69 s | 15.3% | 2.53 s → 0.77 s |

The first two rows used six llama.cpp threads, 39 host expert layers and budgets of 5,120 and 15,360 MiB. The last used seven threads, 37 host expert layers, an explicit CPU mask and 5,850 and 15,360 MiB. Both mid-render tests passed the two-round screen. Each restarted only the disposable ComfyUI worker with the approved profile and exercised four additional prompt pairs. The last row is a separate release check and changes several variables together.

All 32 concurrent requests returned a token before image completion. The original and fresh suites reverse which mode goes first. All decoded pixels and reply digests matched their paired controls. Across the first step-2 comparison, images took 37.93 s in sequence and 44.29 s when also answering. Choose sequential requests if the image itself must arrive as soon as possible.

![Mean elapsed time per image and reply](../media/alpha4-images.svg)

### What changes if both apps already fit?

We used the same two engines, command lines, CPU allowance and eight input pairs in four fresh launches. In Standalone mode the launcher starts each application directly, with no CUDA interception or working set limits. In shared mode the budgets were 5 GiB for llama.cpp and 15 GiB for ComfyUI. The first launch is the first row of the table above. The three additional launches followed later the same day, in the order shown below.

| Launch | Eight pairs in sequence | Eight pairs together | Lowest free VRAM when together |
| --- | ---: | ---: | ---: |
| 1 · VRAMShift | 54.78 s | 35.62 s | 3,806 MiB |
| 2 · Standalone | 54.06 s | 35.50 s | 843 MiB |
| 3 · Standalone | 54.24 s | 35.78 s | 967 MiB |
| 4 · VRAMShift | 56.19 s | 36.04 s | 4,053 MiB |

The concurrent runs averaged **4.45 s per pair Standalone** and **4.48 s with VRAMShift**. Across the 16 concurrent pairs per mode, VRAMShift took **0.54% longer** overall. Its lowest sampled free VRAM was **2,963 MiB higher** (3,806 versus 843 MiB). The 35% time saving above comes from overlapping requests. Here the main benefit of the budgets was keeping more VRAM free at similar speed. All images and replies matched across both launch modes. Each setting repeated the same eight inputs twice.

The [runner](../../experiment/joint_windows.py) sampled physical free VRAM across the whole card through NVML about every 50 ms during each timed request pair. We excluded warmup and used the minimum over all concurrent samples for each setting. Other GPU activity and sampling intervals can affect these readings. The two engines can adapt their own memory use. We did not measure a third job in this test.

## Basalt inference

We used Qwen4-35B-A3B NVFP4 and Basalt’s own expert streaming with a 4,096-slot GPU cache. The engine ran directly or with the published Windows worker in compact mode using the [inference fixture](../../experiment/basalt_inference.py). This isolates the worker without a competing app or the desktop. The [CPU planner](../cli.md#plan-a-shared-launch) suggested the spread mask. The launcher and CPU guard applied the corresponding masks to both native and managed controls.

| Basalt configuration | 12 original | 12 fresh |
| --- | ---: | ---: |
| Direct, 4 workers on 2 L2 caches | 21.08 s | 14.83 s |
| Compact, 4 workers on 2 caches | 21.00 s | 14.84 s |
| Compact, 7 workers on 2 caches | 17.21 s | 11.89 s |
| Compact, 7 workers on 4 caches | 15.21 s | 10.33 s |
| Direct, 7 workers on 4 caches | 15.15 s | 10.20 s |

The first suite ran top to bottom and the second ran in reverse. Each launch loaded the model, warmed it up once, then generated 12 replies. All token sequences agreed across the five launches in each suite. For the six 192-token replies we divided 1,152 tokens by combined engine decode time. The resulting **95.1 → 132.6 tokens/s** is the combined change from the first to the fourth row. Placement alone saved 11.6% and 13.1% at seven workers. Native Basalt with equivalent manual tuning performed similarly. The sharing worker alone did not accelerate decoding.

### Why the chart stops at 4,096 slots

We also ran **eight launches at 9,000 slots**. At both four and seven workers, three long-input requests out of twelve (`p2048`, `p1536`, `p3072`) produced different token sequences between native Basalt and the VRAMShift worker. Standard and compact workers agreed at each fixed worker count and layout. Repeating the four-worker native run and seven-worker compact run reproduced their respective tokens. No model swap occurred during these requests.

These controls rule out compact mapping as the sole difference in these runs. They do not establish the underlying cause. We exclude this entire cache size from the speedup comparison. For exact output requirements, use direct launch at this setting until you have verified your own workload. The underlying replies are represented only by generated-token counts and SHA-256 digests. See the [earlier worker comparison](30-inference.md) for the distinction between native, standard and compact.

## Two llama.cpp servers

We repeated [Experiment 34](34-planning.md) on the Linux release in grouped, spread, spread, grouped order, followed by a full GPU control. For the CPU-offload comparison we kept 18 layers of the first Qwen3 4B server on the GPU, with four efficiency cores per process. The second server used full offload. The first generated 32 tokens, the second 64. The overlapping client asked after 80 ms. The sequential client waited for the first answer.

| Core layout | Pairs | First server alone during its turn | Both sequential | Both overlapping |
| --- | ---: | ---: | ---: | ---: |
| Grouped | 12 | 52.32 s | 62.42 s | 56.46 s |
| Spread | 12 | 38.19 s | 48.39 s | 42.20 s |
| Spread, both fully on GPU | 6 | 2.70 s | 7.79 s | 7.86 s |

All four CPU-offload runs qualified and each extra validation pair matched. The validation pairs are excluded from the table. The six full GPU pairs were faster per request. The controller declined overlap there. Changing GPU offload can change results, so the full GPU run uses its own controls.

## Linux video

The same RTX 4070 Laptop also ran [a Windows comparison](36-windows-laptop.md) with CPU text encoding. The two operating systems used different launch settings, so compare modes within each study.

[Wan 2.1 1.3B](../../workflows/wan-4070.json) generated nine 320 × 192 frames in 50 steps. The client requested a short deterministic Qwen3 reply at steps 5, 20 and 35. Each mode ran three times with fresh processes. We kept the 2 GiB ComfyUI reserve and used 3,150 and 3,980 MiB working sets for adaptive sharing. The shared LLM used four efficiency cores. Standalone used normal process scheduling without a shared affinity setting, so it is a practical control and cannot isolate scheduling overhead.

![Wait for replies and time to finish the video across five modes](../media/alpha4-video.svg)

All 45 replies and 15 decoded videos matched. Both interruption modes completed three handoffs per render. The managed run used CUDA Unified Memory for llama.cpp and checkpointed the renderer. Adaptive kept both workers resident with zero handoffs. Standalone finished in 13.13 s, adaptive in 13.28 s. Prefer an ordinary concurrent launch when it fits reliably and no priority handoff is needed. The chart shows medians. Individual sequential totals were 24.39, 15.92 and 16.01 seconds. The longest run was retained.

## Memory and priority

- **One buffer.** [A Windows test](../../experiment/adaptive_smoke.py) wrote and read 25 GiB through one CUDA allocation across 16 GiB of VRAM and 9 GiB of RAM. A kernel inverted 64 MiB across the boundary. Two other CUDA workers took turns, and all bytes verified afterwards. This tests an allocation, independently of model offload.
- **Three applications.** With [Performance settings](24-three-performance.md), Glimmer 1.5 30B at 16K context replied during Qwen Image sampling, itself interrupting a 33-frame Wan 2.1 video. The first token arrived in 1.250 s, the reply completed in 1.703 s and image step 3 arrived after 3.547 s. Video time including both interruptions was 227.594 s. This was one release run. Tokens, decoded image and video matched the references. All three workers kept their identities.
- **8 GiB GPU.** On Linux, Basalt ran a 34,384,265,959-byte Qwen model using its own streaming. VRAMShift handed the GPU to llama.cpp and restored the original Basalt process. Its two response hashes matched. This was a handoff test, separate from the Windows throughput test.
- **File backing.** The [earlier Glimmer snapshot](16-file-backing.md) in the README illustrates a different feature. It measures private snapshot bytes replaced by file references. The operating system may cache those pages. No total workload larger than system RAM plus VRAM was benchmarked here.

## Reproduce

Use a verified [alpha.4 kit](../install.md) on an idle GPU and isolated catalogs. Keep existing app profiles untouched. Replace machine-specific paths and CPU IDs with your own.

| Test | Procedure |
| --- | --- |
| Windows image and reply | [Experiment 33](33-concurrent.md#reproduce-on-windows) with `--preload --independent` then `--preload --confirm`. For the direct control repeat the independent command twice with `--standalone`, then once more without it. For the 37-layer comparison add `--host-experts 37 --llm-mib 5850 --threads 7 --llm-cpus 16,20,24,28,17,21,25,29` to the second command. Set `VRAMSHIFT_GLIMMER_HOME` to a disposable test folder. |
| Windows Basalt | [Experiment 32](32-inference-placement.md#reproduce-on-hardware) with `--mode native` and `--mode compact` and the release kit’s DLL. Use `--first` for grouped cores. Use the release `tune cpus` output for spread cores. Select the worker counts above and repeat with `--fresh`. |
| Windows memory and three-way handoff | Run `python experiment/adaptive_smoke.py KIT --extension --large` and the [three-process fixture](24-three-performance.md#reproduction) separately. |
| Linux pair | [Experiment 34](34-planning.md#reproduce) using the release kit and the same launch order given above. |
| Linux video | [Stack check](../test-your-stack.md) with the Wan graph and `--steps 5 20 35`. Use `--mode sequential` for the reference, then interrupt with and without [managed memory](../linux.md#cuda-unified-memory-for-llamacpp), [adaptive](20-adaptive.md) and concurrent Standalone. |
| Linux Basalt | [Dedicated profile and runner](../../tools/linux_basalt_pair.py). |

Run `python3 tools/replay_release.py` from the checkout to check the archive without a GPU. Run `python3 tools/benchmark_charts.py --check` to verify that the published figures match it. The [320-trial development matrix](../qualification.md#320-trials-on-one-rtx-4090) has its own replay and is kept separate from these results.
