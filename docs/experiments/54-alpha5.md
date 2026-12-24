# Experiment 54 · Code review during a video render on Windows

We downloaded [v0.1.0-alpha.5](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) and tested the installed Windows worker against the same apps using the NVIDIA driver directly. The test client sends a question when a Wan render reaches step 6. We checked the complete answer, the video and whether the original processes continued.

## When did sharing help?

Before the video server launched, the same code reviews took **2.43 s** for a short question and **4.41 s** for three files with either method, rounded to hundredths. During rendering, the three-file review and video finished in 44.66 s with automatic sharing versus 46.02 s directly. The shorter request favored direct execution. Three launches per method give a useful comparison on this system but cannot predict tail latency.

![Complete replies and time to both outputs in the two repeated comparisons](../media/alpha5-review.svg)

## Installation and recovery

All four [release downloads](../install.md#verify-a-release-download) matched their SHA-256 files and GitHub attestations for [bdeb683](https://github.com/Syraxius/vramshift-unified-memory/commit/bdeb68329cd216e210d3202536525e3ad7505d67). The Windows installer SHA-256 starts with `82342f1948be`. The installed worker SHA-256 is `c38fe27d6228f54bca5505a47a716ec7c65df72b0cc3b68916ff837eb8c419d8`.

- **Windows 11, RTX 4090.** The per-user upgrade passed all five GPU checks with three workers, 11 switches and 72 MiB verified. Running `auto setup` again reused the successful check. Turning sharing off, repeating setup and checking the login setting confirmed that Off persisted. We restored the original On setting and checked that the rules were unchanged.
- **Normal launches.** Two unregistered CUDA clients passed four full-buffer checks. Two llama.cpp processes inherited automatic sharing from the account setting. We alternated four 16-token requests to Qwen3 4B. The two original servers returned matching replies. One parked and resumed on the same PID. [CUDA client test](../../experiment/auto_smoke.py) · [Server test](../../experiment/auto_servers.py)
- **Packaging and recovery.** We tested the Windows installer in an isolated folder and checked installation and shortcut changes for the Linux portable kit in WSL. Both portable kits passed [recovery checks](../../packaging/recovery_smoke.py) including storage interruption, scheduler loss, stale commands and malformed input. Native Linux GPU results are reported separately in [Experiment 52](52-agent-render.md).

## Workload

One RTX 4090 with 24 GiB VRAM and 128 GiB system RAM, Windows build 26300, driver 621.47. We used the [same model files and settings as Experiment 53](53-windows-followup.md#settings). llama.cpp reserved 131,072 tokens for one Muse Glimmer 1.5 30B slot. ComfyUI ran Wan 2.1 14B. The repeated trials used nine frames at 320 × 192 and 24 steps. Two separate launches used 33 frames at 832 × 480 and 20 steps. Both methods used the native PyTorch allocator with dynamic VRAM, asynchronous offload and host pinning disabled. The automatic runs used the installed kit with an isolated session and high priority for llama.cpp. These timings describe that configuration.

Each fresh launch includes a reference answer and video before the timed test, plus three short control completions. Both servers stay up. We use greedy decoding with prompt caching off, the same seed, 128 generated tokens and the same [workflow](../../workflows/wan.json). **First token** and **answer** start when the question arrives. **Both outputs** starts when video generation is submitted. It includes the steps before the question and ends at job completion. Startup and downloading the frames are outside the measurement.

## The short review

The first comparison repeated [Experiment 53](53-windows-followup.md) with the public alpha.5 worker. Glimmer reviewed the `start` method in a short Python queue using 197 input tokens. The median complete answer before launching ComfyUI took 2.43 s with either configuration. During video generation, direct execution took 12.10 s for the reply and 33.15 s for both outputs. VRAMShift took 15.11 s and 37.10 s respectively.

On launch 1, Glimmer finished the answer in one turn. On launches 4 and 5, the render got another GPU turn before the answer ended. The extra handoff coincided with a longer wait. We retained all six observations. The trace shows turn counts without identifying what triggered each switch.

| Launch | LLM alone | First token | Answer | Both outputs | LLM turns during answer |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 · VRAMShift | 2.43 s | 3.50 s | 5.82 s | 29.77 s | 1 |
| 2 · Direct | 2.42 s | 2.15 s | 12.10 s | 33.15 s | — |
| 3 · Direct | 2.43 s | 1.71 s | 11.63 s | 32.51 s | — |
| 4 · VRAMShift | 2.43 s | 4.04 s | 15.11 s | 37.80 s | 2 |
| 5 · VRAMShift | 2.43 s | 4.11 s | 15.29 s | 37.10 s | 2 |
| 6 · Direct | 2.43 s | 2.13 s | 12.10 s | 34.41 s | — |

[All short reviews](../../evidence/auto-alpha5-queue-4090.jsonl)

## The multi-file review

We then asked Glimmer for a concrete design improvement after reading three complete [public Python files](../../experiment/source_review.py). The measured prompt contained **7,223 tokens**. We reversed the sequence of direct and managed launches from the short test.

| Launch | LLM alone | First token | Answer | Both outputs | LLM turns during answer |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 · Direct | 4.41 s | 15.96 s | 29.32 s | 48.39 s | — |
| 2 · VRAMShift | 4.41 s | 14.47 s | 25.73 s | 45.04 s | 3 |
| 3 · VRAMShift | 4.40 s | 14.37 s | 25.36 s | 44.66 s | 3 |
| 4 · Direct | 4.41 s | 12.04 s | 25.58 s | 46.02 s | — |
| 5 · Direct | 4.41 s | 11.69 s | 24.79 s | 44.64 s | — |
| 6 · VRAMShift | 4.41 s | 14.11 s | 25.14 s | 44.34 s | 3 |

The median first token arrived in 12.04 s directly and 14.37 s with VRAMShift. The complete answer took 25.58 s and 25.36 s respectively. Both outputs finished in 46.02 s and 44.66 s. All 24 answers and 216 decoded frames across these two six-launch comparisons matched their corresponding references.

[All multi-file reviews](../../evidence/auto-alpha5-source-4090.jsonl)

## The full Wan workflow

We used the original 832 × 480 workflow with 33 frames and 20 steps. The installed Windows worker handled a multi-file review while the same video job was in progress. The table shows one completed trial. We use it to demonstrate a memory handoff and compare it with its own uninterrupted control.

| Launch | LLM alone | First token | Answer | Both outputs | LLM turns during answer |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 · VRAMShift | 4.39 s | 72.71 s | 117.72 s | 183.11 s | 3 |

The measured job took 183.11 s with alpha.5. The question arrived 50.65 s in. The first token followed 72.71 s later. The full response took 117.72 s from the question and arrived with 14.75 s left on the video. The original render resumed and all 33 decoded RGB frames matched the uninterrupted VRAMShift reference. Response latency depends on reaching safe handoff points.

![Measured GPU and RAM states during the same Wan job](../media/alpha5-memory.svg)

The [207 controller samples](../../evidence/auto-alpha5-memory-4090.jsonl) are from the managed launch. We started sampling during the reference render. Every 1.35 s plus command time we recorded `auto status` for the same two process lifetimes, using their returned state, turn count and tracked MiB. We also observed the last part of this job separately at a shorter interval. We excluded process names, identifiers, paths and request text. Elapsed time in this file starts with the sampling tool. It has a different origin from the generation clock.

The chart uses three samples from the timed job, one before the handoff, one while Glimmer was active and one after the answer. In each, the two allocations totalled 16,293 + 18,688 = 34,981 MiB, or **34.2 GiB** rounded. The parked or waiting worker’s tracked allocations count toward that total. Only the active worker had its tracked memory on the GPU. These values exclude driver overhead and untracked allocations. A 24 GB card still has its physical capacity. This experiment used two working sets that each fit separately.

[Full-size run and uninterrupted control](../../evidence/auto-alpha5-full-4090.jsonl)

### What happened with direct CUDA?

The direct launch finished its uninterrupted video. The decoded frames had a different combined hash from the uninterrupted VRAMShift video. During the second direct render, the client waited 120 seconds without a WebSocket message and ended the trial before submitting the question. This was a test timeout. We did not observe a CUDA allocation failure or obtain a comparable finish time. We exclude this case from speed comparisons.

### Why the reference frames differed

We repeated the uninterrupted controls with a [sampler diagnostic](../../experiment/batch_trace.py). It observed ComfyUI in temporary processes, without editing the installation or forcing either batch choice. It hashes the input to each model call, so we exclude these runs from timing results. Both [diagnostic traces](../../evidence/auto-alpha5-sampler-4090.jsonl) reproduced their original reference hashes.

At step 1, ComfyUI ran both guidance predictions together in both launches. The inputs still matched at step 2. At that step ComfyUI needed more than 7,764.33 MiB available to keep the pair together. It counted reusable PyTorch memory in the available amount.

| Launch | Available to ComfyUI at step 2 | Steps 2–20 | First different input |
| --- | ---: | --- | --- |
| VRAMShift | 8,078.87 MiB | Together | Step 3 |
| Direct | 4,613.04 MiB | Separate | Step 3 |

We then kept VRAMShift on and [replayed the direct batch choices](../../evidence/auto-alpha5-split-4090.jsonl) in the diagnostic process. All **39 sampler inputs and 33 decoded frames** matched the direct reference. Changing the batch shape was enough to reproduce the difference without any mid-render interruption. We also saw memory-dependent grouping in [an earlier study](10-wan-pixels.md).

## Reproduce

Use the verified Windows release. Use the [test client](../../experiment/auto_render.py) from the repository revision containing this report and the public [input files](../../experiment/source_review.py). Follow the [model and environment setup](53-windows-followup.md#settings) on an idle card. Use the same local executable, graph, seed and ComfyUI options for both methods. The test uses temporary app profiles and shuts down only its own processes. Run the [six-launch command](53-windows-followup.md#reproduce) with these changes.

| Trial | Additional arguments | Order |
| --- | --- | --- |
| Short | None | Shared, direct, direct, shared, shared, direct |
| Multi-file | `--review-sources` | Direct, shared, shared, direct, direct, shared |
| Full video | `--review-sources --wan-480p` | Shared, direct |
| Sampler diagnostics | `--review-sources --wan-480p --probe-wan` | Shared, direct. One uninterrupted reference each |
| Split control | `--review-sources --wan-480p --probe-wan --probe-split DIRECT_TRACE.json` | Shared only. Supply the file from the direct diagnostic |

Choose new result paths for each run. For offline verification from the repository root, run `python tools/evaluate.py --os windows` and inspect `automatic.alpha5`. The [replay](../../tools/replay_agent_render.py) checks the package worker, launch order, prompt size, hash of the multi-file input, outputs, GPU turns and job progress. It reports medians in milliseconds for the repeated trials and an individual measurement for the full video. The code review check compares output tokens and text. It does not grade the answer.
