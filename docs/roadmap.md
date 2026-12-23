# VRAMShift Unified Memory production roadmap

For current capabilities, see [tested configurations](../compatibility.json), [hardware results](qualification.md) and [headless operation](cli.md). The milestone notes below track the original plan from 19 December 2026 and subsequent experiments.

Users launch supported applications under VRAMShift once and keep using their normal endpoints. A supported CUDA call may wait under ordinary contention. Each admitted application must resume with its pointers, data and execution dependencies intact.

[Experiment 03](experiments/03-cuda-allocation.md) demonstrated three synthetic clients with four buffers each, one 8 MiB mapping at a time and known checkpoint opportunities. The test worker exits on an unrecoverable driver or pipe error. General suspension safety and recovery remain release blockers.

See the [transfer optimization plan](transfer-plan.md) for a breakdown of first and later interruptions, proposed changes and release checks.

## Finish concurrent workloads sooner

The [Windows pair study](experiments/33-concurrent.md) measures time from the first submission to the last finished output. The next step is to test the same decision on more workloads and a physical Linux GPU. A quick reply matters when a person or an agent needs to intervene. A short reply time alone says little about how soon all the jobs finish.

1. Establish each model's best verified single-app configuration, including [CPU offload](experiments/32-inference-placement.md). Preserve identical inputs and output checks for every scheduling comparison.
2. Compare sequential runs, priority handoffs and concurrent execution when the working sets fit. Test both independent jobs and an agent workflow with required intermediate replies. Hold CPU budget, GPU budget, number of interruptions and verification settings constant.
3. Record end-to-end completion time, per-job completion, first-token latency, peak VRAM and RAM, and failed or changed outputs. Repeat in reverse order and on fresh inputs.
4. Prefer overlap only where all work completes sooner without compromising output integrity or responsiveness. Keep exclusive scheduling as the fallback when the budget is uncertain.

