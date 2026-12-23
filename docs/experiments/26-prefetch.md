# Experiment 26 · Predicting the next transfer

Can VRAMShift hide model transfers behind inference? We tested two sources of information. A development DLL observed copies from unmodified apps. A separate ComfyUI experiment used the running model's module tree and actual block calls to schedule work. Only the second experiment issued prefetches.

[Recorded results](../../evidence/prefetch-4090.json) · [Prefetch experiment](../../experiment/vramshift_prefetch) · [Lean model](../../VRAMShift/TransferProofs.lean)

## Measured generation time

On the RTX 4090 the size of the prefetched group mattered more than the accuracy of the predictor. Inspection anticipated **all 780** next-block transitions in the first four warm short clips. The median still rose from 2.760 to 2.831 seconds. With whole-block prefetch, 419 stages returned a transfer stream, compared with 400 on demand. A correct prediction can keep an extra group pinned and change residency.

Splitting each block into four child groups improved the short clips. Both predictors won seven of eight matched cases against native. The total saving with inspection was 6.72% in the first order and 0.56% in the reverse order. The table includes both rounds. Keep the native configuration as the starting point.

| Warm short clips | Median | Total for eight clips | Time saved vs native |
| --- | ---: | ---: | ---: |
| Native ComfyUI, four streams | 2.746 s | 22.107 s | — |
| Child groups, inspection | 2.643 s | 21.290 s | 3.70% |
| Child groups, learned order | 2.681 s | 21.803 s | 1.37% |

Whole-block controls ran in the first order only. Median short clip times were 2.843 s on demand, 2.831 s with inspection, 2.838 s with learning and 2.862 s with the hybrid. The learned policy made 468 correct predictions out of 468 attempts across the 780 opportunities. It waited for training on the other 312 transitions.

The longer workload favored native four-stream ComfyUI on **all three** warm seeds. Its median was **10.978 s**. The smaller groups took 11.059 s by inspection and 11.028 s by learning. Whole blocks took 11.043 s by inspection, 11.124 s by learning and 11.634 s on demand. These are single-machine observations. Changing group size, driver or model can change both timing and memory pressure.

All 79 generated clips across these short and long sessions matched their corresponding native outputs, including warm-ups (903 decoded frames). The miss test included 25 wrong guesses across five clips and recovered before each requested computation. The installed launcher and normal CUDA worker use none of the experimental scheduling policies.

## How much can CUDA alone tell us?

On Windows, the profiling worker recorded process-local source IDs and sizes for explicit host-to-device requests of at least 64 KiB. We alternated a Qwen3.5 35B A3B Q6_K llama.cpp server and a Wan 2.1 14B BF16 ComfyUI workflow using the [shared 4090 setup](../oversize.md#comparing-transfer-settings). The trace includes startup. We excluded ambiguous generic copies. It measures submitted requests, regardless of completion, and excludes internal VRAMShift transfers.

A predictor kept the last successor for each pair of source ID and size. After two consecutive observations of the same successor for that pair it predicted the next one. A contradiction reset the count. We scored each prediction before feeding back the actual observation.

| Process | Uploads | Predictions / opportunities | Correct among predictions |
| --- | ---: | ---: | ---: |
| ComfyUI | 6,130 | 5,066 / 6,129 | 5,059 / 5,066 (99.86%) |
| llama.cpp | 10,247 | 9,967 / 10,246 | 9,848 / 9,967 (98.81%) |

**A buffer ID can be predictable while its contents change.** Four 1 MiB staging buffers accounted for 9,905 llama.cpp uploads. On the ComfyUI side 5,539 uploads had sizes matching more than one tensor in the Wan file. Its header alone listed 322 different 50 MiB tensors. Packed weights, temporary storage and other models also appear in the process. A unique size still cannot establish tensor identity.

To reproduce this measurement, build with `bash experiment/build_windows_tool.sh --inference --trace-copies` in a development checkout. Use the resulting `build/nvsb-trace-copies.dll` as the worker in a separate development kit. Keep the kit and app logs private. The build records anonymous IDs and sizes in the existing local log. The normal package excludes the instrumentation. Score one fresh worker log at a time with `python -m experiment.vramshift_prefetch.replay LOG` and optionally add `--safetensors FILE` for a header size comparison. A truncated trace is rejected.

## Real lookahead during generation

The prototype searches for one stack of repeated blocks with independent dynamic weights. It can use each whole block or divide it into its direct weight-bearing children. Wan yielded 40 blocks or 160 smaller groups. The code uses no layer names, model IDs, text projection cache or predicted weight values. It uses ComfyUI's actual weight casts and streams.

- **Native** runs the original graph with four offload streams.
- **Demand** acquires one group on entry. This controls for taking over staging without prefetch.
- **Inspection** stages the next group in registration order while the current group computes.
- **Learned** uses only observed group transitions for ordering. It starts without history on each new sampling job. The first two traversals train it. Every forward starts with an empty pending slot.
- **Hybrid** starts with structural order and switches to learned successors. A contradiction suppresses the structural guess for that edge.
- **Miss test** deliberately stages the wrong block once per forward. The requested block always wins.

On a mismatch the prototype drains and releases the unused transfer before acquiring the requested group. It waits for the actual group before compute. Only the current group and one speculative group can be held by this scheduler. The Lean theorems cover the predictor's confidence rule, reset after a contradiction and preservation of completed block order under a successful wait. The model assumes stable group identity and correct stream waits. Driver behavior and the framework's pin management are tested separately.

## Reproduce the experiment

Use a disposable single-user ComfyUI process with the [tested Wan model and environment](../oversize.md#wan-21-14b-bf16). For native timing, disable custom nodes. For the experiment copy only `experiment/vramshift_prefetch` to the test instance's custom nodes directory. Enable just this node. Use dynamic loading, eager CUDA, `--async-offload 4 --bf16-unet --preview-method none`, no other patchers, adapters, graph capture, compilation or simultaneous jobs. The prototype temporarily installs module hooks. It rejects unsupported stacks and belongs in a test instance.

1. Use [the Wan API graph](../../workflows/wan.json) with the BF16 diffusion weights, original text encoder and VAE. Use the default weight dtype. For prefetch runs insert `VRAMShiftPrefetchTest` between nodes 1 and 2. Select `demand`, `inspect`, `learned`, `hybrid`, `child-inspect`, `child-learned` or `miss-test`.
2. Use a fresh process per configuration. Submit 320×192 clips with nine frames and five steps for seeds 191–195. Repeat the two promising child policies and the native control in reverse order. For 512×288 use 17 frames, eight steps and seeds 301–304. Time submission through completed history with a 20 ms poll interval. Exclude the first seed of each process from timing summaries.
3. Decode every output to RGBA and compute the [frame sequence digest](../oversize.md#wan-21-14b-bf16). Each profile stores the SHA-256 of Python's default JSON encoding of its ordered list of clip digests, including warm-up. Compare every seed with native. The `vrs-plan` counters in the private server log report actual stage and prediction counts. A streamed stage means the framework returned a transfer stream. It does not measure PCIe bytes or overlap.
4. To replay the recorded comparison without a GPU, pipe `python tools/replay_prefetch.py short` or `python tools/replay_prefetch.py long` into `vramshiftctl tune compare -` from a development kit. The short replay includes both orders. The long replay includes three warm cases. The CLI only recommends profiles meeting the [paired comparison rule](../oversize.md#compare-settings-for-any-model).
