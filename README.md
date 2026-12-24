<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified Memory</h1>

<p align="center"><strong>Keep your local LLM running while ComfyUI renders. Even when both models won’t fit in VRAM.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5"><img src="https://img.shields.io/badge/download-alpha.5-087f70" alt="Download alpha.5"></a>
  <a href="#will-it-work-on-my-gpu"><img src="https://img.shields.io/badge/NVIDIA_CUDA-Windows_%2B_Linux-3975bb" alt="NVIDIA CUDA on Windows and Linux"></a>
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml/badge.svg?branch=main" alt="Builds and tests"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller-Rust-b94728?logo=rust&amp;logoColor=white" alt="Rust controller"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Policy_proofs-Lean_4-405db8" alt="Policy proofs in Lean 4"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache_2.0-3c5471" alt="Apache 2.0"></a>
</p>

**VRAMShift lets local AI apps share an NVIDIA GPU on Windows and Linux.** Install it once, let the GPU check finish, then launch your apps as usual. No app profiles to create, no API proxy and no changes to your models.

> “Generate a hot air balloon over a lake. Check the image, then turn it into a video.”

Your agent can use its **local LLM** to direct a **local image model**, review the result and start a **local video model**. Change your mind halfway through? The LLM can answer while the render pauses. ComfyUI then resumes the same video job.

**[Set up with an agent](#setup-with-an-agent)** · [Download](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Watch a real session](docs/local-agent.md#watch-a-real-codex-session)

[![Play the 54-second walkthrough. ComfyUI pauses at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[Watch the animation](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [Uncut Codex and Muse Glimmer recording, 1:34](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4) · [Check the job IDs](docs/local-agent.md#watch-a-real-codex-session)

## Setup with an agent

Paste this into a coding agent that can install software on your computer.

```text
Install VRAMShift Unified Memory from https://github.com/Syraxius/vramshift-unified-memory for this account. Follow AGENTS.md and skills/vramshift-setup/SKILL.md at the latest published alpha tag. Verify the GitHub attestation, run auto setup when the GPU is idle and confirm auto status. Preserve my apps, settings and any Off choice. Tell me what to reopen, what passed and how to disable it.
```

The [setup skill](skills/vramshift-setup/SKILL.md) works without a model download. Your agent can [check existing apps](skills/vramshift-discover/SKILL.md) and [verify a real handoff](docs/test-your-stack.md) later. The JSON [CLI](docs/cli.md) also works without the tray.

## Quick start

[**Windows Setup**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe) · [**Debian / Ubuntu / Mint**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb) · [Portable kits](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) · [Verify downloads](docs/install.md#verify-a-release-download) · [Build from source](docs/alpha.md#reproduce-the-desktop)

1. **Install on an idle GPU.** Windows Setup opens the app. On Linux, open VRAMShift from Applications. The first check uses three small CUDA workers. A pass turns sharing on unless you previously chose Off.
2. **Keep using your shortcuts.** Reopen Windows terminals and editors, or sign out and back in on Linux. Start a supported app and use the GPU. Its process appears under **Applications**.
3. **That’s it.** Priorities and exclusions are optional. Turn off sharing in **Applications** or run `vramshiftctl auto disable`. Changes apply to new processes. Existing jobs keep their settings.

[Upgrade and rollback](docs/install.md#automatic-sharing) · [SSH and systemd](docs/linux.md#ssh-and-boot-services) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### Can I run both models on an 8 GB GPU?

**Yes, in this test.** A Qwen3 4B server reserved four 8K context slots on an RTX 4070 Laptop. With it running, ComfyUI failed to allocate another 1.96 GiB for the text encoder. VRAMShift completed both video runs and served four coding requests during each one.

| Linux · llama.cpp + ComfyUI Wan 2.1 | Direct | Automatic sharing |
| --- | ---: | ---: |
| 8K per slot · four replies during the video | Video could not start sampling | 5.85 s |
| 8K per slot · time to both jobs | Did not finish | 26.23 s |
| 2K per slot · time to both jobs | 12.37 s | 19.70 s |

All eight 8K replies matched the direct LLM controls. All 36 decoded frames matched. With smaller contexts both apps fit together, and direct execution was faster. [Workflow, launch order and raw measurements](docs/experiments/52-agent-render.md)

### Can I still ask a question during a long render?

**The first token arrived in 4.62 s instead of 154.03 s.** On an RTX 4090, a 131K Glimmer session answered while Wan paused. Waiting for the video to finish first cost almost two and a half minutes more. The video itself took 8.91 s longer with the interruption. [Earlier Windows priority study](docs/qualification.md#december-23-study)

![Median time from the question to the first token, including time spent waiting for the video](docs/media/video-reply.svg)

### What if my models already fit?

[Four coding requests across two llama.cpp servers](docs/experiments/50-arrival.md) finished in 2.03 s with automatic sharing versus 2.13 s direct on Windows and 3.50 s versus 3.55 s on Linux. Single-server repeats on Linux took 2.05 s either way. These small gaps do not establish a universal inference speedup. For several tasks using the same model, [share one server with multiple slots](docs/experiments/49-local-agents.md).

[All benchmarks](docs/benchmarks.md) · [Compare approaches](docs/choosing.md) · [Raw evidence](evidence/) · [Replay without a GPU](docs/benchmarks.md#replay-without-a-gpu)

## Will it work on my GPU?

Start with a **64-bit Windows or native Linux PC, an NVIDIA GPU and compatible CUDA apps**. Each workload normally needs to fit when it gets its turn. Leave system RAM for parked allocations.

| Your setup | What to know |
| --- | --- |
| [Windows](docs/install.md#windows) | Use WebView2 for the desktop. The per-user CUDA setting can conflict with a profiler. Windows builds have GitHub provenance and no Authenticode signature. |
| [Native Linux](docs/linux.md#automatic-sharing) | Live switching needs driver checkpoint support. Confirm `live_swapping` and the process state with `vramshiftctl auto status`. |
| llama.cpp, Basalt, ComfyUI | Keep engine offload, quantization and normal endpoints. Compatibility depends on the CUDA operations used. [Tested workloads](compatibility.json) |
| Multiple GPUs | [GPU groups](docs/gpu-groups.md) are experimental. The measurements here use one visible GPU. |

This is an alpha. Some CUDA operations require the app to stay resident. [Known limits](docs/release.md#known-failure-boundaries) · [Recovery](docs/recovery.md) · [Hardware reports](docs/qualification.md)

## How VRAMShift shares GPU memory

- **Keep the framework in charge of inference.** VRAMShift intercepts supported CUDA calls below the engines. Your clients continue to talk directly to them.
- **Keep compatible processes resident.** When two measured working sets fit safely, both can make progress. Under pressure the scheduler can pause one, park its data in system RAM and restore it on demand.
- **Check before resuming.** The worker waits for a safe boundary. If it cannot verify the handoff, other work can wait. Lean checks [specific policy and memory invariants](docs/verification.md#what-lean-verifies). Hardware tests cover the driver and engines.

[Desktop guide](tray/README.md) · [Engineering notes](docs/optimizer.md) · [Rust controller](runtime/) · [Agent skills](docs/agents.md) · [Full documentation](docs/README.md)

## Evaluate or contribute

[Run the checks](docs/verification.md#run-the-checks) · [Report hardware results](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
