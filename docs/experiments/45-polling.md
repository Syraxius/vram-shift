# Experiment 45 · Keep two resident apps warm when their status checks overlap

On both Windows and Linux, a second scheduler checking for work could cause two idle clients to give up the GPU. We reproduced the problem by holding the same exclusive polling lock for 450 ms. Neither client submitted work during the overlap. Both had already received three grants and could run together.

| Test | RTX 4090 on Windows | RTX 4070 Laptop on Linux |
| --- | --- | --- |
| Previous worker, poll only | Both parked, four grants each after readback | Both parked, four grants each after readback |
| Updated worker, poll only | Both active, still three grants each | Both active, still three grants each |
| Updated worker, third client | Both parked for the newcomer, four grants each after readback | Both parked for the newcomer, four grants each after readback |

The deliberately long overlap makes a short race reproducible. These results establish one cause of unnecessary handoffs. They do not measure its frequency or explain every extra grant in [experiment 44](44-fills.md).

## How the worker distinguishes waiting work

A waiting process holds a shared signal lock. A scheduler checking the queue briefly attempts an exclusive lock. Previously, any conflict counted as a request. Now an uncontended poll still takes one attempt. On conflict the worker tries a shared lock. A conflicting exclusive owner at that instant rules out a simultaneous shared waiter. If the shared attempt succeeds, the worker releases it and probes again for demand. API errors take the conservative path. The GPU lease and the queue admission rules stay unchanged.

[Lean](../../VRAMShift/Automatic.lean) checks the 27 table entries, persistent demand, a peer holding the exclusive lock at the shared probe, and the empty retry. The proof assumes the lock operations report the specified conflicts. Owners can change between probes. A later arrival can wait for the next poll, and consecutive unrelated conflicts can still trigger a handoff.

The [Windows](../../evidence/auto-poll-4090.jsonl) and [Linux](../../evidence/auto-poll-4070.jsonl) recordings include the poll comparison, a real third client, simultaneous allocation growth, one client exiting, recovery after growth and repeated growth. Each checked 101 MiB per surviving client plus the third client before it exited. Stable clients returned to shared residency. Clients that kept growing required a new grant for each step through final verification.

## Two independent Qwen3 4B servers

Each run started two fresh llama.cpp processes with the same weights and compared both text and token IDs against direct CUDA on the same machine. Each included two warmup replies, four alternating replies to establish shared residency, then six alternating and six simultaneous replies. Across [five Windows runs](../../evidence/auto-poll-models-4090.jsonl) and [one Linux run](../../evidence/auto-poll-models-4070.jsonl), **all 108 replies matched**. In each managed run both servers kept the same three grants through the final twelve replies.

The first four alternating replies cost 3.06–3.32 s on Windows and 5.64 s on Linux with sharing, compared with 0.34 s and 0.81 s directly. The next twelve cost 1.02–1.34 s and 2.38 s with sharing, compared with 1.07 s and 2.45 s directly. Both workloads fit here. This is a residency and output check. One native run per machine cannot establish a throughput advantage.

The Linux server could say `offloaded 37/37 layers to GPU` with just CPU buffers when the CUDA runtime and cuBLAS were missing. We discarded that setup, verified a 2,375.91 MiB CUDA model buffer with the libraries present and repeated the tests. The [harness](../../experiment/auto_inference.py) now requires positive CUDA model storage and full layer offload. Both native controls and the final managed repetition per machine used this stricter check.

## Reproduce

24 December 2026. Windows build 26300, RTX 4090 24 GiB, driver 621.47, llama.cpp b13468 and 32,768 tokens per server. Linux Mint 22.3, RTX 4070 Laptop 8 GiB, driver 595.112.07, llama.cpp b13533 and 2,048 tokens per server. Qwen3 4B Q4_K_M SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5` on both.

Use an idle GPU and private, uninstalled workers. Compare `676d581` with this change. On Windows use `bash experiment/build_windows_tool.sh --inference`. On Linux use `bash packaging/linux-gate.sh build/poll /lib/x86_64-linux-gnu/libcuda.so.1` and point the harness at the resulting `libcuda.so.1`. The Linux baseline used the identical automatic source in the `37dea4c` kit. Each recording includes the worker digest.

```sh
python3 -B experiment/auto_performance.py --library WORKER --clients 2 --mib 101 --pairs 3 --sparse --scenario observe
python3 -B experiment/auto_inference.py --library WORKER --server SERVER --model MODEL --prime 2 --pairs 3 --context 32768
python3 -B tools/replay_automatic.py
```

Run `observe` against both workers. Repeat with `third`, `growth`, `exit`, `recovery` and `churn` on the updated one. For Linux inference substitute `--context 2048 --other-context 2048` to record both warmup replies. Repeat with `--native` in place of `--library WORKER`. The last command validates the archived results without a GPU.
