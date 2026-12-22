# Experiment 09 · Glimmer, image and video on one GPU

For results from the packaged Rust controller, see the [Performance rerun](24-three-performance.md). The timeline below comes from the earlier development harness.

**Windows 11, RTX 4090, driver 621.47, one successful three-process trial.** The test used three independent local endpoints and a fresh server for each app. It exercised the packaged CUDA DLL and Lean executable through the [test harness](../../experiment/three_way.py). The tray uses the same components. All three workers kept their original process IDs.

![GPU lease timeline for the first 80 seconds](../media/three-way.svg)

| Event | Seconds after video submission |
|---|---:|
| Submit Wan 2.1 14B, 832 × 480, 33 frames | 0.000 |
| Submit Qwen Image 2.1 during Wan sampling | 28.391 |
| Request a 24-token completion from Muse Glimmer 1.5 after Qwen step 2 | 54.656 |
| First token | 58.328 |
| Answer complete | 58.781 |
| Qwen step 3 | 62.703 |
| Qwen render complete | 64.734 |
| Wan step 3 | 78.094 |
| Wan render complete | 211.109 |

The [successful trace](../../evidence/three-way-4090.json) contains both ComfyUI prompt IDs, empty pending queues while parked, all eight image and twenty video steps, and twelve GPU grants. At one point all gates were closed with **47,980 MiB of movable GPU backing parked** on a 24,564 MiB device. The broker checked 142,612,749,080 bytes across restores, counting repeat transfers, with zero retries. It used 19 GiB per-app budgets and an 8 GiB pin limit per app. The API clients were independent of the scheduler.

The image and 33 decoded frames matched the archived unrestricted [Qwen](../../evidence/windows/qwen-16k) and [Wan](../../evidence/wan-4090) solo controls. The completion text digest matched the earlier short-context Glimmer answer. The first token arrived 3.672 seconds after the request. The image took another 4.375 seconds to reach step 3. This includes the costs of moving data in both directions. A single successful trace cannot establish latency percentiles, average speedup or general compatibility.

## What failed first

- The [first three-process attempt](../../evidence/three-way-late-4090.json) matched the outputs but missed the image step 2 to step 3 window. A two-second minimum turn delayed the interactive request immediately after Qwen resumed. The revised [Lean policy](../../VRAMShift/Desktop.lean) admits high-priority demand against a lower priority after 250 ms. It retains the longer minimum turn for ordinary competition and the oldest-first rule for overdue requests at eligible opportunities. No timer forces a CUDA kernel to yield.
- [Experiment 08](08-handoff-cost.md) failed strict video equality. In [sampler traces](../../evidence/wan-sampler-4090.json) the initial latent digest matched. Unrestricted ComfyUI combined two predictions and ran 20 batches. Under either 19 or 20 GiB it ran 40 single-prediction batches. The next latent differed. The [diagnostic loader](../../experiment/batch_trace.py) observed the sampler in disposable processes with no batch constraint. The three-app retest used the original 33-frame graph and stock ComfyUI with explicit `--reserve-vram 6.5`. ComfyUI offloaded some weights and the output matched the unrestricted control. That option applies only to the experiment. The unchanged default comparison remains a failure. New matched trials apply the reserve to every Wan mode.
- A [130,912-token text request](../../evidence/qwen-near-limit-late-4090) reused 130,902 tokens. Its text digest and the image matched the controls. The CUDA request arrived 375 ms after dispatch, already 63 ms past step 3. The check failed. The broker sees the first intercepted CUDA call, so CPU tokenization and client timeouts still matter. The diagnostic used the experimental partial mode, which enables generation tracking in the child. Its original manifest recorded only the parent incremental flag. New manifests record the effective flag.

A [second 130,912-token trial](../../evidence/qwen-130k-ids-4090) used the server's tokenizer in advance and sent the measured prompt as token IDs. This time the first CUDA request arrived in 31 ms. Glimmer reused 130,902 cached tokens and completed in 3.563 seconds with 3.047 seconds to first token. All 24 generated IDs and decoded image pixels matched the respective controls. The image took 22.672 seconds. This trial used the newer controller and full parking. The earlier raw-text run used the previous policy and partial mode, so the comparison cannot attribute the whole difference to tokenization. Ordinary clients keep sending their usual requests.

## Basalt cache decision

Cache resizing stays **explicit, isolated and experimental**. The launcher never sends a resize request on an ordinary profile. Cache sizing changes the model server's own policy and can affect other requests. In the tested build an accepted resize can be pending. The isolated harness accepts only a completed HTTP 200 response and checks actual available VRAM. It runs a fresh loopback server and leaves the saved model settings alone.

| Check | Observation |
|---|---|
| [Qwen with elastic cache](../../evidence/basalt-elastic-4090.json) | Changing the reserve released 11,760 MiB in 0.297 s. ComfyUI received an 18,633 MiB budget. The image and fixed answer matched. Reset and follow-up inference succeeded. |
| [Qwen throughput and reset](../../evidence/basalt-elastic-context-4090.json) | One 96-token request took 0.250 s before resizing, 0.610 s with the smaller cache and 0.188 s after reset. Only after reset did the test exercise a 130,884-token prompt. |
| [DeepSeek with original 52 GiB RAM cache](../../evidence/deepseek-admission-4090.json) | The model answered. Windows reported 17,244 MiB of remaining commit. Conservative admission refused the full image peer. The reported deficit includes outstanding reservations and margins. |
| [DeepSeek with 24 GiB test cache](../../evidence/basalt-deepseek-comfy-4090.json) | The earlier round trip succeeded. This changes host caching and requires an explicit launch choice. |

