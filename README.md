<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified&nbsp;Memory</h1>

<p align="center"><strong>Run local LLMs, image and video models on one NVIDIA GPU.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5"><img src="https://img.shields.io/badge/alpha.5-087f70" alt="Download alpha.5"></a>
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/Syraxius/vramshift-unified-memory/check.yml?branch=main&amp;label=tests" alt="Builds and tests"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Rust-b94728?logo=rust&amp;logoColor=white" alt="Rust controller"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Lean_proofs-405db8" alt="Policy proofs in Lean 4"></a>
</p>

**Keep your local LLM running while ComfyUI renders, even when the models only fit one at a time.** VRAMShift lets you oversubscribe VRAM on Windows and Linux. It works at the CUDA layer, moving data between GPU memory and system RAM so [supported apps](#will-it-work-on-my-gpu) can take turns without restarting.

Open llama.cpp, Basalt and ComfyUI as usual. No manual model swaps, launcher profiles or API proxy. [Test your GPU without installing](docs/automatic.md#try-without-changing-login-settings)

**[Windows .exe](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe)** · **[Linux .deb](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb)** · **[AI setup](#setup-with-an-agent)**

> “Generate a hot air balloon over a lake. Check the image, then turn it into a video.”

Your agent uses its **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**. Halfway through, ask for a change to the next shot. Your agent can reply, and ComfyUI resumes the same video job.

On an [8 GB Linux laptop](#what-fits-on-an-8-gb-laptop), **Qwen answered four coding requests during a render** that otherwise ran out of VRAM. On a [24 GB Windows desktop GPU](#how-do-two-models-share-a-24-gb-gpu), Glimmer and Wan shared **34.2 GiB across VRAM and RAM**.

[![Play the 54-second walkthrough. ComfyUI pauses at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[Animation](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · **[Watch a real Codex + Muse Glimmer session, uncut](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs](docs/local-agent.md#watch-a-real-codex-session)

## Setup with an agent

Paste this into a coding agent on the machine with your GPU. It can verify the release, install it for your account and test sharing without downloading a model.

```text
Install VRAMShift from https://github.com/Syraxius/vramshift-unified-memory at v0.1.0-alpha.5 for this account. Follow skills/vramshift-setup/SKILL.md at that tag. Verify the release, wait for an idle GPU and set up automatic sharing. Preserve my apps, models and preferences. Confirm the GPU check, live swapping support, what to reopen and how to switch it off.
```

Sharing applies to new CUDA processes in your account. You can [test a single session](docs/automatic.md#test-your-own-apps-for-one-session), [exclude an app or turn sharing off](docs/automatic.md#disable-or-exclude-an-app).

[What the agent does](skills/vramshift-setup/SKILL.md) · [Headless CLI](docs/cli.md) · [Test-only prompt](docs/automatic.md#try-without-changing-login-settings)

## Quick start

[**Windows Setup**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe) · [**Debian / Ubuntu / Mint**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb) · [Portable kits](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) · [Verify downloads](docs/install.md#verify-a-release-download) · [Build from source](docs/alpha.md#reproduce-the-desktop)

1. **Install on an idle GPU.** Windows Setup opens the app. On Linux, open VRAMShift from Applications. The first check uses three small CUDA workers. A pass turns sharing on unless you previously chose Off.
2. **Launch your apps as usual.** Reopen Windows terminals and editors or sign out and back in on Linux. Send a request and look for the [GPU process](docs/automatic.md#verify-your-apps) in Applications.
3. **Keep the defaults or set priorities.** [Applications](tray/README.md#automatic-gpu-sharing) lets you exclude an app or turn sharing off for future launches. Agents can run `vramshiftctl auto disable`.

[Upgrade and rollback](docs/install.md#automatic-sharing) · [SSH and systemd](docs/linux.md#ssh-and-boot-services) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

[Compare the workloads](docs/benchmarks.md) · [Check the raw results](evidence/) · [Replay without a GPU](docs/benchmarks.md#replay-without-a-gpu)

### How do two models share a 24 GB GPU?

On Windows, [alpha.5](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) tracked **34.2 GiB across llama.cpp and ComfyUI**. While Wan 2.1 14B rendered a video, Muse Glimmer 1.5 30B reviewed three Python files in a 7,223-token prompt. Both servers stayed open on the same RTX 4090.

![34.2 GiB tracked. Wan uses 18.3 GiB while Glimmer’s 15.9 GiB is parked. They swap places and the original render resumes.](docs/media/alpha5-memory.svg)

All 33 frames matched an uninterrupted render with VRAMShift. The 34.2 GiB total includes memory parked in system RAM. [480p workflow, timings and memory samples](docs/experiments/54-alpha5.md#the-full-wan-workflow)

### What fits on an 8 GB laptop?

On an RTX 4070 Laptop running Linux, llama.cpp kept Qwen3 4B loaded with four 8K context slots. ComfyUI needed another 1.96 GiB. **All three direct attempts ran out of VRAM. Both attempts with automatic sharing finished.**

![Two measured timelines. Four replies took 5.43 and 6.28 seconds. Both video jobs resumed and finished.](docs/media/automatic-video.svg)

Four short coding requests arrived together at step 6 of 24. All eight replies and 36 decoded frames matched their references. [Linux development build, settings and direct controls](docs/experiments/52-agent-render.md)

### Can I leave sharing on while I code?

On the Windows RTX 4090, **Glimmer took 2.43 s to review one function and 4.41 s to review three files.** With no render running, the median times for these 128-token replies matched to the nearest hundredth of a second with and without alpha.5.

Once rendering started, the result depended on the workload. The three-file review and video finished slightly sooner with sharing. The short request was faster directly. [All 12 launches, output checks and settings](docs/experiments/54-alpha5.md#when-did-sharing-help)

### Earlier Windows benchmarks with explicit settings

#### Why give the LLM a turn mid-render?

If a tool reports an error or you want to change the next shot, your agent can respond before the current video finishes. In an earlier Windows test with explicit scheduling, we asked Glimmer a question at step 2 of a Wan render. The first token arrived in **4.62 s** with a mid-render turn, compared with **154.03 s** when the question waited for the video to finish. The video finished 8.91 s later. [Medians from a 320-trial Windows study](docs/qualification.md#december-23-study)

![Median time from the question to the first token, including time spent waiting for the video](docs/media/video-reply.svg)

#### Does it save time across an entire workflow?

On an RTX 4090, we ran four two-step ComfyUI jobs with a required Glimmer reply between jobs. **VRAMShift in Performance mode took 29.18 s on average, saving 44 s over native sleep and unload.** Every method produced matching replies and pixels.

![Time to a finished image and three required replies with VRAMShift, native sleep and unload, and llama-swap](docs/media/workflow-time.svg)

[Earlier Windows tests with explicit transfer settings and two to four runs per method](docs/benchmarks.md#three-replies-and-one-image)

#### Can I keep two renders and an LLM open?

On the same GPU in an earlier Performance mode test, Wan started a video, Qwen Image started a still, then Muse Glimmer 1.5 30B answered while both jobs were open. **The first token arrived in 1.22 s** and the 24-token reply finished in **1.66 s**. Both renders continued. [Three launches, settings and median times](docs/experiments/24-three-performance.md)

[Compare GPU sharing with batching, model switching and native offload](docs/choosing.md)

## Will it work on my GPU?

**The biggest gain comes when each model runs well on its own and opening the next one causes a CUDA out of memory error.** VRAMShift moves supported allocations between VRAM and system RAM. If everything already fits, [compare your own workload](docs/automatic.md#verify-your-apps). Direct execution can be faster.

| Your setup | What to know |
| --- | --- |
| [Windows](docs/install.md#windows) | x64 with WebView2. Sharing uses the per-user CUDA tool setting. [Verify the build](docs/install.md#verify-a-release-download) with GitHub attestations. Windows packages are unsigned. |
| [Native Linux](docs/linux.md#automatic-sharing) | x64 with driver checkpoint support for live switching. Confirm `live_swapping` and the process state with `vramshiftctl auto status`. |
| llama.cpp, Basalt, ComfyUI | Keep your endpoints, batching and quantization. For [Windows ComfyUI](docs/automatic.md#windows-comfyui), use `--disable-cuda-malloc` if it stays resident. |
| Multiple GPUs | Automatic swapping on Windows needs one visible GPU. [Explicit GPU groups](docs/gpu-groups.md) are experimental. |

In this alpha, some CUDA operations require the app to stay resident. [Tested apps](compatibility.json) · [Known limits](docs/release.md#known-failure-boundaries) · [Recovery](docs/recovery.md) · [Hardware reports](docs/qualification.md)

## How VRAMShift shares GPU memory

- **Keep your usual tools.** VRAMShift intercepts supported calls at the CUDA layer. Your agent still talks directly to llama.cpp, Basalt and ComfyUI. [How the approaches compare](docs/choosing.md)
- **Oversubscribe VRAM.** Two compatible processes can run together when they fit. Under pressure they take turns, with inactive data parked in system RAM. [One-server and two-server timings](docs/experiments/50-arrival.md)
- **Check before resuming.** The worker waits for a safe boundary. If it cannot verify the handoff, other work can wait. Lean checks [specific policy and memory invariants](docs/verification.md#what-lean-verifies). Hardware tests cover the driver and engines.

[Desktop guide](tray/README.md) · [Engineering notes](docs/optimizer.md) · [Rust controller](runtime/) · [Agent skills](docs/agents.md) · [Full documentation](docs/README.md)

## Evaluate or contribute

[Run the checks](docs/verification.md#run-the-checks) · [Report hardware results](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml) · [Apache 2.0](LICENSE) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Authors and citation](AUTHORS.md)
