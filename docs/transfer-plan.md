# Where the next GPU handoff can get faster

**Design review · 21 December 2026.** This analysis describes the baseline before the streaming changes. [Experiment 17](experiments/17-stream.md) reports the Windows implementation and comparison. [Linux custom storage](linux.md#experimental-streaming-storage) has separate requirements and simulated tests.

## What moves on Windows

[Experiment 15](experiments/15-tiles.md) asked Glimmer the same short question at steps 2, 4 and 6 of a ComfyUI Qwen Image render on one Windows RTX 4090. Each round trip includes saving the renderer, restoring the LLM, saving the LLM and restoring the renderer. Figures below average two runs per configuration and exclude the initial Glimmer park.

| Configuration and rounds | Saved to RAM | Uploaded to GPU | Read back for verification | Upload share of payload |
| --- | ---: | ---: | ---: | ---: |
| Default, all three | 100.73 GiB | 100.57 GiB | 100.57 GiB | 33.3% |
| Combined, all three | 17.88 GiB | 94.37 GiB | <0.001 GiB | 84.1% |
| Combined, first | 16.37 GiB | 31.33 GiB | <0.001 GiB | 65.7% |
| Combined, second and third together | 1.51 GiB | 63.04 GiB | <0.001 GiB | 97.7% |

Combined uses split mappings, zero fill, overlap and two opt-in probabilistic shortcuts. The counters measure payload, excluding scan metadata and driver traffic. Byte shares do not establish time shares. The two runs used closely related builds. Longer conversations and mutable expert caches may change the balance.

**First reply.** Mean time to first token was 3.071 s in combined mode. The renderer had no earlier snapshot to compare against. Its first save moved 16.19 GiB and the controller recorded 2.139 s for the save command including the first release of mappings.

**Later replies.** Across four requests the mean was 1.817 s. The renderer save averaged 143 ms and Glimmer's restore command averaged 1,399 ms. The return trip matters too. Across all six replies the renderer restore command averaged 1,387 ms. Even eliminating every remaining save byte on rounds two and three would remove only 2.3% of their payload.

**Timing caveat.** [The controller](../runtime/src/windows.rs) starts the copy timer before the first partial release. Preloading can start during that interval and the restore command can wait for it. The restore timer alone cannot measure full upload bandwidth. Before comparing changes, record request arrival, safe point, first released byte range, preload start and end, mapping, staging, device copy, verification, gate reopening and first token on one timeline. Track pinned bytes, resident bytes and retry counts. Never sum overlapping intervals as elapsed time.

## Windows priorities

### 1. Keep the upload queue full

[Each of four lanes](../experiment/transfer.h) currently waits for its stream before reusing its one slot. For pageable snapshots, a CPU copy into pinned RAM follows that wait. In strict mode the same lane also waits for readback and comparison. Try two slots per lane, with an event per slot. Stage the next chunk while the previous one is in flight. Keep a slot alive through its last consumer, including the CPU comparison. Carry the original source offset and snapshot generation through the ring.

Start within the existing 32 MiB scratch allowance by testing eight 2 MiB slots with two buffers each. Compare against four 4 MiB slots at equal memory cost, then isolate queue depth from chunk size. Do not double the pin budget silently. For GPU-checked runs, measure batching the [per-block scans](../experiment/tiles.h) into disjoint result ranges and collecting them once per window. Today each scan synchronizes and reads tags back separately. Keep the exact path and include small and partial blocks in coverage tests.

[NVIDIA's transfer guidance](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/index.html#pinned-memory) motivates bounded page-locked buffers. If using the optional [CUDA batch API](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__MEM.html), only batch independent copies. Upload and its dependent readback must remain ordered. Keep ordinary streams on older drivers.

### 2. Start the first restore after a smaller release

[The current overlap path](../experiment/duplex.h) saves and unmaps up to half the outgoing physical span before the peer starts uploading. The first combined handoff reported about 8.09 GiB preloaded. That counter gives no measure of actual simultaneous transfers.

Try a rolling window of 256 MiB, 512 MiB or 1 GiB. As each group finishes saving and unmapping, report the cumulative physical bytes released. The selected peer can map up to that allowance while the renderer saves the next group. Skip the extra messages for very small transfers. Check whether strict verification readbacks compete with the remaining saves. Start only after real demand and a [safe point](experiments/13-safe-handoff.md).

Bind acknowledgements to both workers, epochs and a monotonically increasing sequence. Duplicate credit must buy zero extra bytes. Neither app may submit until the normal grant. On pressure, drain in-flight copies before reversing all speculative mappings. Preserve the parked snapshot and close the gate on ambiguous state.

### 3. Spend existing VRAM headroom on the most expensive blocks

[Retention](../experiment/app_vmm.h) currently chooses the largest fitting mappings. With equal 64 MiB spans, a zero-filled mapping can displace one that requires a full upload. Within the [existing allowance](../runtime/src/protocol.rs), prefer mappings that would otherwise need the most transfer and verification work per physical byte. Use observed costs only for ordering. They never authorize skipping a save. Compare at identical retained byte counts, including the zero-headroom case.

Keep the incoming app's cap and safety margin intact. [Basalt's live handles](experiments/11-basalt.md) stay excluded. A saved pointer or a repeated model name cannot prove that expert data stayed unchanged. Do not infer free VRAM from the difference between model size and card capacity.

### 4. Release the GPU before searching the model file

In the [wider-search disk trial](experiments/16-file-backing.md) the initial combined Glimmer save took 8.475 s, compared with a 2.031 s mean for the in-memory pair on other builds. The three later disk saves averaged 1.082 s. Only one trial used this disk configuration, with a warm file and forced threshold. Those differences include more than file I/O.

- **Move optional work off the critical path.** Today [the worker](../experiment/live_windows.c) calls `reclaim_host` before acknowledging the save. Once a complete valid RAM snapshot exists, unmap and acknowledge parking first. Let the parked worker match bounded groups while the other app runs. Cancel and join at a tile boundary before restore, trim or exit. A synchronous `back` request in the controller can also delay new demand. Keep that probe bounded. If RAM is critically low, preserve the blocking reclamation path before admitting more work.
- **Remember where to look.** [The matcher](../experiment/file_backing.h) clears offsets for rewritten tiles. Retain the previous successful offset separately as a hint. Compare the full 2 MiB again against the held file before decommitting. Suppress repeated expensive misses for a limited time. A missed match leaves the bytes in RAM.
- **Read by offset.** Four lanes currently serialize file reads behind one lock and a shared cursor. Test bounded [Windows overlapped I/O](https://learn.microsoft.com/en-us/windows/win32/fileio/synchronous-and-asynchronous-i-o) with independent offsets on the same locked file. Drain cancellations before reusing buffers. Measure cold and warm files separately, including peak commit, private bytes and available RAM.

## Linux opportunity

Across the [four existing interrupted runs](linux.md#native-image-and-video-results) on the 4070 Laptop, the recorded renderer save plus LLM restore accounted for 95.6% of mean first-token time on Qwen and 96.7% on Wan. These windows include driver and controller work. Shorter polling intervals alone have little room to help here.

[The Linux controller](../runtime/src/linux.rs) passes null storage arguments. NVIDIA's [CUDA 13.5 checkpoint API](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__CHECKPOINT.html) documents custom storage. An external controller can receive mapped GPU data and streams for a checkpoint or restore, perform the copies and call `cuCheckpointOperationComplete`. This could let Linux use a bounded transfer pool and exact zero detection while the driver handles process state.

Treat this as a separate prototype. Check ABI and driver support with a disposable child before enabling it. Budget the controller's retained primary context on an 8 GiB card. Model intermediate states, completion failures and loss of the controller before adding optimizations. Verify restored bytes, process state and matching outputs before unlocking. Keep the original path selectable before checkpointing. Never switch storage protocols halfway through or assume stable offsets across checkpoints. Support on the archived 595.112.07 driver is unconfirmed.

## What to defer

- More general compression or finer dirty tracking for warm saves. [The existing codec trial](experiments/12-snapshot.md) lost time on quantized models. [GCR](https://www.usenix.org/conference/fast26/presentation/zeng) suggests a longer-term direction for exact write tracking. Unknown access must still invalidate reuse.
- Speculative execution of partially restored apps. [PipeSwitch](https://www.usenix.org/conference/osdi20/presentation/bai) uses knowledge of layer order. Keep [early layer execution](experiments/14-adaptive.md) restricted to callers that declare complete dependencies. Ordinary apps still wait for full verification.

## Acceptance for the next release

Pair each policy change with Lean obligations for slot lifetime, exact coverage, bounded release credit, stale responses and rollback. For disk matching, prove every tile always has a valid source through cancellation. Inject delayed completions, final-byte changes, file read errors, duplicate responses and allocation failures in CPU fixtures. The native driver and kernels still require hardware checks.

At release time compare each change independently against the same build with the change disabled. Separate strict and probabilistic modes. Randomize order and separate first and subsequent questions. Include changed prompts, a long context, image and video workflows, and a RAM-pressure case. Report first-token median and p95 with sample counts, render completion, total time, peak memory, failures and output equality. Reject a change that wins by deferring a required answer, restarting an app, changing outputs or weakening the selected verification policy.

## Replay the calculations offline

Run from the repository root. The [Windows events](../evidence/windows-tiles-4090.json) start with one warmup save. The [Linux reports](../evidence/linux-interrupt-4070) contain four ordered operations per interruption.

```python
import json
from pathlib import Path
from statistics import mean

def read(name):
    return json.loads((Path("evidence") / name).read_bytes())

runs = read("windows-tiles-4090.json")["stack"][1:]
default = [r for r in runs if not r["options"]]
combined = [r for r in runs if r["options"] == "split,zero,gpu-check,delta,overlap"]
assert len(default) == len(combined) == 2
for group, start, end in [(default, 1, 13), (combined, 1, 13),
                          (combined, 1, 5), (combined, 5, 13)]:
    events = [r["transfer_bytes"][start:end] for r in group]
    payload = [mean(sum(e.get(field, 0) for e in row if e["kind"] == kind)
                    for row in events) / 2**30
               for kind, field in [("copied", "bytes"), ("restored", "bytes"),
                                   ("restored", "readback_bytes")]]
    print(payload, "upload %", 100 * payload[1] / sum(payload))

for steps in ([0], [1, 2]):
    print("first token ms", mean(r["requests"][i]["first_token_ms"]
                                 for r in combined for i in steps))
    for j in range(4):
        print("command", j, mean(r["transfer_bytes"][1 + 4*i + j]["ms"]
                                 for r in combined for i in steps))

for model in ("qwen", "wan"):
    rows = [read(f"linux-interrupt-4070/{model}-{i}.json") for i in (1, 2)]
    elapsed = sum(q["first_token_ms"] for r in rows for q in r["requests"])
    switching = sum(e["ms"] for r in rows for i, e in enumerate(r["checkpoints"])
                    if i % 4 < 2)
    print(model, "save and restore %", 100 * switching / elapsed)
```
