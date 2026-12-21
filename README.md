<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift</h1>

<p align="center"><strong>Multiple AI workloads. One GPU. Zero restarts.</strong></p>

<p align="center">
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller_%2B_CLI-100%25_Rust-b94728?logo=rust&amp;logoColor=white" alt="Controller and CLI written in 100% Rust"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Formal_verification-Lean_4-405db8" alt="Formal verification of scheduling and memory handoffs in Lean 4"></a>
  <a href="docs/verification.md#run-the-checks"><img src="https://img.shields.io/badge/Unit_tests-Rust_%2B_Python-087f70" alt="Rust and Python unit tests"></a>
</p>

<p align="center">
  <a href="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml?query=branch%3Arelease%2Falpha-1"><img src="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml/badge.svg?branch=release%2Falpha-1" alt="Builds and tests" align="absmiddle"></a>
  &nbsp; <a href="LICENSE">Apache 2.0</a> &nbsp;·&nbsp; <a href="docs/alpha.md">Experimental alpha</a>
</p>

**Oversubscribe your VRAM.** Keep multiple AI apps running on one NVIDIA GPU. When your models don’t fit in VRAM together, they just take turns. You or your agents can orchestrate work across them without manually unloading models or restarting apps.

> “Paint a hot air balloon over a lake, then turn the image into a video.”

Imagine your agent running on a **local LLM**. It directs the **local image model**, reviews the still, then passes it to the **local video model**. **All on your machine, on the same GPU.**

