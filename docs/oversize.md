# Running a model larger than VRAM

The tuning commands are available in alpha.4. The Python research tools run from source. Start with **one** app and a copy of its configuration. Check the same inputs, precision, outputs and memory headroom before combining two apps.

| What the engine knows | What VRAMShift can use across models |
| --- | --- |
| [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/moe-cache.md) knows which experts a token selects and can fetch missing weights. | Reuse eligible saved data and measure what actually changes between turns. |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/model_management.py) can schedule layer transfers on separate streams and reuse staging buffers. | Group compatible copies on existing streams and wait once per scan batch. |
| [Basalt](https://github.com/FahadAlAlawi/basalt-RTX40) can split model data across memory tiers. | Respect the engine's placement. Move only tracked GPU allocations and leave the engine's own host cache intact. |

CUDA allocation sizes and addresses alone do not reveal the next layer or expert. The general path works on eligible allocations across models. The llama.cpp and Wan experiments below use extra information from those engines.

## Tune CPU offload

The [packaged planner](cli.md#plan-a-shared-launch) supports CPU placement and shared memory budgeting on Windows and Linux. The source launcher below also works with a command outside the catalog.

If your GPU can hold more of the model safely, try that first. When a model depends on CPU compute, distributing the workers across shared L2 caches may improve inference. This is an optional [source launcher](../experiment/cache_layout.py). You can test it with an existing command, independently of VRAMShift's CUDA worker. Leave a running server alone and use an isolated launch.

1. Choose a CPU budget that leaves room for your other work. Using Python with psutil, preview the two selections. The Windows test used eight efficiency cores on a hybrid processor. Replace the count and class to suit the machine.
2. Compare the engine alone using its usual options, then change **only** CPU placement. On an engine with a CPU worker setting, test a second worker count separately. Where a host thread coordinates GPU work, a pool one smaller than the CPU budget is worth testing. Check the effective worker count in the engine log.
3. Keep prompt data, cache size, precision, power policy and per-run CPU allowance fixed. Test both short and long prompts with a warm model. Repeat on fresh prompts in reverse order and compare outputs, first-token latency and total time [before adopting a change](#confirm-an-optimization).

```sh
python experiment/cache_layout.py --core-class efficiency --count 8 --first
python experiment/cache_layout.py --core-class efficiency --count 8
python experiment/cache_layout.py --core-class efficiency --count 8 -- my-engine --my-arguments
```

Replace the command after `--` with the executable and arguments you trust. With no command, the launcher prints JSON and exits. It changes its own CPU affinity before starting the child. Launch normally next time to undo the experiment. A process may subsequently change its own affinity.

Automatic selection considers one hardware thread per physical core, within one NUMA node and the current affinity mask. It needs two or more reported performance classes. The Windows path uses the [CPU set inventory](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-system_cpu_set_information) on a single processor group. The Linux path uses sysfs capacity data when present. If the OS does not distinguish classes, use `--eligible` with an explicit list of equivalent logical CPUs on the same NUMA node. Skip SMT siblings. For example, `--eligible 0-3,8-11 --count 4` selects four from that list. CPU IDs are machine specific.

See [experiment 32](experiments/32-inference-placement.md) for measured results on Windows. The helper is separate from the packaged desktop. The desktop still launches your configured command as usual.

## Compare settings for any model

Use `vramshiftctl tune compare trials.json` on Windows or Linux to decide whether a change is worth keeping. This is an offline comparison. It reads your measurements and never launches a model or edits app settings. Use `-` for standard input. The [example file](../evidence/paired-handoffs.json) contains timings and digests from local GPU runs.

1. Start with the strongest settings you already use. Keep the model, precision, prompts, seeds and output length fixed. If testing an agent workflow, include all the steps the user waits for. Test a single app separately from GPU handoffs.
2. Measure the baseline and each candidate in the same order of cases. Use separate IDs for repetitions. Separate cold starts from warm requests. Alternate which configuration runs first in repeated rounds. Include failures in your notes and discard any candidate that fails a request.
3. Supply one `baseline` object and a `candidates` array of 1–32 objects. Each has a unique `name` and a `trials` array of 3–1,024 rows. Each row contains a unique `case`, integer `elapsed_us` (1 µs to one day) and `output_sha256` (64 hex digits). Names and case IDs allow 1–64 ASCII letters, digits, periods, underscores or hyphens. The file limit is 1 MiB.
4. Hash reproducible results such as the generated token sequence or ordered decoded frames. A prompt hash cannot stand in for an output hash. Keep inputs, endpoint details and keys out of the file. The command trusts the measurements and rejects missing or reordered pairs.

The [Lean policy](../VRAMShift/Transfer.lean) requires matching digests, at least 5% less total time, a win on more than half the cases and no case more than 10% slower. The CLI recommends the fastest qualifying candidate, with ties going to the first listed. If none qualifies it returns the baseline. This is a screening rule. Confirm the winner with new cases before changing defaults. Choose candidates with the same verification guarantees when comparing speed alone.

## Confirm an optimization

Use the alpha.4 CLI with its matching Lean policy. See [experiment 28](experiments/28-optimizer.md) for timings and examples.

1. For a uniform expert model, `vramshiftctl tune sweep startup.log --model model.gguf` previews the native automatic fit and candidate combinations of batch size and placement around the calculated split. Use the actual model and one fresh native fit log. A sweep lists test options. It never opens servers, checks peak memory or edits saved flags. Skip settings that exceed your context or runtime limits. Keep native defaults when no partial split fits.
2. Test one configuration at a time in a disposable instance. Replace conflicting flags instead of appending duplicates. Keep an unrestricted native fit in the comparison. Compare short and long replies separately before combining them. For each candidate keep the same name across rounds only when the configuration is identical.
3. Supply the paired files described above. Optionally include `first_token_us` on **every** trial of both files. If present, the Lean policy also rejects more than 10% extra aggregate time to first token or after the first token. The policy cannot validate the timing collection or identity of the supplied model.
4. Run `vramshiftctl tune confirm first.json second.json` after collecting a new round. Give each repetition its own case ID. The baseline name must agree. The command selects the lowest combined total among candidates that qualified twice. It falls back to the baseline when the intersection is empty. Test with new inputs and the reverse launch order. Unique case labels alone cannot establish independence.

## Inspect a local model

Run `vramshiftctl tune inspect MODEL` with the path to an existing model. This reads the tensor directory locally, with a 64 MiB limit for little-endian GGUF v3 and a 16 MiB JSON limit for safetensors. It returns counts without paths, names, metadata text or weight values. It does not load tensors into CUDA or execute model code.

`longest_indexed_stack` counts contiguous zero-based indices under the same name prefix. It gives a structural hint. To learn execution order, observe the app. On the test machine, Wan and Qwen both returned 40. Only Qwen had a uniform routed expert layout usable by the llama.cpp fitter. A null `uniform_experts` means the reader could not establish that layout. Inspection does not verify file integrity, available VRAM or model compatibility.

See [single-app experiments](experiments/27-single-app.md) for the placement sweep and the effect of skipping repeated projections during a render.

## llama.cpp expert placement

For a single NVIDIA GPU and a mixture-of-experts GGUF with equally sized expert layers, llama.cpp can keep some layers' experts in system RAM and cache individual experts on the GPU. Keeping the remaining layers fully resident reduces transfers during prompt processing. Dense models, split devices and uneven expert layers need a different plan.

1. Check that your llama.cpp build supports `--moe-cache-fit` and `-ncmoe`. Start with the native fitter, without manual placement or cache overrides. Capture just one startup log in a private file. For the comparison below we used `--moe-cache-fit -b 512 -ub 512`.
2. Keep the model, context size, batch sizes, device visibility and launch environment fixed. A managed launch can report a smaller budget than a direct launch.
3. Run `vramshiftctl tune llama startup.log --model model.gguf`. The CLI checks all layers for the same routed tensor roles, shapes, storage types and byte spans. The total routed storage must exactly match the fit report in MiB. Use the same unsplit GGUF that produced the log. Equal sizes alone cannot establish file identity. If you verified the count and uniformity independently, `--layers 40` is the manual alternative for the 40-layer example. The log limit is 1 MiB.
4. If the mode is `partial_expert_cache`, replace the baseline placement flags with the returned `placement_args`. Keep the other options. The native fitter will recalculate the actual cache at launch. With mode `native`, keep the original fit. Test time to first token and **total reply time** on your own prompts. Remove `-ncmoe N` to roll back.

The [Lean policy](../VRAMShift/ExpertFit.lean) chooses the largest fully resident layer count that still leaves room to cache at least half the remaining expert bytes under the equal-size model. If the budget cannot support a partial split, it defers to llama.cpp. The proof applies to this arithmetic using the reported MiB. Driver behavior, actual allocation sizes and latency require measurement. The speedup comes from choosing native flags. You can get the same placement by applying them yourself.

## Wan 2.1 text-to-video

For the separate experiment that discovers block structure without a model-specific cache, see [Predicting the next transfer](experiments/26-prefetch.md).

The [optional ComfyUI node](../integrations/comfyui_vramshift) works inside ComfyUI. Copy the directory as `custom_nodes/comfyui_vramshift` in a disposable setup with the tested ComfyUI version. Restart ComfyUI and insert **VRAMShift · Stage Wan weights** between **Load Diffusion Model** and **ModelSamplingSD3**. Bypass the node to compare. Remove the directory and restart to uninstall.

- The node caches the text keys and values for a single sampling call. It compares the embedded BF16 text byte for byte before reuse. Changes to the text, device or batch invalidate reuse. The cache and comparison copy have a 1 GiB size limit.
- In dynamic VRAM mode it also stages the next block on ComfyUI's transfer streams. It waits before use and releases each block after its compute work is queued. Use at least two offload streams. In static mode ComfyUI handles all transfers.
- Use the original unpatched Wan 2.1 text-to-video model, eager CUDA inference and the BF16 weights. Skip custom attention hooks, LoRAs, compilation, graph capture and concurrent samplers sharing a model. This uses version-specific ComfyUI internals. A node failure should end the job. Check the job history before submitting another request.

## Switching between two oversized models on Windows

**For sharing**, use `--disable-cuda-malloc --disable-dynamic-vram` on the tested ComfyUI build with `PYTORCH_CUDA_ALLOC_CONF=backend:native`. The tested render used `--reserve-vram 2.5`, the default two offload streams and a 20 GiB managed GPU budget. Tune the reserve for your own workflow. Allow extra system RAM for model weights, pinned memory and snapshots.

With the default async allocator the controller reported an unsupported CUDA path. Disabling that allocator alone still left most dynamic allocations held by ComfyUI. Loading the video model first left too little reclaimable memory for llama.cpp to start. In the other launch order only 70–72 MiB of the video process could be parked. The static loader made the memory available to the controller at the cost of slower initial loading. Switching between requests does not establish that mid-render interruption is safe for this pair.

## Windows pilot on 23 December 2026

Local development build based on `d433ab5`, Windows build 26300, RTX 4090 (24,564 MiB), driver 621.47, 128 GiB system RAM. The workload processes ran below normal priority on eight logical CPUs. Both model **files individually** exceeded VRAM. [Sample timings and output digests](../evidence/oversize-4090.json) separate the direct and controller runs.

### Qwen3.5 35B A3B Q6_K

The [GGUF](https://huggingface.co/unsloth/Qwen3.5-35B-A3B-GGUF/blob/bc014a17be43adabd7066b7a86075ff935c6a4e2/Qwen3.5-35B-A3B-Q6_K.gguf) was 26.87 GiB. The local llama-server reported build 13468 with an unknown commit. Its executable SHA-256 was `878a29c04350baa0b5df0d6908173527c234df1002ee368098e1a8497ff10081`.

| Direct launch | Median first token | Median full reply | Sum of 18 reply times |
| --- | ---: | ---: | ---: |
| Native `--moe-cache-fit` | 427 ms | 1,116 ms | 22.69 s |
| Native with `-b 512 -ub 512` | 428 ms | 1,184 ms | 22.44 s |
| Same batch settings with suggested `-ncmoe 19` | 283 ms | 1,042 ms | 18.91 s |

Each row covers three fresh processes, six requests per process, one fixed prompt order and 96 generated tokens per request. The launch orders were batch/native/placement, placement/native/batch and native/batch/placement. Use `-c 8192 -np 1 -fa on --cache-ram 0 -t 4 -tb 4`, then run `python experiment/oversize_probe.py --port PORT` against the disposable loopback server. The [probe](../experiment/oversize_probe.py) sends one six-token warmup, then the same six greedy prompts with prompt caching disabled. It reports wall time from request to first streamed token and to completion. Compare the digest of token IDs and decoded text per prompt. Startup and warmup are excluded.

The plan won 15 of 18 paired completion times against native fitting and all 18 against the batch-matched baseline. All outputs matched. The measured fit reported 25,200 MiB of experts and 19,474 MiB available for cache. Inside VRAMShift with a 20 GiB budget the cache estimate fell to 16,918 MiB. That plan selected 27 layers. A separate one-process-per-configuration comparison inside VRAMShift took 8.04 s for the six batch-matched baseline requests and 7.50 s for placement. A smaller budget can cost more time than the placement saves.

### Wan 2.1 14B BF16

Tested [these weights](https://huggingface.co/Comfy-Org/Wan_2.1_ComfyUI_repackaged/blob/ddc3310a3aea914622253a6ef0f14b114ef62f3d/split_files/diffusion_models/wan2.1_t2v_14B_bf16.safetensors) (26.61 GiB) with ComfyUI 0.49.0, PyTorch 2.11.0+cu128, `--bf16-unet --preview-method none`. Use the [Wan graph](../workflows/wan.json) with that BF16 UNet, default weight dtype, the original UMT5 encoder and VAE, and vary the seed each time. With the optional node, route the model from node 1 through it to node 2. Timings run from submitting the graph to completed job history, polled every 80 ms. Compare every decoded RGBA frame at the requested dimensions. For each clip the digest is SHA-256 of Python's default JSON encoding of the ordered list of frame SHA-256 hex digests.

| Direct launch, dynamic loading | 320×192, nine frames, five steps | 512×288, 17 frames, eight steps |
| --- | ---: | ---: |
| Default two streams | 2.81 s | 11.35 s |
| Four streams (`--async-offload 4`) | 2.71 s | **10.96 s** |
| Two streams and VRAMShift node | **2.62 s** | 11.16 s |

These are median warm times. We excluded the first clip in each fresh process. The short test used seeds 191–195, first the node, default and four streams, then default and the node. That gives eight warm samples each for the node and default and four for four streams. The longer test used seeds 301–303, default, node, then four streams, giving two warm samples per configuration. Every corresponding frame matched. The node helped most on the short test. The longer result favors native four-stream offloading and needs more samples.

### Two oversized models sharing the 4090

The two shared-process checks used static loading and three 320×192, nine-frame, five-step generations each. Both launch orders preserved the two process IDs and all frame digests. In each case Qwen answered a six-token request between clips. ComfyUI parked 17,074 MiB and llama.cpp parked up to 19,392 MiB. Initial generation took 48.90 s with ComfyUI first and 63.87 s with Qwen first. Subsequent jobs including the return to ComfyUI took 7.68–8.13 s. The three replies requiring restoration took 3.77–4.39 s. The fourth reply immediately followed Qwen startup and is excluded from that range.

In the data file each Qwen pair is `[first token ms, total ms]`. The Wan arrays include the cold clip first. `renderfirst` and `llmfirst` refer to the static-loader sharing runs. `firstq` is the earlier dynamic-loader experiment that left most memory resident. The earlier ComfyUI-first dynamic launch failed before a second clip could run and is excluded from timings.

## Comparing transfer settings

The model-independent experiment changes **how buffered transfers are submitted**. It needs no layer names, prompt access, model parser or ComfyUI extension.

On a single Windows GPU, append `,batch` to a [compatible transfer setting](cli.md#optional-windows-transfers) on the two app rows and restart them when idle. Remove the option to roll back. The scanner collects multiple allocations before synchronizing. Pinned transfers can combine up to eight adjacent 2 MiB tiles inside one allocation. The operation stops at a fill boundary or a tile that needs different handling. Staged copies and CPU readback stay inside the original buffer sizes. This changes neither the GPU budget nor the verification mode.

The [paired measurements](../evidence/paired-handoffs.json) use the same oversized Qwen and Wan files as above. Each configuration starts fresh. A first clip warms the video model, then the first request starts the LLM side of the workload. The measured sequence starts after the second clip. It alternates a six-token reply with a nine-frame, five-step 320×192 generation at seeds 193, 194 and 195. Each reply used greedy decoding, a fixed prompt and no prompt cache. All comparisons use the token IDs and text or all nine decoded frames. The totals sum the six request times, excluding startup and harness work. Each row has three measured cycles from a single session.

| Transfer configuration | Median reply | Median clip | Three cycles |
| --- | ---: | ---: | ---: |
| Default | 3.780 s | 8.095 s | 35.600 s |
| Conservative | 3.131 s | 7.416 s | 31.669 s |
| Conservative with batching | 3.222 s | 7.386 s | 31.805 s |
| Performance | 1.266 s | 5.670 s | 20.983 s |
| Performance with batching | 1.219 s | 5.582 s | 20.638 s |
| Performance with four ComfyUI streams | 1.278 s | 5.499 s | 20.413 s |
| Performance with four streams and batching, first run | 1.262 s | 5.354 s | 20.159 s |
| Performance with four streams and batching, repeat | 1.261 s | 5.261 s | 20.080 s |

With ComfyUI's `--async-offload 4`, batching cut total time by 1.2% and 1.6% compared with four streams alone. The best run was 4.3% faster than the original two-stream Performance baseline. Both packaged CLIs kept the baseline under the 5% rule. Batching stays opt-in. The results measure alternating requests between two running apps. They cannot predict standalone generation speed or mid-render latency.

Conservative uses `zero,split,overlap,stream`. Performance adds `delta,gpu-check` for fingerprint-based reuse and verification. Compare within the same mode to isolate batching. The evidence also includes three experiments left out of the implementation. These tested scan batching alone, GPU comparison against pinned RAM and growing transfer windows. None showed a convincing end-to-end advantage. All timings are from development builds on the same 4090.

Across the 11 sessions we checked all 44 replies and all 495 decoded frames against the reference digests, including startup and warm-up. The file contains the six timed requests per session. The last two sessions used the packaged build, first without batching and then with it. The first four-stream batched run used the development worker before the option was exposed in the CLI.
