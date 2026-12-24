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

**VRAMShift is a GPU memory layer for local AI on Windows and Linux.** Run a local LLM, generate images and render video on the same NVIDIA GPU, even when the models won’t fit in VRAM together.

**Start with the NVIDIA driver and [VRAMShift](#quick-start). Add your engines as you go.** Plan how much VRAM to give your first model, save launch settings for each app and let your agent manage them from the [CLI](docs/cli.md). Already running llama.cpp, Basalt or ComfyUI? Bring your existing launch commands.

**You choose which apps share the GPU.** Your existing shortcuts still work. VRAMShift coordinates supported workloads at the **CUDA layer** alongside each engine’s quantization, caching and CPU offload. No API proxy or app changes.

**[Set up with an agent](#setup-with-an-agent)** · [Windows and Linux downloads](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

## From your first model to a full workflow

| What you want to do | How VRAMShift helps |
| --- | --- |
| **Fit a larger model** | Inspect a GGUF before loading it. [Plan which layers to keep on the GPU](docs/cli.md#plan-a-shared-launch) and how much space to leave for another app. |
| **Tune one model** | Compare memory, CPU and cache settings with [the same prompts and output checks](#can-one-model-run-faster). Keep the engine’s own optimizations. |
| **Finish two jobs sooner** | Run compatible workloads together when their budgets fit. [Eight images and eight LLM replies](#can-two-models-finish-sooner-together) took **35% less time** together than in sequence. |
| **Keep your agent available** | Oversubscribe VRAM by parking GPU data in system RAM. Give the LLM priority so it can [answer during a render](#when-you-need-to-change-course-mid-render), then resume the same job. |

**New in [source builds](docs/cli.md#compare-memory-layouts-and-run-more-than-two-apps)** · If two of three apps fit, keep one resident while the other two share the remaining space. With three llama.cpp servers, [18 replies took 61% less time on Windows and 40% less on Linux](#what-if-only-two-of-three-apps-fit) than on alpha.4.

**Already running two apps at once?** In a [Windows test with llama.cpp and ComfyUI](docs/experiments/35-release.md#what-changes-if-both-apps-already-fit), setting GPU budgets left **2.9 GiB more VRAM free** at peak use. An image and a reply averaged **4.48 s** with VRAMShift and **4.45 s** running both apps directly.

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your agent can keep its **local LLM** running to orchestrate the whole job. It directs a **local image model**, reviews the still and passes it to a **local video model**. You can ask a question halfway through. With [interruption enabled](#will-it-work-on-my-gpu), **ComfyUI transparently resumes the same video generation after your agent replies.**

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second demo**](docs/media/walkthrough.gif?raw=true) · [MP4](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Recorded GPU handoff](docs/media/handoff-4090.webm)

**[Watch a real run, uncut (1:34)](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs and timings](docs/local-agent.md#watch-a-real-codex-session)

Codex CLI and local Muse Glimmer review a Qwen Image 2.1 still and use it to start a Wan 2.2 video in ComfyUI. At step 5, Glimmer checks in. Watch the same video job continue at step 6. [Set up your own workflow](docs/local-agent.md#example-setup-for-codex-and-comfyui).

## Why VRAMShift?

Each engine knows how to fit its own model. VRAMShift lets you plan for **all the apps you run on the same machine**. You and your agent share the same saved commands, memory budgets, priorities and live status.

| Keep using | What you can do from VRAMShift |
| --- | --- |
| **llama.cpp** with quantized models and CPU expert offload | [Reserve VRAM for the next app](docs/cli.md#plan-a-shared-launch) when choosing a layer split. Keep your usual server URL and context. |
| **Basalt** with its own expert cache and streaming | [Spread CPU workers across caches](#can-one-model-run-faster) and keep that tuning when sharing the GPU. |
| **ComfyUI** with your workflows and model settings | [Share spare VRAM](tray/README.md#share-vram-or-take-turns) or pause a supported render for a priority request. The prompt ID stays the same. |
| **Codex, Claude Code, Hermes or your own agent** | [Find local apps](skills/vramshift-discover/SKILL.md), manage individual servers and [follow a ComfyUI job by ID](docs/local-agent.md#wait-for-a-job-or-an-alarm). |

### When should I turn on GPU sharing?

**Install once and choose per app.** Use **Standalone** for a direct launch. Use shared mode to give an app a GPU budget or priority. With measured budgets and enough room, eligible apps can run concurrently. When memory gets tight, they take turns. [How scheduling works](docs/cli.md#adaptive-scheduling-on-a-single-gpu)

For a coding agent, the difference is most visible when the next step depends on an answer. In an [earlier Windows comparison](#when-your-agent-needs-an-answer-before-it-can-continue), completing one image and three required replies took **29.18 s** with priority handoffs and **73.53 s** with llama.cpp sleep and ComfyUI unload.

## Setup with an agent

Paste this into a coding agent with access to your PC.

```text
Set up https://github.com/Syraxius/vramshift-unified-memory as the GPU
memory manager for my local AI apps. Follow AGENTS.md, verify the
portable release and check my GPU when idle. Find my installed engines
and models. Use automatic sharing if this version supports it. Ask
which apps to test and whether any should be excluded.
Keep my settings, ports and running jobs intact. If I have no apps yet,
report the GPU check and stop. Otherwise, with my approval, plan memory
budgets and test my usual workload. Compare output, response time,
free VRAM and completion time against my current setup.
```

The [setup skill](skills/vramshift-setup/SKILL.md) covers installation, verification and rollback. Use the [discovery skill](skills/vramshift-discover/SKILL.md) as you install more engines. Your agent can [monitor live processes and set rules](skills/vramshift-operate/SKILL.md) with the tray closed. For the alpha.4 launcher, it can [add apps](skills/vramshift-add-app/SKILL.md). Models and agents stay under your control.

## Quick start

[**Download alpha.4**](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4) after installing your NVIDIA driver. Choose the installer for desktop shortcuts or the portable kit for a self-contained folder. [Verify the GitHub build attestation](docs/install.md#verify-a-release-download) before opening a package. Windows builds have no Authenticode signature. [Build from source](docs/alpha.md#reproduce-the-desktop)

| Platform | Installer | Portable |
| --- | --- | --- |
| [Windows x64](docs/install.md#windows) | [Windows Setup (.exe)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/VRAMShift-Setup-x64.exe) | [Windows ZIP](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-windows-x64.zip) |
| [Linux x64](docs/install.md#linux) | [Debian / Ubuntu (.deb)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-amd64.deb) | [Linux tarball](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-x64.tar.gz) |

1. **Check your PC.** Open [**Diagnostics**](tray/README.md#check-gpu-sharing) in VRAMShift with the GPU idle. Three small workers verify 72 MiB across 11 switches. No model downloads required. The Windows desktop uses WebView2.
2. **Add an engine in alpha.4.** Install your apps normally. Choose [**Add app**](tray/README.md#add-your-first-app) and select the executable that uses CUDA, its working folder and its arguments. For ComfyUI, choose its Python interpreter and include `main.py` in the arguments. Keep using your usual editor, chat client or browser.
3. **Set priorities.** Give the LLM higher priority if you want answers during renders. Start the saved rows when the original servers are stopped. On Linux, [enable interruption](docs/linux.md#experimental-render-interruption) on the ComfyUI row. Open [Compatibility](tray/README.md#check-compatibility) to plan a [test with your own apps](docs/test-your-stack.md).

**Source builds after alpha.4** run a GPU check on first launch. Once it passes, [automatic sharing](tray/README.md#automatic-gpu-sharing) turns on by default. Open your apps as usual. Supported CUDA processes appear and disappear automatically, with no app list to maintain. Restart existing apps to include them. Windows and [native Linux](docs/linux.md#automatic-sharing) can pause a supported workload and restore it on demand while both apps stay open. On an 8 GiB RTX 4070 Laptop running Linux, Qwen3 4B answered mid-render and ComfyUI resumed the same Wan 2.1 job. [All nine frames matched the uninterrupted render.](docs/verification.md#linux-mid-render-test)

### Use the tools before loading a model

Extract the verified **6.54 MiB Windows ZIP**. With the GPU idle, run these commands in that folder. The Rust CLI works without Python, administrator access or the desktop.

```powershell
.\vramshiftctl.exe check
.\vramshiftctl.exe check-gpu
.\vramshiftctl.exe status
```

The first two commands took [6.87 seconds at the median](docs/experiments/35-release.md#before-adding-any-apps) on an RTX 4090 across three empty profiles. `status` reports device memory, check results and configured apps. On Linux, use [`./vramshiftctl`](docs/cli.md#find-the-command).

**Have a GGUF already?** The [capacity planner](docs/cli.md#plan-a-shared-launch) reads the model header without loading weights onto the GPU. In our Qwen3.5 35B example, reserving 4,000 MiB for the rest of the LLM and 15,360 MiB for ComfyUI gave a split of **3 expert layers on the GPU and 37 on the CPU**.

<details>
<summary>Preview a split in PowerShell</summary>

Use a local GGUF with uniform routed experts. Replace the path and example allowances with your measured peaks in MiB. Use zero for the last number to plan for just one app.

```powershell
.\vramshiftctl.exe tune inspect ".\model.gguf"
.\vramshiftctl.exe tune capacity ".\model.gguf" 4000 15360
```

The result gives the number of GPU and host layers. Apply the split with your engine’s own flags, then check actual usage at your usual context size. The preview leaves saved commands and running apps unchanged.

</details>

[Install, upgrade or uninstall](docs/install.md) · [Compare launch modes](docs/test-your-stack.md#run-once) · [CLI for agents and scripts](docs/cli.md)

![Automatic GPU sharing with a live list of CUDA processes, an exclusion button and a priority rule](docs/media/automatic.png)

*Source build after alpha.4. Example dashboard using [measured per-app memory](docs/experiments/09-three-workers.md).*

[Desktop guide](tray/README.md) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

[Windows and Linux results](docs/experiments/35-release.md) · [How to read the comparisons](docs/benchmarks.md#how-to-read-the-results) · [Replay the data](docs/benchmarks.md#replay-without-a-gpu) · [Test your own apps](docs/test-your-stack.md)

Application timings start with warm servers. Unless labeled otherwise, results use the published **alpha.4** kits. Each comparison uses the same inputs on the same machine.

### What if only two of three apps fit?

**Source build** · Keep the highest-priority server on the GPU. Let the other two take turns in a second [lane](docs/cli.md#keep-other-apps-running-during-a-handoff). We sent six batches of three simultaneous requests to separate llama.cpp processes running Qwen3 4B. Each reply was 32 tokens. All 18 replies matched on each machine.

![Total time for 18 replies. Windows RTX 4090 went from 39.70 to 15.43 seconds. Linux RTX 4070 Laptop went from 52.35 to 31.32 seconds.](docs/media/gpu-lanes.svg)

**Changing where the cache lives helped even more.** On Windows, using llama.cpp’s own CPU attention cache for one server let all three keep their weights on the GPU at 32K context. The batches took **4.61 s** with VRAMShift and **4.75 s** with the same settings applied directly. The graph holds cache settings fixed to isolate scheduling. [All runs, planner selections and direct controls](docs/experiments/37-lanes.md)

### What ran on one GPU?

**One GPU. Two renders in progress. One local LLM ready to answer.** On a 24 GiB RTX 4090 we started Wan 2.1 in ComfyUI, then Qwen Image 2.1 in another ComfyUI instance. Two steps into the image, we asked Muse Glimmer 1.5 a question.

![One Windows alpha.4 test. Glimmer started replying in 1.25 seconds and finished in 1.70 seconds. The image advanced to the next step in 3.55 seconds.](docs/media/alpha4-three.svg)

Glimmer started replying in **1.25 s**. Both renders resumed with their original prompt IDs. The reply, image and all 33 video frames matched their solo runs. [One Performance mode run](docs/experiments/35-release.md#memory-and-priority) · [Earlier repetitions and memory timeline](docs/benchmarks.md#three-live-apps-on-one-rtx-4090)

### Can two models finish sooner together?

**Eight images and eight replies took 35.62 s together, down from 54.78 s in sequence.** On a 24 GiB RTX 4090, llama.cpp kept most experts of the 27 GiB Qwen3.5 35B model on the CPU. ComfyUI generated a 640 × 512 image while the LLM wrote 64 tokens. Both modes used VRAMShift.

![Windows on alpha.4. The mean time per pair dropped from 6.85 to 4.45 seconds when both requests were ready, and from 6.78 to 5.20 seconds when the question came at step two.](docs/media/alpha4-images.svg)

- **With both apps running concurrently**, budgets of 5 GiB for llama.cpp and 15 GiB for ComfyUI raised the lowest sampled free VRAM from **0.82 to 3.72 GiB**. Average time per pair was 4.45 s in Standalone and 4.48 s with VRAMShift. [Two launches per mode](docs/experiments/35-release.md#what-changes-if-both-apps-already-fit)
- **When a question arrived at step 2 of 8**, the median wait fell from 2.64 s to **0.66 s** compared with waiting for image completion. All 12 replies started before the image finished. The image took 0.53 s longer on average. Every image and reply matched. [How to measure an app pair](docs/cli.md#measured-concurrent-execution)

In a [source build with separate CPU sets](docs/experiments/37-lanes.md#llamacpp-and-comfyui), the same eight images and replies took **35.56 s together** and **56.12 s in sequence**. All pixel and text hashes matched. The images alone took longer during overlap.

### How much does CPU placement help on Linux?

On an **8 GiB RTX 4070 Laptop**, two llama.cpp servers shared eight CPU cores. One ran part of Qwen3 4B on the CPU. Spreading cores across both L2 caches saved **22.5%** in sequence. Overlapping requests brought the total saving to **32.4%**. All paired replies matched.

![12 pairs of requests on Linux. Grouped cores took 62.42 seconds, spread cores took 48.39 seconds and adding overlap took 42.20 seconds.](docs/media/alpha4-linux.svg)

With full GPU offload this small model ran fastest. Overlap added 0.9% and VRAMShift declined it. [Compare both configurations](docs/experiments/35-release.md#two-llamacpp-servers)

### Can one model run faster?

**Source build** · [`tune balance`](docs/cli.md#compare-measured-settings) compares your engine’s own settings under a memory budget. With Qwen3 4B at 32K context and a 3,900 MiB limit, it selected eight CPU threads. Six held-out replies took **3.24 s**, down from **3.73 s** with two threads. Direct llama.cpp took 3.28 s with the same tuning. [Settings and output checks](docs/experiments/37-lanes.md#one-server)

**Basalt went from 95 to 133 tokens/s** on six long Qwen4-35B-A3B replies with 4,096 GPU expert slots. We increased Basalt’s worker count from four to seven and used the [CPU planner](docs/cli.md#plan-a-shared-launch) to spread the same eight cores across four L2 caches.

![12 original and 12 fresh prompts in Basalt. With seven workers spread over four L2 caches, the two sets took 15.21 and 10.33 seconds with VRAMShift, versus 15.15 and 10.20 seconds with the same manual tuning.](docs/media/alpha4-basalt.svg)

With seven workers fixed, placement alone saved **11.6% and 13.1%** on two prompt sets. All 24 replies matched. The same tuning by hand came within 1.3% of the managed times. At 9,000 slots, three replies differed from native Basalt. We [excluded that setting](docs/experiments/35-release.md#why-the-chart-stops-at-4096-slots) from the speed comparison.

### When you need to change course mid-render

> “Wait, this is for a phone. Are we rendering in landscape?”

With a **131K Glimmer session**, pausing Wan for an answer cut the median first-token wait from **154.03 s to 4.62 s**. The video took **8.91 s longer**. That gives your agent time to check the settings or correct the next shot.

![Windows RTX 4090 with Glimmer launched first. Ten runs per mode. Pausing Wan saved 149.41 seconds of waiting.](docs/media/video-reply.svg)

In this [320-trial Windows development study](docs/qualification.md#december-23-study), all 80 sets matched on output. With no competing request, Wan exceeded the 5% overhead target. [Long coding replies](docs/benchmarks.md#a-coding-session-during-a-render) · [Three questions in one render](docs/benchmarks.md#three-questions-during-one-render)

### Can I do this on an 8 GiB Windows laptop?

**Qwen3 4B answered all six requests during two Wan 2.1 renders.** With ComfyUI’s text encoder on the CPU, priority handoffs cut the median wait for the first token from **7.24 s** with native sleep and unload to **0.88 s**. Finishing each video and its three replies took **7.20 s longer** on average. Every decoded frame and reply matched the control.

**If both apps fit, run them together.** With a 256 MiB ComfyUI reserve on this RTX 4070 Laptop, VRAMShift and direct launches both delivered the first token in a median **48.5 ms**. The video and three short replies finished in **94.84 s** with VRAMShift and **94.14 s** running directly. [All 14 runs, settings and output checks](docs/experiments/36-windows-laptop.md)

![Windows 11 on an 8 GiB RTX 4070 Laptop. Five ways to run Qwen3 and Wan, plus a second comparison with a smaller ComfyUI reserve.](docs/media/alpha4-windows-laptop.svg)

### When your agent needs an answer before it can continue

**Three replies and an image in 29.18 s.** In an earlier Windows study, each method ran four two-step Qwen Image jobs. The next stage waited for a Glimmer reply at steps 2, 4 and 6. The timings include all three handoffs and any restarts. The decoded pixels and replies matched.

![Mean time to finish the staged workflow on Windows. VRAMShift Performance 29.18 s, Conservative 41.02 s, native sleep and unload 73.53 s, llama-swap v285 88.70 s.](docs/media/workflow-time.svg)

On the same RTX 4090, Performance mode took **60% less time** than llama.cpp sleep and ComfyUI unload, and **67% less** than llama-swap v285. [Configurations, verification modes and sample sizes](docs/benchmarks.md#three-replies-and-one-image)

### What changes with CUDA Unified Memory?

On **Linux with an 8 GiB RTX 4070 Laptop**, we asked Qwen3 three questions during each Wan video. When taking turns, enabling CUDA Unified Memory for llama.cpp cut the median wait from **3.02 s to 1.32 s**.

![Five modes on Linux. Wan and three replies finished in 16.01 seconds queued, 30.98 with pauses, 20.07 with Unified Memory, 13.28 sharing the GPU and 13.13 in Standalone mode.](docs/media/alpha4-video.svg)

With both workers resident, the wait was **39 ms** with adaptive sharing and **38 ms** in Standalone. All 15 videos and 45 replies matched the [reference runs](docs/experiments/35-release.md#linux-video). [Earlier image and video tests](docs/benchmarks.md#earlier-builds)

### Can a single CUDA allocation exceed VRAM on Windows?

**One 25 GiB buffer on a 24 GiB RTX 4090.** With the [experimental host extension](docs/cli.md#windows-host-extension), a CUDA kernel crossed the boundary between 16 GiB of VRAM and 9 GiB of RAM using a single pointer. Two other workers took turns, then the original worker verified every byte.

![Two Windows tests. A 25 GiB allocation used 16 GiB of VRAM and 9 GiB of RAM. In a separate test 13.26 GiB of a 17.16 GiB snapshot came from the model file.](docs/media/alpha4-memory.svg)

In an earlier model test, [Glimmer used 2.48 GiB of RAM](docs/experiments/23-windows-extension.md#glimmer-and-comfyui) beyond a 16 GiB VRAM budget. When RAM gets tight, [reuse unchanged weights from the model file](#what-if-the-models-add-up-to-more-than-vram-and-ram-combined).

## Will it work on my GPU?

Open [**Diagnostics**](tray/README.md#check-compatibility) (**Compatibility** in alpha.4) to see your GPU, driver, free VRAM and available RAM. If each model works alone but loading both triggers [CUDA out of memory](docs/choosing.md#can-this-help-with-cuda-out-of-memory), use priority scheduling. Each workload normally needs to fit on its turn, with room in system RAM for parked data.

| Platform | Sharing and interruption |
| --- | --- |
| [Windows 11](docs/qualification.md#tested-configurations) | A higher-priority llama.cpp request can interrupt supported ComfyUI renders. See the [8 GiB laptop](docs/experiments/36-windows-laptop.md) and [24 GiB desktop](docs/experiments/35-release.md#memory-and-priority) results. |
| [Native Linux](docs/linux.md) | Servers switch at idle by default. Enable [render interruption](docs/linux.md#experimental-render-interruption) on the ComfyUI row to pause an active render. |
| [Multiple GPUs](docs/gpu-groups.md) | Experimental GPU groups support split models in simulation. Physical multi-card validation is pending. |

This alpha covers selected CUDA paths. Start shared apps from the launcher or CLI. Already running processes keep their current mode. [Tested configurations](docs/qualification.md#tested-configurations) · [Check your own setup](docs/qualification.md#check-a-different-configuration) · [Known limits](docs/release.md#known-failure-boundaries) · [Compatibility JSON](compatibility.json)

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

The [Rust controller and CLI](runtime/) use a [Lean scheduling policy](VRAMShift/Desktop.lean).

| Stage | How it works |
| --- | --- |
| **Inspect the model** | [Read GGUF or safetensors headers](docs/cli.md#plan-a-shared-launch) without loading weights onto the GPU. For supported GGUF layouts, calculate the largest whole-layer split within supplied memory bounds, including space for the other app. |
| **Tune CPU offload** | [Choose physical cores across L2 caches](docs/experiments/35-release.md#basalt-inference), check the effective CPU mask and compare worker counts with the same prompts. Each engine keeps its own kernels, quantization and caches. |
| **Decide what can overlap** | [Measure two rounds](docs/cli.md#measured-concurrent-execution) of sequential and concurrent work, compare output hashes and check time to both results. Optional limits cover the slowest reply and background job. |
| **Plan across apps** | In source builds, [compare measured profiles](docs/cli.md#compare-measured-settings) under CPU, RAM and VRAM limits. [Lanes](docs/cli.md#keep-other-apps-running-during-a-handoff) reserve the memory left behind by parked apps and let independent groups keep working. |
| **Admit or take turns** | [Check live headroom](docs/experiments/20-adaptive.md) before sharing. If pressure rises, fall back to priority scheduling. Experimental [GPU groups](docs/gpu-groups.md) reserve a split model’s devices together and preserve the original GPU of each allocation. |
| **Pause safely** | On Windows, [gate supported CUDA submissions](docs/experiments/13-safe-handoff.md#windows-handoff) and wait for outstanding operations. On Linux, [checkpoint eligible processes](docs/linux.md#experimental-render-interruption) through the driver. |
| **Make room** | [Compact Windows allocations](docs/experiments/29-compact.md) to reduce mapping overhead. Source builds also [pack complementary sizes](docs/experiments/37-lanes.md#moving-fewer-bytes). [Retain selected blocks](docs/experiments/14-adaptive.md) in spare VRAM or [map eligible cold data to RAM](docs/experiments/23-windows-extension.md#adaptive-placement-at-handoffs). Hot and uncertain blocks return to VRAM. |
| **Avoid duplicate copies** | [Reuse unchanged blocks](docs/experiments/15-tiles.md) and [match weights against read-only model files](docs/experiments/16-file-backing.md). Linux [streaming checkpoints](docs/experiments/34-planning.md#hardware-and-limits) can omit zero pages. Source builds [restore sparse regions directly](docs/experiments/37-lanes.md#moving-fewer-bytes) on supporting drivers. |
| **Move less at a time** | [Stream restores](docs/experiments/17-stream.md#what-changed) into VRAM as the outgoing workload releases space. On Linux, eligible [CUDA Unified Memory](docs/experiments/19-unified-memory.md) allocations can use driver-managed demand paging. |
| **Verify before resuming** | The default Windows path compares restored bytes. [Performance mode](docs/experiments/18-word-check.md) checks eligible regions on the GPU. A failed check can trigger a full comparison on retry. Unverified work stays paused. |
| **Recover the session** | [Per-app guardians](docs/recovery.md) preserve workers across a scheduler restart. Agents can [track a ComfyUI job by ID](docs/local-agent.md#wait-for-a-job-or-an-alarm) without submitting it twice. |
| **Check the policy** | [Lean 4 proofs](docs/verification.md#what-lean-verifies) cover modeled scheduling, capacity, device placement and lossless page encoding under stated assumptions. [Tests and hardware replays](evidence/README.md) exercise the controller, native workers and real applications. |

## Evaluate or contribute

- [Replay the release comparisons](docs/benchmarks.md#replay-without-a-gpu) from a trusted checkout with `python3 tools/evaluate.py --os linux` or `python tools/evaluate.py --os windows`.
- [Compare approaches](docs/choosing.md) for model swapping, GPU job queues and CUDA memory management.
- [Prepare a local summary](docs/test-your-stack.md#contribute-another-gpu) or [report a hardware result](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml).
- [Inspect the Lean proofs](docs/verification.md#what-lean-verifies) for scheduling and memory safety properties. [Run the checks](docs/verification.md#run-the-checks) before contributing.

[Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
