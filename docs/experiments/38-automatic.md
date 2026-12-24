# Experiment 38 · Automatic sharing without app profiles

## Windows host memory before the first handoff

On 24 December 2026 we ran two fresh process orders on Windows build 26300, an RTX 4090 24 GiB and driver 621.47. Each worker initialized CUDA, loaded a small kernel, then sampled its own private committed bytes immediately before and after one allocation. Windows can charge process commit for device memory too. This metric measures the impact on the system commit limit. It does **not** measure physical RAM or additional VRAM.

| CUDA allocation | Native CUDA | Automatic at `42b0d56` | Deferred snapshots |
| --- | ---: | ---: | ---: |
| 512 MiB | 513 MiB | 1,026 MiB | 513 MiB |
| 2,048 MiB | 2,052 MiB | 4,104 MiB | 2,052 MiB |

Medians rounded to MiB. [All samples and library hashes](../../evidence/auto-commit-4090.jsonl) are in execution order. The original library hash starts with `0782f25e` and the automatic snapshot build in this change with `2b83021b`.

A solo process no longer commits host space in advance for a possible future handoff. After a verified drain, the controller allocates space for every mapping it plans to save before copying or unmapping any. If a reservation fails, it releases the partial cache, reopens the original mappings under the same lease and retries later. A waiting client may have to wait for more host memory. A parked process needs its saved data until restore succeeds. The active worker can retire those buffers once its grant is five seconds old and nobody is waiting. Explicit profiles have separate storage policies.

The [Lean model](../../VRAMShift/Automatic.lean) establishes the cache discard condition and rejects a partial reservation as authority to hand over the device. The [native test](../../tests/auto_shadow_stub.c) exercises all 64 cache masks with six blocks, failure at each possible allocation, recovery and a held seventh block. The proof assumes accurate allocator results and CUDA completion signals.

### Reproduction

Use a clean shell with no inherited sharing path and an idle GPU. Build the worker with `bash experiment/build_windows_tool.sh --inference`. From Windows, run [auto_performance.py](../../experiment/auto_performance.py) with `--clients 1 --pairs 4 --mib 512` and repeat at 2048. Use `--native`, then `--library PATH` for each DLL and reverse that order. Each timed step includes a pipe round trip, a full-buffer inversion and a one-byte sequence check. Full output comparison happens after timing.

As a regression check, run two clients with `--clients 2 --mib 512 --pairs 4` in original, deferred, deferred, original order. Each process received six grants including warmup and verification. The median step took 310.04 ms before and 309.70 ms after, including handoff. The result supports a memory saving. It does not establish a speedup. In another run with `--pairs 2 --idle 6`, the active process's private commit fell from 1,800,028,160 to 1,060,384,768 bytes. That aggregate includes driver allocations. Both buffers still passed after the next handoffs.

## Shorter waits between independent requests

Automatic workers measure how long a process stayed parked before asking for its next turn. If it slept for at least 32 ms, the next turn can offer an idle probe after 32 ms of quiet. A client already waiting at park keeps the usual 150 ms on Windows or 180 ms on Linux. Time asleep counts toward the existing 20 or 30 ms fairness delay. No probe grants ownership. The ordinary CUDA drain, capture, checkpoint and restore checks still apply. The [Lean policy](../../VRAMShift/Automatic.lean) covers the timing decision, including early and rejected probes.

We tested two ordinary llama.cpp processes using the same Qwen3 4B GGUF, SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`. Each ran with all layers offloaded, one slot, 2K context, three CPU threads and no prompt caching. Each client warmed up once. Alternating sends one request to each in order. Simultaneous sends both together. Each set contains three pairs of fresh prompts with 16 generated tokens per reply. Results are mean wall time over two fresh process launches in opposite order, excluding startup and warmup.

| Machine | Requests | Native CUDA | Automatic at `42b0d56` | Shorter waits |
| --- | --- | ---: | ---: | ---: |
| Windows, RTX 4090 | Alternating | 0.474 s | 5.754 s | 5.067 s |
| Windows, RTX 4090 | Simultaneous | 0.441 s | 2.925 s | 2.561 s |
| Linux, RTX 4070 Laptop | Alternating | 1.209 s | 10.217 s | 9.524 s |
| Linux, RTX 4070 Laptop | Simultaneous | 1.245 s | 5.743 s | 5.285 s |

The reduction across all six pairs was 12.1% on Windows and 7.2% on Linux relative to the earlier automatic worker. **Native CUDA was much faster when both servers fit.** Both automatic builds paid for repeated GPU transfers. All 144 timed replies matched their own machine's native control by text and token IDs.

- Windows configuration as above, llama.cpp build 13468. [Inference samples](../../evidence/auto-inference-4090.jsonl) and [buffer samples](../../evidence/auto-turns-4090.jsonl). The new worker includes deferred snapshots.
- Linux Mint 22.3, driver 595.112.07, RTX 4070 Laptop 8 GiB, llama.cpp build 13533. [Inference samples](../../evidence/auto-inference-4070.jsonl) and [buffer samples](../../evidence/auto-turns-4070.jsonl). A separate three-client test verified 26 buffers including recovery after the owner exited.
- Run [auto_inference.py](../../experiment/auto_inference.py) with `--server PATH --model PATH` and either `--native` or `--library PATH` in native, old, new, new, old, native order. Use the server's CUDA runtime library path. The harness rejects runs without confirmed GPU offload. The initial Windows setup without runtime libraries and attempts at default log verbosity were rejected before timing.
- For isolated handoffs, use `auto_performance.py --pairs 5` with 16 and 512 MiB per process, old, new, new, old per size. Median 512 MiB step time fell from 310 to 187 ms on Windows and from 647 to 483 ms on Linux. At 16 MiB, Windows stayed around 187 ms and Linux fell from 440 to 297 ms. The timer includes the kernel and pipe round trip. Recheck both sets with `python3 tools/replay_automatic.py`.
