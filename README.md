<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift</h1>

<p align="center"><strong>Multiple AI workloads. One GPU. Zero restarts.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml?query=branch%3Arelease%2Falpha-1"><img src="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml/badge.svg?branch=release%2Falpha-1" alt="Builds and tests" align="absmiddle"></a>
  &nbsp; <a href="LICENSE">Apache 2.0</a> &nbsp;·&nbsp; <a href="docs/alpha.md">Experimental alpha</a> &nbsp;·&nbsp; <a href="docs/verification.md">Lean proofs</a>
</p>

**Oversubscribe your VRAM.** Run a local LLM alongside image and video models on one NVIDIA GPU, even when they won’t all fit in VRAM at once. Let your agent orchestrate the whole workflow. No more unloading models or restarting apps by hand.

Keep chatting in [Open WebUI](https://docs.openwebui.com/getting-started/quick-start/connect-a-provider/starting-with-openai-compatible/) or [SillyTavern](https://docs.sillytavern.app/usage/api-connections/) while your agent runs a ComfyUI workflow. Your apps stay open and your agents keep using the same APIs. Requests can take longer while another model has the GPU.

VRAMShift works **at the CUDA layer**, moving data between VRAM and system RAM as [supported apps](#will-it-work-on-my-gpu) like llama.cpp, Basalt and ComfyUI take turns. No code changes or API proxy required.

**[One 24 GiB RTX 4090, three live workloads](docs/experiments/09-three-workers.md)** · In a Windows test, the LLM answered mid-render. Both the image and video jobs resumed and finished with their original IDs. VRAMShift parked **46.9 GiB** of GPU data in system RAM at peak. Linux currently switches when idle.

**[Follow a real agent run](docs/local-agent.md#one-job-two-wake-ups)** · Glimmer planned a shot, [woke on a timer](docs/local-agent.md#wait-for-a-job-or-an-alarm), decided to let the render continue and reviewed the finished image. The whole workflow took **43 seconds**.

**[Set up with an agent](#setup-with-an-agent)** · [Quick start](#quick-start) · [Compatibility](#will-it-work-on-my-gpu) · [Benchmarks](docs/benchmarks.md) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second demo**](docs/media/walkthrough.gif?raw=true) · [Full-size video](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Recorded GPU handoff](docs/media/handoff-4090.webm)

## Setup with an agent

Paste this into a coding agent with access to your machine.

```text
Clone https://github.com/Syraxius/vram-shift at the latest published alpha tag or, if none exists, on release/alpha-1. Follow AGENTS.md to set up my local LLM and ComfyUI on one GPU. Run a small local render, watch its job ID with a timeout, then have the LLM review the result. Verify the GPU handoff and explain rollback. Preserve running jobs and settings.
```

Once set up, try [a local image generation and review workflow](docs/local-agent.md). Your agent needs a way to call ComfyUI and a vision model to inspect the image.

The desktop and [JSON CLI](docs/cli.md) share a [Rust controller](runtime) on Windows and Linux. Agents can manage apps and [watch individual jobs](docs/cli.md) without opening the desktop. [Agent skills](docs/agents.md) cover setup and operation. [Compatibility data](compatibility.json) links each tested configuration to its evidence.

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
| [Native Linux · RTX 4070 Laptop · 8 GiB](docs/linux.md) | Qwen3 4B and ComfyUI shared the GPU in both launch orders. Linux currently waits for idle before switching. |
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