[Current evidence](../README.md#benchmarks) includes a staged workflow that benefits from avoiding reloads, and interruptions where prioritizing an answer delays the render. [Adaptive scheduling](experiments/20-adaptive.md) provides the starting point for overlap.

## Development history

The [experimental alpha](alpha.md) adds a shared Tauri launcher and a Linux process checkpoint path for tested servers. The [Linux pilot](linux.md) covers two launch orders, [repeated render interruptions](linux.md#experimental-render-interruption) and one native Basalt handoff. Windows standalone video equality, full-size Linux qualification, longer stability runs and distribution review remain open.

[Experiment 08](experiments/08-handoff-cost.md) adds the Windows package, Linux hardware kit, fair scheduling, per-row admission and policy replay. See [compatibility.json](../compatibility.json) for current status, and [release checks](release.md) for open requirements. A [second physical card](linux.md#native-results) passed native Linux arena and PyTorch process checkpoint tests. Additional Linux drivers, the 12 or 16 GiB real-model qualification and review of a 24-hour run remain open.

[Experiment 09](experiments/09-three-workers.md) adds one real Windows three-process trace, timed controller failure tests, optional automatic RAM pinning and a resumable qualification runner. The original Wan mismatch, near-limit text timing miss and default DeepSeek host commit refusal remain documented. The full repeated timing and long-duration gates are still open.

## Milestone snapshot

[Experiment 04](experiments/04-live-handoff.md) connects M1 through M5 for a small test configuration. [Experiment 05](experiments/05-local-inference.md) adds a local image generation and visual review with real model weights. [Experiment 06](experiments/06-interrupt-image.md) demonstrates one automatic interruption and return during sampling. [Experiment 07](experiments/07-restore-performance.md) measures verified, on-demand restores across 10 to 341 synthetic allocations. M6 remains a qualification effort for each supported framework and workflow.

| Milestone | Demonstrated | Still required |
|---|---|---|
| M1 observation | Allocation counts, mapped sizes, graph launches and memory queries on two Windows processes | Inventory untracked allocations, internal pools, threads and backends on production versions |
| M2 suspension | Parking an idle server and interrupting a running ComfyUI sampling job for a higher-priority LLM completion | Complete submission coverage, multi-context coordination and capture safety |
| M3 swapping | RAM snapshots, fixed virtual addresses, 32.14 GiB verified over two model restores, partial remap rollback and 2.60 s median verified restore for a synthetic 16 GiB snapshot | Full-model latency under repeated handoffs, KV-cache pressure, backing admission and total pinned RAM limits |
| M4 multiplexing | Configurable app rows, process-specific stops, priority decisions, private control pipes and automatic re-entry | Wider service registration, disconnect handling, cancellation, restart and live qualification of both tray start orders |
| M5 capacity | A 20 GiB tracked budget with separate 15.95 GiB and 16.21 GiB working sets | Whole-device planning, unmanaged memory, host capacity, per-process reserves and admission |
| M6 compatibility | Muse Glimmer 1.5 30B at 16K context with vision, pixel-identical Qwen Image 2.1 output after a mid-render handoff, PyTorch CUDA Graph replay | Full-context Glimmer, Basalt-RTX40, repeated interruptions, image and video workflows and supported custom nodes |

## Desktop controls

The [Windows tray launcher](../tray/README.md) starts saved apps with per-process CUDA tooling and displays GPU residency. Two small PyTorch apps passed independent stop and restart tests. A tensor fixture exercised the Basalt process manager. The tray reports GPU state, wait time and the row budget. Further work includes qualifying more backends and validating long-running sessions.

## Define the contract

- Start with one trusted local user, one NVIDIA GPU, native Windows x64 and named application, driver and workflow combinations. Qualify WSL2 separately.
- Give each managed client a stable usable VRAM budget based on running alone. Allow for the desktop, resident contexts, modules, nonmovable allocations, migration buffers and a safety reserve. Subtract the client's own allocations from its view.
- Each active working set must fit when scheduled. Reserve backing storage for all parked state before admitting a workload. Queue at admission or explain the unmet requirement if it cannot fit.
- Track application and manager use of host memory and storage. A CUDA-only layer cannot give each application a private view of ordinary system RAM and filesystem capacity. Full host resource isolation is a separate project milestone.
- Define normal contention separately from a GPU reset, machine failure, disk loss or an external timeout. Document which faults allow transparent recovery and which require restarting a job.

## Build order and exit criteria

| Stage | Implementation | Evidence needed |
|---|---|---|
| 1. Observe workloads | Opt-in launcher, process registration, version checks, passive CUDA tracing, memory inventory and per-application baselines | Explain memory use through loading, active work, idle, a second request and shutdown. Identify supported API paths and unmovable memory. |
| 2. Pause and resume | Block new submissions, track threads and contexts, drain streams, events, asynchronous copies and callbacks, honor graph capture and replay | Pause a live server without moving memory first. Prove the protocol and demonstrate that new submissions cannot race the pause or deadlock it. |
| 3. Move allocations | Hardware-aligned segments, stable addresses and permissions, repeated allocation lifetimes, pool awareness, versioned RAM snapshots and rollback | Restore a real model and mutable caches at the original addresses. Demonstrate that a second worker can reuse the released physical capacity. |
| 4. Coordinate processes | Resident broker, private IPC, client identities, grant generations, cancellation, process death detection, reconnect and restart reconciliation | Independent applications can join and leave in any order. A stale reply or broker restart cannot produce conflicting grants. Application stdin, stdout and endpoints stay available. |
| 5. Present consistent capacity | Device properties, memory queries, accounting for framework caches, physical and virtual budgets, admission control and headroom | Compare startup plans, layer offload, cache sizes and free-memory reports alone, first, last and after switching. No double counting of cached allocations. |
| 6. Schedule demand | Detect idle and pending GPU work, prioritize LLM over image over video, set a starvation policy, avoid repeated swaps | Measure time to a safe pause and first useful output. Exercise bursts and continuous demand. Document the progress possible for lower classes. |
| 7. Manage backing storage | Bounded RAM pools, staging buffers, snapshot integrity, pressure handling, optional SSD spill and cleanup | Exercise full storage, short writes and interrupted restores. Preserve a current copy through every transition. Require SSD support for any advertised workload beyond the RAM budget. |
| 8. Recover and operate | Fault handling, scoped IPC permissions, protected snapshots, diagnostics, metrics, installation, version checks, disablement and rollback | Errors cannot silently corrupt state or release unconfirmed ownership. Operators can identify wait reasons, resource consumption and unsupported features. |
| 9. Qualify releases | Hardware regression suite, model-scale stress runs, compatibility matrix and measured latency targets | Pass the checklist on every advertised combination. Requalify relevant paths when application, backend or driver versions change. |

## Two early feasibility tests

**An idle server can hold most of VRAM.** Waiting for its next synchronization call could leave a second client blocked indefinitely. Initiate a pause while the server waits for a network request, then test a pause during inference. Prevent accesses until restore completes. Check that pause never requires a lock held by a blocked application thread.

**A priority class needs an observable identity.** A process can have a configured class. Image and video graphs inside a single ComfyUI process may be indistinguishable at the CUDA layer. Use separate instances initially if their priorities must differ. Per-workflow priorities inside one process require an additional reliable signal.

## Continuing verification

| Component | Lean obligations | Runtime evidence |
|---|---|---|
| Lifecycle | Model running, draining, saving, parked, restoring, faulted and exiting states. Prevent unmap before quiescence, resume before restore and premature regrant. | Race submissions against pause, simulate lost acknowledgements and interrupt each phase. Check that native events mean what the model assumes. |
| Memory | Extend proofs to hardware granularity, physical capacity, backing reservations and snapshot versions. Preserve an authoritative copy and client isolation. | Differential traces, native fault simulation, large byte comparisons, memory pressure and physical reuse. |
| Scheduling | Prove priority among eligible clients. Extend stale-grant rejection across restarts. State assumptions about safe points and arrivals for any progress theorem. | Cancellation, short-request floods, long kernels, idle servers and latency distributions. |
| Compatibility | Specify supported operations and conservative handling of unknown state. Keep proofs linked to executable decisions. | Compare exact software versions to unmanaged baselines, including async pools, graph replay and child processes where applicable. |

Run [CPU checks](../check.sh) in CI and maintain real-GPU qualification separately. Proofs about completed transfers depend on the native implementation actually completing them.

## Application and platform qualification

- **llama.cpp** — Trace model load, prefill, decode, idle, context reuse, cancellation and unload. Compare deterministic tokens or logits within a justified tolerance. The [upstream CUDA backend](https://github.com/ggml-org/llama.cpp/blob/master/ggml/src/ggml-cuda/ggml-cuda.cu) includes a virtual memory path. Check what the installed build uses.
- **ComfyUI** — Pin PyTorch and specific image and video workflows. Exercise repeat runs, cancellation, model changes and supported custom nodes. Compare fixed-seed outputs against baseline variability. [ComfyUI memory accounting](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/model_management.py) combines CUDA and framework data. [PyTorch allocators and CUDA Graphs](https://docs.pytorch.org/docs/stable/notes/cuda.html) need dedicated tests.
- **Basalt-RTX40** — Target the installed [v0.3.10 Windows x64 build](https://github.com/FahadAlAlawi/Basalt-RTX40/releases/tag/Basalt-RTX40-v0.3.10) for Ada (sm_89). Local benchmarks already establish native inference on the RTX 4090. Trace this build in stage 1 alongside llama.cpp. Record VRAM usage, host-resident experts, NVMe reads and the free-RAM guard during loading, decode, idle and repeated requests. Verify that parking another client preserves Basalt's host-memory headroom. Qualify VRAMShift pause and restore separately from native inference.
- **Platform** — NVIDIA documents [process checkpointing](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CHECKPOINT.html) for Linux. Verify WSL2 separately. Windows needs its own coordination around [CUDA virtual memory](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__VA.html). [Stream priorities](https://docs.nvidia.com/cuda/cuda-programming-guide/02-basics/asynchronous-execution.html) cannot force immediate preemption.

## Proposed release checklist

- [ ] Publish supported versions and behavior for unsupported configurations.
- [ ] Run independently addressed LLM, image and video workloads whose combined live state exceeds usable VRAM. Each must fit independently.
- [ ] Verify retained state and output quality through active and idle switches, cancellations, exits and broker restarts.
- [ ] Set acceptable p95 and p99 queue delay, first-token delay, token gaps, workflow duration and throughput loss before qualification. Measure alone and under contention, including client deadlines.
- [ ] Start with a 24-hour mixed workload and 1,000 model-scale handoffs. Require zero corrupted results, unexpected contention-related allocation failures, deadlocks or crashes, and no unbounded growth of memory, storage or handles.
- [ ] Test safe failure and cleanup under memory pressure, device faults, broker loss and storage exhaustion.
- [ ] Validate installation, updates, disablement and rollback. Leave unrelated applications outside interception.

These are proposed qualification targets. The prototype has not met them yet.
