# Experiment 03 — Verified allocation across three CUDA clients

19 December 2026 · GeForce RTX 4090 · WSL2 Ubuntu and Windows x64 · Lean 4.37.1

**Result** — Three concurrent test processes each used four live buffers with the same private 8 MiB limit. The scheduler gave one process at a time permission to map the backing. Every worker recovered its own data at its original addresses. This exercise used synthetic CUDA programs for the LLM, image and video classes.

## Verification and CPU tests

A clean build of [the local check](../../check.sh) passed in a fresh directory without previous build products. At the time of the run, the project contained 40 named theorems across the policy, allocator and session files. Lean replayed four modules including the executable. The axiom audit covered 405 declarations, including compiler-generated helpers. In a disposable copy, an extra axiom asserting false caused the audit to fail as intended.

The original protocol passed 126 cases. All 16 unit and integration tests passed. They covered the following behaviors.

- A fixed-seed sequence of 5,000 commands compared the compiled scheduler's replies to a Python bitmap model. Each class had an independent map of occupied 256-byte units. The oracle used a contiguous byte search.
- Directed cases exercised alignment boundaries, zero and oversized requests, fragmented gaps, double and interior frees, wrong owners, old grant numbers and attempted completion with live buffers.
- The real Lean executable drove scripted clients through both priority and burst schedules. Separate tests covered unexpected worker events, incomplete messages and corrupt scheduler responses.
- The C interposer ran against a [CPU driver stub](../../tests/slot_stub.c) that erases the backing on unmap. It restored all 8 MiB and rejected malformed replies. Simulated failures during create, map, access setup, synchronization, save, unmap, restore and address release prevented the corresponding success notification.

The [allocator](../../VRAMShift/Pool.lean) and [session](../../VRAMShift/Managed.lean) are executed directly in the scheduler. See the [proof inventory and development workflow](../verification.md#what-lean-verifies).

## Hardware results

The three commands below ran the GPU harness after compilation. Each mode ran the original two-worker test and the new three-worker test. The table describes the 32-round burst runs.

```sh
./check.sh --multi --rounds 32 --bursts
./check.sh --windows --multi --rounds 32 --bursts
./check.sh --transparent --multi --rounds 32 --bursts
```

| Mode | Workers | Buffers per worker | Grants | Owner changes | Restores | Bytes compared |
|---|---:|---:|---:|---:|---:|---:|
| WSL2 preload | 2 | 1 | 66 | 65 | 64 | 512 MiB |
| WSL2 preload | 3 | 4 | 99 | 98 | 96 | 768 MiB |
| Explicit Windows DLL | 2 | 1 | 66 | 65 | 64 | 512 MiB |
| Explicit Windows DLL | 3 | 4 | 99 | 98 | 96 | 768 MiB |
| Transparent Windows | 2 | 1 | 66 | 65 | 64 | 512 MiB |
| Transparent Windows | 3 | 4 | 99 | 98 | 96 | 768 MiB |

The six runs compared 3,840 MiB in total across 480 restores. This counts verified data after each restore. It is neither a transfer-rate measurement nor a claim about performance at model scale.

### Three-client workload

The [fixture](../../experiment/multi_client.py) uses only CUDA calls to obtain and manipulate memory. Its checks are specific to this 8 MiB test. Initial block sizes in MiB are `1, 2, 3, 2` for video, `2, 2, 2, 2` for image and `3, 2, 1, 2` for LLM.

1. Each worker fills its logical budget. Invalid frees and over-budget requests return CUDA errors without losing the existing layout.
2. Freeing the second and fourth blocks produces two separate 2 MiB gaps. A 3 MiB request fails while the free-byte count remains 4 MiB. A 257-byte allocation consumes 512 bytes at the first gap. Releasing adjacent allocations lets the client reuse that whole gap.
3. Each worker fills all four live blocks with independent random data. Four kernels invert the bytes. At synchronization the worker saves its arena to RAM and waits for permission to resume.
4. After every restore the worker compares every byte using the original pointers. It frees and reallocates the second block, checks the address and remaining budget, and uploads the expected data for the next round.
5. The final turn releases the allocations out of order and restores the full free-byte count. There is one more grant per process than there are checkpoints.

With bursts enabled each video step makes two higher-priority requests available. The scheduler selects LLM first, then image, then video resumes. A separate three-round Windows run with all higher classes continuously pending produced 12 grants, three owner changes and nine successful restores. LLM finished first, then image, then video.

### Windows controls

Two fresh copies of NVIDIA's `vectorAdd.exe` produced the same output as the baseline through the shared Lean allocator. The observer saw three 200,000-byte allocations and three frees. The SDK executable and original Python fixture retained their [previous SHA-256 values](02-windows-interception.md#full-buffer-comparison).

A separate [llama.cpp device query](../../experiment/llama_device_check.py) reported 24,563 MiB total and 22,006 MiB free before the diagnostic, 4,096 MiB free during it, and 22,006 MiB free afterwards. The executable and CUDA backend remained unchanged. The existing server was left running. These diagnostic launches used only `--list-devices`.

## Remaining risks

The proofs do not establish correct CUDA interception, successful physical copies, or safe operation of arbitrary application code. The native failure tests demonstrate that the test worker stops on an unrecoverable driver or pipe error. A production application would still need a recovery design before a no-crash guarantee could be made.

The memory limit covers the managed arena only. Contexts, modules and other allocations can still use physical GPU memory. A checkpoint moves the whole arena through RAM. The prototype has one arena lifetime per worker, no SSD tier, no interruption of running kernels and no guaranteed upper bound on latency.
