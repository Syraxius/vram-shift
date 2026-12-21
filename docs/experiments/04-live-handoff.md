# Experiment 04 — Live Windows inference handoffs

19 December 2026 · Windows x64 · RTX 4090 · NVIDIA 621.47 · Linux Lean broker under WSL2

**Result** — Two fresh inference processes took turns using a logical 96 MiB limit for mapped allocations. Their simultaneous demand for those mappings was 116 MiB. Both processes stayed alive and produced the same outputs as their direct baselines after the broker transferred ownership in both directions.

This is a controlled experiment. The total GPU memory consumed by contexts, modules, internal pools and workspaces was outside that 96 MiB limit. The experiment did not deliberately exhaust physical VRAM.

## What ran

- A second, unmodified copy of the installed Glimmer build of `llama-server.exe` (`glimmer-b4db4eb`) loaded the [Stories15M Q8_0 test model](https://huggingface.co/ggml-org/models/blob/main/tinyllamas/stories15M-q8_0.gguf) at a loopback-only endpoint. The harness compares exact token IDs, text and token counts from 24-token requests using deterministic sampling and repeated prompt prefixes. This tests that server binary with a small model. Muse Glimmer 30B and its adapter stayed outside the experiment.
- A separate process used ComfyUI Portable's Python and PyTorch, a [small seeded neural network](../../experiment/live_client.py), CUDA Graph capture and replay, and ComfyUI's own `common_upscale` function on image and video-shaped tensors. The harness checks hashes against an unmanaged run, verifies the first layer's address and compares memory reports. No full diffusion workflow, custom node, ComfyUI server or Basalt engine was exercised.
- [The harness](../../experiment/live.py) uses the programs' normal interfaces. Application traffic travels directly to each program. Only the new test children inherit two anonymous control pipes and the CUDA test tool. The existing server and tray process were left running.

## How a handoff works

1. [The native tool](../../experiment/live_windows.c) gates selected launches, copies, fills, allocations and frees before submission. It reserves a stable virtual address per tracked allocation, maps physical backing in the driver's allocation granularity and reserves host snapshot space. Intercepted device memory queries report 96 MiB minus the client's own rounded charges.
2. A covered call from a parked worker generates a demand signal and waits. [The broker](../../experiment/residency.py) asks the compiled Lean program to select a pending class. An LLM request can interrupt an image worker. A lower-priority request waits for 250 ms of observed inactivity by the higher class. The threshold is a heuristic and does not indicate the end of a client request.
3. The worker closes its submission gate, waits for admitted host calls to return, pushes the CUDA context on the control thread and synchronizes it. This can run while the application is idle. It does not interrupt an executing kernel.
4. Acknowledgements move [the Lean protocol](../../VRAMShift/Residency.lean) through draining, copying and unmapping. The worker copies all tracked live bytes to RAM before removing mappings. Each unmap is followed by a CUDA allocation-handle probe. The broker releases ownership only after the parked report.
5. The next holder maps backing at the original addresses and uploads its snapshots. The qualification build reads back every requested byte and compares it with the snapshot before the broker opens the gate. Full readback is intentionally expensive.
6. On recoverable allocation pressure during restoration, the worker unmaps the partially restored set and keeps the complete host snapshot. The broker retries the same grant for a bounded interval. A simulated shortage on the second block exercised this path for both workers in the image-first run. Other fatal failures can still terminate the test worker.

## Measurements

| 32-round run | Grants | Successful restores | Bytes read back and compared | Simulated restore failures recovered |
|---|---:|---:|---:|---:|
| LLM first | 68 | 66 | 3,675,572,736 | 0 |
| PyTorch first | 69 | 67 | 3,755,396,608 | 2 |
| Total | 137 | 133 | 7,430,969,344 | 2 |

The LLM had seven tracked allocations using 36 MiB of backing, with 31,557,120 requested bytes. PyTorch had ten using 80 MiB, with 79,823,872 requested bytes. The difference comes from mapping granularity. These counts measure mapped ranges. They do not measure the Windows driver's residency outside those ranges.

Both runs checked the parked LLM's HTTP health endpoint. Both also started a 2,048-step PyTorch request, waited for active GPU submissions, issued an LLM request and confirmed the first request remained outstanding when the LLM acquired the slot. The interrupted computation resumed automatically and matched its uninterrupted output. Graph launch counters increased in both processes. No throughput or request latency guarantee follows from these checks.

## Reproduce

On this PC open **VRAMShift Swap Check** from Windows Start. Choose the startup order and optional simulated memory pressure, then click **Run check**. This runs three pairs plus the priority interruption and uses the installed test artifacts. The [window](../../experiment/SwapCheck.pyw) is independent of ordinary tray launches. It requires the WSL project at its current location.

For a developer rebuild from Ubuntu on WSL2, use the local Windows runtime locations defined in [live.py](../../experiment/live.py). The [build helper](../../experiment/live-check.sh) obtains the small GGUF if needed and verifies SHA-256 `2eda49203f2f044f3dddf29a7dd7cc861ef5a0340f518a19613d73ba6d9c06b6`.

```sh
./check.sh --live --rounds 32
./check.sh --live --rounds 32 --image-first --test-pressure
```

The harness checks GPU 0 for at least 1,500 MiB free and at most 20% utilization before the baselines and the paired run. This is a point-in-time check. It reserves no memory and does not prevent background performance impact.

## Remaining limits

Lean proves the state transitions, eligibility and grant checks under truthful reports. Native call coverage, asynchronous dependencies, copy integrity, control-thread behavior and reports remain empirical. The live path uses separate CUDA virtual memory mappings and native accounting. The earlier fixed-arena allocator proofs do not establish correctness of that code.

This test covers selected versioned driver entry points, one GPU and one context per client. It does not establish safe arbitrary graph capture during suspension, per-thread default streams, imported allocations, multiple contexts, direct application-managed virtual memory, stream-ordered pools, child workers or arbitrary CUDA extensions. A disconnected controller or unrecoverable CUDA error can still terminate these lab processes. The daemon lifecycle, crash recovery, model-scale memory admission, whole-device capacity presentation, host and SSD accounting and real application qualification remain open. Keep normal presets on the guarded launcher.
