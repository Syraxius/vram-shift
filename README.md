<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified Memory</h1>

<p align="center"><strong>Multiple AI workloads. One GPU. Zero restarts.</strong></p>

<p align="center">
  <a href="#will-it-work-on-my-gpu"><img src="https://img.shields.io/badge/CUDA-Windows_%2B_Linux-3975bb" alt="CUDA on Windows and Linux"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller_%2B_CLI-100%25_Rust-b94728?logo=rust&amp;logoColor=white" alt="Controller and CLI written in 100% Rust"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Formal_verification-Lean_4-405db8" alt="Formal verification of scheduling and memory handoffs in Lean 4"></a>
  <a href="docs/verification.md#run-the-checks"><img src="https://img.shields.io/badge/Unit_tests-Rust_%2B_Python-087f70" alt="Rust and Python unit tests"></a>
</p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml/badge.svg?branch=main" alt="Builds and tests" align="absmiddle"></a>
  &nbsp; <a href="LICENSE">Apache 2.0</a> &nbsp;·&nbsp; <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4">Download alpha.4</a> &nbsp;·&nbsp; <strong><a href="#setup-with-an-agent">Let your agent set it up</a></strong>
</p>

**Keep your local LLM running while ComfyUI generates images and video, even when the models won’t fit in VRAM together.**

VRAMShift is a **GPU memory manager and launcher for Windows and Linux**. It works alongside **llama.cpp, Basalt and ComfyUI**. Keep your quantization, caches and CPU offload. VRAMShift coordinates the apps at the **CUDA layer** so they can **oversubscribe VRAM** on your NVIDIA GPU.

**Run jobs together when they fit. Let them take turns when they don’t.** VRAMShift can move GPU data to system RAM, make room for a priority request and resume the same job. Your apps keep their usual APIs. No proxy, code changes or manual model reloads.

