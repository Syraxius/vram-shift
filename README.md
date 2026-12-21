<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift</h1>

<p align="center"><strong>Multiple AI workloads. One GPU. Zero restarts.</strong></p>

<p align="center">
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller_%2B_CLI-100%25_Rust-b94728?logo=rust&amp;logoColor=white" alt="Controller and CLI written in 100% Rust"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Formal_verification-Lean_4-405db8" alt="Formal verification of scheduling and memory handoffs in Lean 4"></a>
  <a href="docs/verification.md#run-the-checks"><img src="https://img.shields.io/badge/Unit_tests-Rust_%2B_Python-087f70" alt="Rust and Python unit tests"></a>
</p>

<p align="center">
  <a href="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml?query=branch%3Amain"><img src="https://github.com/Syraxius/vram-shift/actions/workflows/check.yml/badge.svg?branch=main" alt="Builds and tests" align="absmiddle"></a>
  &nbsp; <a href="LICENSE">Apache 2.0</a> &nbsp;·&nbsp; <a href="docs/alpha.md">Experimental alpha</a>
</p>

**Oversubscribe your VRAM. Keep your local AI agent available.**

Run multiple AI apps on one NVIDIA GPU. When the models won’t fit in VRAM together, they take turns automatically. No manual model loading, unloading or app restarts.

> “Generate a hot air balloon over a lake, then turn the image into a video.”

Your agent uses a **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**.

