# Experiment 46 · Avoid a second trip through RAM when both apps fit

The [previous scheduler](45-polling.md) needed two successful handoffs per client to establish a stable footprint. For a quiet app, we can take two readings during its first exclusive turn. This eliminates one save and restore per qualifying process.

## Two Qwen3 4B servers

Each row averages two launches. We started the servers one at a time and warmed each with one request. The first column of times covers the next four alternating requests, including every handoff they trigger. The second covers six alternating and six simultaneous requests with both servers resident. Each reply had 16 tokens.

| Platform | Worker | First four | Next twelve | Grants per server at end |
| --- | --- | ---: | ---: | ---: |
| [Windows RTX 4090](../../evidence/auto-idle-models-4090.jsonl) | Direct CUDA | 0.32 s | 1.09 s | — |
| | Previous | 3.14 s | 1.08 s | 3 |
| | Idle check | 1.75 s | 1.05 s | 2 |
| [Linux RTX 4070 Laptop](../../evidence/auto-idle-models-4070.jsonl) | Direct CUDA | 0.82 s | 2.45 s | — |
| | Previous | 5.60 s | 2.38 s | 3 |
| | Idle check | 2.90 s | 2.38 s | 2 |

The first four took **44% less time on Windows and 48% less on Linux** compared with the previous worker. Direct CUDA finished those requests fastest. Startup and the first two warmup requests are outside the timed comparison. All 216 responses including warmups matched native text and token IDs on the same machine. Two repetitions cannot resolve small steady-state differences.

## Which checks still run?

A real waiter and a quiet first grant trigger the check. The worker measures at a safe boundary, briefly reopens the application gate while retaining exclusive GPU access, then checks again at a second safe boundary at least 32 ms later. This can add a polling interval at first contention. No sampling runs just because a solo app is idle.

The [Windows worker](../../experiment/auto_windows.h) checks the submission generation. The [Linux worker](../../experiment/auto_linux.c) checks recent activity, including readers that arrived as the gate closed. A missed reading, intervening call, excessive drift, unconfirmed drain or busy checkpoint cannot qualify the pair through this path. The readings must be positive and agree within 32 MiB on the same capacity. Each peak is limited to half the card after reserving 1 GiB. Every checkpoint still needs a successful release. Restore checks and slot locks continue to apply. After shared growth, both fresh observations still require separate exclusive grants.

[Lean](../../VRAMShift/Automatic.lean) verifies the decision tables, minimum interval, matching activity, capacity and drift bounds. It assumes correct telemetry and activity observations. No observation predicts future memory growth. The [native tests](../../tests/auto_pair_stub.c) check expiry, reuse, drift and every combination of flags. The [driver fixture](../../tests/test_auto_linux.py) simulates a clean return, a 64 MiB change, and a busy lock between observations.

## Pressure controls

- [Windows](../../evidence/auto-idle-gates-4090.jsonl) and [Linux](../../evidence/auto-idle-gates-4070.jsonl) both retained two grants under a competing poll. Both clients yielded to a new third client. We checked simultaneous growth, exit, recovery, repeated growth and 101 MiB per surviving client.
- [Windows, Qwen3 4B and Muse Glimmer 1.5 30B](../../evidence/auto-idle-pressure-4090.jsonl) still needed six and five grants. Twelve replies took 20.10 s before and 20.08 s after. Every output matched the corresponding native history.
- [Linux, two 4,352 MiB allocations](../../evidence/auto-idle-pressure-4070.jsonl) still required four grants each. Four alternating operations took 8.52 s before and 8.51 s after. All 8.5 GiB passed readback in every run.

## Reproduction

24 December 2026. Follow [experiment 45](45-polling.md#reproduce) for the exact GPUs, drivers, llama.cpp builds, Qwen file, contexts and commands. Compare `d3a606b` against the automatic workers in this experiment. Recordings identify binaries by SHA-256. For the paired servers run native, previous, updated, updated, previous, native. Run all six 101 MiB scenarios on the updated workers.

On Windows use the [mixed-model commands](40-sparse.md#reproduction) with a native reference followed by previous, updated, updated, previous. On Linux run `python3 -B experiment/auto_performance.py --library WORKER --mib 4352 --pairs 2` in the same four-worker order. Replay with `python3 -B tools/replay_automatic.py`.