**Setting up a Windows AI PC?** Start with the [6.54 MiB portable kit](#quick-start) after the NVIDIA driver. Check GPU sharing before downloading any models. Then [plan a memory split](docs/cli.md#plan-a-shared-launch) for your first GGUF or install your engines as usual. Only apps you launch in shared mode participate.

| What you can do | Measured on one GPU |
| --- | --- |
| [Fit a bigger workflow](#can-two-models-finish-sooner-together) | **27 GiB LLM + image generation on a 24 GiB RTX 4090.** llama.cpp offloaded experts to the CPU. VRAMShift budgets left [2.9 GiB more VRAM free](docs/experiments/35-release.md#what-changes-if-both-apps-already-fit) at peak use, with a 0.54% increase in total time. |
| [Tune one model](#can-one-model-run-faster) | **95 → 133 tokens/s** on long Basalt replies with a limited GPU cache. We tuned the worker count and spread the same eight CPU cores across more caches. |
| [Get both results sooner](#can-two-models-finish-sooner-together) | **35% less time** on Windows when we overlapped eight image and reply pairs instead of sending the requests in sequence. On [8 GiB Linux](#how-much-does-cpu-placement-help-on-linux), core placement and overlap saved **32%** on two llama.cpp servers. |

**One GPU. Two renders in progress. One local LLM ready to answer.** [Glimmer started replying in 1.25 seconds](#what-ran-on-one-gpu). Both renders resumed.

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your agent uses a **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**. If something goes wrong halfway through, ask the agent to check it. With [interruption enabled](#will-it-work-on-my-gpu), **ComfyUI transparently resumes the same video generation after your agent replies.**

**[Set up with an agent](#setup-with-an-agent)** · [Install on Windows or Linux](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second demo**](docs/media/walkthrough.gif?raw=true) · [MP4](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Recorded GPU handoff](docs/media/handoff-4090.webm)

**[Watch a real run, uncut (1:34)](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs and timings](docs/local-agent.md#watch-a-real-codex-session)

Codex CLI and local Muse Glimmer review a Qwen Image 2.1 still and use it to start a Wan 2.2 video in ComfyUI. At step 5, Glimmer checks in. Watch the same video job continue at step 6. [Set up your own workflow](docs/local-agent.md#example-setup-for-codex-and-comfyui).

## Why VRAMShift?

Your inference engine knows how to run its model. It rarely knows that a second app is about to need 14 GiB for an image. **VRAMShift works alongside the optimizations you already use.**

| Keep using | What VRAMShift adds |
| --- | --- |
| **llama.cpp** with quantized GGUFs and CPU expert offload | [Plan how many layers fit](docs/cli.md#plan-a-shared-launch) while reserving space for the renderer. Keep your existing server URL, context and client. |
| **Basalt** with its own expert cache and streaming | [Place CPU workers across caches](#can-one-model-run-faster). When another app needs the GPU, preserve the supported GPU state and let Basalt keep managing its model. |
| **ComfyUI** with your workflows and model settings | [Share spare VRAM](#can-two-models-finish-sooner-together) or [pause a supported render](#when-you-need-to-change-course-mid-render) for a priority request. The original prompt ID survives. |
| **Your agent** with Codex, Claude Code, Hermes or another client | Let it [discover apps](skills/vramshift-discover/SKILL.md), start and stop individual servers and [follow an exact render job](docs/local-agent.md#wait-for-a-job-or-an-alarm) through the [Rust CLI](docs/cli.md). |

### When should I turn on GPU sharing?

- **One model at a time.** Keep your usual shortcuts or choose **Standalone**. You can [inspect a model and plan CPU offload](docs/cli.md#plan-a-shared-launch) without changing how it starts.
- **Two jobs that fit.** [Compare ordinary concurrent launches](docs/test-your-stack.md#run-once) with a measured pair. Check both outputs and the time until both jobs finish. If they finish at similar speeds, [compare free VRAM](docs/experiments/35-release.md#what-changes-if-both-apps-already-fit).
- **Your agent needs the GPU back mid-render.** Set a higher priority for the LLM. In an earlier Windows test, [one image and three required replies](#when-your-agent-needs-an-answer-before-it-can-continue) took **29.18 s** with priority handoffs and **73.53 s** with llama.cpp sleep and ComfyUI unload.

## Setup with an agent

Paste this into a coding agent with access to your machine.

```text
Set up https://github.com/Syraxius/vramshift-unified-memory using
AGENTS.md and a verified portable release. Check my GPU when idle.
Find my local AI apps and ask which to add. If I have none, report
the check and stop. Preserve my settings, ports and running jobs.
With my approval, compare my usual launch with VRAMShift using my
own models. Check outputs, time to first reply and time to finish
all jobs. Recommend which apps to run in shared mode and why.
```

The [setup skill](skills/vramshift-setup/SKILL.md) covers verification and rollback. Your agent can [add apps](skills/vramshift-add-app/SKILL.md) and [operate them](skills/vramshift-operate/SKILL.md) without opening the tray. VRAMShift includes the launcher, controller and CLI. Bring your own models and agent.

**Evaluating a machine?** Check [supported configurations](compatibility.json). From a trusted checkout, run `python tools/evaluate.py --os windows` or `python3 tools/evaluate.py --os linux` to [verify recorded results offline](evidence/README.md). The `alpha4` section separates the two platforms. Run the hardware check below to test the local GPU.

## Quick start

[**Download VRAMShift Unified Memory alpha.4**](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4) for Windows or Linux. The installers and portable kits have GitHub build attestations. Windows Setup installs per user and needs WebView2. The executables have no Authenticode signature. [Verify your download](docs/install.md#verify-a-release-download) or [build from source](docs/alpha.md#reproduce-the-desktop).

| Platform | Installer | Portable |
| --- | --- | --- |
| [Windows x64](docs/install.md#windows) | [Windows Setup (.exe)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/VRAMShift-Setup-x64.exe) | [Windows ZIP](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-windows-x64.zip) |
| [Linux x64](docs/install.md#linux) | [Debian / Ubuntu (.deb)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-amd64.deb) | [Linux tarball](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-x64.tar.gz) |

1. **Check the GPU.** With the GPU idle, open [Diagnostics](tray/README.md#check-gpu-sharing). Three small workers switch 11 times and verify 72 MiB. You can do this without any models.
2. **Add your apps.** Choose **Add app** and enter each working launch command. Start the app from its row when the original server is stopped. Give the LLM higher priority if you want it to answer mid-render.
3. **Try a handoff.** Open [Compatibility](tray/README.md#check-compatibility), choose an existing workflow and start the apps through VRAMShift. On Linux, [enable interruption](docs/linux.md#experimental-render-interruption) on the ComfyUI row first.

**Prefer PowerShell?** From the verified Windows ZIP’s extracted folder, with the GPU idle, run the package and GPU checks. No models, Python or administrator access required.

```powershell
.\vramshiftctl.exe check
.\vramshiftctl.exe check-gpu
```

On an RTX 4090 the two commands took [6.87 seconds at the median](docs/experiments/35-release.md#before-adding-any-apps) across three empty profiles. All passed and the app lists stayed empty. [Check a real handoff](docs/test-your-stack.md) separately.

To return to a direct launch, finish the request, stop that row and use your usual shortcut. [Verify, upgrade or uninstall](docs/install.md)

![VRAMShift Unified Memory on Windows. Muse Glimmer is running in llama.cpp, two ComfyUI workers are parked in RAM and Basalt is ready to launch.](docs/media/desktop.png)

*Example configuration with [measured per-app memory](docs/experiments/09-three-workers.md). You choose the apps and their priorities.*

[Desktop guide](tray/README.md) · [Headless operation](docs/cli.md) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

The [alpha.4 rerun](docs/experiments/35-release.md) uses the published builds on Windows and native Linux. Each comparison keeps the model and inputs fixed. Times exclude server startup. Earlier studies are identified separately. [Replay the results](evidence/README.md) or [measure your own apps](docs/test-your-stack.md).

### What ran on one GPU?

**A video, an image and a local LLM.** On a 24 GiB RTX 4090, we started Wan 2.1 in ComfyUI, then Qwen Image 2.1 in a second ComfyUI instance. Two steps into the image, we asked Muse Glimmer 1.5 a question.

![One Windows alpha.4 test. Glimmer started replying in 1.25 seconds and finished in 1.70 seconds. The image advanced to the next step in 3.55 seconds.](docs/media/alpha4-three.svg)

Glimmer started replying in **1.25 s**. The same image and video jobs resumed, with their original prompt IDs. The reply, the image and all **33 video frames** matched their solo controls. [One alpha.4 run in Performance mode](docs/experiments/35-release.md#memory-and-priority).

<details>
<summary>See the original three-run study and how much moved to RAM</summary>

![Three earlier Performance runs on a Windows RTX 4090. Glimmer started replying in 1.22 s, finished in 1.66 s and the image advanced in 3.33 s.](docs/media/three-performance.svg)

In [three earlier runs](docs/experiments/24-three-performance.md) the first token arrived in **1.20–1.25 s**. In [a separate trace](docs/experiments/09-three-workers.md), VRAMShift parked up to **46.9 GiB in RAM**. That trace used different pinning settings and an older controller.

![Wan paused for Qwen Image, then Glimmer answered. The image resumed first, followed by the same video.](docs/media/three-way.svg)

</details>

### Can two models finish sooner together?

**Eight images and eight LLM replies took 35.62 s together, down from 54.78 s in sequence.** On a 24 GiB RTX 4090, llama.cpp kept most experts of a 27 GiB Qwen3.5 35B model on the CPU. That left room for ComfyUI to generate a 640 × 512 image while the LLM generated 64 tokens.

![Windows on alpha.4. The mean time per pair dropped from 6.85 to 4.45 seconds when both requests were ready, and from 6.78 to 5.20 seconds when the question came at step two.](docs/media/alpha4-images.svg)

**If both apps already fit, what do you gain?** We ran both at once with and without VRAMShift. The lowest free VRAM we measured rose from **0.82 to 3.72 GiB** with 5 GiB for llama.cpp and 15 GiB for ComfyUI. An image and a reply took **4.45 s Standalone** and **4.48 s with VRAMShift** on average. [Two launches per mode, eight pairs each](docs/experiments/35-release.md#what-changes-if-both-apps-already-fit).

**Ask during a render.** In a second test we asked at step 2 of 8. The first token arrived before the image finished **12 out of 12 times**. Median wait fell from **2.64 s to 0.66 s**. The image itself took 0.53 s longer on average. Every reply and decoded image matched.

The sequential comparisons kept both servers running and sent the question after the image finished. [Measured overlap](docs/cli.md#measured-concurrent-execution) checks local timings and output hashes before approving a pair. An earlier [GPU expert cache test](docs/experiments/33-concurrent.md) took 8.9% longer with overlap, so VRAMShift declined it.

### How much does CPU placement help on Linux?

On an **8 GiB RTX 4070 Laptop**, two llama.cpp servers shared eight CPU cores. One ran part of Qwen3 4B on the CPU. Spreading each server’s cores across both L2 caches saved **22.5%** in sequence. Adding overlap brought the total saving to **32.4%**. All paired replies matched.

![12 pairs of requests on Linux. Grouped cores took 62.42 seconds, spread cores took 48.39 seconds and adding overlap took 42.20 seconds.](docs/media/alpha4-linux.svg)

With full GPU offload, this small model ran fastest. Overlap added **0.9%**, and VRAMShift declined it. [See the control](docs/experiments/35-release.md#two-llamacpp-servers) · [Plan a shared launch](docs/cli.md#plan-a-shared-launch)

### Can one model run faster?

**Basalt went from 95 to 133 tokens/s** on six long Qwen4-35B-A3B replies with a 4,096-slot GPU expert cache. We changed Basalt’s own worker count from four to seven and used the [CPU planner](docs/cli.md#plan-a-shared-launch) to spread eight cores across four L2 caches.

![12 original and 12 fresh prompts in Basalt. With seven workers spread over four L2 caches, the two sets took 15.21 and 10.33 seconds with VRAMShift, versus 15.15 and 10.20 seconds with the same manual tuning.](docs/media/alpha4-basalt.svg)

The two changes together saved **27.8% and 30.3%** on the two sets. With seven workers fixed, placement alone saved **11.6% and 13.1%**. All 24 replies matched. Applying the same tuning by hand in Basalt came within 1.3% of these times. You can keep that tuning when you need GPU sharing too.

At 9,000 slots, three replies differed from native Basalt. We [excluded that setting](docs/experiments/35-release.md#why-the-chart-stops-at-4096-slots) from the timing comparison.

[See all cache sizes and controls](docs/experiments/35-release.md#basalt-inference) · [Tune llama.cpp expert placement](docs/oversize.md#llamacpp-expert-placement)

### When you need to change course mid-render

> “Wait, this is for a phone. Are we rendering in landscape?”

An answer during the render gives you time to correct the next shot, check a setting or investigate a stalled workflow. In a **131K Glimmer session**, pausing Wan to answer cut the median wait for the first token from **154.03 s to 4.62 s**. The render took **8.91 s longer**.

![Windows RTX 4090 with Glimmer launched first. Ten runs per mode. Pausing Wan saved 149.41 seconds of waiting.](docs/media/video-reply.svg)

In the [latest 320-trial Windows study](docs/qualification.md#320-trials-on-one-rtx-4090), all 80 matched sets agreed on pixels and replies. This development build exceeded the 5% target for overhead on Wan with no competing request. The [alpha.4 tests](docs/experiments/35-release.md) use separate packages and workloads.

<details>
<summary>Long coding answers and short image renders</summary>

With a 26K-token Rust session in context, Glimmer returned **256 tokens in 8.89 s** during a Wan render. Waiting for the video first took **151.56 s** for the same reply. Finishing both tasks cost 3.77 s extra. [One earlier matched pair](docs/experiments/25-coding.md).

In an earlier image test we asked three questions. Pausing after step 4 cut the mean wait from 7.16 s to 1.93 s. If there’s no urgency, finishing the image first can save total time.

![Time to first token at steps 2, 4 and 6. The queued delay includes remaining rendering and reply queue time.](docs/media/first-token.svg)

[See the different transfer settings and timings](docs/benchmarks.md#three-questions-during-one-render).

</details>

### When your agent needs an answer before it can continue

**Three replies and one image in 29.18 s.** In an earlier Windows study, VRAMShift Performance took **67% less time** than llama-swap v285 and **60% less time** than native llama.cpp sleep and ComfyUI unload.

Every method ran four two-step Qwen Image jobs. At steps 2, 4 and 6, the next stage waited for the same short Glimmer reply. The clock included all three handoffs and any server restarts. The replies and decoded pixels matched across methods.

![Mean time to finish the staged workflow on Windows. VRAMShift Performance 29.18 s, Conservative 41.02 s, native sleep and unload 73.53 s, llama-swap v285 88.70 s.](docs/media/workflow-time.svg)

Windows RTX 4090 · 24 GiB · means after warmup. Performance used [opt-in GPU verification](docs/experiments/18-word-check.md) across four runs. Conservative used byte-for-byte checks. Each of the other configurations had two earlier runs on the same card. [All timings and settings](docs/benchmarks.md#three-replies-and-one-image).

### What changes with CUDA Unified Memory?

On **Linux with an 8 GiB RTX 4070 Laptop**, we asked Qwen3 three questions during each Wan video. When taking turns, enabling CUDA Unified Memory for llama.cpp cut the median wait from **3.02 s to 1.32 s**. With space for both apps, VRAMShift kept them resident and the wait fell to **39 ms**.

![Five modes on Linux. Wan and three replies finished in 16.01 seconds queued, 30.98 with pauses, 20.07 with Unified Memory, 13.28 sharing the GPU and 13.13 in Standalone mode.](docs/media/alpha4-video.svg)

Standalone was just as responsive at **38 ms**. Sharing keeps priority handoffs available if [memory pressure increases](docs/experiments/20-adaptive.md). All **15 videos and 45 replies** matched the control. [Release tests and settings](docs/experiments/35-release.md#linux-video)

<details>
<summary>Does Unified Memory help image generation too?</summary>

[Earlier paired runs](docs/experiments/19-unified-memory.md#same-linux-package-alternating-settings) saw shorter waits for Qwen Image, though the complete image workflow took 3.54 s longer.

![Earlier Ubuntu-compatible Linux test on an RTX 4070 Laptop. Enabling Unified Memory helped video completion time and lengthened image completion time.](docs/media/unified-memory.svg)

</details>

### Can a single CUDA allocation exceed VRAM on Windows?

**One 25 GiB buffer on a 24 GiB RTX 4090.** With the [Windows host extension](docs/cli.md#windows-host-extension), a CUDA kernel crossed the boundary between 16 GiB of VRAM and 9 GiB of RAM using a single pointer. After two other processes used the GPU, the original worker resumed and verified every byte.

![Two Windows tests. A 25 GiB allocation used 16 GiB of VRAM and 9 GiB of RAM. In a separate test 13.26 GiB of a 17.16 GiB snapshot came from the model file.](docs/media/alpha4-memory.svg)

For a real model, [Glimmer used 2.48 GiB of additional RAM](docs/experiments/23-windows-extension.md#glimmer-and-comfyui) above a 16 GiB VRAM budget in an earlier test. When host memory is the constraint, [reuse unchanged weights from the original model file](#what-if-the-models-add-up-to-more-than-vram-and-ram-combined).

[More benchmarks](docs/benchmarks.md) · [Raw measurements](evidence/README.md) · [Why Wan pixels can change under memory pressure](docs/experiments/10-wan-pixels.md)

## Will it work on my GPU?

VRAMShift is a good fit if your models run individually but hit [CUDA out of memory](docs/choosing.md#can-this-help-with-cuda-out-of-memory) together. By default, each workload needs enough room on its turn. Parked apps can use system RAM and, optionally, their original model files.

For a single allocation that exceeds VRAM, see the [experimental Windows host extension](#can-a-single-cuda-allocation-exceed-vram-on-windows) and [Linux managed memory](docs/linux.md#cuda-unified-memory-for-llamacpp).

Open [Compatibility](tray/README.md#check-compatibility) to see your GPU, driver, free VRAM and available system RAM. [Compare tested setups](docs/qualification.md#tested-configurations) or [try a handoff with your own models](docs/agents.md#verify-a-real-handoff).

| Platform | What to use |
| --- | --- |
| [Windows 11](docs/qualification.md) | Start llama.cpp and ComfyUI through VRAMShift. Give llama.cpp higher priority to interrupt supported image and video renders. |
| [Native Linux](docs/linux.md) | Supported servers switch at idle by default. To let higher-priority llama.cpp requests [pause and resume ComfyUI](docs/linux.md#experimental-render-interruption), enable interruption on the ComfyUI row in alpha.4. |
| [Basalt RTX40](docs/benchmarks.md#should-i-try-it) | Tested with Qwen and DeepSeek on Windows and Qwen on Linux. The amount of VRAM reclaimed depends on cache settings. |

Launch each app through VRAMShift from the start. Existing processes cannot join a session. This alpha covers selected CUDA paths. [Check the tested configurations](compatibility.json) and [known limits](docs/release.md#known-failure-boundaries) before running long jobs.

[Multiple GPUs](docs/gpu-groups.md) are experimental. The scheduler can assign apps to different cards or group the cards used by a split model. Each allocation returns to its original GPU. This path has passed simulations and awaits physical dual-GPU tests.

### Is this like unified memory on a Mac?

A discrete NVIDIA GPU still has its own VRAM. VRAMShift keeps supported apps available by deciding which data needs to be there right now. The memory an app sees depends on its allocator and settings.

- **Windows** can save and restore tracked allocations. The [optional host extension](docs/cli.md#windows-host-extension) lets a supported CUDA allocation span VRAM and RAM. The GPU accesses the RAM portion over PCIe.
- **Native Linux** can use [NVIDIA CUDA Unified Memory](docs/linux.md#cuda-unified-memory-for-llamacpp) for eligible allocations. The driver moves pages on demand while VRAMShift schedules the apps.

### What if the models add up to more than VRAM and RAM combined?

[File-backed snapshots](docs/cli.md#optional-windows-file-backing) can help when system RAM gets tight. In one Windows test, **77% of Glimmer’s snapshot** matched its original GGUF model file. VRAMShift released **13.26 GiB** of duplicate snapshot data, leaving **3.90 GiB** in private storage while ComfyUI ran.

In principle, that lets you keep models open whose combined size exceeds physical VRAM plus RAM. Windows still needs space for a full save if an app changes every chunk. [See what we measured and what determines the limit](docs/experiments/16-file-backing.md#how-much-can-fit).

### Can I use two LLMs or add an audio model?

You choose the combination. Give each server its own port and priority. The launcher has integrations for llama.cpp, Basalt and ComfyUI, plus an [experimental CUDA option on Windows](docs/cli.md#definitions-and-telemetry). For two LLMs, audio or a custom workload, review the [tested configurations](compatibility.json) and [check a round trip](docs/agents.md#verify-a-real-handoff) with your own apps.

## How VRAMShift shares GPU memory

Clients connect directly to your servers. On Windows, VRAMShift transparently intercepts and orchestrates supported CUDA calls inside each app. On native Linux, the default scheduler uses [CUDA process checkpoints](docs/linux.md#experimental-render-interruption).

![On Windows, VRAMShift Unified Memory intercepts supported CUDA calls from llama.cpp, Basalt and ComfyUI. It moves data between GPU VRAM and system RAM and can read unchanged data from the original model file on SSD.](docs/media/windows-handoff.svg)

When a higher-priority app needs the GPU, VRAMShift waits for a safe point. It can save the paused app’s data in RAM, then restore it at the same GPU addresses. With [file backing](docs/experiments/16-file-backing.md) enabled, it can read unchanged blocks from the original model file on an SSD. Changed blocks stay in RAM. The model file is read-only.

### What happens if the scheduler stops mid-render?

Starting with **alpha.3**, each managed app has its own guardian. If the scheduler exits, VRAMShift reconnects a new one while the apps keep their processes and GPU assignments. Your agent can keep watching the original job. VRAMShift never resubmits the prompt.

We [stopped the scheduler twice on an RTX 4090](evidence/windows-scheduler-recovery-4090.json) with three CUDA test workers running. All three kept their original processes. All six readbacks matched the original data.

Open **Activity** or run `vramshiftctl status` to see what recovered and what needs attention. If an app itself crashes, continuing from a saved file requires [an app that supports checkpoints](docs/recovery.md#resume-an-app-checkpoint). [See how recovery works](docs/recovery.md).

## Inside a GPU handoff

The [Rust controller and CLI](runtime/) use a [Lean scheduling policy](VRAMShift/Desktop.lean). The desktop and agents operate the same catalog. Here’s what happens between a launch and a resumed CUDA request.

| Stage | How it works |
| --- | --- |
| **Inspect the model** | [Read GGUF or safetensors headers](docs/cli.md#plan-a-shared-launch) without loading weights onto the GPU. For supported GGUF layouts, calculate the largest whole-layer split within supplied memory bounds, including space for the other app. |
| **Tune CPU offload** | [Choose physical cores across L2 caches](docs/experiments/35-release.md#basalt-inference), check the effective CPU mask and compare worker counts with the same prompts. Each engine keeps its own kernels, quantization and caches. |
| **Decide what can overlap** | [Measure two rounds](docs/cli.md#measured-concurrent-execution) of sequential and concurrent work, compare output hashes and check time to both results. Optional limits cover the slowest reply and background job. |
| **Admit or take turns** | [Check live headroom](docs/experiments/20-adaptive.md) before sharing. If pressure rises, fall back to priority scheduling. Experimental [GPU groups](docs/gpu-groups.md) reserve a split model’s devices together and preserve the original GPU of each allocation. |
| **Pause safely** | On Windows, [gate supported CUDA submissions](docs/experiments/13-safe-handoff.md#windows-handoff) and wait for outstanding operations. On Linux, [checkpoint eligible processes](docs/linux.md#experimental-render-interruption) through the driver. |
| **Make room** | [Compact small Windows allocations](docs/experiments/29-compact.md) to reduce mapping overhead. [Retain selected blocks](docs/experiments/14-adaptive.md) in spare VRAM or [map eligible cold data to RAM](docs/experiments/23-windows-extension.md#adaptive-placement-at-handoffs). Hot and uncertain blocks return to VRAM. |
| **Avoid duplicate copies** | [Reuse unchanged blocks](docs/experiments/15-tiles.md) and [match weights against read-only model files](docs/experiments/16-file-backing.md). Linux [custom streaming checkpoints](docs/experiments/34-planning.md#hardware-and-limits) can skip 64 KiB zero pages inside mixed tiles on supporting drivers. |
| **Move less at a time** | [Stream restores](docs/experiments/17-stream.md#what-changed) into VRAM as the outgoing workload releases space. On Linux, eligible [CUDA Unified Memory](docs/experiments/19-unified-memory.md) allocations can use driver-managed demand paging. |
| **Verify before resuming** | The default Windows path compares restored bytes. [Performance mode](docs/experiments/18-word-check.md) checks eligible regions on the GPU. A failed check can trigger a full comparison on retry. Unverified work stays paused. |
| **Recover the session** | [Per-app guardians](docs/recovery.md) preserve workers across a scheduler restart. Agents can [track a ComfyUI job by ID](docs/local-agent.md#wait-for-a-job-or-an-alarm) without submitting it twice. |
| **Check the policy** | [Lean 4 proofs](docs/verification.md#what-lean-verifies) cover modeled scheduling, capacity, device placement and lossless page encoding under stated assumptions. [Tests and hardware replays](evidence/README.md) exercise the controller, native workers and real applications. |

## Evaluate or contribute

- [Compare approaches](docs/choosing.md) for model swapping, GPU job queues and CUDA memory management.
- [Replay recorded tests](evidence/README.md) without a GPU, [prepare a compact report](docs/test-your-stack.md#contribute-another-gpu) or [report a hardware result](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml).
- [Inspect the Lean proofs](docs/verification.md#what-lean-verifies) for scheduling and memory safety properties. [Run the checks](docs/verification.md#run-the-checks) before contributing.

[Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
