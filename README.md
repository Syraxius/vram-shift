<h1 align="center"><img src="desktop/public/mark.svg" width="40" height="40" align="absmiddle" alt=""> VRAMShift Unified Memory</h1>

<p align="center"><strong>Share one NVIDIA GPU across local LLMs, image and video models.</strong></p>

<p align="center">
  <a href="https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5"><img src="https://img.shields.io/badge/download-alpha.5-087f70" alt="Download alpha.5"></a>
  <a href="https://github.com/Syraxius/vramshift-unified-memory/actions/workflows/check.yml?query=branch%3Amain"><img src="https://img.shields.io/github/actions/workflow/status/Syraxius/vramshift-unified-memory/check.yml?branch=main&amp;label=tests" alt="Builds and tests"></a>
  <a href="runtime/"><img src="https://img.shields.io/badge/Controller-Rust-b94728?logo=rust&amp;logoColor=white" alt="Rust controller"></a>
  <a href="docs/verification.md#what-lean-verifies"><img src="https://img.shields.io/badge/Policy_proofs-Lean_4-405db8" alt="Policy proofs in Lean 4"></a>
</p>

**Keep your local LLM running while ComfyUI renders, even when both models won’t fit in VRAM together.** VRAMShift shares GPU memory at the CUDA layer on Windows and Linux. Open your supported apps as usual. No manual model swaps, server restarts or API proxy.

**[Windows Setup](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe)** · **[Linux .deb](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb)** · **[Install with an agent](#setup-with-an-agent)** · [Check compatibility](#will-it-work-on-my-gpu)

> “Generate a hot air balloon over a lake. Check the image, then turn it into a video.”

Your agent can use its **local LLM** to direct a **local image model**, review the still and pass it to a **local video model**. Ask a question halfway through and the LLM can answer. ComfyUI transparently resumes the same video job.

On an [8 GB laptop](#can-i-run-both-models-on-an-8-gb-gpu), ComfyUI ran out of VRAM with Qwen loaded. With VRAMShift, **Qwen answered four coding requests mid-render** and every video frame matched the reference.

[![Play the 54-second walkthrough. ComfyUI pauses at 53% while llama.cpp answers, then resumes on the same GPU.](docs/media/walkthrough.gif)](docs/media/walkthrough.gif?raw=true)

[Animation](docs/media/walkthrough.mp4) · [Still](docs/media/walkthrough.png) · **[Watch a real Codex + Muse Glimmer session, uncut](https://raw.githubusercontent.com/Syraxius/vramshift-unified-memory/main/docs/media/agent-session.mp4)** · [Follow the job IDs](docs/local-agent.md#watch-a-real-codex-session)

## Setup with an agent

Paste this into your local coding agent. It can verify the download, install the release and test your GPU without downloading a model.

```text
Install VRAMShift for this account from https://github.com/Syraxius/vramshift-unified-memory at v0.1.0-alpha.5. Follow skills/vramshift-setup/SKILL.md to verify the release and set up automatic sharing when idle. Preserve my apps and preferences. Confirm what passed, what to reopen and how to switch it off.
```

[What the agent does](skills/vramshift-setup/SKILL.md) · [Headless CLI](docs/cli.md) · [Try without changing login settings](docs/automatic.md#try-without-changing-login-settings)

## Quick start

[**Windows Setup**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/VRAMShift-Setup-x64.exe) · [**Debian / Ubuntu / Mint**](https://github.com/Syraxius/vramshift-unified-memory/releases/download/v0.1.0-alpha.5/vramshift-linux-amd64.deb) · [Portable kits](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) · [Verify downloads](docs/install.md#verify-a-release-download) · [Build from source](docs/alpha.md#reproduce-the-desktop)

1. **Install on an idle GPU.** Windows Setup opens the app. On Linux, open VRAMShift from Applications. The first check uses three small CUDA workers. A pass turns sharing on unless you previously chose Off.
2. **Launch your apps as usual.** Reopen Windows terminals and editors or sign out and back in on Linux. Send a request and look for the [GPU process](docs/automatic.md#verify-your-apps) in Applications.
3. **Keep the defaults or set priorities.** [Applications](tray/README.md#automatic-gpu-sharing) lets you exclude an app or turn sharing off for future launches. Agents can use `vramshiftctl auto disable`.

[Upgrade and rollback](docs/install.md#automatic-sharing) · [SSH and systemd](docs/linux.md#ssh-and-boot-services) · [Troubleshooting](docs/troubleshooting.md)

## Benchmarks

The first two tests use development builds of automatic sharing on Linux and Windows. The remaining tests use earlier Windows builds with explicit settings. [Compare the setups](docs/benchmarks.md)

### Can I run both models on an 8 GB GPU?

**All eight answers and 36 decoded frames matched their references.** We kept Qwen3 4B loaded in llama.cpp with four 8K context slots on an RTX 4070 Laptop. ComfyUI needed another 1.96 GiB and failed before sampling. With automatic sharing, both apps finished twice.

![Two measured timelines. Four replies took 5.43 and 6.28 seconds. Both video jobs resumed and finished.](docs/media/automatic-video.svg)

At step 6 of 24, four short coding requests arrived together. [See the jobs, context sizes and direct controls](docs/experiments/52-agent-render.md).

### Can my local LLM finish a code review sooner?

On a 24 GB RTX 4090, we sent Muse Glimmer 1.5 30B a code-review request while ComfyUI rendered a Wan 2.1 video. **The full 128-token answer arrived in 6.44 s with VRAMShift and 12.35 s directly.** Direct execution started streaming sooner. With VRAMShift, both jobs finished in 12% less time.

![Median time to a complete 128-token answer and to both finished outputs, with and without automatic sharing.](docs/media/windows-followup.svg)

The 131K session used a 197-token prompt. All six launches produced the same answer and video frames. [Settings, raw results and four-request comparison](docs/experiments/53-windows-followup.md)

### Can I still ask a question during a long render?

**Glimmer started replying nearly two and a half minutes sooner.** We asked a question at step 2 of a Wan render. Letting the LLM take a turn cut the median wait for the first token from **154.03 s to 4.62 s**. The video finished 8.91 s later. [320 observations across image and video workloads](docs/qualification.md#december-23-study)

![Median time from the question to the first token, including time spent waiting for the video](docs/media/video-reply.svg)

### Does it save time across an entire workflow?

We ran four two-step ComfyUI jobs on a Windows RTX 4090, with a required Glimmer reply between jobs. **VRAMShift in Performance mode took 29.18 s on average, saving 44 s over native sleep and unload.** Every method produced matching replies and pixels.

![Time to a finished image and three required replies with VRAMShift, native sleep and unload, and llama-swap](docs/media/workflow-time.svg)

[Earlier Windows tests with explicit transfer settings and two to four runs per method](docs/benchmarks.md#three-replies-and-one-image)

### What about two renders and one LLM?

On a single RTX 4090, Wan started a video, Qwen Image started a still, then Muse Glimmer 1.5 30B answered while both jobs were open. **The first token arrived in 1.22 s** and the 24-token reply finished in **1.66 s**. Both renders continued. [Three launches in Performance mode, median times](docs/experiments/24-three-performance.md)

[Benchmarks by workload](docs/benchmarks.md) · [Compare approaches](docs/choosing.md) · [Raw measurements](evidence/) · [Replay without a GPU](docs/benchmarks.md#replay-without-a-gpu)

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
