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
