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

**Run more AI models than fit in VRAM. Keep your apps open and your local agent in charge.**

Choose the [apps you use](#will-it-work-on-my-gpu), set their priorities and let them take turns automatically. VRAMShift moves data between NVIDIA GPU memory and system RAM as your apps need it.

You no longer have to *unload* your local agent’s LLM just to generate an image locally in ComfyUI. With VRAMShift, **you can keep your local agent running to orchestrate the entire ComfyUI workflow** from a single prompt.

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your own agent uses a **local LLM** to prompt a **local image model**, review the still and pass it to a **local video model**.

See how [Codex can use Muse Glimmer 1.5 through llama.cpp](docs/local-agent.md#example-setup-for-codex-and-comfyui) to orchestrate Qwen Image 2.1 and Wan 2.1 in ComfyUI.

Your agent can keep working and handle issues as they come up. Ask “How’s it going?” halfway through a supported render. **After your agent replies, ComfyUI transparently resumes video generation from where it paused.**

On Windows and Linux, VRAMShift lets you **oversubscribe VRAM** across **one or more NVIDIA GPUs**. It works at the **CUDA layer**, so supported apps keep their usual APIs. No code changes or API proxy required.

**Other ways to use VRAMShift**

- **Keep coding.** Ask [your coding assistant](docs/agents.md#which-apps-should-i-launch) to review a patch through llama.cpp while a video renders in the background.
- **Share a laptop GPU.** On Linux, [two PyTorch workers](docs/linux.md#optional-pytorch-test) took turns on an 8 GiB card with 4.5 GiB of synthetic weights each.
- **Keep a large LLM available.** Leave [DeepSeek running in Basalt](docs/experiments/11-basalt.md#what-the-hardware-runs-establish) and run another GPU workload between prompts.
- **Prioritize a quick preview.** [Render a still during a long video job](docs/experiments/09-three-workers.md), then pick up where the video left off.

**[Set up with an agent](#setup-with-an-agent)** · [Install on Windows or Linux](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second animation**](docs/media/walkthrough.gif?raw=true) · [Full-size video](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Watch a real GPU handoff](docs/media/handoff-4090.webm)

## Why VRAMShift?

| What you can do | How it works |
| --- | --- |
| **Skip server restarts** | Three replies and an image took [29.18 s with VRAMShift Performance vs 88.70 s with llama-swap](#benchmarks) on a Windows RTX 4090. Both model servers stayed running with VRAMShift. |
| **Use less system RAM** | [File-backed snapshots](#what-if-the-models-add-up-to-more-than-vram-and-ram-combined) can help when the models add up to more than VRAM and RAM combined. In one Windows test, reusing the original file released **13.26 GiB** of duplicate snapshot data. |
| **Bring your own AI apps** | [Windows and native Linux](#will-it-work-on-my-gpu) support CUDA workloads across multiple processes. Pick the servers, models and priorities that fit your workflow. |
| **Automate setup and operation** | [Agent skills](docs/agents.md) and a [Rust CLI](docs/cli.md) let your agent discover apps, preview changes and manage individual workloads without opening the tray. |
| **Check the guarantees** | [Lean proofs](docs/verification.md#what-lean-verifies) cover scheduling and memory transfer rules. [Tests and hardware traces](evidence/README.md) check the implementation and compare restored outputs. |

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

### When your agent needs an answer before it can continue

**Three LLM replies and one finished image in 29.18 seconds on one RTX 4090.** Keeping both servers running with VRAMShift Performance took **67% less time** than replacing servers with llama-swap v285 in this test.

ComfyUI rendered Qwen Image in four stages. At steps 2, 4 and 6, the next stage had to wait for Muse Glimmer to reply. Every method produced the same three replies and the same image pixels.

![Mean workflow time on Windows. VRAMShift Performance took 29.18 seconds, VRAMShift Conservative 41.02, native llama.cpp sleep and ComfyUI unload 73.53, and llama-swap v285 88.70.](docs/media/workflow-time.svg)

**Performance** uses [opt-in checks on the GPU](docs/experiments/18-word-check.md) to reduce data transfers. **Conservative** uses the default byte-for-byte verification. Both keep the original servers running.

The chart shows averages after warmup on Windows with 24 GiB of VRAM. We ran Performance four times. The [other three configurations](docs/benchmarks.md#three-replies-and-one-image) each had two runs in an earlier test on the same card.

### When you need to change course mid-render

> “Wait, this is for a phone. If we’re rendering in landscape, stop and switch to 9:16.”

Catching a wrong aspect ratio halfway through can save minutes of rendering. VRAMShift pauses ComfyUI so your local LLM can respond while there’s still time to act. With the right ComfyUI tools, your agent can check the settings, investigate a problem or cancel and resubmit the job. If everything looks right, the same render resumes.

**How soon can your agent respond?** On a long Wan video render, interrupting for one reply cut the median wait for the first token from **161 seconds to 4.2 seconds**. The render took **8 seconds longer**. [10 runs per mode on an earlier build](docs/qualification.md#320-trials-on-one-rtx-4090) · Windows RTX 4090 · Glimmer at 131K context

We also asked three short questions during one eight-step image render. Halfway through, Glimmer started answering in **1.93 s** on average when ComfyUI paused. The queued reply started **7.16 s** after we asked.

![Time from asking to the first token at steps 2, 4 and 6. Pausing the render took 3.41, 1.93 and 1.91 seconds on average. Waiting for the render, GPU handoff and queued replies took 7.63, 7.16 and 6.69 seconds.](docs/media/first-token.svg)

ComfyUI resumed the same job after each reply and matched the control image pixel for pixel. **Performance** finished the image and three replies in **28.44 s** on average over two runs. The queued control used full readback and finished all the work sooner, in **20.72 s**. [See how the two workflows differ](docs/benchmarks.md#three-questions-during-one-render).

### What changes with CUDA Unified Memory?

On an **8 GiB RTX 4070 Laptop** running native Linux, we alternated driver checkpoints and [on-demand paging for llama.cpp](docs/linux.md#cuda-unified-memory-for-llamacpp) in the same build. We asked three questions during each render. All replies and output frames matched the controls.

![On native Linux, managed memory shortened the median first-token wait from 2.51 to 1.35 seconds for Wan and 2.41 to 1.15 seconds for Qwen Image. Video finished in 19.64 versus 26.32 seconds, and the image in 43.73 versus 40.19 seconds.](docs/media/unified-memory.svg)

Video finished **25% sooner**. For images, the agent answered sooner and the render took 3.54 s longer. That’s why the Linux setting is optional. If your apps can already run together, [test Standalone first](docs/experiments/19-unified-memory.md#when-the-apps-can-run-concurrently). On this laptop it delivered the quickest replies without scheduling priorities.

**When both workloads fit**, an [experimental adaptive pair](docs/experiments/20-adaptive.md) can keep both on the GPU and return to priority scheduling when memory gets tight. In three Linux video runs with a 2 GiB ComfyUI reserve, median first token fell from 2.27 seconds to 38 ms. With ComfyUI’s default reserve, two of three runs switched back to taking turns.

On **Windows**, the new transfer pipeline cut median time for a Qwen image and three replies from **38.78 to 36.20 s** on an RTX 4090 with full byte verification. [Three runs per setting, output hashes and hardware details](docs/experiments/19-unified-memory.md)

### What ran on one GPU?

| Hardware | Measured result |
| --- | --- |
| Windows · RTX 4090 · 24 GiB | VRAMShift moved **46.9 GiB** into system RAM across [three live apps](docs/experiments/09-three-workers.md). Glimmer answered while both renders were in progress. Both kept their job IDs. The image and all 33 frames matched solo runs. |
| Windows · RTX 4090 · 24 GiB | In [83 seconds](docs/local-agent.md#from-a-still-to-a-video), Glimmer directed Qwen Image, reviewed the PNG, sent it to Wan and reviewed the last frame. [Watch the result](docs/media/teapot.mp4). |
| Linux · RTX 4070 Laptop · 8 GiB | Qwen3 answered three times per render across two images and two short videos. ComfyUI resumed after [all 12 interruptions](docs/linux.md#native-image-and-video-results). First tokens arrived in **2.34–2.52 s**. All four outputs matched their controls pixel for pixel. |

[More benchmarks](docs/benchmarks.md) · [Replay the results offline](evidence/README.md) · [Why Wan pixels can change under memory pressure](docs/experiments/10-wan-pixels.md)

## Will it work on my GPU?

VRAMShift can help when your models run individually but hit [CUDA out of memory](docs/choosing.md#can-this-help-with-cuda-out-of-memory) together. By default, each workload needs enough room on its turn. Parked apps can use system RAM and, optionally, their original model files.

**What if a single allocation is larger than the GPU?** On Windows we tested a [25 GiB CUDA buffer on a 24 GiB RTX 4090](docs/experiments/23-windows-extension.md). A kernel wrote across the VRAM and RAM boundary. Another process used the GPU, then the original process verified every byte. In a separate test, Muse Glimmer used **2.48 GiB of RAM beyond its device allocation** with a 16 GiB VRAM budget and answered three questions during one ComfyUI render. This experimental [host extension](docs/cli.md#windows-host-extension) requires an explicit RAM budget and a supported allocator.

**One GPU** is enough. The published hardware results cover individual NVIDIA cards.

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
| [RAM-backed CUDA allocations on Windows](docs/experiments/23-windows-extension.md) | A supported allocation can extend into system RAM. A separate adaptive policy can leave lightly used blocks in RAM across handoffs and bring them back to VRAM when reuse rises. |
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
