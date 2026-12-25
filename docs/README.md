# VRAMShift Unified Memory documentation

[Project overview](../README.md) · [Supported configurations](../compatibility.json) · [Troubleshooting](troubleshooting.md)

## Get started

[Install once and verify automatic sharing](automatic.md) · [Agent setup](../skills/vramshift-setup/SKILL.md) · [Try the GPU without changing login settings](automatic.md#try-without-changing-login-settings)

| Goal | Guide |
| --- | --- |
| Let a local LLM orchestrate image and video generation on one GPU | [Local agent workflow](local-agent.md) |
| Check automatic sharing on a real workload | [Glimmer during image and video generation](experiments/55-return-window.md#follow-up-measurements) · [Windows alpha.5 with Glimmer and Wan](experiments/54-alpha5.md) · [Qwen and Wan on an 8 GB Linux laptop](experiments/52-agent-render.md) |
| Explore automatic sharing experiments | [One server, two servers and a video interrupted by an LLM](experiments/38-automatic.md) · [Fixed-input experiment on Windows](experiments/39-fixed-input.md) |
| Reproduce alpha.4 inference, concurrent jobs and memory results | [Published package tests](experiments/35-release.md) · [8 GiB Windows laptop](experiments/36-windows-laptop.md) · [Offline replay](../tools/replay_release.py) |
| Run a local LLM while ComfyUI renders | [Quick start](../README.md#quick-start) and [desktop controls](../tray/README.md) |
| Budget VRAM and CPU cores | [Shared launch planner](cli.md#plan-a-shared-launch) and [Linux and Windows tests](experiments/34-planning.md) |
| Check whether two jobs finish sooner together | [Measured concurrency](experiments/33-concurrent.md) and [pair commands](cli.md#measured-concurrent-execution) |
| Pick CPU cores for inference | [Preview the cache layout launcher and test it on your workload](oversize.md#tune-cpu-offload) |
| Tune CPU offload for GPU inference | [Compare worker counts and CPU cache layouts](experiments/31-inference-scaling.md) |
| Compare two long-context models | [Sparse snapshots and verified handoffs](experiments/40-sparse.md) |
| Check inference speed and memory savings | [Qwen4 on Basalt with compact allocations](experiments/30-inference.md) |
| Reduce overhead for many small CUDA allocations | [Compact mode, benchmarks and compatibility limits](experiments/29-compact.md) |
| Tune a model larger than VRAM | [Compare settings for any model, tune expert placement and test GPU handoffs](oversize.md) |
| Install or configure with a coding agent | [Setup and verification](agents.md) |
| Download and install on Windows or Linux | [Installers and portable kits](install.md) |
| Recover a running workflow | [Scheduler recovery, job status and app checkpoints](recovery.md) |
| Manage apps without the tray | [JSON CLI](cli.md) and [operations skill](../skills/vramshift-operate/SKILL.md) |
| Run on a Linux workstation or laptop | [Native Linux prerequisites and tests](linux.md) |
| Choose between a model proxy, a GPU queue and CUDA memory sharing | [Compare approaches](choosing.md) |
| See what moves between VRAM and RAM | [Animated walkthrough](walkthrough.md) and [Windows architecture](../README.md#how-vramshift-shares-gpu-memory) |

## Validate a workload

- [Optimization research and evidence](optimizer.md) links single-app results, limitations and follow-up experiments.

- [Measurements and trade-offs](qualification.md) cover time to first token, extra render time and output equality.
- [Benchmark overview](benchmarks.md) covers the RTX 4090, the 8 GiB RTX 4070 Laptop and tested Basalt configurations.
- [Evidence replay](../evidence/README.md) checks the saved samples without starting GPU work.
- [Experiment reports](experiments/README.md) include failed attempts and reproduction instructions.
- [Verification](verification.md) separates the scheduler properties proved in Lean from the native behaviors tested on hardware.

## Repository map

| Path | Purpose |
| --- | --- |
| [VRAMShift](../VRAMShift), [Main.lean](../Main.lean) | Scheduling, allocation, handoff proofs and the executable policy |
| [desktop](../desktop) | Windows and Linux Tauri application, interface tests and media renderer |
| [runtime](../runtime) | Rust CLI, app catalog, session supervisor, server readiness and hardware checks |
| [experiment](../experiment) | CUDA interception, Basalt app integration, reference controllers and workload harnesses |
| [packaging](../packaging) | Portable builds, installers, notices and isolated process tests |
| [skills](../skills), [AGENTS.md](../AGENTS.md) | Reusable setup and operations instructions |
| [tests](../tests), [check.sh](../check.sh) | Offline checks and regressions |
| [tools](../tools) | Evidence analysis, package preparation and release review |
| [tray](../tray) | Desktop user guide, legacy Windows launcher and maintainer fixtures |
| [workflows](../workflows), [evidence](../evidence) | Test graphs, model hashes and recorded outcomes |

[Build the desktop](alpha.md#reproduce-the-desktop) · [Contribute](../CONTRIBUTING.md) · [Report a problem](support.md) · [Release checks](release.md) · [Roadmap](roadmap.md) · [Identity](identity.md)

[Check an existing pair](test-your-stack.md) · [Compare three required handoffs with deferred replies](comparison.md)
