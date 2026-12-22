# Experiments and reproductions

Start with the [current test report](../qualification.md) for package results. Each experiment below records a particular build, setup and question. Historical commands and filenames can differ from current builds.

| Report | Question |
| --- | --- |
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
