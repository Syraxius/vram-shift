<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified&nbsp;Memory</h1>

<p align="center"><strong>Keep your local LLM, image and video models running on one GPU.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.6"><img src="https://img.shields.io/badge/alpha.6-087f70" alt="Download alpha.6"></a>
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/Syraxius/vramshift-unified-memory/check.yml?branch=main&amp;label=tests" alt="Builds and tests"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Rust-b94728?logo=rust&amp;logoColor=white" alt="Rust controller"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Lean_proofs-405db8" alt="Policy proofs in Lean 4"></a>
</p>

**Your local AI agent can keep working while ComfyUI renders, even when both models won’t fit in VRAM.** VRAMShift moves data between GPU memory and system RAM so [CUDA apps](#will-it-work-on-my-gpu) can share an NVIDIA GPU on Windows and Linux. Open llama.cpp, Basalt or ComfyUI as usual. No manual model swaps or API proxy.

While ComfyUI generated an image, [**Muse Glimmer reviewed three files in 5.76 seconds**](#benchmarks), down from 20.16 seconds running directly on Windows. Both jobs finished **30% sooner** on the same RTX 4090.

**[Windows .exe](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.6/VRAMShift-Setup-x64.exe)** · **[Linux .deb](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.6/vramshift-linux-amd64.deb)** · **[Install with an agent](#setup-with-an-agent)**

> “Generate a hot air balloon over a lake. Check the image, then turn it into a video.”

Your agent uses a **local LLM** to direct a **local image model**, inspect the still and pass it to a **local video model**. Ask for a change to the next shot halfway through. Your agent can reply, then ComfyUI resumes the same video job.

**Already have a workflow?** Launch your apps as usual. [Prioritize the one you interact with](docs/automatic.md#prioritize-an-interactive-app) or [try sharing without installing](docs/automatic.md#try-without-changing-login-settings).

[![Play the 54-second walkthrough. ComfyUI pauses at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[Animation](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · **[Watch a real Codex + Muse Glimmer session, uncut](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs](docs/local-agent.md#watch-a-real-codex-session)

## Setup with an agent

Paste this into a coding agent on the machine with your GPU.

```text
Install VRAMShift v0.1.0-alpha.6 from https://github.com/Syraxius/vramshift-unified-memory for this account. Follow skills/vramshift-setup/SKILL.md at that tag. Verify the download, run setup on an idle GPU and confirm automatic sharing. Keep my apps, models, rules and any saved Off choice intact. Show me what to reopen, how to give an interactive app priority and how to turn sharing off.
```

The check uses three small CUDA workers. It needs no model download. [Setup skill](skills/vramshift-setup/SKILL.md) · [Headless CLI](docs/cli.md) · [Test-only prompt](docs/automatic.md#try-without-changing-login-settings)

## Quick start

[**Windows Setup**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.6/VRAMShift-Setup-x64.exe) · [**Debian / Ubuntu / Mint**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.6/vramshift-linux-amd64.deb) · [Portable kits](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.6) · [Verify downloads](docs/install.md#verify-a-release-download) · [Build from source](docs/alpha.md#reproduce-the-desktop)

1. **Install on an idle GPU.** Windows Setup opens the app. On Linux, open VRAMShift from Applications. The first successful check enables sharing unless you previously chose Off.
2. **Open your apps normally.** Reopen Windows terminals and editors or sign out and back in on Linux. New CUDA processes in your account appear in **Applications**.
3. **For faster interactive replies**, give your LLM server [High priority](docs/automatic.md#prioritize-an-interactive-app) before launching it. You can [exclude an executable or turn off sharing](docs/automatic.md#disable-or-exclude-an-app) for future launches.

[Verify a handoff](docs/automatic.md#verify-your-apps) · [Upgrade and rollback](docs/install.md#automatic-sharing) · [SSH and systemd](docs/linux.md#ssh-and-boot-services) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

### How fast can my agent answer during a render?

We gave Muse Glimmer 1.5 30B three Python files to review while ComfyUI generated a 1024 × 1024 image with Qwen Image 2.1. Both apps stayed open on a single 24 GB RTX 4090.

**Glimmer finished its reply before the direct Windows run delivered its first token.** The longest pause between tokens fell from 3.00 seconds to 23 milliseconds. ComfyUI resumed the same image, and we had both results in 24.74 seconds instead of 35.49.

![Code review during image generation. Glimmer replied in 5.76 s with VRAMShift versus 20.16 s directly. The three shorter requests also finished sooner, including one during a Wan video render.](docs/media/alpha6-review.svg)

**In all ten pairs, the reply came sooner and both jobs finished earlier.** Every reply and decoded frame matched its reference. The chart shows medians for a local Windows build of the alpha.6 worker versus direct launches. We kept app settings fixed and gave llama.cpp [High priority](docs/automatic.md#prioritize-an-interactive-app) with VRAMShift. [First tokens, warmup and individual runs](docs/experiments/55-return-window.md#alpha6-source-build) · [ComfyUI settings](docs/experiments/55-return-window.md#what-we-measured) · [Replay the data](docs/benchmarks.md#replay-without-a-gpu)

### What fits on an 8 GB laptop?

On an RTX 4070 Laptop running Linux, llama.cpp kept Qwen3 4B loaded with four 8K context slots. ComfyUI needed another 1.96 GiB. **All three direct attempts ran out of VRAM. Both attempts with automatic sharing finished.**

![Two measured timelines. Four replies took 5.43 and 6.28 seconds. Both video jobs resumed and finished.](docs/media/automatic-video.svg)

Four short coding requests arrived together at step 6 of 24. All eight replies and 36 decoded frames matched their references. [Linux development build, settings and direct controls](docs/experiments/52-agent-render.md)

### Keep a 30B assistant and a 14B video model open

On a 24 GB Windows GPU, VRAMShift tracked **34.2 GiB across llama.cpp and ComfyUI**. Wan 2.1 was rendering a 480p video when Glimmer took a turn. Both servers stayed open. All 33 frames matched an uninterrupted render with the same worker.

![Wan uses 18.3 GiB while Glimmer’s 15.9 GiB is in RAM. They switch places and the original render resumes.](docs/media/alpha5-memory.svg)

[Windows alpha.5 memory samples](docs/experiments/54-alpha5.md#the-full-wan-workflow) · [Three apps sharing one GPU](docs/experiments/24-three-performance.md) · [Compare with unloading and llama-swap](docs/benchmarks.md#three-replies-and-one-image) · [All benchmarks](docs/benchmarks.md)

## Will it work on my GPU?

**Start here if each model runs well alone but the second one causes a CUDA out of memory error or stalls the first.** Allow system RAM for parked data. If both already fit, [compare your own workload](docs/automatic.md#verify-your-apps) before enabling sharing everywhere.

| Your setup | What to know |
| --- | --- |
| [Windows](docs/install.md#windows) | x64 with WebView2. Sharing uses the per-user CUDA tool setting. [Verify the build](docs/install.md#verify-a-release-download) with GitHub attestations. Windows packages are unsigned. |
| [Native Linux](docs/linux.md#automatic-sharing) | x64 with driver checkpoint support for live switching. Confirm `live_swapping` and the process state with `vramshiftctl auto status`. |
| llama.cpp, Basalt, ComfyUI | Keep your endpoints, batching and quantization. For [Windows ComfyUI](docs/automatic.md#windows-comfyui), use `--disable-cuda-malloc` if it stays resident. |
| Multiple GPUs | Automatic swapping on Windows needs one visible GPU. [Explicit GPU groups](docs/gpu-groups.md) are experimental. |

In this alpha, some CUDA operations require the app to stay resident. [Tested apps](compatibility.json) · [Known limits](docs/release.md#known-failure-boundaries) · [Recovery](docs/recovery.md) · [Hardware reports](docs/qualification.md)

## How VRAMShift shares GPU memory

- **Oversubscribe VRAM at the CUDA layer.** VRAMShift intercepts supported calls and schedules GPU work by priority. Apps keep their own APIs, model formats and optimizations. Your agent keeps using the same tools. [How it compares](docs/choosing.md)
- **Move less data.** Compatible processes can stay active together. Under pressure, the Windows worker can [keep part of a paused model in VRAM](docs/experiments/55-return-window.md#how-the-worker-makes-room) and reclaim it if another app needs space. Linux uses [driver checkpoints](docs/linux.md#automatic-sharing).
- **Resume the same job.** The worker waits for a safe boundary before switching. On Windows a busy, high-priority process can get up to two extra seconds based on its measured restore time. [Lean proofs](docs/verification.md#partial-parking-on-windows) cover memory and scheduling bounds. [Hardware tests](docs/qualification.md) check outputs and process continuity.

[Desktop guide](tray/README.md) · [Engineering notes](docs/optimizer.md) · [Rust controller](runtime/) · [Agent skills](docs/agents.md) · [Full documentation](docs/README.md)

## Evaluate or contribute

[Run the checks](docs/verification.md#run-the-checks) · [Report hardware results](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml) · [Apache 2.0](LICENSE) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
