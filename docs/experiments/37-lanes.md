# Experiment 37 · Keep one server resident while two others switch

Three local servers were ready to answer, but their measured memory budgets only allowed two at once. We gave the busiest server its own **lane** on the GPU. The other two could exchange places without evicting it. That change alone reduced time to the last reply by **61% on Windows** and **40% on Linux** across six batches.

[CLI guide](../cli.md#compare-memory-layouts-and-run-more-than-two-apps) · [Raw timings and hashes](../../evidence/lanes.json) · [Replay](../../tools/replay_lanes.py) · [Verification](../verification.md#what-lean-verifies)

![The same 18 replies on each platform, using alpha.4 and two GPU lanes](../media/gpu-lanes.svg)

## Three simultaneous requests

The workload used three independent llama.cpp processes, each serving Qwen3 4B. We warmed up each process, submitted three different prompts simultaneously and timed from submission to the last response. Each server generated 32 tokens at temperature zero with prompt reuse disabled. Times below sum six batches. Each setup also ran the same requests sequentially. We reversed the order for the second set of prompts. All replies matched the corresponding sequential controls and the alpha.4 replies on the same platform, including token IDs.

| GPU and context per process | Published alpha.4 | Two lanes | Transfer events during the batches |
| --- | ---: | ---: | ---: |
| Windows RTX 4090, 32,768 tokens | 39.70 s | **15.43 s** | 27 → 12 |
| Linux RTX 4070 Laptop, 24,576 tokens | 52.35 s | **31.32 s** | 24 → 12 |

These context sizes are allocations. The prompts were short. We held thread counts, model, context, placement and CPU pool fixed within each row. The Windows runs kept the attention caches on the GPU. On Linux the caches were in RAM. The timings exclude launch, status queries between batches and shutdown. The transfer counts are controller events, which have different granularity on each platform.

In alpha.4, adding a third shared worker returned the group to exclusive scheduling. With lanes, server A retained its grant in all six batches. Servers B and C alternated in the second lane. Linux reserved 3,136 MiB for A and 3,840 MiB for B and C together. That includes 704 MiB for the parked process. The total of **6,976 MiB** fits on this 8 GiB card with headroom. The sum of three independent peaks would be 9,408 MiB.

### Avoiding a transfer altogether

On the 4090 we then kept all three sets of weights on the GPU and moved **one attention cache** into RAM using llama.cpp’s `--no-kv-offload`. All three grants fit without a handoff. Every configuration below used 32K context and produced the same 18 replies.

| Placement | VRAMShift source build | Direct llama.cpp using the same settings |
| --- | ---: | ---: |
| Cache of server C in RAM, manually selected | **4.61 s** | 4.75 s |
| Cache of server A in RAM, selected from solo measurements | 5.22 s and 5.10 s | **4.86 s** |

The major gain came from changing placement. A user who can already fit everything can apply these settings directly. The planner screened eight configurations and preferred A’s cache in RAM, projecting 3.90 s under ideal overlap. The actual results show why we confirm a plan under load. Solo timings miss contention, and the faster manual layout also used a different CPU assignment. With 24K contexts, three GPU caches fit on Windows and finished in 2.79 s. That smaller context is a separate capacity choice.

### What happened under Linux memory pressure?

At 32K with three host caches, alpha.4 parked two processes and then waited for enough RAM to save the third. The 120-second request timed out. We observed about 9.3 GiB of available RAM and 2.7 GiB of occupied process VRAM. The old check required more than the entire card plus 2 GiB. The timed-out run has no elapsed-time result. We used the completed 24K comparison for the chart.

For a native checkpoint on one GPU with a measured peak, a source build now tries a second check when the board-sized reserve would fail. It budgets the larger of the declared peak and all observed device usage plus 512 MiB, up to physical capacity. It requires over 2 GiB of RAM left and checks again after the CUDA lock. Missing bounds, multiple cards and custom or managed storage retain the original guard. This assumes that the checkpoint payload stays within the modeled bound. A failing second check takes the existing unlock and state-confirmation path.

The same 32K configuration then completed in **53.03 s** with one active server and **31.33 s** with two lanes. All 18 outputs matched. The earlier two-lane build took 31.44 s. Two servers alone took 7.22 s together versus 11.08 s in sequence. Applying that two-server plan directly took 7.27 s. A separate 2K, 19-GPU-layer trial confirmed three concurrent grants on the laptop. Its output differed from the longer-context reference, so it stays outside the comparison.

## One server

Under a 3,900 MiB budget on Windows and 3,500 MiB on Linux, we tested the same Qwen3 model with 32K context. The first profile was an unconstrained full-GPU reference. Moving 14 layers onto the GPU with the rest on the CPU produced two different responses out of eight on each system. The planner excluded that profile. Keeping the weights on the GPU with the attention cache in RAM preserved all eight responses. The full-GPU configuration was fastest when it fit.

| Eight responses | All on GPU, outside budget | Weights on GPU, cache in RAM | Sampled memory increase with host cache |
| --- | ---: | ---: | ---: |
| Windows | 1.36 s | 4.61 s | 3,016 MiB |
| Linux | 3.56 s | 7.96 s | 2,761 MiB |

We next varied host threads on Windows with a host cache. Using six prompts from the first pass, `tune balance` selected eight threads. We relaunched in reverse order and used six **different** prompts for confirmation. Two, four and eight threads took **3.73 s, 3.57 s and 3.24 s** respectively. All replies matched. Using more CPU capacity reduced time by 13.1% over two threads. Direct llama.cpp took 3.72 s and 3.28 s with two and eight threads. Use a smaller pool when another app also needs the CPU.

## llama.cpp and ComfyUI

We repeated the [image and reply workload](35-release.md#llamacpp-and-comfyui) on the 4090. Qwen3.5 35B Q6_K used 39 CPU expert layers and generated 64 tokens per request. Qwen Image 2.1 ran eight steps per 640 × 512 image. Both requests were ready at the start. Each row covers eight pairs with both apps resident. This exercises ordinary shared scheduling without the new lane option.

| CPU layout | Sequential | Concurrent | Time for images alone during overlap |
| --- | ---: | ---: | ---: |
| Six LLM threads, shared CPU pool | 55.78 s | 36.38 s | 30.41 s |
| Seven LLM threads, one other CPU for ComfyUI | 56.12 s | 35.56 s | 30.69 s |

The second layout saved 36.6% versus its own sequential run. The images themselves took 26.32 s in sequence. The difference between layouts is small in this sample. All decoded pixels and reply hashes matched. Prefer sequential requests when the image alone is the deadline.

## Moving fewer bytes

These are focused GPU tests. The model runs above used the regular backing path.

- **Windows allocation packing.** The compact allocator now considers large requests that leave a usable 4 KiB gap. It prefers the placement that grows the saved span least, then the smallest available gap. With 192 alternating buffers near 1,280 and 768 KiB, the same contents required **96 mappings and 192 MiB** instead of 192 mappings and 384 MiB. The median time for two save and restore cycles fell from 184.31 to 136.47 ms. Resident-only reuse fell from 13.97 to 4.59 ms. The [test](../../experiment/compact_bench.c) replaces every third allocation, verifies contents and checks for leaked resources. The same test program ran against the earlier and revised compact implementations in A–B–B–A order, three measured rounds per block with pinning both on and off. The earlier code was taken from `a0b38ac`. [Opt-in settings](29-compact.md)
- **Linux sparse restore.** For a sparse 2 MiB tile, clear the destination and transfer up to four contiguous runs of nonzero 64 KiB pages when enough bytes can be skipped. Check all bytes on readback. On a 128 MiB device buffer, the median for one live page per tile fell from **26.76 to 14.51 ms**. Four live pages in two runs took 16.03 ms versus 26.85 ms. Alternating pages used the dense fallback, 27.44 ms in both cases. Each mask had a warm-up and eight measured rounds with alternating order. We exercised the [storage path](../../runtime/src/checkpoint.rs) on real CUDA buffers. The laptop driver did not support a complete custom-storage process checkpoint. Packaged driver tests cover the callback sequence and recovery from corruption.

## Reproducing the measurements

Windows 11 used an RTX 4090, driver 621.47, i9-14900KF and 128 GB RAM. The eight available logical CPUs were 16, 17, 20, 21, 24, 25, 28 and 29. The Linux Mint 22.3 laptop used an RTX 4070 Laptop, driver 595.112.07, i9-13900H and 32 GB RAM on AC power. CPUs 12–19 were available. We used llama.cpp b13468 on Windows and b13533 on Linux for the 4B model. Both copies of the [Qwen3 4B Instruct AWQ GGUF](34-planning.md#hardware-and-limits) had SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`.

The archive records kit manifest hashes. The first Windows and Linux lane checks used controller changes from `fdfc8e4` and the Linux fixture update in `c6501a3`. Builds at `7dbb426` include the Linux headroom change and the planner for more than two apps. The [download](../../README.md#quick-start) remains alpha.4. These measurements come from maintainer machines, with no model or package downloads needed for replay.

```sh
python3 tools/replay_lanes.py
python3 tools/replay_lanes.py --study windows-trio > study.json
python3 tools/benchmark_charts.py --check
```

Use a source build of `vramshiftctl tune balance study.json` on the intended machine with the GPU idle. Set the CPU pool and limits to local values. The example uses a conservative 8 GiB host allowance per 4B server. Other exports are `windows-solo`, `windows-threads`, `linux-solo` and `linux-pair`. The preview changes no saved settings.

To run a new hardware comparison, supply your own verified kit, local llama.cpp executable and GGUF. The [harness](../../experiment/lanes.py) starts disposable servers. Profile fields are GPU layers, GPU cache flag, CPU threads, peak MiB and lane with parked MiB. The following example reproduces the Linux 24K settings. Measure appropriate bounds before adapting it.

```sh
python3 experiment/lanes.py --execute --kit "$KIT" --server "$SERVER" --model "$MODEL" \
  --cpus 12,13,14,15,16,17,18,19 --minimum-free 7150 --context 24576 \
  --layout lanes --profiles 99,0,2,3136,auto:704 99,0,3,3136,auto:704 99,0,3,3136,auto:704 \
  --out lanes.json
```

For the release control use the alpha.4 kit, `--layout adaptive` and a new output file. Only use `--layout direct` for a combination that fits together. The harness requires Python 3.10+ and Windows direct runs use psutil. The recorded free VRAM is sampled before and after requests. Allow for transient peaks. See [how to measure your own workload](../benchmarks.md#how-to-read-the-results).
