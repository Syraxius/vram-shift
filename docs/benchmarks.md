# GPU sharing benchmarks for local AI

Choose the question your machine needs to answer. Each study identifies the hardware, build, control and output checks. Times describe those workloads. A failure to allocate memory has no completion time.

| Decision | What to compare | Evidence |
| --- | --- | --- |
| Get a reply while a render is in progress | Compare the first token, longest pause, full reply and time to both outputs with the same apps launched directly | [Glimmer 30B and Qwen 35B with ComfyUI on Windows](experiments/55-return-window.md#alpha6-source-build) |
| See how RAM extends capacity | Follow tracked memory before, during and after a request on the same 24 GB GPU | [34.2 GiB across two processes on Windows](experiments/54-alpha5.md#the-full-wan-workflow) |
| Keep both apps loaded | Direct vs automatic at 2K and 8K context reservations | [Qwen + Wan, 8 GB Linux laptop](experiments/52-agent-render.md) |
| Decide when to enable sharing | Time the same request alone and during a video. Check both jobs and matching outputs | [Windows alpha.5 with 197 and 7,223 input tokens](experiments/54-alpha5.md) · [Earlier development build](experiments/53-windows-followup.md) |
| Keep coding through a long video | Time to a first token, a complete answer and both outputs | [26K-token Rust prompt](experiments/25-coding.md) · [320-trial Windows study](qualification.md#december-23-study) |
| Orchestrate a multi-step workflow | Time to the final image with three required replies | [Native sleep, llama-swap and two VRAMShift settings](#three-replies-and-one-image) |
| Choose one inference server or several | Hold the context pool fixed, then compare concurrency and startup separately | [One-server batching](experiments/49-local-agents.md) · [Two-server residency](experiments/50-arrival.md) |
| Leave sharing enabled | Compare direct and managed with no competing request | [Single-model controls](experiments/50-arrival.md#controls-and-output-checks) · [24 repeated batches](experiments/52-agent-render.md#what-matched) |
| Reduce memory pressure | Inspect the parked process and check restored output | [Windows long contexts](experiments/40-sparse.md) · [Verified zero regions](experiments/44-fills.md) |

[Hardware and app versions](qualification.md#tested-configurations) · [All experiments](experiments/README.md) · [Automatic setup](automatic.md) · [Verify a real workflow](automatic.md#verify-your-apps)

## How to read the results

Choose the comparison that answers your question. Use the same model, context, GPU offload, render settings and inputs across launch modes. Time both the first reply token and the last completed output. A faster reply can delay the image or video.

| Question | Control and result | What changes the interpretation |
| --- | --- | --- |
| Do GPU budgets help when both apps fit? | [RTX 4090, Windows](experiments/35-release.md#what-changes-if-both-apps-already-fit) · Two launches in each mode, eight concurrent pairs per launch. The minimum sampled free VRAM was 843 MiB in Standalone and 3,806 MiB with budgets. | Total time increased 0.54%. Free memory is a board-wide reading sampled every 50 ms. The workload used llama.cpp CPU expert offload in both modes. |
| Can the same servers finish more work? | [Windows image and reply](experiments/35-release.md#llamacpp-and-comfyui) · Overlapping submissions saved 35% with both requests ready at the start. At image step 2, overlap saved 23.3%. | Both arms used VRAMShift. At step 2 the image alone took 0.53 s longer on average. A different [GPU expert cache configuration](experiments/33-concurrent.md) took 8.9% longer overall, so the policy declined overlap. |
| Does CPU placement help? | [Basalt on Windows](experiments/35-release.md#basalt-inference) · At seven workers and 4,096 slots, spreading the same cores across more L2 caches saved 11.6% and 13.1% on two prompt sets. | The 95 to 133 tokens/s result also changes the worker count. Manually tuned Basalt was within 1.3%. At [9,000 slots](experiments/35-release.md#why-the-chart-stops-at-4096-slots), three of twelve token sequences differed from direct execution. That configuration is excluded. |
| How much can two servers save on Linux? | [RTX 4070 Laptop](experiments/35-release.md#two-llamacpp-servers) · With CPU offload, core placement saved 22.5% in sequence. Adding overlap saved 32.4% overall. | Full GPU offload was fastest for this small model. Overlap added 0.9% in that control and the controller declined it. |
| Will my agent answer during a render? | [Windows development comparison](qualification.md#december-23-study) · With 131K Glimmer launched first, the median first token arrived in 4.62 s when interrupted and 154.03 s when deferred. | Video took 8.91 s longer. Uncontended Wan exceeded the 5% overhead target. [Reserve settings can affect pixels](qualification.md#why-pixel-equality-is-still-a-gate). This study predates alpha.4. |
| Can I keep my LLM available on an 8 GiB Windows laptop? | [Qwen3 and Wan on Windows 11](experiments/36-windows-laptop.md) · Compare sleep and unload, priority handoffs and simultaneous launches. | ComfyUI ran its text encoder on the CPU. The VRAM reserve affected how much of the video model stayed on the GPU. |
| Does Linux managed memory help? | [Wan on Linux](experiments/35-release.md#linux-video) · CUDA Unified Memory reduced median first-token wait during interruption from 3.02 to 1.32 seconds. | With both workers resident, adaptive sharing and Standalone took 39 and 38 ms. Compare video completion times too. |

### Replay without a GPU

From a trusted checkout, run `python3 tools/replay_return_window.py` for the Windows handoff experiments or `python3 tools/evaluate.py --os windows` for the platform report. Use `--os linux` for Linux. These commands run on the CPU and need no models.

For the [alpha.6 comparison](experiments/55-return-window.md#alpha6-source-build), read `automatic.return_window.alpha6_source` in the Windows report. Each task lists `direct` and `high` medians in milliseconds. The adjacent `alpha6_source_pairs` field gives the number of launch pairs per task. `alpha6_faster_pairs` counts how often VRAMShift was quicker for each metric across the ten pairs. It includes the standalone reply and first control after the reference render.

| Field | What the clock measures |
| --- | --- |
| `first`, `reply` | From asking the question to the first token or to the complete reply |
| `gap` | Longest pause between consecutive tokens |
| `both` | From submitting the timed render until both results are ready |
| `sequence` | From submitting the earlier reference render, including the control request |
| `solo` | Time for the same reply before the renderer starts |

The Windows `automatic.alpha5` section covers earlier video reviews. Run `python3 tools/replay_release.py` for alpha.4 or see `alpha4` in the report. The Windows report also includes `headroom` and `first_run`. The separate `windows_matrix_d433ab5` study distinguishes completion and output checks from timing targets. [Evidence index](../evidence/README.md)

To measure another machine, [compare your own launch modes](test-your-stack.md#run-once) and [prepare a local summary](test-your-stack.md#contribute-another-gpu). Include your RAM capacity and free VRAM, app versions, model settings and GPU driver. Keep unsuccessful runs with the settings that produced them.

## Earlier builds

[Compare the Windows transfer pipeline and the Linux CUDA Unified Memory pilot](experiments/19-unified-memory.md) with the previous build. Each run includes three questions during a single render. The [concurrent baseline](experiments/19-unified-memory.md#when-the-apps-can-run-concurrently) shows when both apps can already coexist.

The earlier Linux tests measured both image and video requests. [Responding sooner during image generation](experiments/19-unified-memory.md#same-linux-package-alternating-settings) added 3.54 s to the full image workflow.

![Earlier CUDA Unified Memory comparison for Linux image and video jobs](media/unified-memory.svg)

**29.18 seconds for three required LLM replies and a finished Qwen image.** In four Windows trials with the Performance configuration, llama.cpp and ComfyUI stayed running throughout. [Replay the measurements](../evidence/README.md) or [review the checks](experiments/18-word-check.md).

**[Watch a 35-second handoff](media/handoff-4090.webm)** · [Raw events and timings](qualification.md) · [Compare approaches](choosing.md) · [Three LLM requests during one image](comparison.md)

On an RTX 4090, the packaged launcher started Glimmer with a 131K context and ComfyUI. After image step 2, Glimmer returned its first token in 4.31 seconds. The same render resumed at step 3 and matched the solo pixels. The recording shows live test telemetry from both servers being ready through the final checks. It captures one run.

## Planning two jobs on Linux

On a Linux RTX 4070 Laptop with CPU offload, [two Qwen3 servers](experiments/34-planning.md) took 62.01 seconds to finish 12 pairs sequentially. Distributing the same eight cores across L2 caches saved 21.7%. Adding overlap brought the saving to 32.1%. With full GPU offload this small model ran faster and overlap no longer helped.

## Concurrent inference and rendering

On a Windows RTX 4090, [12 mid-render questions](experiments/33-concurrent.md) with CPU expert offload took 83.05 seconds in sequence and 60.95 seconds with overlap, including the images. The [measured launch](cli.md#measured-concurrent-execution) accepted the first eight comparisons and saved 30.8% on four further pairs. On eight independent jobs per app, overlapping the requests saved 38.9%. The same policy declined a GPU expert cache configuration that lost all eight timing comparisons.

## Single-model inference

[CPU placement on Windows](experiments/32-inference-placement.md) reduced total time for 12 Qwen4 replies from 17.35 to 15.44 seconds with seven Basalt workers, and from 11.91 to 10.37 seconds on fresh prompts. The [alpha.4 rerun](experiments/35-release.md#basalt-inference) also measures direct Basalt at the same settings. Both comparisons used the same eight-core allowance and 4,096 GPU expert slots. Choose a larger GPU cache where possible. [Test your own CPU layout](oversize.md#tune-cpu-offload).

## A coding session during a render

[Run a 26K-token Rust follow-up](experiments/25-coding.md) with a warm context. During a 33-frame Wan render, all 256 tokens arrived in **8.89 s** with interruption and **151.56 s** with queuing. Both tasks finished in **181.11 s** and **177.34 s** respectively. One matched pair on a Windows RTX 4090.

## Three replies and one image

On a 24 GiB RTX 4090, every method ran the same four two-step ComfyUI jobs and waited for the same short Glimmer reply at steps 2, 4 and 6. The clock ran from the first submission after warmup to the final image, including all three handoffs and any server restarts. The decoded pixels and replies matched across methods.

| Method | Elapsed seconds per run | Mean | Original servers stayed running |
| --- | --- | ---: | --- |
| VRAMShift · Performance | 29.922, 28.703, 29.734, 28.344 | **29.18 s** | Both |
| VRAMShift · Conservative | 41.438, 40.610 | 41.02 s | Both |
| Native llama.cpp sleep and ComfyUI unload | 73.078, 73.985 | 73.53 s | Both |
| llama-swap v285 | 90.218, 87.187 | 88.70 s | Servers restarted |

The first row comes from [Experiment 18](experiments/18-word-check.md#cost-on-one-rtx-4090). The other rows come from the [earlier comparison](experiments/17-stream.md#three-required-replies) on the same card. Native coordination used a two-second sleep timer and ComfyUI `/free`. A separate native output check in Experiment 18 took 67.796 s. The chart keeps the original two-run reference group together. These are small samples for this workflow and these settings.

**Performance** and **Conservative** describe the two benchmark configurations. To reproduce either one, apply the corresponding [Windows transfer settings](cli.md#optional-windows-transfers) to both shared rows.

| Configuration | How it verifies restored data | Environment variable |
| --- | --- | --- |
| Performance | Checks data on the GPU and reuses matching saved blocks | `VRAMSHIFT_TRANSFER=split,zero,gpu-check,delta,overlap,stream` |
| Conservative | Reads back every byte for comparison, the default verification policy | `VRAMSHIFT_TRANSFER=zero,split,overlap,stream` |

The [strengthened checks](experiments/18-word-check.md#replaying-accidental-changes) detected all **62,914,560 synthetic changes** in the CPU replay. The CUDA scan matched the reference in **6,140 comparisons** on the RTX 4090 under WSL2. [What the arithmetic proof covers](experiments/18-word-check.md#what-changed).

## Three questions during one render

The [test client](../tools/check_stack.py) starts a timer at each sampler milestone in one continuous ComfyUI job. In the Performance runs it asks Glimmer immediately and the render pauses for each reply. In the queued control, the client records the same milestones, lets ComfyUI finish the image, then asks all three questions in order. Each timer stops at the first token of its own reply. The final column includes the image and all three complete replies.

| When Glimmer answered | Step 2 (s) | Step 4 (s) | Step 6 (s) | All work done (s) |
| --- | ---: | ---: | ---: | ---: |
| Pause to answer, run 1 | 3.281 | 1.859 | 2.032 | 28.157 |
| Pause to answer, run 2 | 3.547 | 2.000 | 1.782 | 28.719 |
| **Pause to answer, mean** | **3.41** | **1.93** | **1.91** | **28.44** |
| Wait for render, one control | 7.625 | 7.156 | 6.687 | 20.719 |

![Time to first token at steps 2, 4 and 6 with pauses and with questions queued](media/first-token.svg)

**Where did the 7.16 seconds at step 4 go?** The render had 1.828 s left. The next 5.328 s included switching the GPU back to Glimmer, answering the first question and starting the second reply. The queued control restored Glimmer with full byte readback. The pause runs used Performance transfers. The chart compares both workflows end to end, so the difference includes both scheduling and transfer settings.

[Raw requests and transfer counters](../evidence/windows-word-check-4090.json) · [Conservative on the earlier build](experiments/17-stream.md#three-interruptions-during-a-single-render) · [Reproduce both workflows](experiments/18-word-check.md#reproduce)

## Three live apps on one RTX 4090

[Three Performance runs](experiments/24-three-performance.md) used the packaged Rust controller on the same desktop. They tracked time from the LLM request to its first token, the end of the reply and the next image step. All three apps stayed running. The first token took 1.20–1.25 seconds. A [separate trace](experiments/09-three-workers.md) with an earlier controller and different pinning settings parked up to 46.9 GiB in RAM.

![Glimmer replying during two ComfyUI jobs in Performance mode](media/three-performance.svg)

### Earlier GPU timeline

In [one Windows trial](experiments/09-three-workers.md), Wan was sampling a video when a second ComfyUI process started a Qwen image. Glimmer answered during the image job. Both render jobs resumed under their original prompt IDs. The image and all 33 video frames matched archived solo outputs. The test used an explicit 6.5 GiB ComfyUI reserve for Wan and a 16K Glimmer context.

![Measured GPU grants for three simultaneous servers](media/three-way.svg)

The [raw trace](../evidence/three-way-4090.json) includes the cost of switching. Glimmer took 4.125 seconds to answer. The next image step arrived 8.047 seconds after the request. The [earlier attempt](../evidence/three-way-late-4090.json) missed its timing window. Run `python tools/evaluate.py --os windows` to replay these checks offline.

## What has actually worked?

Download [the interactive trace from Experiment 06](trace.html) and open the HTML file locally to follow the handoff between llama.cpp and ComfyUI.

On Windows 11 with one RTX 4090, Muse Glimmer 1.5 30B answered a request during a ComfyUI render. The **same render resumed at step 3**. Qwen Image matched the solo render pixel for pixel in both startup orders. These are single observations per order with a 16K context. They show the cost of a switch and how it affects response time.

| Request after step 2 | First token if deferred | First token if interrupted | Extra render time vs deferred |
|---|---:|---:|---:|
| [Qwen Image, Glimmer started first](../evidence/windows/qwen-16k) | 7.80 s | 5.50 s | 10.64 s |
| Qwen Image, ComfyUI started first | 7.63 s | 5.31 s | 9.98 s |
| [Wan video, Glimmer started first](../evidence/wan-4090) | 144.05 s | 7.42 s | 10.98 s |

**Wan can produce different pixels when available VRAM changes.** The [default configuration](experiments/08-handoff-cost.md) and the [131K comparison with a 6.5 GiB reserve](../evidence/windows-wan-131k-mismatch.json) both failed exact standalone equality. In the latter comparison, all three managed runs agreed across 33 frames. [Standalone replays](experiments/10-wan-pixels.md) reproduced the outlier pixel for pixel when ComfyUI split the two guidance predictions at just three steps. The release check still requires exact equality. The [16K replay and larger reserve trial](qualification.md#why-pixel-equality-is-still-a-gate) explain why we repeated the comparison. The [320-trial run with an 8.5 GiB reserve](qualification.md#320-trials-on-one-rtx-4090) passed all 80 matched comparisons. See the [earlier interruption trace](experiments/06-interrupt-image.md) and [synthetic 16 GiB restore measurements](experiments/07-restore-performance.md).

The [4090 hardware checks](experiments/08-handoff-cost.md#hardware-observations-on-20-december-2026) completed **1,001 Windows switches** and **1,004 WSL2 switches** with small synthetic CUDA workers. Both runs used the same physical RTX 4090.

On **native Linux with an 8 GiB RTX 4070 Laptop**, llama.cpp served Qwen3 4B while ComfyUI ran Qwen Image 2.1 and a reduced Wan 2.1 video workflow in sequence. Both [text first](../evidence/linux-pair-normal-4070.json) and [image first](../evidence/linux-pair-reverse-4070.json) preserved the same server instances during each run. All ten short text responses matched. One image and nine video frames matched across the two orders. The test checks output consistency across launches. An [incoming prompt during generation](../evidence/linux-overlap-4070.json) waited 14.471 s and completed after the renderer reached idle. The [standalone run](../evidence/linux-solo-4070.json) matched the shared text, image and all nine frames. These earlier tests used idle handoffs.

With [Linux interruption enabled on main](linux.md#experimental-render-interruption), all 12 requests returned during sampling. First tokens took 2.34–2.52 seconds. Waiting for idle finished the combined work sooner on both small workflows. The recorded times include all three replies.

On that laptop, [native Basalt RTX40](../evidence/linux-basalt-4070.json) also yielded the GPU to llama.cpp and returned the same short answer after a 1.241 s restore. This single test used Qwen4 35B at a 1,024-token context with SSD-backed experts. [Reproduction details](linux.md#native-basalt-pilot).

In a separate test, two PyTorch processes took turns with **4.5 GiB of synthetic weights each**. Six restores preserved all 27 GiB of checked weights and reproduced the linear layer outputs. Median driver restore time was 0.75 s before verification. [See the measurements and limits](linux.md#native-results).

## Should I try it?

| Your workload | Current evidence |
|---|---|
| Windows 11 x64, one NVIDIA GPU, local llama.cpp and ComfyUI, enough host RAM | [See the alpha.4 handoff](experiments/35-release.md#memory-and-priority) and [test your own pair](test-your-stack.md). |
| Linux x86-64, NVIDIA CUDA VMM | [Run the Linux kit](linux.md). The native tests cover [three small clients](../evidence/linux-4070.json) and [two PyTorch workers](../evidence/linux-checkpoint-4070.json). The [launcher pilot](linux.md#launch-local-servers) detects incoming work on the configured server port. |
| Glimmer 131K with Qwen Image | The [tray controller test](../evidence/tray-131k-4090.json) reused 65,538 cached tokens and resumed a busy renderer. A [separate near-limit test](experiments/08-handoff-cost.md) needed a pretokenized request to meet its timing window. |
| Basalt RTX40 | Both [Qwen](../evidence/basalt-qwen-4090.json) and [DeepSeek](../evidence/basalt-deepseek-4090.json) resumed after a small worker ran. [Qwen released 3.45 GiB of mappings](experiments/11-basalt.md) and DeepSeek needed a smaller test cache. Use between requests. |
| Wan video on Windows | On the 4090, [the unrestricted run changed pixels](qualification.md#why-pixel-equality-is-still-a-gate). With 8.5 GiB reserved, the 320-trial comparison matched all outputs. Windows results on 12 and 16 GiB GPUs are pending. |
| Arbitrary CUDA programs, distributed multi-process serving, SSD spill, attaching to running apps | Outside the current scope. |

For a machine-readable answer, use [compatibility.json](../compatibility.json). Run `python3 tools/evaluate.py --os windows` or select `linux` or `wsl2`. This replays saved event checks and recalculates measured transfer medians offline. It makes no changes and downloads nothing.
