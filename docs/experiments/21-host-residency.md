# Experiment 21 · Keeping a CUDA pointer usable from RAM on Windows

**Can an unchanged CUDA kernel use one buffer that is partly in VRAM and partly in system RAM?** Yes, in this isolated Windows test. The kernel even wrote the part we expected it to skip. Those writes survived the next handoff and the return to VRAM.

[Recorded result](../../evidence/windows-host-residency.json) · [Driver API fixture](../../experiment/host_residency.py) · [Lean model](../../VRAMShift/Remote.lean) · [Failure tests](../../tests/test_host_residency.py)

See the [PyTorch timing comparison](22-host-matvec.md) for the effect of repeated reads. This is a feasibility test. The installed Windows launcher and its default restore policy are unchanged.

## What Linux taught us

The NVIDIA Linux driver [batches and replays GPU faults](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/kernel-open/nvidia-uvm/uvm_gpu_replayable_faults.c), [prefetches dense regions](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/kernel-open/nvidia-uvm/uvm_perf_prefetch.c) and [limits repeated migrations](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/kernel-open/nvidia-uvm/uvm_perf_thrashing.c#L263-L270). The last mechanism can keep data in place and let another processor access it remotely. It periodically reconsiders placement because remote access can become expensive.

[CUDA on Windows](https://docs.nvidia.com/cuda/cuda-programming-guide/02-basics/understanding-memory.html#limited-unified-memory-support) exposes a limited managed memory model. Our process cannot intercept and replay arbitrary GPU page faults. Leaving a hole in an allocation could cause an illegal access. We can borrow the remote access strategy using [CUDA virtual memory management](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/virtual-memory-management.html).

The fixture reserves one contiguous 4 MiB CUDA range. Each 2 MiB half has its own physical backing. Only the backing changes. The kernel always receives the original base pointer. This differs from [the opt-in cold buffer API](20-adaptive.md), where the caller requests a separate mapped pointer.

## Three turns on an RTX 4090

Both trials start with the same deterministic data in VRAM. They use one reservation, the same kernel argument and the unchanged [invert kernel](../../experiment/driver_client.py). Each turn first parks both halves in system RAM. A half already there stays in place.

| Turn | Kernel writes | Full restore | Mixed placement |
| --- | --- | --- | --- |
| 1 | First 2 MiB | Both halves in VRAM | First half in VRAM, second in RAM |
| 2 | All 4 MiB | Both halves in VRAM | Same placement, including a GPU write to RAM |
| 3 | First 2 MiB | Both halves in VRAM | Second half still contains the write from turn 2 |
| Final check | No kernel | Both halves in VRAM | Return the second half to VRAM |

| Explicit placement copies | Full restore | Mixed placement |
| --- | ---: | ---: |
| To RAM across all turns | 12 MiB | 8 MiB |
| To VRAM before launches | 12 MiB | 6 MiB |
| To VRAM for the final check | 0 MiB | 2 MiB |
| **Total including final promotion** | **24 MiB** | **16 MiB** |

All four full-buffer comparisons passed in each trial, including after the final promotion. The output histories had identical SHA-256 digests. The fixture also compares the staged and remapped bytes during each migration. No failures occurred in the recorded pair.

**These are copy sizes.** The table excludes validation readbacks and the kernel's own reads and writes over PCIe. The second turn reads and writes the entire 2 MiB remote half. The table cannot establish total bus traffic, latency or throughput. [NVIDIA's guidance on mapped memory](https://docs.nvidia.com/cuda/cuda-c-best-practices-guide/index.html#zero-copy) explains why repeated remote access can be expensive on a discrete GPU.

## How a transfer stays safe

1. Stop submissions and synchronize the only context. Keep the old allocation handle.
2. Create private physical backing on GPU 0 or host NUMA node 0. Map it temporarily at a separate staging address, copy the bytes, synchronize and compare every byte.
3. Unmap the staging address, replace the backing at the original address and restore GPU read/write permissions. Check the actual location through the retained handle and compare the data again.
4. Release the old handle only after validation. On a replacement failure, try to reinstall the old handle. The fixture aborts on any failure, including failed rollback.

The [proof](../../VRAMShift/Remote.lean) permits any kernel effect on the logical memory, including writes outside the predicted working set. A completed trace preserves the same per-address values as a flat store. This assumes exclusive access during remapping, truthful mapping checks, synchronized transfers and correct CUDA operations. The Python driver calls and GPU hardware are outside the proof. CPU tests inject failures during allocation, synchronization, staging, copying, replacement and rollback.

## Reproduce

Recorded on 2026-12-22 with Windows 11 build 26300, GeForce RTX 4090, NVIDIA 621.47, CUDA Driver API 13.5 and 64-bit Python 3.12.10. The fixture was added on top of `43ae84870e47`. Run from the checkout containing this report, in a new process. The script needs the NVIDIA driver and no model files. It uses device 0 and requires compatible 2 MiB mappings. Running without `--run` prints help without loading CUDA.

```powershell
python -B experiment/host_residency.py --run
python -B -m unittest discover -s tests -p test_host_residency.py
```

The first command runs the control followed by mixed placement. The second replays the byte-level result on CPU and exercises error paths without CUDA.

## Before enabling this for applications

The test owns its allocations and has a single submitter. The next candidate is a small, bounded set of private, independently mapped blocks in the Windows interception layer. Keep high-reuse weights in VRAM. Count host mappings against the pinned RAM budget. Use observable reuse or explicit ranges as hints and periodically promote a remote block to reassess the cost. A remote write must invalidate any stale snapshot or file-backed copy.

Only remap while all users are drained and the submission gate is closed. Exclude shared handles, peer mappings, untracked contexts and graph capture until tested. Fall back to ordinary full restoration when capability or eligibility checks fail. An opaque kernel can access addresses that were never visible in a copy call. Coverage of every address at launch is essential.

Compare identical Glimmer and ComfyUI workloads on an idle GPU before choosing a policy. Measure time to first token, whole-render time, peak pinned memory and output equivalence. Include a dense control that touches the entire buffer repeatedly. One model's inactive space can be another model's hottest data.
