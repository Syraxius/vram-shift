# Experiment 28 · Tuning one oversized model

Windows RTX 4090, one disposable process at a time. We used the [same hardware, local models and software](../oversize.md#windows-pilot-on-23-december-2026) as experiment 27. The CLI ran offline. The experimental node ran inside a separate ComfyUI instance. No other app shared the GPU. These are development measurements. Background builds overlapped parts of the runs.

[Raw results](../../evidence/optimizer-4090.json) · [Offline replay](../../tools/replay_optimizer.py) · [Research and follow-ups](../optimizer.md)

## llama.cpp

The best choice depended on reply length. On the original 12 requests, larger batches and explicit placement reduced time to first token. Extending the test with six longer replies reduced the advantage considerably. For this mix we kept native automatic fitting.

For each fresh server, warm up once with six tokens. Run both [prompt sets](../../experiment/oversize_probe.py) in order, with 96 tokens per reply, cache disabled and greedy decoding. Use the [original launch settings](../oversize.md#qwen35-35b-a3b-q6_k) and `--moe-cache-fit`. In the table the batch applies to both `-b` and `-ub`. Explicit placement means `-ncmoe 19` unless noted.

Use `python experiment/oversize_probe.py --port PORT --suite short --profile native --round-id first` on a disposable loopback server for the first sweep. Use `--suite mixed` for the second. This sends one warmup and either 12 or 18 measured requests to an already running server. Use the same round ID for all profiles being paired. Put the native profile under `baseline` and the alternatives in `candidates` for [the comparison CLI](../oversize.md#confirm-an-optimization). Change the round ID for a new measurement.

| First sweep in launch order | Batch | Total for 12 replies | Output mismatches |
| --- | ---: | ---: | ---: |
| Native fit | 512 | 13.578 s | 0 |
| Explicit placement | 512 | 12.055 s | 0 |
| Placement with `--moe-cache-cpu-share 0.125` | 512 | 13.312 s | 1 |
| Placement with n-gram drafts | 512 | 15.057 s | 3 |
| Explicit placement | 1,024 | 11.679 s | 0 |
| Explicit placement | 2,048 | 11.534 s | 0 |
| Native fit | 1,024 | 12.797 s | 0 |

N-gram flags were `--spec-type ngram-simple --spec-ngram-simple-size-n 4 --spec-ngram-simple-size-m 6`. The two variants with different output digests failed the equality gate. The experiment establishes a difference in generated outputs. It does not diagnose the cause.

The second sweep added all six validation prompts again at 384 generated tokens each. The first 12 cases still requested 96 tokens each. The unrestricted native fit omitted explicit batch and placement flags. Each comparison uses its own native output hashes.

| Second sweep in launch order | Total for 18 replies | Change vs unrestricted fit |
| --- | ---: | ---: |
| 19 host layers, batch 2,048 | 28.520 s | 2.71% faster |
| Native fit, batch 2,048 | 29.260 s | 0.19% faster |
| Unrestricted native fit | 29.316 s | Baseline |
| 19 host layers, batch 512 | 29.879 s | 1.92% slower |
| 23 host layers, batch 2,048 | 28.833 s | 1.65% faster |
| 14 host layers, batch 2,048 | 32.135 s | 9.62% slower |

All second-round hashes matched. The 19-layer, 2,048-batch setting took 11.57 s versus 12.91 s on the short replies and 16.95 s versus 16.40 s on the longer replies. Keep startup, first-token latency, time after the first token and end-to-end reply time separate. The CPU share and draft experiments are excluded from the generated sweep.

## ComfyUI

Use the [isolated procedure](26-prefetch.md#reproduce-the-experiment) with four native offload streams and the [experimental node](../../experiment/vramshift_prefetch). Enable just one policy per process. Keep the model frozen, the same numeric modes throughout, and only one sampler active. The test assumes the framework correctly versions weight changes. Avoid hooks, graph capture, concurrent edits and untracked writes. Temporary casting uses the framework's ordinary forward on a shallow module copy, leaving the original VBAR mapping untouched.

| Mode | What changes |
| --- | --- |
| `temporary` | Stage eligible CPU BF16 projection parameters transiently on the first use of each sampler. Retain copies of results through that sample. |
| `repeat` | Keep one input snapshot and its projection results across samples on the same patched model. Recheck identity, input bytes, parameter versions and patch generation. |
| `repeat-stream` | Combine that cache with temporary casts. |
| `child-cold` | Read the framework's residency hints and schedule only likely misses and their predecessor hooks. The ordinary demand path handles stale hints. |
| `child-plan` | Use CUDA events to profile one demand traversal, then choose transfers for subsequent passes with the same input shape. |

**Privacy and lifetime.** Both repeat modes hold prompt-derived tensors in GPU memory across requests in a single private experiment. The cache belongs to the patch. Changing conditioning triggers native computation and invalidates the cached entry. Restart the disposable process to discard the cache. Leave repeat modes disabled on shared servers. The 896 MiB cap is for retained tensors. The new replacement rule uses weight bytes per output byte as a proxy for value and requires a strict increase in the total weight bytes represented. The current 790 MiB workload fits without replacement.

**Transfer planning.** The [planner](../../experiment/vramshift_prefetch/schedule.py) estimates overlap as the smaller of the preceding compute window and the observed wait. It charges 30 µs for each participating group, sharing hook costs across adjacent transfers. A dynamic program selects one-step prefetches with a maximum of 512 MiB in modeled staging and a 384 MiB free-memory reserve. It can select nothing. This is a bound on estimated staging bytes. New faults, unrelated allocations and timing variation can change actual resource use. The [Lean lemma](../../VRAMShift/TransferProofs.lean) covers adjacent selected sizes under the accounting model. Exhaustive tests compare the planner against every subset for 2,178 small inputs.

The first short sweep compared temporary casting (12.124 s), an early version of cold scheduling with temporary casts (12.229 s), native (10.736 s) and single-sample reuse (10.055 s) across four warm clips each. Temporary casts alone cost time. For later tests we separated the cold scheduler from the temporary-cast experiment.

The next test generated clips for seeds 191–198. The first clip warmed up the process. We kept the original prompt through seed 195, switched to the [balloon prompt](27-single-app.md#reproduce-and-replay) at 196–197 and switched back at 198. The following totals include all prompt changes in the final column.

| Configuration | Cold first clip | Four more with the same prompt | Seven warm clips including changes |
| --- | ---: | ---: | ---: |
| Native | 10.727 s | 11.312 s | 24.159 s |
| Repeat with temporary casts | 11.971 s | 9.505 s | 22.975 s |
| Repeat with normal casts | 10.601 s | 10.103 s | 22.954 s |
| Measured transfer plan | 10.822 s | 11.128 s | 23.626 s |
| Cold group hints | 10.488 s | 10.682 s | 22.860 s |

The final short comparison reversed the start order, used the balloon prompt throughout and ran seeds 601–607. The long comparison used the original prompt, seeds 301–304, 512×288, 17 frames and eight steps. Both comparisons include cold timings in the archive and exclude the first clip from warm totals.

In the fresh short test, repeat with temporary casts took **14.124 s** for six warm clips versus **16.491 s** natively, a **14.35%** reduction. It won all six cases. Including the cold clip, the totals were 25.863 s and 26.971 s. Over three warm long clips the totals were 33.020 s versus 33.051 s, a difference of just 0.09%. Including startup of the first clip, native finished sooner. Keep native behavior for this longer workload. The decoded hashes for all 82 clips (802 frames including controls) matched their corresponding references.

The recorded first calibration selected 17 groups out of 160 with a modeled overlap of 43.356 ms. The full measured workflow saved 2.21% with the planner. The simpler cold-group schedule won all seven warm cases with prompt changes and saved 5.38% in that one round. Repeat with temporary casts won both repeated short-prompt rounds. Neither comparison establishes improved performance on other models.

## Replay

From the repository root with the matching development CLI on the path, run the following commands. The trace sweep evaluates 264 combinations of staging budget and hook cost. Its estimated overlap is a model output. Only the end-to-end controls above measure actual speed.

```sh
python3 tools/replay_optimizer.py mixed | vramshiftctl tune compare -
python3 tools/replay_optimizer.py repeated > first.json
python3 tools/replay_optimizer.py fresh > second.json
vramshiftctl tune confirm first.json second.json
python3 tools/replay_optimizer.py simulate
```

Other comparison names include `llama`, `short-text`, `decode`, `temporary`, `prompt-change` and `long`. The same-prompt comparison excludes changed prompts by design. Use the full `prompt-change` run to evaluate a workflow with changing inputs.
