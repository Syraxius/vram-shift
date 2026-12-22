<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift</h1>

<p align="center"><strong>The flexibility of unified memory for local AI on Windows and Linux.</strong></p>

<p align="center">
  <a href="#will-it-work-on-my-gpu"><img src="https://img.shields.io/badge/CUDA-Windows_%2B_Linux-3975bb" alt="CUDA on Windows and Linux"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller_%2B_CLI-100%25_Rust-b94728?logo=rust&amp;logoColor=white" alt="Controller and CLI written in 100% Rust"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Formal_verification-Lean_4-405db8" alt="Formal verification of scheduling and memory handoffs in Lean 4"></a>
  <a href="docs/verification.md#run-the-checks"><img src="https://img.shields.io/badge/Unit_tests-Rust_%2B_Python-087f70" alt="Rust and Python unit tests"></a>
</p>

<p align="center">
  <a href="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml?query=branch%3Amain"><img src="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml/badge.svg?branch=main" alt="Builds and tests" align="absmiddle"></a>
  &nbsp; <a href="LICENSE">Apache 2.0</a> &nbsp;·&nbsp; <a href="docs/alpha.md">Experimental alpha</a> &nbsp;·&nbsp; <strong><a href="#setup-with-an-agent">Let your agent set it up</a></strong>
</p>

**Run more AI models than fit in VRAM. Keep your local agent in charge.**

