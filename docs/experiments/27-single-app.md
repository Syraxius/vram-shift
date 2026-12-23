# Experiment 27 · Single-app reuse

A prefetch can hide part of a transfer. Can we avoid the transfer altogether? We tested two ways to do that on a single Windows RTX 4090, one process at a time. Both model files exceed 24 GiB. The [models, builds and machine](../oversize.md#windows-pilot-on-23-december-2026) are the same as the earlier pilot. These are direct app runs with an offline placement suggestion or an isolated ComfyUI test node. Neither requires GPU sharing.

[Measurements](../../evidence/solo-4090.json) · [Replay](../../tools/replay_solo.py) · [Header reader](../../runtime/src/inspection.rs) · [Projection cache](../../experiment/vramshift_prefetch/reuse.py)

## Expert placement in llama.cpp

An expert model routes each token to a subset of the available weights. [Basalt](https://github.com/FahadAlAlawi/basalt-RTX40) can keep experts in system memory and [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/moe-cache.md) can cache the experts a request needs. The engine knows the actual routing decisions. Repeated transfers to a staging buffer can carry different weights.

We used [model inspection](../oversize.md#inspect-a-local-model) to identify a uniform layout without a model allowlist. The Qwen3.5 35B A3B Q6_K directory contained 733 tensors. It reported 40 layers, 256 experts per layer and 8 active experts per token. Its 25,200 MiB of routed weights agreed with the startup log. The native fit reported 19,474 MiB of cache capacity. The [placement policy](../../VRAMShift/ExpertFit.lean) left 19 expert layers on the host and 21 fully resident. llama.cpp manages the cache for the host layers throughout generation.

The first sweep used one new server per candidate, with identical batch settings. Each row sums six 96-token replies after warmup. We repeated the suggested split and the baseline in reverse order, then tried six new prompts. The first sweep and the reverse round both used the original prompts.

| Host placement | First sweep | Reverse order | New prompts |
| --- | ---: | ---: | ---: |
| Native fit | 7.506 s | 7.513 s | 6.868 s |
| 19 layers | 6.326 s | 6.337 s | 5.745 s |
| 14 layers | 6.443 s | | |
| 12 layers | 6.832 s | | |
| 16 layers | 6.431 s | | |
| 11 layers | 7.393 s | | |
| 23 layers | 6.434 s | | |

The suggested placement saved **15.7%** in the matched original rounds and **16.4%** on new inputs. It won all twelve original pairs and five of the six fresh pairs. One 1,171-token input accounted for 839 ms of the 1,124 ms saved on new prompts. The slowest regression took an extra 42 ms. All token and text hashes matched. The benefit comes from the native flags. Reading the header removes the need to count layers manually. It cannot predict which experts a future token will use.

## Reusing shared inputs in ComfyUI

The Wan 2.1 14B BF16 file had 1,095 tensors and a 40-block naming pattern. The experiment discovers the live stack independently of the header. It looks for an input tensor shared across different groups of linear layers. It saves a private input snapshot and a bounded set of outputs for the current sampler invocation only. On a hit it returns a copy and avoids invoking the layer. On a miss the original layer runs, including its normal weight fetch.

The pilot allowed 512 MiB and reused 50 outputs per later step. Its eight warm short clips took 22.806 s versus 22.949 s natively. Rechecking input bytes on every use took 11.280 s against 11.135 s for the first four native clips. The three longer pilot clips took 33.415 s versus 34.397 s natively. These small differences led us to test a larger limit and explicitly combine the cache with [child-group prefetch](26-prefetch.md).

The 896 MiB limit admitted 78 outputs and the shared input in 790 MiB on this workload. The combined scheduler excludes cached projections from speculative transfers. A changed input can still request the original weights on demand. The table sums submission-to-completion time and excludes the first clip of each fresh process.

| Mode | Four short | Four in reverse order | Three longer | Six new short |
| --- | ---: | ---: | ---: | ---: |
| Native, four streams | 10.991 s | 10.945 s | 33.352 s | 16.529 s |
| Reuse, native streams | 10.310 s | 11.892 s | 33.035 s | 15.346 s |
| Reuse and child prefetch | 10.531 s | 10.540 s | 35.472 s | 15.484 s |

Combining reuse with prefetch saved **3.94%** across the two original short rounds and **6.32%** on fresh short clips. It took **6.36% more time** on the longer workload. Reuse alone saved **7.16%** on fresh clips and **0.95%** on longer ones, but took **1.22% more time** across the original short rounds. The ordered hashes matched across all 96 clips, including 1,024 decoded frames. Local build work overlapped part of the initial short comparison. All samples remain in the table, including slow cases. The fresh prompts and seeds ran after packaging finished. Keep the native default until a configuration wins on the intended workflow.

## Conditions for reuse

The [Lean model](../../VRAMShift/TransferProofs.lean) proves that a lookup returns the same value as recomputation given a deterministic function, valid stored results and a sound check of the entire key. Retaining any subset of those entries preserves validity. This proof does not establish those assumptions for Python, PyTorch or CUDA.

The prototype assumes frozen weights, deterministic plain linear operations and a single eager sampler. It checks input shape, dtype, device and exact bytes. In versioned mode it can reuse a successful comparison for the same tensor and PyTorch mutation version within one forward. Inference tensors without a version require a new comparison. Weight replacement, a known version change or a detected patch bypasses reuse. Writes that bypass version tracking, concurrent modifications, custom kernels with side effects and changes to numeric modes are outside this experiment. The limits cover retained tensor bytes. Allow extra room for activations, returned copies and the allocator.

## Reproduce and replay

- Follow the [llama.cpp method](../oversize.md#qwen35-35b-a3b-q6_k) with `--moe-cache-fit -ub 512 -b 512`. Add `-ncmoe N` only for explicit placements. The second prompt suite uses `python experiment/oversize_probe.py --port PORT --validation`. Compare the SHA-256 of tokens and decoded text for every request.
- Follow the [isolated ComfyUI procedure](26-prefetch.md#reproduce-the-experiment). For the pilot select `reuse` or `reuse-check`. For the larger cache select `reuse-wide` or `child-reuse`. Use native ComfyUI without any custom nodes for the control. The fresh short suite uses seeds 601–607 and the positive prompt “A cobalt blue hot air balloon floats above a snowy alpine lake at dawn. The camera holds steady.” Compare hashes of all decoded frames, including cold clips. Restart the test process without the node to remove it.
- To replay the timings offline from a development checkout, pipe the JSON into the matching CLI. Use `sweep`, `placement`, `fresh-text`, `pilot`, `pilot-long`, `short`, `long` or `fresh-video`. The [screening policy](../oversize.md#compare-settings-for-any-model) checks output agreement and per-case regressions as well as total time.

```sh
python3 tools/replay_solo.py placement | vramshiftctl tune compare -
python3 tools/replay_solo.py fresh-video | vramshiftctl tune compare -
```
