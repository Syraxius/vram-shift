# What a handoff costs on one GPU

[Watch the 35-second live test](media/handoff-4090.webm) · [Inspect the events](../evidence/alpha-9486f4e/windows-image.json) · [Reproduce the builds](alpha.md)

Measurements in this report are historical development runs. Revision identifiers refer to the original builds. See [evidence provenance](../evidence/README.md) for replay instructions.

## Tested configurations

| Platform | GPU | Workloads and results |
| --- | --- | --- |
| Windows 11 | GeForce RTX 4090 · 24 GiB | [Glimmer with two ComfyUI renders](experiments/24-three-performance.md) · [CUDA allocation test](experiments/23-windows-extension.md#one-contiguous-allocation) · [Basalt](experiments/11-basalt.md) |
| Native Linux | GeForce RTX 4070 Laptop · 8 GiB | [Qwen3 with ComfyUI image and video workflows](linux.md#native-image-and-video-results) · [CUDA Unified Memory](experiments/19-unified-memory.md) |

For app versions, driver requirements and per-workload results, see the [compatibility data](../compatibility.json). To check another configuration, [compare a handoff with an uninterrupted run](test-your-stack.md).

## Native Linux preemption

The [RTX 4070 Laptop trials](linux.md#experimental-render-interruption) on `2b5ef67` used the GitHub build from `main`. Each of four renders resumed three times. The six reports include the uninterrupted controls and identify every checkpoint by role. Replay with `python3 tools/evaluate.py --os linux`.

## Agent wake-up tests with Rust

On 21 December 2026 we ran the packaged Rust controller and CLI on two machines. These are local development builds. Each report records its revision and package manifest digest where available. A published download needs separate qualification.

| Machine | What the agent host observed |
| --- | --- |
| Windows 11, RTX 4090, 24 GiB | [Qwen Image](../evidence/rust-pilot/windows-image.json) and [Wan video](../evidence/rust-pilot/windows-video.json) each raised a one-second alarm and later reported completion for the **same job**. Both original servers survived. Glimmer reused 65,538 cached tokens, returned the control answer during sampling and answered again after an independent stop. The image and 33 frames matched their solo pixel digests. |
| Windows 11, RTX 4090, 24 GiB | [Basalt Qwen](../evidence/rust-pilot/windows-basalt-qwen.json) and [DeepSeek](../evidence/rust-pilot/windows-basalt-deepseek.json) each alternated with a tensor worker. Both answers matched and both workers restored with zero retries. DeepSeek used a 24 GiB test cache. |
| Native Linux, RTX 4070 Laptop, 8 GiB | [Text first](../evidence/rust-pilot/linux-pair-normal.json) and [image first](../evidence/rust-pilot/linux-pair-reverse.json) each delivered two completion events. Five replies, one image and nine reduced video frames per order matched the [solo hashes](../evidence/linux-solo-4070.json). The [overlap test](../evidence/rust-pilot/linux-overlap.json) waited for idle. [Basalt](../evidence/rust-pilot/linux-basalt.json) restored and answered again. |

The Windows GNU builds used modified checkouts based on `f58ec1f` for the watcher and `64a1800` for Basalt. A first Basalt test read stale transfer counters. The fixture now waits for the fourth grant before asserting both restores. The Linux kit used `843f8f8`. A first Linux launch without the CUDA library directories ran llama.cpp on CPU and failed the CUDA check. [Verify the backend](linux.md#launch-local-servers) before launching.

The [watch command](local-agent.md#wait-for-a-job-or-an-alarm) returns an event to its caller. The host decides when to invoke the model. These checks exercised the event path and the GPU handoff. They used a scripted request at step 2.

The following measurements use the earlier **9486f4e development build**.

## Windows 11 · RTX 4090 · 24 GiB

The [packaged launcher test](../experiment/tray_check.py) adds two ordinary entries in an isolated catalog through the agent helper. It checks that a second preview reuses them. It starts a 131,072-token Glimmer server, warms a long prefix and starts ComfyUI. It sends a text request after sampler step 2 and rejects a Stop during the active render. Both the prompt ID and original server instances must survive. After rendering, it stops ComfyUI independently, checks another Glimmer request and stops Glimmer.

| Run | First token | Full reply | Gap between steps 2 and 3 | Render duration |
| --- | ---: | ---: | ---: | ---: |
| [Qwen Image A](../evidence/alpha-9486f4e/windows-glimmer.json) | 4.656 s | 5.141 s | 9.265 s | 22.625 s |
| [Qwen Image B](../evidence/alpha-9486f4e/windows-image.json) | 4.313 s | 4.797 s | 8.890 s | 22.282 s |
| [Wan video](../evidence/alpha-9486f4e/windows-video.json) | 4.156 s | 4.640 s | 15.343 s | 174.219 s |

All three replies reused 65,538 cached tokens and returned the same 24 token IDs as the [131K control](../evidence/pageable-wan/controls.json). Each image matched the [solo image](../evidence/windows/pageable-qwen/observations.jsonl). All 33 decoded Wan frames matched the [solo video](../evidence/pageable-wan/observations.jsonl). These comparisons use a single RTX 4090 and fixed workflows. The long prompt repeats a synthetic prefix. These short checks establish that the tested applications worked. They cannot estimate typical latency.

The recording is a continuous view of run B from both servers being ready through the final checks. [The recorder](../desktop/record.mjs) reads the test events and controller state. It displays process IDs, reported owner, prompt ID, elapsed time, completed steps and the hash prefix. It never displays the test prompt or desktop. The state panel shows the last observation with both workers present during cleanup. To reproduce it, start `node record.mjs DEV_DIRECTORY NEW_LOG NEW_FILE.webm` in desktop before the Qwen test. Use a fresh standard output log from unbuffered Python. The view is scoped to the Qwen fixture on this host.

## How much time did interrupting save?

A [separate matched 16K experiment](../evidence/windows/pageable-qwen) compared all four modes in one launch order. With a waiting client, the first token took 7.187 s when deferred and 4.140 s with interruption. The client gained 3.047 s. The renderer finished 9.391 s later. A solo render took 12.313 s and managed rendering without competing work took 12.219 s. One observation is too little to claim a speed improvement.

A [diagnostic build](../evidence/windows/profile-qwen.jsonl) measured 1.608 s in snapshot allocation with automatic pinning. Two runs with pageable snapshots spent under 4 ms there. Full pinning may still help during transfers. New profiles default to pageable snapshots and keep 32 MiB of pinned scratch space per worker. Saved per-app choices still apply. The profiler DLL stays out of the release kit.

## 320 trials on one RTX 4090

### December 23 study

[All 320 observations](../evidence/matrix-d433ab5) were recorded with the Windows development harness based on `d433ab5`, on the 24 GiB RTX 4090 with 128 GiB RAM. The controller test processes used eight efficiency cores at below-normal priority. This run predates [the packaged alpha.4 tests](experiments/35-release.md). Wan reserved 8.5 GiB. Each row includes ten matched repetitions of all four modes. The question comes after sampling step 2. Times are medians in seconds. Extra render time compares pausing with deferring. Overhead compares an uncontended managed render with a solo run.

| Render | Context | Started first | Wait if deferred | Wait if interrupted | Extra render time | Uncontended overhead |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| Qwen Image | 16K | Glimmer | 7.09 | 4.53 | 9.37 | -0.14% |
| Qwen Image | 16K | ComfyUI | 7.05 | 4.51 | 9.35 | -0.51% |
| Qwen Image | 131K | Glimmer | 7.55 | 5.01 | 9.68 | -0.51% |
| Qwen Image | 131K | ComfyUI | 7.54 | 4.97 | 9.66 | 0.88% |
| Wan video | 16K | Glimmer | 153.41 | 4.05 | 8.38 | 6.40% |
| Wan video | 16K | ComfyUI | 153.44 | 4.07 | 8.47 | 6.32% |
| Wan video | 131K | Glimmer | 154.03 | 4.62 | 8.91 | 6.31% |
| Wan video | 131K | ComfyUI | 153.99 | 4.66 | 8.72 | 6.41% |

All 80 sets matched on decoded pixels. The deferred and interrupted replies matched on generated tokens and answer digests. All groups reduced the wait for an answer. **The four Wan groups missed the 5% uncontended overhead target.** All four Qwen Image groups met it. Timing differences between studies cannot isolate a cause because launch conditions also changed.

Run `python3 tools/matrix_report.py evidence/matrix-d433ab5` to replay the complete study. The earlier comparison remains available under `windows_repeated` in the offline evaluator.

### Earlier study

[Download the raw observations and input manifests](../evidence/matrix-9486f4e). This completed run used the Windows development harness from **9486f4e**, a 24 GiB 4090, 128 GiB system RAM and an **8.5 GiB reserve for Wan**. We tested two workloads, two Glimmer contexts, both launch orders and four scheduling modes, ten times each. The packaged Rust controller has separate tests.

The clock starts when the agent wants a reply after sampling step 2. Deferral includes waiting to send the request until rendering finishes. Interruption lets Glimmer answer before step 3. The times below are medians in seconds. Extra render time compares interruption against deferral. The final column compares managed rendering with no competing request against rendering alone.

| Render | Context | Started first | Wait if deferred | Wait if interrupted | Extra render time | Uncontended overhead |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| Qwen Image | 16K | Glimmer | 6.56 | 3.97 | 8.38 | 1.32% |
| Qwen Image | 16K | ComfyUI | 6.57 | 3.97 | 8.36 | −0.38% |
| Qwen Image | 131K | Glimmer | 6.91 | 4.35 | 8.39 | 1.70% |
| Qwen Image | 131K | ComfyUI | 6.94 | 4.44 | 8.87 | −1.22% |
| Wan video | 16K | Glimmer | 154.48 | 3.62 | 8.19 | 3.58% |
| Wan video | 16K | ComfyUI | 155.16 | 3.83 | 12.63 | 3.90% |
| Wan video | 131K | Glimmer | 160.95 | 4.23 | 8.00 | 3.25% |
| Wan video | 131K | ComfyUI | 160.82 | 4.27 | 8.34 | 3.42% |

All 80 matched sets produced identical pixels across solo, managed, deferred and interrupted runs. Deferred and interrupted responses matched on tokens and answer digests. Interrupting a long video saved over 150 seconds of waiting in each tested group. For a short image the agent gained about 2.5 seconds at a cost of more than eight seconds of rendering. Let the image finish if there is no urgent work.

Replay the checks offline with `python tools/matrix_report.py evidence/matrix-9486f4e`. For machine-readable comparisons use `python tools/evaluate.py --os windows` and read `windows_repeated`. The timings compare scheduling modes on this host. They do not measure other projects.

## Why pixel equality is still a gate

We stopped the earlier comparison after 84 of 320 observations with two failed groups. [Experiment 10](experiments/10-wan-pixels.md) reproduces the 131K failure. In the [16K renderer-first failure](../evidence/windows-wan-16k-replay.json), splitting the two guidance predictions at step 18 alone reproduced the standalone output, including all 33 frames. A separate 768 MiB pressure test split steps 9 through 18 and produced a third digest. With an 8.5 GiB reserve, the same temporary allocation at step 18 preserved paired predictions and the managed digest. We did not measure which outside allocation caused the original free-memory change.

The completed comparison used **8.5 GiB for Wan in all modes** on this machine, stock ComfyUI and zero pinned snapshot allowance. The reserve belongs to this workflow and host. New app entries do not inherit a Wan-specific reserve. Ten repetitions per order, two contexts, two workflows and four modes give 320 trials. Every group must match pixels and answer tokens, keep median uncontended overhead below 5% and improve median first-token latency. The failed 6.5 GiB run and all diagnostic replays stay separate.

## Other checks and limits

- [Windows Basalt Qwen](../evidence/alpha-9486f4e/windows-basalt-qwen.json) and [DeepSeek](../evidence/alpha-9486f4e/windows-basalt-deepseek.json) each answered identically before and after a small CUDA worker ran. The tests used the package's native policy, DLL and runtime modules with an isolated harness. DeepSeek used a 24 GiB test cache. No automatic cache resizing was enabled.
- Native Linux on the RTX 4070 Laptop ran [LLM first](../evidence/alpha-9486f4e/linux-pair-normal.json) and [renderer first](../evidence/alpha-9486f4e/linux-pair-reverse.json). The same ten text answers, one image and nine reduced video frames matched across orders. An [incoming request](../evidence/alpha-9486f4e/linux-overlap.json) took 13.508 s while the server waited for idle. [Basalt](../evidence/alpha-9486f4e/linux-basalt.json) also survived a round trip. See the [Linux guide](linux.md) for the smaller models and dimensions.
- Hardware-only startup tests passed on [Windows](../evidence/alpha-9486f4e/windows-gpu.json) and [Linux](../evidence/alpha-9486f4e/linux-gpu.json). The current **Diagnostics** check uses three workers and needs no weights.
- The Lean proofs cover the policy on reported events. Device behavior, the Windows hooks, checkpoint execution and server integrations require hardware tests. GPU reset and supervisor loss can still lose a job. Separate 24-hour tests, independent installations and more GPU capacities remain open.
