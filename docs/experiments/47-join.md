# Experiment 47 · Let a returning client join a resident process

The returning server needs its data back. The server already using the GPU can often leave its allocations in place. With two Qwen3 4B processes we cut the number of full restores needed to reach simultaneous residency from two to one.

## First four replies after warmup

| Machine | Direct CUDA | Two restores | One restore | Time saved vs two |
| --- | ---: | ---: | ---: | ---: |
| [RTX 4090 · Windows](../../evidence/auto-join-models-4090.jsonl) | 0.34 s | 1.77 s | 1.06 s | 40% |
| [RTX 4070 Laptop · Linux](../../evidence/auto-join-models-4070.jsonl) | 0.82 s | 2.91 s | 1.58 s | 45% |

The next twelve replies took 1.02, 1.13 and 1.05 seconds on Windows, and 2.45, 2.38 and 2.41 seconds on Linux in the same order. All 216 replies matched the corresponding direct text and token IDs. Startup and the initial request per server are outside these timings. Direct CUDA remained quicker for this pair that fits. Each round includes fresh processes and the same prompt history.

## What changes

A cold client arriving behind an exclusive owner can take the shared lease and **both** resident slots when the owner parks. Only one client can submit work at that point. The original client, if already qualified, may ask to join without holding either slot. It gives up on the invitation after at most 72 polls with five-millisecond sleeps, or earlier for regular demand. Neither client uses a saved profile or communicates through its inference API.

The resident client needs [two stable readings](46-quiet.md) under exclusive access, a waiting joiner, no ordinary waiter and a safe boundary. Windows uses its existing context completion check. Linux confirms that CUDA locked the process and returned to the running state before checking memory again. The resident then releases one slot and keeps the other. The joiner must still own a slot, pass the ordinary restore controls and wait for a verified restore before admitting submissions. Both apps keep the original growth and capture guards.

The [Lean model](../../VRAMShift/Automatic.lean) proves that owning both slots excludes a second reader, returning one slot preserves admission of the original owner, two distinct owners cannot grow concurrently and the two observed bounds fit with the reserve. These results assume OS lock exclusion, valid memory observations and complete interception of the relevant growth events. The [lock fixture](../../tests/auto_pair_stub.c) checks partial acquisition, competing demand and a departed joiner. The [Linux driver fixture](../../tests/test_auto_linux.py) checks a resident transition without a save, and a 64 MiB drift that requires parking.

## Pressure and reproduction

[Windows](../../evidence/auto-join-gates-4090.jsonl) and [Linux](../../evidence/auto-join-gates-4070.jsonl) both retained the original processes with two grants for the first app and one for the second. A third arrival still parked both. Growth, repeated allocations, recovery, overlapping polls and exit preserved all checked bytes.

The [Qwen and Muse comparison](../../evidence/auto-join-pressure-4090.jsonl) averaged 21.33 seconds before and 21.40 seconds after. Each worker had one run with an extra grant. The [8.5 GiB Linux test](../../evidence/auto-join-pressure-4070.jsonl) averaged 8.49 and 8.51 seconds. Neither comparison shows a throughput gain under that pressure.

24 December 2026. Repeat [experiment 46](46-quiet.md#reproduction) with the same hardware, drivers, server binaries, models and run orders, using `9e3a7a5` as the previous worker. The recorded worker hashes start with `f042e171` and `0bb3074c` on Windows, `ff56af1a` and `86d19afb` on Linux. Use `python3 -B tools/replay_automatic.py` to check the recorded controls offline.
