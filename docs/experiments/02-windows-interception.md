# Experiment 02 — Transparent interception on Windows

19 December 2026 · GeForce RTX 4090 · driver 621.47 · Windows x64 · CUDA toolkit 12.3

**Result.** A newly launched Windows program can use its normal CUDA API and command line while VRAMShift intercepts selected calls inside the process. The test leaves the installed files and the parent environment unchanged. It requires control of the launch environment.

## llama.cpp device query

The [device check](../../experiment/llama_device_check.py) ran the installed `glimmer-b4db4eb` build three times. All three launches used `llama-server.exe --list-devices` with the same cuBLAS 13 path. The tool was enabled for the middle launch only.

| Launch | Total CUDA memory reported | Free CUDA memory reported |
|---|---:|---:|
| Normal | 24,563 MiB | 22,305 MiB |
| Diagnostic cap | 24,563 MiB | 4,096 MiB |
| Normal again | 24,563 MiB | 22,305 MiB |

In the middle run, the original CUDA query returned 22,305.7 MiB free. The tool reduced the estimate to 4,096 MiB and preserved the total. This was a test value, not a physical reservation. The returned value is capped only for the exact device-listing invocation. The existing server retained its PID and start time. The hashes of the tested executable and its CUDA backend remained unchanged.

This demonstrates control of a memory query in the real llama.cpp build. No model was loaded in these processes. It does not establish control over all memory planning decisions or the ability to suspend an inference request.

## NVIDIA vector addition

The SDK's unmodified `vectorAdd.exe` computes 50,000 sums and checks its answer. The [harness](../../experiment/run.py) compared three cases.

1. A normal launch passed the sample's own validation.
2. A pass-through observer saw three successful allocations of 200,000 bytes and three successful frees. Standard output matched the normal launch.
3. Two instances ran under the compiled Lean scheduler. Each placed its three vectors in a distinct 8 MiB virtual address range in its own process. Before dispatching the kernel, the tool drained the context, copied the arena to RAM and unmapped its GPU backing. The higher-priority instance ran between the first instance's save and restore. Both processes passed and produced exactly the normal standard output.

There were four grants, two changes of owner and two save/restore cycles. The sample checks its results. The separate Python test below checks every payload byte. The SDK executable's SHA-256 before and after was `c7a89517a208b2e8c101b4c11146060c81fa520f4f6f65bfb4668d67dcd1478d`.

## Full-buffer comparison

The [existing Python client](../../experiment/driver_client.py) used the same command line for both normal and managed launches, without the explicit library argument. It reported 24,563.5 MiB of total CUDA memory normally. The managed client saw a private 8 MiB test budget. Two clients each ran 32 kernels.

| Mode | Grants | Owner changes | Restores | Bytes verified |
|---|---:|---:|---:|---:|
| Windows CUDA tool | 66 | 65 | 64 | 512 MiB |
| Windows explicit DLL control | 66 | 65 | 64 | 512 MiB |
| WSL2 preload control | 66 | 65 | 64 | 512 MiB |

All byte and address checks passed. The Python client's SHA-256 before and after was `5ce8fca2af299eb16296ec22e76f4ac86b3bb3d4803c75ca0e0f9053d651e2e0`.

## Why the first attempt missed the SDK's calls

Intercepting the named Windows driver exports worked for the direct driver client. The tool loaded for the SDK executable but observed zero allocations. On this driver the Windows export and the [versioned CUDA entry point](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__DRIVER__ENTRY__POINT.html) had different addresses. Resolving the versioned implementation captured the SDK calls. The observer test requires the actual allocation trace, so a clean exit alone cannot pass.

The [Windows test tool](../../experiment/windows_tool.c) uses the startup mechanism documented by the CUDA toolkit's local `extras/CUPTI/samples/cupti_trace_injection/README.txt`. The harness gives only the selected child the CUDA tool path. [MinHook 1.3.4](https://github.com/TsudaKageyu/minhook/releases/tag/v1.3.4) redirects specific CUDA calls within that process. The build downloads the pinned source into the ignored build directory, verifies the archive digest and copies its license beside the DLL.

## Verification limits

All 13 Lean theorems and 126 scheduler protocol checks passed. The two new proofs cover alignment, bounds and separation of slices in the arithmetic model. They assume a valid reserved base and do not verify C code or driver behavior.

The test restricts active swapping to two known single-threaded workloads. It needs the supervisor's pipes and an identified safe boundary. It has no support for arbitrary binaries, mid-kernel interruption, asynchronous allocator pools, multiple contexts, CUDA graph replay, live model eviction or guaranteed client timeouts. No tests of Basalt or ComfyUI were performed.

## Reproduce

From the project root in WSL2 with Windows Python and the CUDA 12.3 demo suite installed, run the following. See [the prerequisites](../verification.md#run-the-checks) for the other tools.

```sh
./check.sh --transparent --rounds 32 --bursts
```

The independent llama.cpp check uses native Windows Python. From the project root in PowerShell after building the tool, supply paths for the local installation. The cuBLAS directory can be omitted if its DLLs are already discoverable.

```powershell
python.exe -B .\experiment\llama_device_check.py 'C:\path\to\llama-server.exe' --cuda-bin 'C:\path\to\cuda13'
```

The diagnostic requires a CUDA0 listing in the tested format with more than 4,096 MiB initially reported free. It fails if the diagnostic fails to lower the value or if the normal view does not return.