While ComfyUI renders, you can [keep working in Codex, Claude Code or Hermes Agent](docs/agents.md#which-apps-should-i-launch), or chat in SillyTavern.

VRAMShift works **at the CUDA layer**, moving data between VRAM and system RAM so CUDA apps can share one GPU. [Supported apps](#will-it-work-on-my-gpu) like llama.cpp, Basalt and ComfyUI stay open and keep their usual APIs. No code changes or API proxy required.

**[Set up with an agent](#setup-with-an-agent)** · [Quick start](#quick-start) · [Compatibility](#will-it-work-on-my-gpu) · [Benchmarks](docs/benchmarks.md) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second demo**](docs/media/walkthrough.gif?raw=true) · [Full-size video](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Recorded GPU handoff](docs/media/handoff-4090.webm)

**Measured on one 24 GiB RTX 4090 running Windows** · In one [three-process test](docs/experiments/09-three-workers.md), VRAMShift parked **46.9 GiB** in system RAM. The LLM answered while both renders were in progress. Each job resumed and finished with its original ID. In a [separate 83-second run](docs/local-agent.md#from-a-still-to-a-video), Glimmer directed Qwen Image, reviewed the PNG and used it to animate the scene with Wan. [Watch the result](docs/media/teapot.mp4).

**Measured on an 8 GiB RTX 4070 Laptop running Linux** · Qwen3 answered three times during each ComfyUI render. ComfyUI resumed after [all 12 handoffs](docs/linux.md#experimental-render-interruption). All four renders matched their uninterrupted controls pixel for pixel. First tokens arrived in **2.34–2.52 s**.

**When does switching pay off?** In [one matched test](docs/comparison.md), an agent needed three replies to finish an image. The full workflow took **41.48 s** with VRAMShift, **73.14 s** with native offloading and **90.84 s** with llama-swap. When replies could wait until the end, batching them finished sooner.

## Setup with an agent

Paste this into a coding agent with access to your machine.

```text
Clone https://github.com/Syraxius/vram-shift at the latest published alpha tag or, if none exists, on release/alpha-1. Follow AGENTS.md to set up my local LLM and ComfyUI on one GPU. Run a small local render, watch its job ID with a timeout, then have the LLM review the result. Verify the GPU handoff and explain rollback. Preserve running jobs and settings.
```

**[Test your own apps](docs/test-your-stack.md)** · [Three required replies vs. three questions that can wait](docs/comparison.md)

Once set up, try [a local image generation and review workflow](docs/local-agent.md). Your agent needs a way to call ComfyUI and a vision model to inspect the image.

The [controller](runtime) and [JSON CLI](docs/cli.md) are written entirely in Rust. Agents can manage apps and [watch individual jobs](docs/cli.md) on Windows and Linux without opening the desktop. [Agent skills](docs/agents.md) cover setup and operation. [Compatibility data](compatibility.json) links each tested configuration to its evidence.

## Quick start

1. **Get VRAMShift.** [Prepare a verified portable kit](docs/agents.md#check-a-package) or [build from source](docs/alpha.md#reproduce-the-desktop). Bring your own apps and models.
2. **Check your GPU.** Open `VRAMShift.exe` on Windows or `./VRAMShift` on Linux. On first use, [Diagnostics](tray/README.md#check-gpu-sharing) runs three small CUDA workers before you add apps. Leave the GPU idle. No models are needed.
3. **Add your apps.** Choose **Add app**, enter the executable, folder and arguments, then set a priority. For example, give llama.cpp high priority and ComfyUI normal priority. Select **Start** in each row. Use different ports for servers you want open together.

![VRAMShift launcher with Muse Glimmer 1.5 30B in llama.cpp, ComfyUI running Qwen Image and Wan, and Basalt with Qwen4-35B-A3B saved for later](docs/media/desktop.png)

*Example configuration with [measured per-app memory](docs/experiments/09-three-workers.md). You choose the apps and their priorities.*

[Desktop guide](tray/README.md) · [Headless operation](docs/cli.md) · [Troubleshooting](docs/troubleshooting.md)

## Will it work on my GPU?

If each model runs on its own but launching both causes a [CUDA out of memory error](docs/choosing.md#can-this-help-with-cuda-out-of-memory), VRAMShift may help. Each workload must fit on its turn. You need enough system RAM for the parked data. Launch apps through VRAMShift from the start. It cannot attach to an existing process.

| Tested setup | What happened |
| --- | --- |
| [Windows 11 · RTX 4090 · 24 GiB](docs/qualification.md) | In one mid-render test, Glimmer returned its first token in **4.31 seconds**. ComfyUI resumed at the next step. The image matched the solo render pixel for pixel. |
| [Windows · LLM, image and video](docs/experiments/09-three-workers.md) | In one run, both ComfyUI jobs kept their prompt IDs. The Qwen image and all 33 Wan frames matched their solo outputs. [Wan can change pixels under memory pressure.](docs/experiments/10-wan-pixels.md) |
| [Native Linux · RTX 4070 Laptop · 8 GiB](docs/linux.md) | On `main`, [opt in to mid-render interruption](docs/linux.md#experimental-render-interruption) for ComfyUI and a higher-priority llama.cpp server. Tested with Qwen Image and Wan. The default and alpha.1 candidate wait for idle. |
| [Basalt RTX40](docs/benchmarks.md#should-i-try-it) | Separate trials covered Qwen and DeepSeek on Windows and Qwen on Linux. The amount of VRAM reclaimed depends on the cache configuration. |

This alpha covers selected CUDA paths. Start with disposable work. [Check limits and failure modes](docs/release.md#known-failure-boundaries) before running long jobs.

**[161 seconds → 4.2 seconds](docs/qualification.md#320-trials-on-one-rtx-4090)** to the first token during a Wan video render. The render took 8 seconds longer. These are medians for one Windows RTX 4090 test with a 131K context, comparing two scheduling modes in the historical development harness.

### Can I use two LLMs or add an audio model?

The launcher accepts additional CUDA applications. Give each server its own port and priority. The [tested configurations](compatibility.json) cover specific models and runtimes. For a new combination, [check a round trip](docs/agents.md#verify-a-real-handoff) with your own apps before relying on it.

## How VRAMShift shares GPU memory

Your editor talks directly to llama.cpp and your browser opens ComfyUI as usual. On Windows, VRAMShift intercepts supported CUDA calls inside each app.

![VS Code, a chat app and a browser connect directly to llama.cpp, Basalt and ComfyUI. VRAMShift sits between those apps and CUDA, moving data between GPU VRAM and system RAM.](docs/media/windows-handoff.svg)

When a higher-priority app needs the GPU, VRAMShift waits for a safe point and moves tracked data from VRAM to system RAM. Before the paused app resumes, VRAMShift restores and verifies the data at the same GPU addresses. The trade-off is transfer time. [See how much time a switch costs](docs/qualification.md#how-much-time-did-interrupting-save).

## Evaluate or contribute

- [Compare approaches](docs/choosing.md) for model swapping, GPU job queues and CUDA memory management.
- [Replay recorded tests](evidence/README.md) locally without a GPU, or [report a hardware result](https://github.com/Syraxius/vram-shift/issues/new?template=hardware.yml).
- [Inspect the Lean proofs](docs/verification.md#what-lean-verifies) for scheduling and memory safety properties. [Run the checks](docs/verification.md#run-the-checks) before contributing.

[Changelog](CHANGELOG.md) · [Roadmap](docs/roadmap.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