Choose the [apps you use](#will-it-work-on-my-gpu), set their priorities and let them take turns automatically. On Windows and Linux, VRAMShift lets you **oversubscribe VRAM** by moving data between NVIDIA GPU memory and system RAM at the **CUDA layer**. Supported apps keep their usual APIs. No code changes or API proxy required.

You can keep your local agent running to orchestrate a ComfyUI workflow from a single prompt, even when its LLM and the image model won’t fit in VRAM together.

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your agent uses a **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**. [See how to set this up with Codex, llama.cpp and ComfyUI](docs/local-agent.md#example-setup-for-codex-and-comfyui).

**One GPU. Two local renders in progress. One local LLM ready to answer. No manual loading/unloading/restarts.**

In [one Windows test on a 24 GiB RTX 4090](docs/experiments/09-three-workers.md), Muse Glimmer started replying in **3.67 seconds** with both a Qwen image and a Wan video in progress. ComfyUI resumed both jobs automatically. The image and all 33 video frames matched their solo runs pixel for pixel.

**[Set up with an agent](#setup-with-an-agent)** · [Install on Windows or Linux](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second animation**](docs/media/walkthrough.gif?raw=true) · [Full-size video](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Watch a real GPU handoff](docs/media/handoff-4090.webm)

## Why VRAMShift?

| What you can do | How it works |
| --- | --- |
| **Skip server restarts** | In a [workflow that required three LLM replies](#when-your-agent-needs-an-answer-before-it-can-continue), VRAMShift Performance finished the image and replies in **67% less time** than llama-swap v285 on a Windows RTX 4090. |
| **Use less system RAM** | [File-backed snapshots](#what-if-the-models-add-up-to-more-than-vram-and-ram-combined) can help when the models add up to more than VRAM and RAM combined. In one Windows test, reusing the original file released **13.26 GiB** of duplicate snapshot data. |
| **Bring your own AI apps** | [Windows and native Linux](#will-it-work-on-my-gpu) support CUDA workloads across multiple processes. Pick the servers, models and priorities that fit your workflow. |
| **Automate setup and operation** | [Agent skills](docs/agents.md) and a [Rust CLI](docs/cli.md) let your agent discover apps, preview changes and manage individual workloads without opening the tray. |
| **Check the guarantees** | [Lean proofs](docs/verification.md#what-lean-verifies) cover scheduling and memory transfer rules. [Tests and hardware traces](evidence/README.md) check the implementation and compare restored outputs. |

**Other ways to use VRAMShift**

- **Keep coding.** Ask [your coding assistant](docs/agents.md#which-apps-should-i-launch) to review a patch through llama.cpp while a video renders in the background.
- **Share a laptop GPU.** On Linux, [two PyTorch workers](docs/linux.md#optional-pytorch-test) took turns on an 8 GiB card with 4.5 GiB of synthetic weights each.
- **Keep a large LLM available.** Leave [DeepSeek running in Basalt](docs/experiments/11-basalt.md#what-the-hardware-runs-establish) and run another GPU workload between prompts.
- **Prioritize a quick preview.** [Render a still during a long video job](docs/experiments/09-three-workers.md), then pick up where the video left off.

## Setup with an agent

**Paste this into a coding agent that can access your machine.** It can check your GPU, verify the Windows or Linux package and suggest a test using your own apps and models.

```text
Set up https://github.com/Syraxius/vram-shift using AGENTS.md and a verified build.
Check my GPU and find the local AI apps I already use. Show me which can
share the GPU and ask which to add, including an option for all ready apps.
Keep my settings and running jobs intact. Suggest a small test with my
chosen apps and existing models. Ask before starting any workloads.
```

[App discovery](skills/vramshift-discover/SKILL.md) runs locally. Choose individual apps, all ready apps, another folder to search, or skip adding apps for now. Keep using your [usual clients](docs/agents.md#which-apps-should-i-launch), including Codex, Claude Code, Hermes Agent and SillyTavern.

<details>
<summary><strong>Optional example for llama.cpp and ComfyUI</strong> · Test a reply during a render</summary>

```text
Clone https://github.com/Syraxius/vram-shift and follow AGENTS.md.
Use a verified main build and docs/test-your-stack.md. Preserve running jobs
and settings. Give llama.cpp higher priority than ComfyUI. On native Linux,
enable LinuxPreempt on the ComfyUI test row.

Preview a small approved workflow. Run a sequential control, then compare
with --mode interrupt. Verify a reply during sampling, the same job and
server instances across the pause, a full save and restore, and matching
outputs. Report any failures or unsupported steps and explain rollback.
```

</details>

Your agent can use the [Rust CLI](docs/cli.md) to add, edit, start and stop apps and check job status without opening the tray.

[Agent skills](docs/agents.md) · [Test your own apps](docs/test-your-stack.md) · [Build a local image-to-video workflow](docs/local-agent.md)

## Quick start

**Windows x64** · Open [VRAMShift Setup](docs/install.md#windows) to install for your account.

**Linux x64** · Open the [Debian or Ubuntu package](docs/install.md#linux) in your software installer, or use the portable kit.

Until the first [release](https://github.com/Syraxius/vram-shift/releases), use the [verified development download](docs/install.md#verify-a-development-download). Bring your own apps and models.

1. **Check the GPU.** Open VRAMShift while the GPU is idle. [Diagnostics](tray/README.md#check-gpu-sharing) tests sharing with small local buffers.
2. **Choose your apps.** Use the agent prompt above or **Add app**. Choose a priority and a distinct port for each server.
3. **Try a handoff.** Open [Compatibility](tray/README.md#check-compatibility) for a suggestion based on your apps. Use an existing workflow. On Linux, [enable interruption](docs/linux.md#experimental-render-interruption) on the ComfyUI row for mid-render replies.

No suitable pair installed yet? [Watch a real GPU handoff](docs/media/handoff-4090.webm).

![VRAMShift launcher with Muse Glimmer 1.5 30B in llama.cpp, ComfyUI running Qwen Image and Wan, and Basalt with Qwen4-35B-A3B saved for later](docs/media/desktop.png)

*Example configuration with [measured per-app memory](docs/experiments/09-three-workers.md). You choose the apps and their priorities.*

[Desktop guide](tray/README.md) · [Headless operation](docs/cli.md) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### What ran on one GPU?

On a 24 GiB RTX 4090, Wan 2.1 was generating a video when a second ComfyUI instance started a Qwen Image 2.1 job. Two steps into the image, we asked Muse Glimmer 1.5 a question.

![Timeline on a 24 GiB RTX 4090. Wan paused for Qwen Image, then Glimmer answered. Qwen resumed first, followed by Wan.](docs/media/three-way.svg)

Glimmer finished its 24-token reply in **4.13 s**. VRAMShift parked up to **46.9 GiB in system RAM**. All three processes stayed alive and both renders kept their original job IDs. [One Windows trial, 16K context, with settings and output checks](docs/experiments/09-three-workers.md).

In a [separate 83-second run](docs/local-agent.md#from-a-still-to-a-video), Glimmer chose a scene, reviewed the image, directed the animation and checked the last frame. [Watch the resulting video](docs/media/teapot.mp4).

### When you need to change course mid-render

> “Wait, this is for a phone. Are we rendering in landscape?”

Your agent can check the settings while there’s still time to change direction. In a Wan video test, letting Glimmer answer before the next sampling step saved **over two and a half minutes of waiting**. The render took **8 seconds longer**.

| When does Glimmer get the GPU? | Median time from question to first token |
| --- | ---: |
| Wait for Wan to finish the video | 160.95 s |
| Pause Wan, answer, then resume the same video | **4.23 s** |

Windows RTX 4090 · Glimmer launched first with 131K context · 10 runs per mode. This comparison comes from an [earlier 320-trial study](docs/qualification.md#320-trials-on-one-rtx-4090). All 80 matched sets produced identical pixels across the four scheduling modes.

<details>
<summary>What if the image is nearly finished?</summary>

We also asked three short questions during one eight-step image render. Halfway through, Glimmer started answering in **1.93 s** on average when ComfyUI paused. The queued reply started **7.16 s** after we asked.

![Time from asking to the first token at steps 2, 4 and 6. Pausing the render took 3.41, 1.93 and 1.91 seconds on average. Waiting for the render, GPU handoff and queued replies took 7.63, 7.16 and 6.69 seconds.](docs/media/first-token.svg)

ComfyUI resumed the same job after each reply and matched the control image pixel for pixel. **Performance** finished the image and three replies in **28.44 s** on average over two runs. The queued control used full readback and finished all the work sooner, in **20.72 s**. [See how the two workflows differ](docs/benchmarks.md#three-questions-during-one-render).

</details>

### When your agent needs an answer before it can continue

**Three required replies and one image in 29.18 s.** VRAMShift Performance took **67% less time** than llama-swap v285 and **60% less time** than native llama.cpp sleep and ComfyUI unload in this Windows test.

Every method ran four two-step Qwen Image jobs. At steps 2, 4 and 6, the next stage waited for the same short Glimmer reply. The clock included all three handoffs and any server restarts. The replies and decoded pixels matched across methods.

![Mean time to finish the staged workflow on Windows. VRAMShift Performance 29.18 s, Conservative 41.02 s, native sleep and unload 73.53 s, llama-swap v285 88.70 s.](docs/media/workflow-time.svg)

Windows RTX 4090 · 24 GiB · means after warmup. Performance used [opt-in GPU verification](docs/experiments/18-word-check.md) across four runs. Conservative used byte-for-byte checks. The three other configurations each had two earlier runs on the same card. [All timings and settings](docs/benchmarks.md#three-replies-and-one-image).

### What changes with CUDA Unified Memory?

**On an 8 GiB RTX 4070 Laptop running Linux**, enabling CUDA Unified Memory for llama.cpp reduced the median wait for the first token during Wan video from **2.51 s to 1.35 s**. The video and all three replies finished **25% sooner**. The image test also delivered faster replies, but took 3.54 s longer overall.

![First token and total time with and without CUDA Unified Memory on Linux. Wan video finished in 19.64 versus 26.32 seconds. Qwen Image finished in 43.73 versus 40.19 seconds.](docs/media/unified-memory.svg)

We alternated settings on the same build. All replies and frames matched the controls. [Three renders and nine questions per setting](docs/experiments/19-unified-memory.md#same-linux-package-alternating-settings).

<details>
<summary>What if both workloads fit at the same time?</summary>

On the same Linux laptop, [adaptive scheduling](docs/experiments/20-adaptive.md) let both apps run together with a 2 GiB ComfyUI reserve. Median time to first token fell from 2.27 s to **38 ms** across nine questions in three video runs. With the default reserve, two of three runs switched back to taking turns. If both apps always fit, [try Standalone first](docs/experiments/19-unified-memory.md#when-the-apps-can-run-concurrently).

</details>

### Can a single CUDA allocation exceed VRAM on Windows?

**25 GiB behind one CUDA pointer on a 24 GiB RTX 4090.** In a [synthetic test](docs/experiments/23-windows-extension.md), a kernel wrote across the boundary between 16 GiB of VRAM and 9 GiB of system RAM. After other processes used the GPU, every byte checked out.

In a [separate real-model test](docs/experiments/23-windows-extension.md#glimmer-and-comfyui), we limited Glimmer to 16 GiB of VRAM on the same card. It used **2.48 GiB of additional RAM** and answered three questions during a single ComfyUI render. The replies and image matched the control. A single model larger than the physical card still needs testing.

[Windows host extension settings](docs/cli.md#windows-host-extension) · [Tested Linux workflows](docs/linux.md#native-image-and-video-results)

[More benchmarks](docs/benchmarks.md) · [Replay the results offline](evidence/README.md) · [Why Wan pixels can change under memory pressure](docs/experiments/10-wan-pixels.md)

## Will it work on my GPU?

VRAMShift can help when your models run individually but hit [CUDA out of memory](docs/choosing.md#can-this-help-with-cuda-out-of-memory) together. By default, each workload needs enough room on its turn. Parked apps can use system RAM and, optionally, their original model files.

For a single allocation that exceeds VRAM, see the [experimental Windows host extension](#can-a-single-cuda-allocation-exceed-vram-on-windows) and [Linux managed memory](docs/linux.md#cuda-unified-memory-for-llamacpp).

**One NVIDIA GPU** is enough. The published hardware results cover individual NVIDIA cards.

**Multiple GPUs** are [experimental](docs/gpu-groups.md). Pin apps to separate cards to run them together, or let one llama.cpp server split a model across both. When another app needs a shared card, VRAMShift schedules the split model as one job. Each part returns to its original GPU before the model resumes. The multi-card paths have passed simulations. Physical dual-GPU testing is pending.

| Platform | What to use |
| --- | --- |
| [Windows 11](docs/qualification.md) | Start llama.cpp and ComfyUI through VRAMShift. Give llama.cpp higher priority to interrupt supported image and video renders. |
| [Native Linux](docs/linux.md) | Supported servers switch at idle by default. To let higher-priority llama.cpp requests [pause and resume ComfyUI](docs/linux.md#experimental-render-interruption), use a verified `main` build and opt in on the ComfyUI row. |
| [Basalt RTX40](docs/benchmarks.md#should-i-try-it) | Tested with Qwen and DeepSeek on Windows and Qwen on Linux. The amount of VRAM reclaimed depends on cache settings. |

Launch each app through VRAMShift from the start. Existing processes cannot join a session. This alpha covers selected CUDA paths. [Check the tested configurations](compatibility.json) and [known limits](docs/release.md#known-failure-boundaries) before running long jobs.

### Is this like unified memory on a Mac?

You can keep more models available than your GPU could hold by itself. On a PC with a discrete NVIDIA GPU, VRAM and system RAM stay physically separate. VRAMShift decides **which app gets the GPU** and coordinates the handoff. Moving data still takes time, and each active workload needs enough room to run.

On Windows we stream data in both directions and check the restored bytes by default. The optional host extension gives supported CUDA allocations one continuous address range, with part backed by GPU-accessible RAM. Repeated reads from RAM travel over PCIe. On supported native Linux systems, [CUDA Unified Memory for llama.cpp](docs/linux.md#cuda-unified-memory-for-llamacpp) can also let NVIDIA move individual pages on demand while VRAMShift schedules the apps.

### What if the models add up to more than VRAM and RAM combined?

[File-backed snapshots](docs/cli.md#optional-windows-file-backing) can help when system RAM gets tight. In one Windows test, **77% of Glimmer’s snapshot** matched its original GGUF model file. VRAMShift released **13.26 GiB** of duplicate snapshot data, leaving **3.90 GiB** in private storage while ComfyUI ran.

In principle, that lets you keep models open whose combined size exceeds physical VRAM plus RAM. Windows still needs space for a full save if an app changes every chunk. [See what we measured and what determines the limit](docs/experiments/16-file-backing.md#how-much-can-fit).

### Can I use two LLMs or add an audio model?

You choose the combination. Give each server its own port and priority. The launcher has integrations for llama.cpp, Basalt and ComfyUI, plus an [experimental CUDA option on Windows](docs/cli.md#definitions-and-telemetry). For two LLMs, audio or a custom workload, review the [tested configurations](compatibility.json) and [check a round trip](docs/agents.md#verify-a-real-handoff) with your own apps.

## How VRAMShift shares GPU memory

Clients talk directly to your existing servers. On Windows, VRAMShift intercepts supported CUDA calls inside each app. On native Linux, it uses [CUDA process checkpoints](docs/linux.md#experimental-render-interruption) by default. The diagram shows one Windows setup.

![VS Code, a chat app and a browser connect directly to llama.cpp, Basalt and ComfyUI. VRAMShift sits between those apps and CUDA, moving data between GPU VRAM and system RAM.](docs/media/windows-handoff.svg)

In the Windows example, when a higher-priority app needs the GPU, VRAMShift waits for a safe point and moves tracked data from VRAM to system RAM. Before the paused app resumes, VRAMShift restores and verifies the data at the same GPU addresses. The trade-off is transfer time. [See how much time a switch costs](docs/qualification.md#how-much-time-did-interrupting-save).

## Inside a GPU handoff

The [Rust controller](runtime/) uses a [scheduling policy written in Lean](VRAMShift/Desktop.lean) to decide which app gets the GPU next. GitHub Actions checks the proofs and audits their axiom dependencies. The [test suite](docs/verification.md#run-the-checks) also exercises the controller, simulates failed handoffs and replays real GPU traces.

| Technique | What it does |
| --- | --- |
| [RAM-backed CUDA allocations on Windows](docs/experiments/23-windows-extension.md) | A supported allocation can span VRAM and system RAM in one continuous address range. The GPU can access both parts directly. |
| [Adaptive placement on Windows](docs/experiments/23-windows-extension.md#adaptive-placement-at-handoffs) | At a handoff, the opt-in policy can leave lightly used blocks in RAM after two observed turns. It restores hot blocks to VRAM. Repeated accesses count toward the threshold. If a kernel hides its access pattern, the next restore uses VRAM. |
| [Demand paging on Linux](docs/experiments/19-unified-memory.md) | An idle llama.cpp process can yield the GPU while CUDA keeps its managed pages available for eviction. Pages that stay resident can skip the trip through RAM. |
| [CUDA safe points](docs/experiments/13-safe-handoff.md#windows-handoff) | On Windows, VRAMShift checks that outstanding GPU work has finished and no new call slipped in. If the app is still busy, it keeps its turn. |
| [Selective VRAM retention](docs/experiments/14-adaptive.md#how-a-turn-works) | The Windows controller reserves space for the incoming app and keeps parts of the paused model in any spare VRAM. Those blocks can skip the round trip through RAM. |
| [Streaming restores](docs/experiments/17-stream.md#what-changed) | With streaming and overlap enabled on Windows, the LLM can start moving back into VRAM as the renderer releases space in 512 MiB increments. Execution waits for verification. |
| [GPU memory verification](docs/experiments/18-word-check.md) | The Windows Performance configuration checks 64 KiB regions on the GPU. In the CPU replay, the same checks detected all 62.9 million injected changes across six test patterns. |
| [File-backed snapshots](docs/experiments/16-file-backing.md) | Under RAM pressure, Windows can reuse bytes from a local model file after checking that they match the snapshot byte for byte. |
| [CUDA checkpointing on Linux](docs/linux.md#experimental-render-interruption) | With interruption enabled, the Rust controller can checkpoint a ComfyUI process, let llama.cpp answer and restore the same render automatically. |
| [Formal verification with Lean](docs/verification.md#what-lean-verifies) | Lean proves properties of the scheduling and transfer models, including bounds on how much VRAM a restore can use before the outgoing app finishes saving. |

## Evaluate or contribute

- [Compare approaches](docs/choosing.md) for model swapping, GPU job queues and CUDA memory management.
- [Replay recorded tests](evidence/README.md) locally without a GPU, or [report a hardware result](https://github.com/Syraxius/vram-shift/issues/new?template=hardware.yml).
- [Inspect the Lean proofs](docs/verification.md#what-lean-verifies) for scheduling and memory safety properties. [Run the checks](docs/verification.md#run-the-checks) before contributing.

[Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
