# Experiments and reproductions

Start with the [current test report](../qualification.md) for package results. Each experiment below records a particular build, setup and question. Historical commands and filenames can differ from current builds.

| Report | Question |
| --- | --- |
| [55 · Partial parking on Windows](55-return-window.md) | Can keeping some allocations resident reduce both the wait for an answer and time to finish a ComfyUI render? |
| [54 · Windows alpha.5](54-alpha5.md) | Can a local LLM review three source files while ComfyUI renders a 480p video on one GPU? |
| [53 · A Windows code review](53-windows-followup.md) | How quickly can a 30B model answer while a 14B video model is sampling? |
| [52 · Coding while rendering](52-agent-render.md) | When does one local LLM serving four requests leave too little VRAM for ComfyUI? |
| [51 · CUDA graph scheduling](51-pacing.md) | Can a brief pause between graph launches help two busy servers finish sooner? |
| [50 · Immediate requests](50-arrival.md) | Can a returning server share VRAM with a peer that is already busy? |
| [49 · Local agents](49-local-agents.md) | Should parallel tasks share one model server or use several processes? |
| [48 · Concurrent requests](48-fanout.md) | Can both working sets stay resident through small workspace allocations? |
| [47 · Returning clients](47-join.md) | Can the first server return without evicting a compatible peer? |
| [46 · First handoff](46-quiet.md) | When is an idle sample reliable enough to avoid another trip through RAM? |
| [45 · Status checks](45-polling.md) | Can the controller distinguish competing work from two observers polling at once? |
| [44 · Zero verification](44-fills.md) | When does it pay to verify zero regions on the GPU? |
| [43 · Memory pressure](43-pressure.md) | Can the driver report enough physical headroom to size a cache? |
| [42 · Quantized inference](42-affine.md) | Can several dot products share the same weight reads? |
| [41 · Repeated uploads](41-routes.md) | How much do fragmented copies cost during inference? |
| [40 · Long contexts](40-sparse.md) | Can the worker avoid copying unused regions of a large context? |
| [39 · Fixed input](39-fixed-input.md) | Can a single oversize model spend less time uploading weights without changing engine settings? |
| [38 · Automatic sharing](38-automatic.md) | What do solo apps and alternating servers pay for automatic sharing? |
| [37 · Scheduling and memory layouts](37-lanes.md) | Can one app stay resident while others swap, and when can engine settings avoid the swap entirely? |
| [36 · Windows on an 8 GiB laptop](36-windows-laptop.md) | How quickly can Qwen3 answer while ComfyUI renders a Wan video with limited VRAM and 32 GB of RAM? |
| [35 · Frameworks and VRAMShift](35-release.md) | How do engine offload, CPU placement and GPU sharing work together in the published alpha.4 kits? |
| [34 · Workload planning](34-planning.md) | How do CPU placement, memory budgets and overlapping requests interact on an 8 GiB laptop and a 24 GiB desktop? |
| [33 · Concurrent inference and rendering](33-concurrent.md) | When does overlap finish both jobs sooner, and when should the scheduler decline it? |
| [32 · Inference with CPU offload](32-inference-placement.md) | How do worker count and cache placement affect a model that runs partly on the CPU? |
| [31 · Scheduling CPU work during GPU inference](31-inference-scaling.md) | When do CPU placement, expert workers and GPU transfer volume matter? |
| [30 · Real inference with compact allocations](30-inference.md) | Do fewer CUDA mappings improve first-token latency or decode throughput on a 35B model? |
| [29 · Compact CUDA allocations](29-compact.md) | When can many small buffers share a mapping and beat the native allocator? |
| [28 · Single-app optimizer](28-optimizer.md) | When do temporary weights, repeated inputs and selective prefetch help? |
| [27 · Single-app reuse](27-single-app.md) | When can we avoid transferring weights or repeating a calculation? |
| [26 · Predicting the next transfer](26-prefetch.md) | Can inspected or learned block order beat native offloading on a model larger than VRAM? |
| [25 · Coding during a render](25-coding.md) | Can a local LLM generate a 256-token Rust reply in a 26K-token session before the next video step? |
| [24 · Three apps in Performance mode](24-three-performance.md) | How quickly can Glimmer answer while Qwen Image and Wan video are both running? |
| [23 · Windows host extension](23-windows-extension.md) | Can one CUDA allocation exceed the card's physical VRAM and survive a handoff? |
| [22 · Restore or read from RAM](22-host-matvec.md) | When do repeated PyTorch reads outweigh a smaller restore on Windows? |
| [21 · Mixed residency on Windows](21-host-residency.md) | Can an unchanged kernel read and write RAM and VRAM through the same CUDA pointer? |
| [20 · Adaptive residency](20-adaptive.md) | When can two apps safely share a GPU without a handoff? What happens when measured memory runs low? |
| [19 · CUDA Unified Memory](19-unified-memory.md) | Can driver paging shorten Linux handoffs, and can Windows improve full readback within the same pinned memory budget? |
| [18 · Detecting paired changes](18-word-check.md) | Can the GPU detect two changed words without a full readback? |
| [17 · Streaming restores](17-stream.md) | How quickly can the same agent workflow finish with VRAMShift, native coordination or llama-swap? |
| [16 · File-backed snapshots](16-file-backing.md) | Can exact matches in a model file reduce private RAM under pressure? |
| [15 · Incremental saves and overlapping transfers](15-tiles.md) | How much actually changes during a render, and which transfers can we skip? |
| [14 · Transferring fewer bytes](14-adaptive.md) | How do retained mappings, protected backups, host staging and opt-in layer execution work together? |
| [13 · Safe handoffs and partial transfers](13-safe-handoff.md) | What if the GPU needs another CPU submission? How much can we leave in VRAM? |
| [12 · Skipping and compressing transfers](12-snapshot.md) | Which shortcuts improve a verified park and restore cycle? |
| [11 · Basalt cache ownership](11-basalt.md) | What moves and what could stall during generation? |
| [10 · Wan output differences](10-wan-pixels.md) | Why did the same seed produce different pixels under memory pressure? |
| [09 · Three local workloads](09-three-workers.md) | Can Glimmer answer while two ComfyUI jobs keep their original prompt IDs? |
| [08 · Handoff cost](08-handoff-cost.md) | How much sooner does a reply arrive and how much later does the render finish? |
| [07 · Restore performance](07-restore-performance.md) | What changes the cost of restoring 16 GiB? |
| [06 · Image interruption](06-interrupt-image.md) | Can an image job resume at the next step and match the solo result? |
| [05 · Local inference](05-local-inference.md) | Can Glimmer and ComfyUI exchange work through their ordinary endpoints? |
| [04 · Live handoffs](04-live-handoff.md) | How does a running inference process yield GPU memory? |
| [03 · CUDA allocation](03-cuda-allocation.md) | Can three synthetic clients keep stable virtual addresses? |
| [02 · Windows interception](02-windows-interception.md) | Can the launcher intercept supported CUDA calls in a fresh process? |
| [01 · Baseline](01-baseline.md) | Can two processes exchange one mapped GPU allocation? |

[Archived evidence](../../evidence/README.md) · [Verification and proofs](../verification.md)