## Save and restore

The [36-cycle synthetic sweep](../../evidence/windows-transfer-4090.jsonl) compares complete save, unmap and verified restore cycles. Medians below use three cycles per cell and four 4 MiB lanes. The raw file also includes 2 MiB lanes. These are transfer measurements. They cannot establish application first-token improvements.

| MiB / blocks | Serial save | Parallel save | Parallel save + pinned snapshots |
|---|---:|---:|---:|
| 16,384 / 10 | 3.997 s | 3.696 s | 2.527 s |
| 18,884 / 15 | 4.569 s | 4.365 s | 2.898 s |

The packaged launcher uses parallel saves and verified restores for large transfers, with fallback to serial copies when staging is unavailable. Automatic pinning is optional in **Edit**. It reserves at most one eighth of physical RAM per app, with a quarter-machine aggregate cap, available-memory checks and separate host commit checks. The synthetic fully pinned results may exceed the actual automatic allowance.

Partial retention and skipping unchanged snapshot copies are lab options. The broker keeps complete allocations only within the headroom left for a peer. It restores all missing mappings before reopening the gate. Unknown writes invalidate reuse. Lean generates the reuse truth table and proves the implication given immutable or unchanged bytes. Native tracking and CUDA behavior are separate assumptions. General on-demand page faults, predictive prefetch and SSD spill are outside this implementation.

## First matched set

The [first four trials](../../evidence/windows-first-set-4090) used a 16K Glimmer context, Glimmer first, automatic snapshot pin limits and the Qwen image graph. Decoded pixels matched all four ways. Both request modes matched the text and 24 generated token IDs of the two LLM-only controls. A single matched set has no timing pass.

| Mode | Image time | Time to first token from step 2 |
|---|---:|---:|
| Standalone | 13.609 s | — |
| Managed alone | 15.813 s | — |
| Request deferred | 15.828 s | 5.063 s |
| Request interrupted the render | 21.500 s | 2.563 s |

The first token arrived 2.500 seconds earlier and the image took 5.672 seconds longer versus deferring. Managed-alone overhead was 16.2%, above the 5% target. The earlier 16K LLM-first interruption measured [5.500 seconds](../../evidence/windows/qwen-16k) to first token. Different builds and a single observation per configuration make a speedup claim premature.

## Recovery and reproduction

The [short hardware fixture](../../evidence/windows-w4-4090.json) verified 80 MiB in ten restores with stable handle counts. The [Windows hardware checks](../../evidence/windows-recovery-4090.json) include controller loss at drain, save, park, restore and open. The guardian keeps the CUDA pipes and replays only acknowledged policy transitions to the new controller. Both workers verified their original bytes. Worker-death tests retain the surviving worker. **Losing the guardian still ends the workers.** Recovery after machine failure, driver reset or a stalled controller has no guarantee.

Run the following offline from the checkout.

```sh
./check.sh
python3 tools/evaluate.py --os windows
python3 experiment/restore_metrics.py evidence/windows-transfer-4090.jsonl
python3 tools/three_way_chart.py
```

On the Windows development host use the pinned fixtures from [Experiment 08](08-handoff-cost.md) and a trusted extracted package. These commands launch separate tests. Finish one before starting another. Both leave private worker logs and outputs on the local machine.

```powershell
.\packaging\qualify.ps1 -Stage $stage -Python $python -Action Three
.\packaging\qualify.ps1 -Stage $stage -Python $python -Action Matrix
```

The matrix spans 2 renderers × 2 contexts × 2 launch orders × 10 repeats × 4 modes, plus fresh LLM-only controls. It reverses mode order on alternate repeats, checks decoded pixels, completion text, token IDs, active prompts and restores, and preserves failures. The 131K configuration uses a 65,536-word repeated prefix. Each run freezes its source and native files. Results live in `%LOCALAPPDATA%\VRAMShift\lab\<run-id>`. Review `summary.json` and the raw observations. A completed trial count alone does not establish the timing targets. Run `python tools/matrix_report.py <run-directory>` to recompute the count, missing rows, failures and medians independently. A timing pass needs ten matched repeats per order, under 5% median overhead for the managed renderer alone and positive median first-token savings across each group. No p95 claim is made from ten trials.

Before each trial the runner waits for an idle desktop session, at least 21,000 MiB free, utilization at most 20% and GPU temperature below 78 °C. These checks do not reserve the GPU against other tools during a run. To pause after the current trial, create an empty file named `<run-id>.stop` beside progress.json in the lab directory. To continue, repeat the matrix command with `-Resume <original-run-id>`. Only matching inputs and settings are accepted. A failed group stays failed. Use a fresh run for changed code. Long-duration stability testing is separate.
