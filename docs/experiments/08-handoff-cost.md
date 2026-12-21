# Experiment 08 · When does interruption save time?

**Status** · Windows pilot on one RTX 4090. One matched set per reported order. No group qualifies for a timing claim yet. The question is how early the user gets a correct answer and how much later the render finishes.

## Measured Windows handoffs

All times are seconds. First-token time starts at the end of step 2, including time spent waiting to send the deferred request. Render time starts at ComfyUI's execution-start event. All modes used fresh processes. The numbers are individual trials.

| Graph and startup order | Solo render | Managed alone | Deferred render | Interrupted render | Deferred first token | Interrupted first token |
|---|---:|---:|---:|---:|---:|---:|
| [Qwen Image, 16K, LLM first](../../evidence/windows/qwen-16k) | 12.657 | 13.031 | 16.016 | 26.656 | 7.797 | 5.500 |
| Qwen Image, 16K, image first | 12.703 | 12.859 | 15.547 | 25.531 | 7.625 | 5.312 |
| [Qwen Image, 131K, LLM first](../../evidence/windows/qwen-131k) | 13.219 | 13.422 | 15.921 | 26.265 | 8.031 | 5.937 |
| Qwen Image, 131K, image first | 12.938 | 12.750 | 15.531 | 27.922 | 8.359 | 6.938 |
| [Wan 33 frames, 16K, LLM first](../../evidence/wan-4090) | 159.969 | 164.531 | 166.610 | 177.594 | 144.047 | 7.422 |

The short graph saved 1.421–2.313 seconds of waiting and added 9.984–12.391 seconds to the render. The longer graph saved 136.625 seconds of waiting for 10.984 seconds of extra render time. Only the Qwen graph matched the unrestricted solo control. Restores included full readback. Neither timing nor pixel equivalence can be assumed for other graphs.

The [131K LLM-only controls](../../evidence/windows/qwen-131k/controls.json) used the same Glimmer build with and without interception. Both answers and all four paired answers had identical text digests and 24 generated tokens. The controls measured 47.13 and 47.42 decoded tokens per second, respectively for standalone and managed, in a single short completion. They do not establish a throughput difference. All six completions reused 65,538 of 65,548 prompt tokens. This exercises a long prompt in a 131,072-token context, without filling the context.

**Wan failed the four-way pixel test.** Interrupted, deferred and managed-alone runs produced the same decoded RGBA digest. The unrestricted solo run differed at 12,874,714 of 13,178,880 pixel positions across the 33 frames. A [separate control](../../evidence/wan-pressure-4090) used uninstrumented ComfyUI with 3,328 MiB held by another process. It took 164.235 seconds and matched all managed frames. This isolates available VRAM as a sufficient change to reproduce the difference on this system. ComfyUI can vary batching based on free memory. The exact operation responsible was not traced. The strict comparator still rejects the original set.

A separate [131K video interruption](../../evidence/wan-131k-4090) started ComfyUI first with the 95d7e1e package's policy and CUDA DLL. The render finished in 177.765 seconds. The first token arrived after 7.609 seconds, with 65,538 prompt tokens reused. The output matched all 33 managed frames and the LLM-only answer. This was a single interruption with no matching deferred trial. It establishes continuity in the reverse order and cannot measure speedup.

The 16K image run used the first implementation of private VMM tracking. The video run used the subsequent generated eligibility table. Both are development builds. Each archive records the actual DLL, policy, workflow and model digests. More recent work added support for leaving live handles in place. Never pool measurements across these revisions.

## What failed during development

The [failure log](../../evidence/windows-development-failures.json) identifies the development DLLs that triggered each refusal or timeout. The archived tests contain generated workload identifiers and counters. Source machine paths, application logs, credentials and rendered media stay local.

- A 20 GiB request missed the observed Windows headroom by 122 MiB. The controller now briefly retries a capacity deficit while servicing other workers. It still refuses an oversized request. The paired pilot uses 19 GiB per process and 32 MiB of pinned staging. The launcher retains its configured budgets.
- The original blanket hold on `cuMemCreate` prevented this llama.cpp build from ever yielding. A whole local device mapping can now move after its handle has been released and local read/write access is established. Incomplete mappings block parking. Live, fully mapped handles stay backed, and their bytes remain charged to the owning process. RAM allocated on a CPU NUMA node stays in place.
- [Basalt Qwen](../../evidence/basalt-qwen-4090.json) kept most of its GPU memory behind live handles. It released only 3.45 GiB of GPU backing and verified 3,442,543,100 saved bytes. A small peer worked. A full second model may have insufficient room.
- The [52 GiB DeepSeek configuration](../../evidence/basalt-deepseek-refused-4090.json) answered but hit the host commit check when adding a second worker. With a [24 GiB test cache](../../evidence/basalt-deepseek-4090.json), DeepSeek verified 15,070,503,212 saved bytes. Both successful Basalt tests set thinking off, checked a fixed one-word answer before and after a handoff, and verified the second worker's 8 MiB payload. No application configuration file was changed.

