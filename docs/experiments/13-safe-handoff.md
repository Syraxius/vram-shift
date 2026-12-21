# Experiment 13 · When can an application give up the GPU?

A [Basalt graph](11-basalt.md#what-could-stall-or-fail) can wait for a flag from the CPU. The CPU may need to submit more GPU work before it can set the flag. Blocking that submission and waiting for all streams to finish could leave both sides waiting.

## Windows handoff

1. A priority decision requests a pause. If a tracked call, capture or mapping update is in progress, the worker replies `busy` and the app keeps its turn.
2. The worker releases the admission lock and records a [context event](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CTX.html) covering outstanding work across streams. New capture starts are serialized with recording to avoid invalidating a capture. The worker [queries completion](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__EVENT.html). For a fresh event it polls with a 64 ms budget. A new submission can yield once with an 80 ms timeout, then enter if the gate is still open. The worker wakes waiting threads early on a failed attempt. Further retries with an unchanged count only query the pending event once. OS and driver delays can extend these scheduling budgets.
3. Under the submission lock the worker checks that **no call entered since the recorded count**, even a read that already returned. It checks the mapping and capture conditions again. Only then can it close the gate and save eligible allocations. Each retry with new work needs a fresh event. A missing context-event API, unsupported operation or failed probe keeps the worker resident.
4. The existing save, unmap, remap and full byte verification still apply. A failed restore under memory pressure rolls back before the next attempt. The controller grants access only after verification.

The [Lean proof](../../VRAMShift/Desktop.lean) assumes that the event covers the recorded submissions and that the admission counter and checks are accurate. The [native tests](../../tests/safe_point_stub.c) exercise races, pending events and failures in the [worker code](../../experiment/safe_point.h). This change also tracks cooperative launches, 2D fills and capture into an existing graph on supported drivers.

Continuous submissions may delay a turn indefinitely. Driver calls can themselves stall. Application watchdogs and CUDA operations outside the intercepted set remain limitations. This test establishes neither full Basalt compatibility during decoding nor a Linux preemption result.

## Results on an RTX 4090

The [Windows fixture](../../experiment/guard_smoke.py) launches a CUDA graph on a nonblocking stream. One thread waits on a CPU flag for at most 500 ms. The broker must refuse the first pause, keep the same owner and allow a 2D fill to be submitted **before** the CPU sets the flag. We also issue a cooperative launch, check the submission counter, then park, restore and read the fill back. This passed, as did capture into an existing graph and the live-handle tests. The packaged Rust hardware check reported seven switches and six verified restores.

We also asked Muse Glimmer to answer between Qwen Image sampler steps 2 and 3 in ComfyUI. All four [traces](../../evidence/windows-safe-handoff-4090.jsonl) preserve the original timing criterion. Each row is **one run**. The two short probes found safe handoffs too late. We included these failures so that a successful render alone cannot pass the test.

| Fresh event polling budget | Launch order | Last step before reply | Result |
| --- | --- | ---: | --- |
| Single query | LLM first | 4 | Missed window |
| 8 ms | LLM first | 5 | Missed window |
| 64 ms | LLM first | 2 | First token 4.703 s, complete 5.156 s |
| 64 ms | ComfyUI first | 2 | First token 4.688 s, complete 5.141 s |

The final two runs kept both processes and the same ComfyUI prompt through all eight steps and a follow-up LLM request. Their output pixels matched 16 archived solo renders. Reply and token hashes matched 16 archived deferred runs from the separate ongoing matrix at the time of testing. These references establish output consistency for this input. The new worker is outside that matrix. The traces replace local process and prompt IDs with consistent aliases per run.

## How much memory needs to move?

VRAMShift already [pipelines restores](../../experiment/transfer.h) through four streams with 4 MiB chunks. An app sees its mappings only after the last chunk passes verification. To test moving fewer bytes, we used the existing [whole-allocation retention](../../experiment/app_vmm.h) option with three 64 MiB buffers. We parked and immediately restored the same worker with a synthetic amount of spare VRAM. There was no competing model. All three allocations were checked byte for byte after each turn.

| Kept in VRAM | Saved / restored | Median park through reopen | Ten samples (ms) |
| ---: | ---: | ---: | --- |
| 0 MiB | 192 / 192 MiB | 49.58 ms | 49.93, 47.77, 50.10, 49.01, 50.86, 48.63, 49.85, 49.32, 51.03, 47.64 |
| 128 MiB | 64 / 64 MiB | 17.67 ms | 17.30, 17.01, 17.92, 17.24, 18.07, 18.54, 17.69, 17.18, 17.66, 17.82 |

One warm-up per setting, then five rounds of full, partial, partial, full. The timer includes controller messages and the worker's normal restore verification. The additional comparison of all three buffers falls outside the timer. Median time fell **64%**. The worker still reserves host backup space for retained buffers. We measured transfer time, with no demonstrated reduction in RAM use. The Rust desktop kept this policy disabled in this experiment. [Experiment 14](14-adaptive.md) adds a bounded policy and pressure recovery. A real budget must cover each peer's growth, nonmovable allocations, driver overhead and concurrent admissions. A new arrival or a low-memory retry also needs a safe way to reclaim retained blocks.

## Which streaming techniques could help?

- [llama-swap capacity pools](https://github.com/mostlygeek/llama-swap/blob/main/docs/kb/guides/routing/groups-and-matrix.md) account for pending starts and eviction costs. Apply that idea at allocation granularity. Keep blocks that fit after reserving the next workload's headroom.
- [cuda-vmm-swap](https://github.com/bjivanovich/cuda-vmm-swap) prepares host data in the background. With a known waiting app, VRAMShift could prepare a bounded amount of its verified snapshot while saving the current owner. This avoids guessing the next request. Measure host bandwidth contention and page-lock pressure.
- [FaaSwap](https://xiaonan-debug.github.io/files/FaaSwap.pdf#page=7) overlaps layer execution with transfer. A transparent worker lacks a reliable list of addresses a kernel or captured graph may touch. Early execution needs application-provided dependencies or a supported way to service faults before the access. An observed order from an earlier request cannot prove safety.
- [vLLM sleep mode](https://docs.vllm.ai/en/stable/features/sleep_mode/) can discard KV state. Dropping application data requires an explicit contract. For unchanged data with a provable backup, [skipping the save](12-snapshot.md) preserves state and cuts traffic.

## Reproduce

Tested 21 December 2026 on Windows 11, NVIDIA RTX 4090, driver 621.47. The final worker SHA-256 was `0d9752aa37f6da620abc239fbfef5f63d47100c4e7c2190fa78954d361d96c29`. Run `python3 -B -m unittest discover -s tests -p test_qualification.py` to replay the recorded handoffs offline. The two historical prototypes are included as data.

Build the [Windows worker and policy](../alpha.md#reproduce-the-desktop) and place `nvsb-apps.dll` and `vramshift-policy.exe` under `build`. On an idle Windows GPU, use a Python environment with psutil. The final command additionally requires the maintainer's [Glimmer and Qwen Image fixtures](06-interrupt-image.md). Run each launch order separately.

```powershell
python -B experiment/guard_smoke.py
$env:NVSB_LAB_SAVE = '1'
python -B experiment/pilot.py --execute --workload qwen --context 16384 --modes interrupt --orders llm-image --pins 0
python -B experiment/pilot.py --execute --workload qwen --context 16384 --modes interrupt --orders image-llm --pins 0
```
