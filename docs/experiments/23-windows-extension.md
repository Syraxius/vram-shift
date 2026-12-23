# Experiment 23 · One CUDA allocation larger than the GPU

A Windows client allocated **25 GiB behind one CUDA pointer on a 24 GiB GeForce RTX 4090**. A normal CUDA kernel read and wrote across the boundary between device memory and RAM. Three processes took turns. After the original process resumed, all 25 GiB matched the expected bytes.

[Results](../../evidence/windows-host-extension.json) · [Setup and rollback](../cli.md#windows-host-extension) · [Memory policy and proofs](../../VRAMShift/Remote.lean) · [Windows fixture](../../experiment/adaptive_smoke.py)

## What unified memory means here

A single address range lets a kernel access data on either side of the boundary. Windows applications using intercepted private `cuMemAlloc` calls can opt into a larger budget. When a request spans both tiers, the initial portion uses VRAM and the rest uses locked system RAM accessible over PCIe. Even a wholly host-backed request can succeed if allowance remains. The RAM portion stays mapped until the application frees the allocation. An unsupported device mapping or insufficient memory can still cause an allocation error.

| Behavior | Windows host extension | Native Linux with full CUDA Unified Memory |
| --- | --- | --- |
| Which API supplies the larger allocation? | Supported private CUDA driver allocations through VRAMShift | Managed allocations, including [eligible redirected calls](../linux.md#experimental-managed-allocation-for-standalone-apps) |
| What capacity does the app see? | Intercepted `cuMemGetInfo` returns the configured device plus host allowance. Other queries can still see physical VRAM. | The CUDA device retains its physical capacity. Apps can estimate available memory separately. |
| Who decides placement? | VRAMShift splits at allocation time. Separately, some private blocks can change placement at handoffs. | The driver can migrate managed pages during execution. |
| What happens on a surprise access? | The address already has backing. A remote access travels over PCIe. | On supported devices the driver can service faults and replay GPU work. |

NVIDIA describes the [platform differences and oversubscription rules](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/unified-memory.html). This Windows implementation uses [CUDA virtual memory management](https://docs.nvidia.com/cuda/cuda-programming-guide/04-special-topics/virtual-memory-management.html). A GPU access never deliberately targets an unmapped hole. Device-only workspaces, application-owned VMM handles, async allocators, graph capture, IPC, peer mappings and libraries that inspect pointer attributes require separate compatibility checks.

## What we tested

### One contiguous allocation

The card reported 24,564 MiB of total device memory. A disposable row used a 16,384 MiB device allowance and 9,280 MiB of additional RAM. The intercepted memory query reported 25,664 MiB at startup.

1. Allocate one 25,600 MiB range. The first 16,384 MiB use VRAM and the remaining 9,216 MiB use RAM.
2. Allocate another 64 MiB entirely in RAM. Confirm that the next byte is refused without changing the free count.
3. Fill the large allocation with a different byte pattern every 32 MiB. Invert 64 MiB spanning the boundary with the original [CUDA kernel](../../experiment/driver_client.py).
4. Give the GPU to other clients. Verify that the device portion was restored to the same process. Compare every byte of the original allocation, check the separate RAM allocation, free both and verify that the entire reported budget returns.

A smaller test uses 256 MiB of VRAM and 128 MiB of RAM. Of the first 320 MiB allocation, 224 MiB use VRAM and 96 MiB use RAM. The test then fills the remaining RAM and a 32 MiB device workspace. The allocation policy prefers to leave up to 1 GiB available for device-only scratch pools, bounded by one eighth of the device budget and half the host extension. It can borrow that space to satisfy a larger allocation.

### Adaptive placement at handoffs

The [adaptive path](../../experiment/remote.h) uses a single pinned backing as both snapshot and optional GPU-accessible memory. It covers up to 256 MiB of whole, aligned private blocks on one GPU. It counts bytes in intercepted one-dimensional copies and fills. A worker using the layer launch API charges the full declared dependencies. Two consecutive observed turns that each touch at most one eighth of a block make it eligible for a RAM mapping. A large transfer, opaque kernel, missing evidence or failed mapping returns the next restore to the ordinary path. After three consecutive remote turns, the worker restores the block to VRAM to reassess placement.

In 14 controlled turns with two 64 MiB blocks, the worker restored the hot block every time. It sometimes left the other block in RAM. A kernel unexpectedly inverted the entire remote block. The next turn read every byte after promotion to VRAM. A repeated dense access also triggered promotion. The records show the 64 MiB remote periods and the periodic refresh. This tests selection and correctness. See [Experiment 22](22-host-matvec.md) for separate timing data on immutable matrices.

### Glimmer and ComfyUI

The application check uses llama.cpp with Muse Glimmer 1.5 30B and a 131,072-token context alongside ComfyUI 0.49.0 with [Qwen Image 2.1](../../workflows/qwen.json). The LLM device budget was deliberately reduced to 16 GiB, with a 4 GiB host allowance. The Glimmer test exceeded its configured VRAM budget. The [25 GiB allocation test](#one-contiguous-allocation) exceeded the card’s physical VRAM with a single buffer. A later [27 GiB model test](35-release.md#llamacpp-and-comfyui) used llama.cpp CPU offload. It did not use this host-extension path.

In the final paired run, the controller observed **2,536 MiB** in the LLM's host extension. The LLM answered all three questions before the image finished, with first tokens in 3.562, 3.281 and 3.360 seconds. The run took 33.234 seconds. The same workers stayed alive and the image and three reply hashes matched the sequential control. The control took 17.141 seconds and delivered all replies after rendering. This comparison checks capacity and continuity. A single run per mode with different interruption timing cannot establish a speedup.

## What remains to optimize

The Windows worker already supports [overlapping transfers](17-stream.md), [retention](14-adaptive.md), [changed tiles](15-tiles.md) and [file-backed snapshots](16-file-backing.md) in different modes. The remote experiment runs separately. Combining modes needs a single authoritative copy when a remote kernel writes, plus correct accounting when a partial restore is cancelled.

[NVIDIA’s Linux driver](https://github.com/NVIDIA/open-gpu-kernel-modules/blob/main/kernel-open/nvidia-uvm/uvm_perf_prefetch.c) can use fault history to prefetch dense regions. The Windows hook sees selected API calls, so it cannot reliably infer those regions inside an opaque kernel. [vLLM](https://docs.vllm.ai/en/latest/api/vllm/config/offload/) can use model-layer knowledge to prefetch groups of weights. A promising next comparison would measure prefetching for known layers against leaving them in RAM. The existing layer API provides a place to test that with cooperating callers.

## Reproduction

Windows 11 build 26300, GeForce RTX 4090, driver 621.47, CUDA Driver API 13.5 and 64-bit Python 3.12.10. The development kit was built on `f0b3b92` plus this experiment. The results include component digests. Use a disposable current source build, a single idle card and ample available system RAM and commit. The large trial used a 128 GiB machine. It can lock more than 9 GiB and needs space for a 16 GiB snapshot.

```powershell
python -B experiment/adaptive_smoke.py $kit --remote
python -B experiment/adaptive_smoke.py $kit --extension
python -B experiment/adaptive_smoke.py $kit --extension --large
```

For the developer model fixtures, run `experiment/compare_stack.py` with `--package KIT --steps 2 4 6 --mode sequential`. Use its report for `--mode interrupt --reference REPORT --llm-memory 16384 4096` with the same package and steps. Both use isolated catalogs. For your own apps, see [the stack check](../test-your-stack.md).

## Failure history and verification boundary

An initial app comparison refused a reference from a different revision. A new reference resolved that check. The initial 16 GiB trial then ran out of device memory at startup. Reserving device workspace addressed the observed failure. The allocation test alone did not reveal the extra workspace Glimmer needs at startup. A controller unit test also exposed ambiguity in an all-zero telemetry extension. The worker now omits the extension when no bytes are mapped remotely and the parser rejects the ambiguous message.

Lean verifies the placement table, access accounting, partition budgets and the logical effect of remaps and writes under the synchronization and mapping assumptions. [CPU tests](../../tests/remote_stub.c) inject mapping, access, allocation and rollback failures against the native code. The actual driver, hook coverage and application behavior remain outside those proofs.
