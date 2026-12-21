# Experiments and reproductions

Start with the [current test report](../qualification.md) for package results. Each experiment below records a particular build, setup and question. Historical commands and filenames can differ from current builds.

| Report | Question |
| --- | --- |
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