Your LLM server stays running. Halfway through the render, ask “How’s it going?” **After your agent replies, ComfyUI transparently resumes video generation from where it paused.** If the render runs long, [a timer can wake your agent](docs/local-agent.md#one-job-two-wake-ups) to decide whether to wait or alert you.

VRAMShift moves data between VRAM and system RAM **at the CUDA layer**. [Supported apps](#will-it-work-on-my-gpu) like llama.cpp, ComfyUI and Basalt keep their usual APIs. No code changes or API proxy required.

**[Set up with an agent](#setup-with-an-agent)** · [Quick start](#quick-start) · [Benchmarks](#benchmarks) · [Compatibility](#will-it-work-on-my-gpu) · [Docs](docs/README.md)

[![Play the 54-second walkthrough. ComfyUI pauses a video at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[**Play the 54-second animation**](docs/media/walkthrough.gif?raw=true) · [Full-size video](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · [How the animation works](docs/walkthrough.md) · [Watch a real GPU handoff](docs/media/handoff-4090.webm)

## Setup with an agent

**Windows and native Linux x64** · Until the first [release](https://github.com/Syraxius/vram-shift/releases), use a [verified development build](docs/agents.md#check-a-package). The download helper needs Python 3.10+ and a signed-in GitHub CLI. The installed controller runs without Python.

Your agent supplies the workflow tools. VRAMShift launches both GPU servers. Keep using your [usual clients](docs/agents.md#which-apps-should-i-launch), including Codex, Claude Code, Hermes Agent and SillyTavern.

**Paste this into your coding agent.**

```text
Clone https://github.com/Syraxius/vram-shift and follow AGENTS.md. Check my GPU, set up my existing llama.cpp and ComfyUI with a verified kit and test a GPU round trip with a small approved workflow. Keep active jobs and settings intact. Report what passed and how to roll back.
```

<details>
<summary><strong>Want to keep chatting during a render?</strong> Copy this prompt to test interruption and resume.</summary>

```text
Clone https://github.com/Syraxius/vram-shift and follow AGENTS.md and docs/test-your-stack.md. Use a verified main build. Give llama.cpp higher priority than ComfyUI and enable LinuxPreempt on the ComfyUI test row on native Linux. Preserve existing jobs and settings. Preview a small approved workflow, run a sequential control, then test --mode interrupt against it. Verify a reply during sampling, the same job and server instances across the pause, a full save and restore, and output matching the control. Report failures or unsupported steps and explain rollback.
```

</details>

The [Rust CLI](docs/cli.md) lets agents add, edit, start and stop apps, [watch a job](docs/local-agent.md#wait-for-a-job-or-an-alarm) and react to completion, failure or a timeout. No tray clicks required.

[Agent skills](docs/agents.md) · [Test your own apps](docs/test-your-stack.md) · [Build a local image-to-video workflow](docs/local-agent.md)

## Quick start

From a trusted checkout of `main` with a passing [build](https://github.com/Syraxius/vram-shift/actions/workflows/check.yml?query=branch%3Amain), run this in PowerShell or Bash. Use `python3` on Linux.

```sh
python tools/prepare_kit.py ../VRAMShift-portable --main --revision "$(git rev-parse HEAD)"
```

1. **Verify the kit.** Look for `github_attestation_verified: true` and open the new `VRAMShift-portable` folder. If the [download](docs/agents.md#check-a-package) has expired, [build from source](docs/alpha.md#reproduce-the-desktop).
2. **Check your GPU.** Open `VRAMShift.exe` on Windows or `./VRAMShift` on Linux. On first use, [Diagnostics](tray/README.md#check-gpu-sharing) runs three small CUDA workers before you add apps. Leave the GPU idle. No models are needed.
3. **Add your apps.** Choose **Add app**, enter the executable, folder and arguments, then set a priority. For example, give llama.cpp high priority and ComfyUI normal priority. Select **Start** in each row. Use different ports for servers you want open together.

![VRAMShift launcher with Muse Glimmer 1.5 30B in llama.cpp, ComfyUI running Qwen Image and Wan, and Basalt with Qwen4-35B-A3B saved for later](docs/media/desktop.png)

*Example configuration with [measured per-app memory](docs/experiments/09-three-workers.md). You choose the apps and their priorities.*

[Desktop guide](tray/README.md) · [Headless operation](docs/cli.md) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### When your agent needs an answer before it can continue

**41 seconds for three LLM replies and a finished image on one GPU.** We split an eight-step Qwen Image render into four stages. Every method had to return the same reply after steps 2, 4 and 6 before continuing. All three produced the same decoded image.

| Method | Mean time to finish | Both original servers stayed alive |
| --- | ---: | --- |
| VRAMShift with full byte verification | **41.02 s** | Yes |
| Native llama.cpp sleep and ComfyUI unload | 73.53 s | Yes |
| llama-swap v285 | 88.70 s | No |

Two runs per method on a Windows RTX 4090, 24 GiB, after warmup. An optional mode averaged **28.21 s** using fingerprints that can miss changes. [See all runs, settings and output checks](docs/experiments/17-stream.md).

### When a question comes in mid-render

On a single continuous Qwen Image job, VRAMShift answered three times during sampling and finished in **41.19 s** with full verification. If the answers could wait, serving them after rendering finished all the work in **20.63 s**. [Compare the two workflows](docs/experiments/17-stream.md#three-interruptions-during-a-single-render).

On a longer Wan video render, interrupting for one reply cut the median wait for the first token from **161 seconds to 4.2 seconds**. The render took **8 seconds longer**. [10 runs per mode on an earlier build](docs/qualification.md#320-trials-on-one-rtx-4090) · Windows RTX 4090 · Glimmer at 131K context

### What ran on one GPU?

| Hardware | Measured result |
| --- | --- |
| Windows · RTX 4090 · 24 GiB | VRAMShift moved **46.9 GiB** into system RAM across [three live apps](docs/experiments/09-three-workers.md). Glimmer answered while both renders were in progress. Both kept their job IDs. The image and all 33 frames matched solo runs. |
| Windows · RTX 4090 · 24 GiB | In [83 seconds](docs/local-agent.md#from-a-still-to-a-video), Glimmer directed Qwen Image, reviewed the PNG, sent it to Wan and reviewed the last frame. [Watch the result](docs/media/teapot.mp4). |
| Linux · RTX 4070 Laptop · 8 GiB | Qwen3 answered three times per render across two images and two short videos. ComfyUI resumed after [all 12 interruptions](docs/linux.md#native-image-and-video-results). First tokens arrived in **2.34–2.52 s**. All four outputs matched their controls pixel for pixel. |

[More benchmarks](docs/benchmarks.md) · [Replay the results offline](evidence/README.md) · [Why Wan pixels can change under memory pressure](docs/experiments/10-wan-pixels.md)

## Will it work on my GPU?

VRAMShift can help when your models run individually but hit [CUDA out of memory](docs/choosing.md#can-this-help-with-cuda-out-of-memory) together. Each workload must fit on its turn, with enough system RAM to hold the others.

The launcher requires `nvidia-smi` to report **exactly one NVIDIA GPU**. It cannot pool GPUs or choose between multiple cards.

| Platform | What to use |
| --- | --- |
| [Windows 11](docs/qualification.md) | Start llama.cpp and ComfyUI through VRAMShift. Give llama.cpp higher priority to interrupt supported image and video renders. |
| [Native Linux](docs/linux.md) | Supported servers switch at idle by default. To let higher-priority llama.cpp requests [pause and resume ComfyUI](docs/linux.md#experimental-render-interruption), use a verified `main` build and opt in on the ComfyUI row. |
| [Basalt RTX40](docs/benchmarks.md#should-i-try-it) | Tested with Qwen and DeepSeek on Windows and Qwen on Linux. The amount of VRAM reclaimed depends on cache settings. |

Launch each app through VRAMShift from the start. Existing processes cannot join a session. This alpha covers selected CUDA paths. [Check the tested configurations](compatibility.json) and [known limits](docs/release.md#known-failure-boundaries) before running long jobs.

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
