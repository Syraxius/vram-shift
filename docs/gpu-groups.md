# Share multiple NVIDIA GPUs

One app can use several GPUs. For example, [llama.cpp layer splitting](https://github.com/ggml-org/llama.cpp/blob/master/docs/multi-gpu.md) can place different layers of one LLM and their KV caches on different cards. Keep that server in **one row**. It chooses where the layers go. VRAMShift schedules the process as a unit and preserves that placement across handoffs.

**Experimental on Windows and native Linux.** The controller and memory tests use simulated devices. A real two-card run is pending. Published performance measurements use single cards.

## Choose the cards

In **Edit → GPU order**, select the cards in the order the app should see them. Reset to CUDA order to use every device visible to the launcher. If the app uses only one of two cards, selecting just that card lets a second app use the other one independently.

| Example configuration | Physical cards | What happens |
| --- | --- | --- |
| Local chat | A | Can run while the renderer uses B. |
| Renderer | B | Can run while chat uses A. |
| Larger llama.cpp server | B, then A | Needs both cards. CUDA 0 is B and CUDA 1 is A inside this server. |

The last row can retain the user's existing `--split-mode layer --tensor-split 3,1` arguments. The first share still belongs to B. Actual layer placement and memory requirements depend on the model and llama.cpp build. Select a single card for an app that needs one GPU. A multi-card selection reserves the entire set even if the program leaves some devices idle.

For an agent, read `vramshiftctl status` and choose from `result.device.cards`. Use full UUIDs in the row's `Variables` field. For example, with two invented UUIDs in reverse order, the setting is

```text
CUDA_VISIBLE_DEVICES=GPU-00000000-0000-0000-0000-000000000002,GPU-00000000-0000-0000-0000-000000000001
```

Preserve the other lines in `Variables`. On the next launch, compare `gpu_uuids` on the live row to the intended order. [CUDA ordinals](https://docs.nvidia.com/cuda/cuda-programming-guide/05-appendices/environment-variables.html) are local to the process. Numeric masks are resolved in a separate CUDA process before launch. The launcher rejects repeated or missing cards and selections outside its inherited visibility. Use full physical GPU UUIDs for durable settings. Keep the launcher environment stable during a session.

## What happens on a conflict

Suppose the split LLM is parked and a renderer occupies B. A new question makes the LLM eligible for **both** A and B. A lower-priority renderer can yield at a supported safe point. A busy higher-priority owner normally continues. The existing policy considers idle time, minimum running time and waiting time. Linux waits for idle by default and supports [opt-in interruption](linux.md#experimental-render-interruption) for specific ComfyUI requests. A new launch can report a busy server. Requests to an already parked server remain pending.

The scheduler checks every conflicting owner before requesting releases. Each successful release can remain parked if a later one fails. The new process receives no partial grant. When an app on A needs the GPU again, the whole split server parks together. Other apps can use B independently while the split server waits.

- **Windows** assigns the configured budget per card, with automatic limits computed independently. Host commit and pinned memory are shared across groups. A split worker uses synchronous copies and full readback. The worker maps each tracked chunk back at its reserved address on its original GPU in its original context, then restores recorded permissions. A failed mapping or readback rolls back the attempted restore. Single-device transfer optimizations and optional file backing stay off for split workers.
- **Linux** uses the driver's [whole-process checkpoint and restore](https://docs.nvidia.com/cuda/cuda-driver-api/group__CUDA__CHECKPOINT.html) without requesting GPU remapping. The host RAM check covers the selected cards together plus 2 GiB. The optional custom streaming store still requires a single-card host.

Use one CUDA process per managed row. Applications must honor their launch visibility. Distributed ranks, IPC sharing across processes, MIG, changes to GPU topology during a session and automatic rebalancing are outside this scope. A single allocation still has to fit on its original GPU.

## Verification

[Lean](../VRAMShift/Groups.lean) verifies the admission rule over arbitrary sequences of grants and releases and the acceptance rule for a complete restore. The controller calls that policy. The [Windows worker](../experiment/group_memory.h) uses its generated gate table. The proofs assume accurate UUIDs, a consistent inventory, complete tracking, correct driver responses and faithful execution of the checks. They do not establish driver support or timing on a particular pair of GPUs.

The [Windows fixture](../packaging/gate_smoke.py) and [Linux fixture](../packaging/linux_resume_smoke.py) exercise separate owners, a split worker with reversed device order and repeated same-process handoffs. [Native tests](../tests/group_stub.c) inject a missing or mismatched GPU, a rejected access mapping, allocation pressure and corrupt readback.

### Physical two-card check

1. With both GPUs idle, inspect `status` and run `check --gpu` in a matching kit. The Windows diagnostic splits each worker's 8 MiB across the visible devices. Confirm `devices_tested` is 2. The Linux arena diagnostic only covers one device.
2. Start two disposable supported apps with disjoint selections. Confirm two owners and successful independent requests.
3. Launch a split server in reversed order. Check its log for real allocations on both GPUs and verify its ordered UUIDs. Keep all three process IDs.
4. Alternate deterministic requests between the smaller apps and the split server. Compare the same inputs against each app running alone. Check owner sets, placements, restored output and unchanged process IDs. Separately exercise idle switching and eligible preemption. Record the exact build, GPUs and driver before reporting results.