In a separate [DeepSeek and ComfyUI trial](../../evidence/basalt-deepseek-comfy-4090.json), DeepSeek completed the same request in 6.422 seconds between sampler steps 2 and 3. The original job resumed with a matching image and an empty pending queue. The broker verified 47,541,233,244 bytes across three restores. The test used the 24 GiB RAM cache, a 19 GiB DeepSeek GPU budget and an automatic 20,063 MiB ComfyUI budget. The API response was non-streaming, so the 6.422 seconds measure full response time.

## Three levels of evidence

| Check | What it establishes | What remains |
|---|---|---|
| [Recorded 16K trial](../../evidence/interruption-4090.json) | The original ComfyUI job continued from step 2 to step 3 and produced the same decoded pixels. Open the [interactive timeline](../trace.html) locally. | The trace predates the current transfer pipeline. It has no deferred-request control. |
| [Windows kit](../../experiment/kit.py) and [Linux kit](../linux.md) | Known bytes in disposable CUDA workers survive switching. Windows tests alternate legacy and per-thread reads. Linux tests a separate fixed arena. | Neither uses real model weights. WSL2 and native Linux are distinct platforms. |
| [Paired pilot](../../experiment/pilot.py) | Compares a single graph, seed, model build and context across four modes. A second completion checks the resumed server. | Run on dedicated hardware, review every failure and repeat on a smaller card with fitting workloads. |

The [packaged controller test](../../evidence/tray-131k-4090.json) used the tray's row commands with a temporary catalog. Glimmer reported a 131,072-token context and reused 65,538 of 65,548 prompt tokens. Stopping a busy renderer was refused. After it finished, stopping its row left Glimmer able to answer another prompt. This exercised real servers through the controller. The tray's graphical controls have separate tests.

## Hardware observations on 20 December 2026

**Revision 80bd541** ran on an RTX 4090 with driver 621.47. Both reports came from freshly extracted kits on one physical machine. These workloads use different scheduling protocols and payloads. The elapsed times cannot rank operating systems.

| Fixture | Switches | Fully checked restores or checkpoints | Bytes checked | Elapsed |
|---|---:|---:|---:|---:|
| [Windows live](../../evidence/windows-4090.json) | 1,001 | 1,000 | 8,388,608,000 | 265.75 s |
| [WSL2 Linux arena](../../evidence/wsl2-4090.json) | 1,004 | 1,002 | 8,405,385,216 | 7.783 s |

The Windows run used 500 rounds, with zero pressure retries and a maximum observed demand-to-grant time of 266 ms. Sampled combined worker and supervisor RSS after the first round ranged from 439,488,512 to 439,902,208 bytes. Sampled handle counts finished at 987, down from 1,008 after warmup. These measurements cover about four minutes. The WSL2 run used 334 rounds with three contexts and a kernel checking multiple buffers.

### Unsafe-operation checks

The [guard fixture](../../experiment/guard_smoke.py) exercises ten Windows cases. Each worker writes a sentinel, tries to park, survives a deliberate Lean policy restart, refuses a second owner and checks the sentinel. The [fault fixture](../../experiment/fault_smoke.py) checks capacity refusal, a simulated allocation failure after a partial restore and real worker exit at each of five command boundaries. These are boundary tests, without killing a driver operation mid-copy.

| Observed operation | Tested behavior |
|---|---|
| Legacy stream capture | Park refused while capture was active. One allocation was parked and verified after capture ended. |
| Stream-ordered allocation, CUDA managed memory, host callback, aliased mapping | Each operation kept the worker resident. Another worker can remain blocked until this worker exits. |
| Unmapped or partially assembled VMM | Wait for release or a complete mapping. Test both handle release orders. |
| Contiguous VMM pool, live VMM handle | Verify data and allocation charges. A live handle can be used again after the round trip. |
| Second context | A second-context allocation returned CUDA error 801. The original context stayed resident and readable. An app may treat the failed allocation as fatal. |

An abrupt supervisor exit closed both disposable workers. Their work was lost. ABI coverage remains partial. Further tests are needed for arbitrary child processes, graph operations and GPU resets.

## Inputs

- [Qwen Image 2.1](../../workflows/qwen.json) uses 640 × 512, eight steps and seed 42. The [input manifest](../../workflows/qwen-models.json) lists each remote revision, size and digest. The graph's output prefix is isolated.
- [Wan 2.1 T2V 14B](../../workflows/wan.json) uses 832 × 480, 33 frames, 20 steps and seed 42. The [model manifest](../../workflows/wan-models.json) pins three files. On Windows, opt in with `py -3.12 workflows/fetch.py "$env:LOCALAPPDATA\VRAMShift-Dev\models"`. Allow 19.82 GiB for these weights. Resume by repeating the command. Inspect partial files after a digest error.
- The Windows pilot uses the same Glimmer server, 30B model, vision projection and adapter as [the original trial](06-interrupt-image.md). It records hashes of the actual server, DLLs, policy and weights. A 131,072-token configuration warms a repeated prefix, then requires evidence of at least 60,000 prompt tokens and 50,000 reused tokens.

