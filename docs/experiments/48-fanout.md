# Experiment 48 · Four local coding tasks at once

A coding agent can ask for a bug review, a patch, tests and documentation in parallel. When those requests hit two local inference processes, a few MiB of extra workspace used to make one process evict the other. Both servers now stay resident through both bursts in this test.

This measures **local inference**. The test harness sends requests directly to unmodified llama.cpp. It runs no Codex sessions, tools or cloud inference. It measures time to receive the replies, without assessing their usefulness.

## Two independent servers, two request slots each

Each burst ends when the last of four 128-token replies arrives. Lower is faster. Means cover four bursts per configuration on each computer.

| Device | Direct llama.cpp | Previous VRAMShift | Updated VRAMShift | Less time vs previous |
| --- | ---: | ---: | ---: | ---: |
| [Windows · RTX 4090 · 24 GiB](../../evidence/auto-fanout-paired-4090.jsonl) | 1.725 s | 2.284 s | **1.579 s** | 31% |
| [Linux · RTX 4070 Laptop · 8 GiB](../../evidence/auto-fanout-paired-4070.jsonl) | 3.559 s | 6.489 s | **3.445 s** | 47% |

All 96 timed replies in this comparison matched the corresponding direct token IDs and text on the same machine. These two launches per configuration measure the improvement over the previous scheduler. They give little evidence for a speed advantage over direct inference.

**Latency and startup costs matter.** The first stream started later than with the previous build, from 43 to 65 ms on Windows and 107 to 145 ms on Linux. Counting process startup, warmup, a 400 ms idle interval and both bursts gives 7.40 / 8.58 / 7.29 seconds on Windows and 10.09 / 17.02 / 10.96 seconds on Linux, in table order. This sum excludes the harness reading the status files. The first process still needs a restore.

## Why a small allocation could cause a large transfer

1. A qualified server signals interest while parked. Its peer can check for a stable working set while idle, after a real allocation. An interest signal alone cannot trigger a save. A real waiter still takes precedence. The returning process still needs the OS lease, a free slot and the normal restore checks.
2. On Linux the driver reserved about 380 MiB on the laptop. The old calculation included those same bytes in both servers' footprints. [NVML v2](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) lets us deduct that reservation once from physical capacity. The worker leaves the free count unchanged, keeps external usage in the estimate and requires coherent byte counts. Older drivers keep the conservative v1 path.
3. Each process can spend up to 64 MiB of unused space in its own half of usable VRAM on the first pairing. The device reserve remains 1 GiB. For example, an 8 MiB CUDA virtual-memory allocation during parallel inference on Windows now fits this allowance. Ordinary device allocations and sized virtual-memory handles consume rounded bytes under the submission lock. Failure and free never refund bytes. Capture, unknown sizes, unsupported growth and exhaustion use the existing exclusive path.

[Lean](../../VRAMShift/Automatic.lean) proves the rounding, cumulative debit and two-reader bounds, plus the standby decisions. These proofs assume that the sampled footprints bound the initial allocations and the driver honors the size model. The Linux worker budgets requests in 2 MiB units. Hidden driver allocations and competing external processes can change actual free memory. [Native fixtures](../../tests/auto_pair_stub.c) cover non-power-of-two units, overflow, malformed telemetry, capture and slot ownership.

The [Windows](../../evidence/auto-fanout-guard-4090.jsonl) and [Linux](../../evidence/auto-fanout-guard-4070.jsonl) hardware checks allocated, filled, checked and freed sixteen 4 MiB buffers per server without another grant. Request seventeen forced exclusive access. The original 202 MiB also verified byte for byte. Separate tests exercised a third process, polling collisions, 68 MiB growth, repeated churn, recovery and process exit.

## Reproduce

24 December 2026. [Hardware, drivers, llama.cpp builds and Qwen3 4B Q4_K_M checksum](45-polling.md#reproduce). Use 2,048 context tokens per request slot and three CPU threads per server. The [harness](../../experiment/auto_fanout.py) warms each process with 32 tokens, waits 400 ms, then issues two bursts against a small Python queue. Each request names its server slot. Streaming uses greedy decoding, seed 42, prompt caching disabled and exactly 128 generated tokens. A barrier releases all four clients together. Each finish time includes dispatch delay from that barrier.

Run direct, previous (`6884943`), updated, updated, previous, direct in fresh processes on an otherwise idle GPU. Supply the worker DLL on Windows or `libcuda.so.1` on Linux. Use a separate profile for each run. The harness isolates the automatic worker and records time, counts and SHA-256 digests without storing conversations.

```sh
python experiment/auto_fanout.py --model MODEL --server LLAMA_SERVER --servers 2 --native
python experiment/auto_fanout.py --model MODEL --server LLAMA_SERVER --servers 2 --library WORKER
python experiment/auto_performance.py --library WORKER --mib 101 --sparse --pairs 3 --scenario scratch
python -B -m tools.replay_fanout
```

Repeat the buffer command with `observe`, `third`, `growth`, `exit`, `recovery` and `churn` for the other checks. The last command replays the checked-in records on a CPU.
