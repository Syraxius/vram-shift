# Experiment 17 · Three decisions on one GPU

**How long does the whole workflow take when every stage needs an LLM reply?** On this Windows RTX 4090, VRAMShift with full byte verification finished in **41.02 seconds** on average. Native sleep and unload took **73.53 seconds** and llama-swap v285 took **88.70 seconds**. Both original VRAMShift servers stayed alive. An opt-in mode with weaker checks took **28.21 seconds**.

[All 16 runs, settings and output hashes](../../evidence/windows-stream-4090.json) · [Offline replay](../../tools/evaluate.py) · [Transfer settings](../cli.md) · [Design review](../transfer-plan.md)

The fingerprint timing here predates the [additional word checks in Experiment 18](18-word-check.md). Exact verification remains the default.

## Three required replies

Every method ran the same four two-step ComfyUI jobs. The client saved and reloaded the intermediate latent and waited for the same expected short answer after steps 2, 4 and 6. Elapsed time starts at the first submission and ends when the last output is ready. It includes the three round trips and any server replacements. Initial launch and warmup are excluded.

| Method | Run 1 (s) | Run 2 (s) | Mean (s) | First token range (s) |
| --- | ---: | ---: | ---: | ---: |
| Native llama.cpp sleep and ComfyUI unload | 73.078 | 73.985 | 73.532 | 7.08–7.91 |
| llama-swap v285 | 90.218 | 87.187 | 88.703 | 7.20–8.22 |
| VRAMShift, exact | 41.438 | 40.610 | 41.024 | 4.05–4.27 |
| VRAMShift, fingerprints | 28.188 | 28.235 | 28.212 | 1.69–3.20 |
| VRAMShift, fingerprints without streaming | 29.265 | — | — | 1.78–3.33 |

All nine runs matched the four stage graphs, decoded image and three replies. Native coordination kept both processes alive. llama-swap replaced processes. Native used two seconds of llama.cpp idle time and ComfyUI `/free`. That timer and the proxy configuration affect these results. See the [comparison protocol](../comparison.md#reproduce). The client supplies explicit boundaries for all methods here. This test measures the cost of switching at those boundaries.

## Three interruptions during a single render

The second test used one continuous, unmodified graph. The control queued the questions until the render finished. Every interrupted run answered all three during sampling, kept the same server instances, completed three round trips and matched the control pixels and replies. The continuous and staged images differ, so each protocol has its own reference.

| Method | First token after each question (s) | All work done (s) |
| --- | --- | ---: |
| Deferred control | 7.688 / 7.250 / 6.797 | 20.625 |
| Exact | 4.610 / 4.187 / 4.063 | 41.187 |
| Fingerprints without streaming, first | 3.704 / 1.828 / 1.781 | 29.281 |
| Fingerprints without streaming, second | 3.531 / 1.766 / 1.813 | 28.719 |
| Fingerprints with streaming, first | 3.282 / 1.796 / 1.766 | 28.157 |
| Fingerprints with streaming, second | 3.219 / 1.719 / 1.703 | 27.578 |
| Fingerprints with streaming and file backing | 3.688 / 1.750 / 1.765 | 28.546 |

With fingerprints, turning on streaming reduced the mean from 29.00 to 27.87 seconds on this build (3.9%). The first reply improved from 3.62 to 3.25 seconds. That comparison covers the combined streaming changes. The larger difference against native and proxy coordination includes the whole scheduling and transfer strategy. The [earlier combined runs](15-tiles.md#measurements) on other builds were faster in absolute terms. These samples cannot establish a release-to-release speedup.

With the original Q4_K file already warm, forcing the file threshold restored 13,126, 13,238 and 13,238 MiB from the file across the three LLM turns. Background matching can finish after the initial save event. These counters measure snapshot bytes, not physical disk traffic or net free RAM. No cold file or deliberate host exhaustion was tested.

## What changed

- [Windows transfers](../../experiment/transfer.h) use two 2 MiB slots per CPU lane with four lanes and 32 MiB total staging space. A slot drains before reuse. Optional GPU verification batches scans in separate result ranges. Exact verification still checks every restored byte.
- [The controller](../../runtime/src/windows.rs) can begin restoring after each 512 MiB of released capacity on large transfers. It checks epoch and cumulative credit. The destination must wait for full verification before submitting work. Disk-backed destinations skip this preload.
- [Retention](../../experiment/app_vmm.h) ranks eligible blocks by estimated transfer cost per physical byte within the existing budget. [File matching](../../experiment/file_backing.h) can run after parking, rechecks offset hints against the full tile and uses independent reads. [Lean obligations and assumptions](../verification.md#streaming-transfers) cover the corresponding model.

## Reproduce

21 December 2026 · Windows 11 build 26300 · RTX 4090 24 GiB · driver 621.47 · development tree based on `2880aff`, package label `2880aff-stream`. The archive identifies the tested manifest. Start llama.cpp b4db4eb with Muse Glimmer 1.5 30B Q4_K, vision and the mrfakename adapter, 131,072 context, then ComfyUI d165b10 with [Qwen Image 2.1](../../workflows/qwen.json), seed 42, 640 × 512. The three repeated greedy prompts allow eight tokens with prompt caching disabled. A longer conversation can change reuse.

Use the [comparison fixtures](../comparison.md#reproduce). Pass `--barriers` for the staged test. In interrupt mode add `--transfer zero,split,overlap,stream` for exact checks. For the optional fingerprint configuration use `--transfer split,zero,gpu-check,delta,overlap,stream`. Remove the final `,stream` for the comparison. The `delta` and `gpu-check` options can miss changes on a fingerprint collision and are disabled by default. The disk trial also used `--backing-file` with the LLM's GGUF. No manual app changes were required.

All 16 attempts completed. Run order is recorded, with the main staged arms repeated in reverse order. Each setting has only one or two samples on one machine. These are observations, not estimates of tail latency. For offline validation run `python3 tools/evaluate.py --os windows` and inspect `windows_stack.streaming`. Replay checks archived results and counters. Settings for the staged runs come from the launch command. The archive omits local job IDs and file paths.

## Linux coverage

[Linux streaming storage](../linux.md#experimental-streaming-storage) uses driver checkpoints and an independent transfer implementation. The package tests cover the driver protocol with a simulated CUDA library. On the same RTX 4090 under WSL2, CUDA 13.5, the following test copied a 16 MiB plus 17 byte buffer containing alternating data and zero tiles, overwrote it and verified the restored bytes on a real GPU.

```sh
cargo test --locked --manifest-path runtime/Cargo.toml device_round_trip -- --ignored
```

A separate disposable process returned `CUDA_ERROR_NOT_SUPPORTED` (801) from `cuCheckpointProcessLock` under WSL2. Native Linux process handoff performance with custom storage remains unmeasured. The [previous laptop measurements](../linux.md#native-image-and-video-results) used driver storage.