The API graphs can be inspected independently. The pilot currently expects a local llama.cpp installation and a pinned ComfyUI environment as described in [inference.py](../../experiment/inference.py). It uses no separate generation project or external prompt generator. The app tray and the small hardware kits do not require these installations.

## Run the Windows pilot

Set the following process environment variables for the developer harness. These paths stay outside the repository. Ordinary desktop and CLI users configure their own applications instead.

| Variable | Directory or file |
| --- | --- |
| VRAMSHIFT_LLM_ROOT | Directory containing runtime and models as laid out in [the fixture](../../tray/default-apps.json). Basalt also needs the matching external tools/local_basalt.py module. |
| VRAMSHIFT_COMFY_ROOT | Directory containing ComfyUI, source-revision.txt and the .venv Python environment. |
| VRAMSHIFT_GLIMMER_HOME | For the original Codex fixture only, the directory holding local.key and codex/glimmer.json. The packaged test creates its own temporary key. |
| VRAMSHIFT_TORCH_PYTHON | Optional Python executable for the tensor worker. Defaults to the image environment. |
| VRAMSHIFT_WAN_MODELS | Optional alternative to the downloaded Wan model directory above. |

Build the controller and CUDA tool, then run from the development checkout. These commands only check inputs unless you supply `--execute`. Allow time for full-file hashing. Use a dedicated idle GPU for execution. Each trial starts fresh processes on private loopback ports. It never stops a pre-existing server.

```powershell
$python = "$env:VRAMSHIFT_COMFY_ROOT\.venv\Scripts\python.exe"
$lean = "$env:LOCALAPPDATA\VRAMShift-Dev\package-native\.lake\build\bin\vramshift-policy.exe"
& $python -B experiment\pilot.py --lean $lean --workload qwen
& $python -B experiment\pilot.py --lean $lean --workload wan --context 131072
```

For CPU discovery of the local graph nodes and model names, append `--cpu-check`. This starts an isolated ComfyUI without submitting a job. For a first paired execution, append `--execute`. For the pilot, use `--execute --repeat 10` for each context and graph. Each repeat covers both startup orders. All four modes start cold rendering processes. The two request modes warm the LLM identically. Alternate mode order between repeats. Keep private logs and images in the ignored build directory.

Use `--llm-controls` with `--execute` to compare both answers to the same prompt on a standalone LLM and a managed LLM with no renderer. The following commands start real workloads one at a time on a free test GPU. Basalt uses loopback port 8090. No server is attached or replaced.

```powershell
& $python -B experiment\pilot.py --lean $lean --workload qwen --context 131072 --execute --llm-controls --modes interrupt deferred solo managed --orders image-llm llm-image
& $python -B experiment\pilot.py --lean $lean --workload wan --context 16384 --execute --orders llm-image --modes interrupt deferred solo managed
& $python -B experiment\pilot.py --lean $lean --workload wan --context 16384 --execute --orders llm-image --modes solo --solo-hold-mib 3328
& $python -B experiment\pilot.py --lean $lean --workload wan --context 131072 --execute --orders image-llm --modes interrupt
& $python -B experiment\basalt_check.py --lean $lean --alias unbound
& $python -B experiment\basalt_check.py --lean $lean --alias deepseek --resident-gib 24
& $python -B experiment\basalt_check.py --lean $lean --alias deepseek --resident-gib 24 --qwen-render
```

| Mode | What runs |
|---|---|
| Solo | ComfyUI alone without interception |
| Managed | ComfyUI alone under the broker |
| Deferred | Both apps, request arrival at step 2 and dispatch after the render |
| Interrupt | Both apps, request sent at step 2 |

Run `python experiment/qualification.py path/to/observations.jsonl` to recompute medians. The comparator rejects mismatches in group identity, steps, process continuity, decoded frames, response digest, progress or restore observations. `python tools/evaluate.py --os windows` additionally checks the archived manifests, compares available LLM-only controls and replays each reported handoff. It lists the failed Wan comparison separately. A passing timing group needs ten complete pairs, less than 5% median solo overhead and positive median first-token savings. Never pool short and long runs, devices, orders or contexts. Broader LLM throughput measurements, exact token-ID comparisons and native offload comparisons remain open.

## Release gates

A green CI check is a development build. Before a private beta, require real-model results, the Windows 24 GiB and 12 or 16 GiB physical tests, live cancellation and recovery tests, and a 24-hour run with at least 1,000 handoffs and stable memory and handles. A burst of synthetic handoffs cannot substitute for the duration test. Publish no p95 until 100 comparable observations exist. Preserve redacted failure reports. Check the full [release checklist](../release.md).
