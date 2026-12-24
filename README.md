<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified Memory</h1>

<p align="center"><strong>One GPU. Keep your local LLM, image and video models running together.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5"><img src="https://img.shields.io/badge/download-alpha.5-087f70" alt="Download alpha.5"></a>
  <a href="#will-it-work-on-my-gpu"><img src="https://img.shields.io/badge/NVIDIA_CUDA-Windows_%2B_Linux-3975bb" alt="NVIDIA CUDA on Windows and Linux"></a>
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml/badge.svg?branch=main" alt="Builds and tests"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller-Rust-b94728?logo=rust&amp;logoColor=white" alt="Rust controller"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Policy_proofs-Lean_4-405db8" alt="Policy proofs in Lean 4"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache_2.0-3c5471" alt="Apache 2.0"></a>
</p>

**Oversubscribe VRAM on Windows and Linux.** VRAMShift moves data between NVIDIA GPU memory and system RAM so you can keep models loaded even when they won’t fit in VRAM together. It works at the CUDA layer. Install once, then open supported apps like llama.cpp, Basalt and ComfyUI as usual. No configuration files or API proxy.

**[Windows installer](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe)** &nbsp;·&nbsp; **[Linux .deb](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb)** &nbsp;·&nbsp; **[Let your agent install it](#setup-with-an-agent)** &nbsp;·&nbsp; [See the benchmarks](#benchmarks)

> “Generate a hot air balloon over a lake. Check the image, then turn it into a video.”

Keep your agent’s **local LLM** running while ComfyUI renders. In one prompt, your agent can direct a **local image model**, review the still and pass it to a **local video model**. Ask a question halfway through and the LLM can answer. ComfyUI transparently resumes the same video job.

On an [8 GB RTX 4070 laptop](#can-i-run-both-models-on-an-8-gb-gpu), ComfyUI ran out of VRAM with Qwen loaded. With VRAMShift, **Qwen answered four coding requests mid-render** and the video finished with every frame matching the reference.

[![Play the 54-second walkthrough. ComfyUI pauses at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[Animation](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · **[Watch a real Codex + Muse Glimmer session, uncut](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs](docs/local-agent.md#watch-a-real-codex-session)

## Setup with an agent

Paste this into a coding agent that can install software on your computer.

```text
Install VRAMShift for this account from https://github.com/Syraxius/vramshift-unified-memory at v0.1.0-alpha.5. Follow skills/vramshift-setup/SKILL.md to verify the release and set up automatic sharing when idle. Preserve my apps and preferences. Confirm what passed, what to reopen and how to switch it off.
```

The [setup skill](skills/vramshift-setup/SKILL.md) works without a model download. Your agent can [check existing apps](skills/vramshift-discover/SKILL.md) and [verify a real handoff](docs/automatic.md#verify-your-apps) later. The JSON [CLI](docs/cli.md) also works without the tray.

## Quick start

[Try without changing login settings](docs/automatic.md#try-without-changing-login-settings) · [Verify your apps](docs/automatic.md#verify-your-apps)

[**Windows Setup**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe) · [**Debian / Ubuntu / Mint**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb) · [Portable kits](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) · [Verify downloads](docs/install.md#verify-a-release-download) · [Build from source](docs/alpha.md#reproduce-the-desktop)

1. **Install on an idle GPU.** Windows Setup opens the app. On Linux, open VRAMShift from Applications. The first check uses three small CUDA workers. A pass turns sharing on unless you previously chose Off.
2. **Keep using your shortcuts.** Reopen Windows terminals and editors, or sign out and back in on Linux. Start a supported app and use the GPU. Its process appears under **Applications**.
3. **Stay in control.** [Applications](tray/README.md#automatic-gpu-sharing) lets you change priorities, exclude an app or turn sharing off. Agents can run `vramshiftctl auto disable`. Existing jobs keep their settings.

[Upgrade and rollback](docs/install.md#automatic-sharing) · [SSH and systemd](docs/linux.md#ssh-and-boot-services) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### Can I run both models on an 8 GB GPU?

**Two successful runs. Eight matching answers. All 36 decoded frames matched.** We kept Qwen3 4B loaded in llama.cpp with four 8K context slots reserved on an RTX 4070 Laptop. At step 6 of 24 in a ComfyUI Wan render, four coding requests arrived together.

![Two measured timelines. Four replies took 5.43 and 6.28 seconds. Both video jobs resumed and finished.](docs/media/automatic-video.svg)

Direct execution failed in the text encoder when ComfyUI needed another 1.96 GiB. With smaller 2K slots, both apps fit and direct execution finished sooner. [Short prompts, context sizes, direct controls and output checks](docs/experiments/52-agent-render.md)

### Can I still ask a question during a long render?

**Get an answer while you can still change direction.** We asked Glimmer a question during a Wan render. Letting the LLM take a turn cut the median wait for the first token from **154.03 s to 4.62 s**. The same video finished 8.91 s later. [Earlier Windows priority study](docs/qualification.md#december-23-study)

![Median time from the question to the first token, including time spent waiting for the video](docs/media/video-reply.svg)

### Does it save time across an entire workflow?

A workflow that needs three LLM replies to finish one image pays for every model reload. We ran four two-step ComfyUI jobs on a Windows RTX 4090, with a required Glimmer reply between jobs. **VRAMShift in Performance mode took 29.18 s on average, saving 44 s over native sleep and unload.** Every method produced matching replies and pixels.

![Time to a finished image and three required replies with VRAMShift, native sleep and unload, and llama-swap](docs/media/workflow-time.svg)

[Earlier Windows tests with explicit transfer settings and two to four runs per method](docs/benchmarks.md#three-replies-and-one-image)

### What if my apps already fit?

Keep your engine’s batching, quantization and CPU offload. For multiple assistants on one model, [share a server with several slots](docs/experiments/49-local-agents.md). With two separate servers, VRAMShift can keep both resident when their measured working sets fit.

| Four coding replies after warmup | Direct | Automatic sharing |
| --- | ---: | ---: |
| One Qwen server · Linux RTX 4070 Laptop | 2.05 s | 2.05 s |
| Two Qwen servers · Linux RTX 4070 Laptop | 3.54 s | 3.50 s |
| Two Qwen servers · Windows RTX 4090 | 2.13 s | 2.03 s |

The one-server times were the same to two decimal places. The largest gap across the two-server tests was a tenth of a second. [One-server controls](docs/experiments/52-agent-render.md#what-matched) · [Two-server startup and first-token times](docs/experiments/50-arrival.md)

[Benchmarks by workload](docs/benchmarks.md) · [Compare approaches](docs/choosing.md) · [Raw measurements](evidence/) · [Replay without a GPU](docs/benchmarks.md#replay-without-a-gpu)

## Will it work on my GPU?

Start with **one visible NVIDIA GPU, x64 Windows or native Linux, and compatible CUDA apps**. Each workload normally needs to fit when it gets its turn. Leave system RAM for parked allocations.

| Your setup | What to know |
| --- | --- |
| [Windows](docs/install.md#windows) | Use WebView2 for the desktop. The per-user CUDA setting can conflict with a profiler. Windows builds have GitHub provenance and no Authenticode signature. |
| [Native Linux](docs/linux.md#automatic-sharing) | Live switching needs driver checkpoint support. Confirm `live_swapping` and the process state with `vramshiftctl auto status`. |
| llama.cpp, Basalt, ComfyUI | Keep engine offload, quantization and normal endpoints. Compatibility depends on the CUDA operations used. [Tested workloads](compatibility.json) |
| Multiple GPUs | Automatic swapping on Windows needs one visible GPU. [Explicit GPU groups](docs/gpu-groups.md) are experimental. |

In this alpha, some CUDA operations require the app to stay resident. [Known limits](docs/release.md#known-failure-boundaries) · [Recovery](docs/recovery.md) · [Hardware reports](docs/qualification.md)

## How VRAMShift shares GPU memory

- **Keep the framework in charge of inference.** VRAMShift intercepts supported CUDA calls below the engines. Your clients continue to talk directly to them.
- **Keep compatible processes resident.** When two measured working sets fit safely, both can make progress. Under pressure the scheduler can pause one, park its data in system RAM and restore it on demand.
- **Check before resuming.** The worker waits for a safe boundary. If it cannot verify the handoff, other work can wait. Lean checks [specific policy and memory invariants](docs/verification.md#what-lean-verifies). Hardware tests cover the driver and engines.

[Desktop guide](tray/README.md) · [Engineering notes](docs/optimizer.md) · [Rust controller](runtime/) · [Agent skills](docs/agents.md) · [Full documentation](docs/README.md)

## Evaluate or contribute

[Run the checks](docs/verification.md#run-the-checks) · [Report hardware results](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
