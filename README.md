<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified Memory</h1>

<p align="center"><strong>Run more AI models than fit in VRAM. Keep your apps running.</strong></p>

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

Choose the [apps you use](#will-it-work-on-my-gpu) and set their priorities. VRAMShift lets you oversubscribe VRAM at the **CUDA layer** on **Windows and Linux**. Supported apps can share the GPU when their working sets fit. When memory gets tight, they take turns as VRAMShift moves data between VRAM and system RAM. No manual unloading, server restarts or API proxy required.

**One GPU. Two renders in progress. One local LLM ready to answer.** On a 24 GiB RTX 4090, Muse Glimmer started replying in **1.22 seconds**. [Both renders resumed](#what-ran-on-one-gpu).

**When both jobs fit, let them run together.** On Windows, [eight images and eight LLM replies](#can-two-models-finish-sooner-together) finished **38.9% sooner** than running each pair in sequence. On an 8 GiB Linux laptop, [CPU placement and overlap](#how-much-does-cpu-placement-help-on-linux) cut time for 12 pairs of CPU-offloaded requests from **62.01 to 42.10 seconds**.

**Let your local agent orchestrate the whole workflow from one prompt.**

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your agent uses a **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**. If you need to change direction or troubleshoot halfway through, the LLM can answer. With [interruption enabled](#will-it-work-on-my-gpu), **ComfyUI transparently resumes the same video job after your agent replies.**

**[Set up with an agent](#setup-with-an-agent)** · [Install on Windows or Linux](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second demo**](docs/media/walkthrough.gif?raw=true) · [MP4](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Recorded GPU handoff](docs/media/handoff-4090.webm)

**[Watch a real run, uncut (1:34)](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs and timings](docs/local-agent.md#watch-a-real-codex-session)

Codex CLI and local Muse Glimmer review a Qwen Image 2.1 still and use it to start a Wan 2.2 video in ComfyUI. At step 5, Glimmer checks in. Watch the same video job continue at step 6. [Set up your own workflow](docs/local-agent.md#example-setup-for-codex-and-comfyui).

## Why VRAMShift?

| What you want to do | What we measured |
| --- | --- |
| **Run more than fits in VRAM** | [Three apps shared a 24 GiB GPU](#what-ran-on-one-gpu). In a separate Windows test, a CUDA kernel used [one 25 GiB allocation](#can-a-single-cuda-allocation-exceed-vram-on-windows) across VRAM and RAM. |
| **Speed up a model you already use** | With a limited GPU expert cache, [Qwen4 in Basalt](#can-one-model-run-faster) finished two prompt sets **27% and 31% sooner**. All 24 replies matched. The [CPU planner](docs/cli.md#plan-a-shared-launch) is included in alpha.4. |
| **Finish two jobs sooner** | [Qwen3.5 35B and ComfyUI](#can-two-models-finish-sooner-together) finished **38.9% sooner** when both requests were ready together and **26.6% sooner** when the question came mid-render, compared with running each pair in sequence. |
| **Finish a workflow across multiple models** | When the next image step needed an LLM reply, [three replies and one image](#when-your-agent-needs-an-answer-before-it-can-continue) took **29.18 s** with VRAMShift Performance, **73.53 s** with native sleep and unload, and **88.70 s** with llama-swap v285. |
| **Keep an agent responsive** | During a Wan video render, pausing to answer cut the [median wait for the first token](#when-you-need-to-change-course-mid-render) from **161 s to 4.2 s**. Rendering took 8 s longer. |
| **Use an 8 GiB laptop GPU** | On native Linux, [Qwen3 answered during four ComfyUI renders](docs/linux.md#native-image-and-video-results). ComfyUI resumed after **all 12 interruptions** and the outputs matched the controls. |

The first five results used a Windows RTX 4090. [Compare approaches](docs/choosing.md) or [check your own stack](docs/test-your-stack.md).

**Other ways to share your GPU**

- Keep [DeepSeek available in Basalt](docs/experiments/11-basalt.md#what-the-hardware-runs-establish) and run another workload between prompts.
- Ask your [coding assistant](docs/agents.md#which-apps-should-i-launch) to review a patch through llama.cpp while a video renders.
- Give a [quick image preview](docs/experiments/09-three-workers.md) priority over a video job, then let the video pick up where it left off.

## Setup with an agent

Paste this into a coding agent with access to your machine. It can use your existing apps and models.

```text
Set up https://github.com/Syraxius/vramshift-unified-memory
using AGENTS.md and a verified release. Check my GPU and find
the local AI apps I already have. Show me which can share
the GPU and ask which to add, including all ready apps.
Keep my settings and running jobs intact. Propose a small
test using my apps and models. Ask before starting workloads.
```

The [setup skill](skills/vramshift-setup/SKILL.md) covers verification and rollback. Your agent can [discover apps](skills/vramshift-discover/SKILL.md), [configure profiles](skills/vramshift-add-app/SKILL.md) and [manage workloads](skills/vramshift-operate/SKILL.md) through the [Rust CLI](docs/cli.md). Keep using your usual clients, including Codex, Claude Code, Hermes Agent and SillyTavern.

**Evaluating VRAMShift for someone else?** Read [compatibility.json](compatibility.json) for tested configurations and limitations. Run `python3 tools/evaluate.py --os linux` or `python tools/evaluate.py --os windows` from a trusted checkout to [replay the recorded evidence](evidence/README.md) without a GPU.

## Quick start

[**Download VRAMShift Unified Memory alpha.4**](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4) for Windows or Linux. The installers and portable kits have GitHub build attestations. [Verify your download](docs/install.md#verify-a-release-download) or [build from source](docs/alpha.md#reproduce-the-desktop).

| Platform | Installer | Portable |
| --- | --- | --- |
| [Windows x64](docs/install.md#windows) | [Windows Setup (.exe)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/VRAMShift-Setup-x64.exe) | [Windows ZIP](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-windows-x64.zip) |
| [Linux x64](docs/install.md#linux) | [Debian / Ubuntu (.deb)](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-amd64.deb) | [Linux tarball](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.4/vramshift-linux-x64.tar.gz) |

1. **Check the GPU.** In [Diagnostics](tray/README.md#check-gpu-sharing), run the small sharing test while your GPU is idle.
2. **Add your apps.** Choose **Add app**, enter each launch command and set its priority. Give the LLM higher priority if you want it to answer mid-render.
3. **Try a handoff.** Open [Compatibility](tray/README.md#check-compatibility), choose an existing workflow and start the apps through VRAMShift. On Linux, [enable interruption](docs/linux.md#experimental-render-interruption) on the ComfyUI row first.

![VRAMShift Unified Memory on Windows. Muse Glimmer is running in llama.cpp, two ComfyUI workers are parked in RAM and Basalt is ready to launch.](docs/media/desktop.png)

*Example configuration with [measured per-app memory](docs/experiments/09-three-workers.md). You choose the apps and their priorities.*

[Desktop guide](tray/README.md) · [Headless operation](docs/cli.md) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### What ran on one GPU?

On a **24 GiB RTX 4090**, we started a Wan 2.1 video, then launched a Qwen Image 2.1 render in a second ComfyUI instance. Two steps into the image, we sent Muse Glimmer 1.5 a prompt.

![Windows RTX 4090. With two renders in progress, Glimmer returned its first token in 1.22 s, completed its reply in 1.66 s and Qwen Image reached the next step in 3.33 s.](docs/media/three-performance.svg)

Across [three Performance runs](docs/experiments/24-three-performance.md), time to first token ranged from **1.20 to 1.25 seconds**. All three servers stayed up. Both ComfyUI jobs kept their original IDs. The reply matched the reference, and the image and all 33 video frames matched their solo runs pixel for pixel.

<details>
<summary>How did three workloads share 24 GiB of VRAM?</summary>

In an [earlier run with parallel saves](docs/experiments/09-three-workers.md), VRAMShift parked up to **46.9 GiB in system RAM**. The timeline shows when each worker had access to the GPU. That run used a different controller and pinning settings. Its first token took 3.67 seconds.

![Earlier Windows run. Wan paused for Qwen Image, then Glimmer answered. Qwen Image resumed first, followed by Wan.](docs/media/three-way.svg)

</details>

In a [separate 83-second run](docs/local-agent.md#from-a-still-to-a-video), Glimmer chose a scene, reviewed the image, directed the animation and checked the last frame. [Watch the resulting video](docs/media/teapot.mp4).

### Can two models finish sooner together?

**When both requests were ready together**, eight images and eight LLM replies took **34.06 seconds** with overlap, down from **55.72 seconds** in sequence. We ran one pair at a time on a Windows RTX 4090.

**When a question arrived at step 2 of 8**, llama.cpp started answering before ComfyUI finished the image in all 12 trials. Mean time to both outputs fell from **6.92 to 5.08 seconds**.

![Twelve Windows RTX 4090 comparisons with Qwen3.5 35B and Qwen Image 2.1. Overlapping requests reduced mean time to both outputs by 26.6%, from 6.92 to 5.08 seconds.](docs/media/concurrent-inference.svg)

Both apps stayed open with the same GPU budgets. The 27 GiB language model ran partly on the CPU. In the mid-render test, the images took 0.39 seconds longer on average. Every image matched pixel for pixel, and every reply matched in tokens and text.

The [alpha.4 controller](docs/cli.md#measured-concurrent-execution) checks whether overlap helps on your setup. It approved this pair after two rounds. With a different GPU cache configuration, the same check declined overlap because running both jobs together took **8.9% longer**. [See the runs and replay the decisions](docs/experiments/33-concurrent.md).

### How much does CPU placement help on Linux?

On an **8 GiB RTX 4070 Laptop**, two llama.cpp servers shared eight efficiency cores. One ran part of Qwen3 4B on the CPU. Giving each server access to both L2 caches saved **21.7%** with one request at a time. Overlapping requests brought the total saving to **32.1%**. All paired replies matched.

![Linux CPU offload, 12 pairs. Grouped cores took 62.01 seconds, spreading cores took 48.54 seconds, and adding overlap took 42.10 seconds.](docs/media/linux-planning.svg)

**If the whole model fits, try full GPU offload first.** That was fastest for this small model. In that control, overlap added 0.8% and VRAMShift declined it. [Reproduce the comparison](docs/experiments/34-planning.md) · [Plan your own workload](docs/cli.md#plan-a-shared-launch)

### Can one model run faster?

**Qwen4-35B-A3B in Basalt went from 96 to 132 tokens/s** on the long replies in our CPU offload test. The GPU held 4,096 expert slots, so the CPU had to compute many of the remaining expert operations. We gave Basalt seven worker threads instead of four and used VRAMShift’s experimental launcher to spread the work across four L2 caches, keeping the same eight-core budget.

![Basalt on Windows with eight CPU cores. Increasing the worker count and spreading CPU work across more L2 caches cut time for 12 replies from 21.06 to 15.44 seconds and from 15.06 to 10.37 seconds on fresh prompts.](docs/media/cpu-inference.svg)

With seven workers on both sides, **CPU placement alone saved 11% and 13%**. Each bar totals 12 requests after warmup on an i9-14900KF. All 24 replies matched token for token.

**Keep the larger GPU cache when it fits.** At 9,000 expert slots, Basalt finished the original suite in under six seconds and adding a worker saved just 1.2%.

[Try the packaged CPU planner](docs/cli.md#plan-a-shared-launch) · [Reproduce the Windows test](docs/experiments/32-inference-placement.md) · [See the llama.cpp placement test](docs/experiments/27-single-app.md#expert-placement-in-llamacpp)

### When you need to change course mid-render

> “Wait, this is for a phone. Are we rendering in landscape?”

Your agent can check the settings while there’s still time to change direction. On a Wan video, Glimmer started answering in **4.23 seconds**. Waiting until Wan finished took **160.95 seconds**. The render took **8 seconds longer**.

![Time from a question during a Wan render to Glimmer’s first token. Waiting for the render took 160.95 seconds. Pausing it for the reply took 4.23 seconds.](docs/media/video-reply.svg)

Windows RTX 4090 · Glimmer launched first with 131K context · 10 runs per mode. This comparison comes from an [earlier 320-trial study](docs/qualification.md#320-trials-on-one-rtx-4090). All 80 matched sets produced identical pixels across the four scheduling modes.

**What about a longer coding reply?** With a 26K-token Rust session already in context, Glimmer returned **256 tokens in 8.89 s** during a Wan render. Waiting for the video first took **151.56 s** to get the same reply. Finishing both tasks cost 3.77 s extra. [One matched pair on the 4090, including cache use and output checks](docs/experiments/25-coding.md).

<details>
<summary>What if the image is nearly finished?</summary>

We also asked three short questions during one eight-step image render. Halfway through, Glimmer started answering in **1.93 s** on average when ComfyUI paused. The queued reply started **7.16 s** after we asked.

![Time from asking to the first token at steps 2, 4 and 6. Pausing the render took 3.41, 1.93 and 1.91 seconds on average. Waiting for the render, GPU handoff and queued replies took 7.63, 7.16 and 6.69 seconds.](docs/media/first-token.svg)

ComfyUI resumed the same job after each reply and matched the control image pixel for pixel. **Performance** finished the image and three replies in **28.44 s** on average over two runs. The queued control used full readback and finished all the work sooner, in **20.72 s**. [See how the two workflows differ](docs/benchmarks.md#three-questions-during-one-render).

</details>

### When your agent needs an answer before it can continue

**Three replies and one image in 29.18 s.** VRAMShift Performance took **67% less time** than llama-swap v285 and **60% less time** than native llama.cpp sleep and ComfyUI unload in this Windows test.

Every method ran four two-step Qwen Image jobs. At steps 2, 4 and 6, the next stage waited for the same short Glimmer reply. The clock included all three handoffs and any server restarts. The replies and decoded pixels matched across methods.

![Mean time to finish the staged workflow on Windows. VRAMShift Performance 29.18 s, Conservative 41.02 s, native sleep and unload 73.53 s, llama-swap v285 88.70 s.](docs/media/workflow-time.svg)

Windows RTX 4090 · 24 GiB · means after warmup. Performance used [opt-in GPU verification](docs/experiments/18-word-check.md) across four runs. Conservative used byte-for-byte checks. Each of the other configurations had two earlier runs on the same card. [All timings and settings](docs/benchmarks.md#three-replies-and-one-image).

### What changes with CUDA Unified Memory?

**On an 8 GiB RTX 4070 Laptop running Linux**, enabling CUDA Unified Memory for llama.cpp reduced the median wait for the first token during Wan video from **2.51 s to 1.35 s**. The video and all three replies finished **25% sooner**. The image test also delivered faster replies, but took 3.54 s longer overall.

![First token and total time with and without CUDA Unified Memory on Linux. Wan video finished in 19.64 versus 26.32 seconds. Qwen Image finished in 43.73 versus 40.19 seconds.](docs/media/unified-memory.svg)

We alternated settings on the same build. All replies and frames matched the controls. [Three renders and nine questions per setting](docs/experiments/19-unified-memory.md#same-linux-package-alternating-settings).

<details>
<summary>What if both workloads fit at the same time?</summary>

On the same Linux laptop, [adaptive scheduling](docs/experiments/20-adaptive.md) let both apps run together with a 2 GiB ComfyUI reserve. Median time to first token fell from 2.27 s to **38 ms** across nine questions in three video runs. With the default reserve, two of three runs switched back to taking turns. If both apps always fit, [try Standalone first](docs/experiments/19-unified-memory.md#when-the-apps-can-run-concurrently).

</details>

### Can a single CUDA allocation exceed VRAM on Windows?

**One 25 GiB buffer on a 24 GiB RTX 4090.** In our [CUDA allocation test](docs/experiments/23-windows-extension.md#one-contiguous-allocation), a kernel wrote across the boundary between 16 GiB of VRAM and 9 GiB of system RAM using a single pointer. After other processes used the GPU, the original app resumed and verified every byte.

In a separate [Glimmer and ComfyUI test](docs/experiments/23-windows-extension.md#glimmer-and-comfyui) on the same card, we set Glimmer’s VRAM budget to **16 GiB**. It used **2.48 GiB of additional system RAM** and answered three questions during one render. All three replies and the image matched the control.

[Windows host extension settings](docs/cli.md#windows-host-extension) · [Tested Linux workflows](docs/linux.md#native-image-and-video-results)

[More benchmarks](docs/benchmarks.md) · [Replay the results offline](evidence/README.md) · [Why Wan pixels can change under memory pressure](docs/experiments/10-wan-pixels.md)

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

The [Rust controller](runtime/) runs a [scheduling policy written in Lean](VRAMShift/Desktop.lean). Some of the following optimizations are [opt-in](docs/cli.md#optional-windows-transfers). The best combination depends on your workload.

| Technique | What it does |
| --- | --- |
| [CUDA interception](docs/experiments/13-safe-handoff.md#windows-handoff) | On Windows, VRAMShift waits for outstanding GPU work to finish and blocks new submissions before moving data. |
| [Adaptive scheduling](docs/experiments/20-adaptive.md) | Windows can [pair two supported apps automatically](tray/README.md#share-vram-or-take-turns) when their budgets fit. Linux accepts measured peaks. Memory pressure switches the pair back to taking turns. |
| [Measured overlap](docs/experiments/33-concurrent.md) | The CLI checks time to both outputs, response latency and output hashes across two rounds. You can also set limits on the longest wait and background job. The live memory check still applies at launch. |
| [Hot and cold allocations](docs/experiments/23-windows-extension.md#adaptive-placement-at-handoffs) | On Windows, two consecutive turns with light use can keep a block in RAM. Frequent reads count toward the threshold. Hot blocks and blocks with uncertain usage return to VRAM on the next restore. |
| [Multi-GPU scheduling](docs/gpu-groups.md) | Reserve all the GPUs a split model needs together and restore each allocation to its original card. This experimental path has passed simulations. |
| [CPU cache placement](docs/experiments/34-planning.md) | The controller distributes a fixed set of CPU cores across L2 caches and checks the selected affinity before the app runs. |
| [GPU capacity planner](docs/cli.md#plan-a-shared-launch) | A Lean policy finds the largest whole-layer split that fits the supplied bounds while reserving space for a second workload. |
| [Streaming restores](docs/experiments/17-stream.md#what-changed) | The incoming app’s data can start moving back to VRAM as the outgoing app releases space, in 512 MiB increments. Execution waits for verification. |
| [Selective retention](docs/experiments/14-adaptive.md) | Keep selected allocations in spare VRAM to avoid a round trip through RAM. |
| [Changed blocks](docs/experiments/15-tiles.md) | Reuse saved blocks when checks show their contents still match. This cuts repeated transfers between the GPU and RAM. |
| [File-backed snapshots](docs/experiments/16-file-backing.md) | Reclaim RAM by checking blocks against the original model file byte for byte and keeping only a reference to matching data. |
| [RAM-backed CUDA allocations](docs/experiments/23-windows-extension.md) | A supported Windows allocation can span VRAM and RAM in one continuous address range. A CUDA kernel can read and write both parts. |
| [Linux checkpointing](docs/linux.md#experimental-render-interruption) and [demand paging](docs/experiments/19-unified-memory.md) | Pause and restore supported CUDA processes. For eligible managed allocations, let the NVIDIA driver migrate pages on demand. |
| [GPU verification](docs/experiments/18-word-check.md) | Performance mode checks 64 KiB regions on the GPU. A CPU replay of the checks detected all 62.9 million injected changes across six patterns. The default policy compares every restored byte. |
| [Restore verification and recovery](docs/recovery.md) | An eligible copy that fails verification gets one more attempt with a full byte comparison. If the result remains uncertain, VRAMShift keeps the affected work from resuming. |
| [Formal verification](docs/verification.md#what-lean-verifies) | Lean proves properties of the scheduling and memory models, including restore budgets and data preservation under stated assumptions. Tests and GPU traces check the implementation. |

## Evaluate or contribute

- [Compare approaches](docs/choosing.md) for model swapping, GPU job queues and CUDA memory management.
- [Replay recorded tests](evidence/README.md) without a GPU, [prepare a compact report](docs/test-your-stack.md#contribute-another-gpu) or [report a hardware result](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml).
- [Inspect the Lean proofs](docs/verification.md#what-lean-verifies) for scheduling and memory safety properties. [Run the checks](docs/verification.md#run-the-checks) before contributing.

[Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
