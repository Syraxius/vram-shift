# Experiment 51 · Scheduling repeated graph launches from two CUDA processes

**Keep native scheduling as the default.** When two busy Windows servers each had one request slot, alternating short periods of CUDA graph submission improved group completion within the same processes. The benefit varied across fresh launches, and we found little benefit on the Linux laptop. Graph pacing is confined to a separate lab build.

If all the tasks use the same model, [one server with several slots](49-local-agents.md) still gives the engine a chance to batch them. This test covers two independent local processes. It measures inference for a code review, patch, tests and documentation. The worker sees CUDA calls, without reading prompts or changing model settings.

## Comparing policies inside the same processes

We measured the time from four simultaneous requests until all four replies arrived. A left the server's original CUDA scheduling in place. B enabled the adaptive policy. Both arms used the same VRAMShift processes and resident weights. Each pair of consecutive groups used identical inputs. Each cell averages eight groups in two launches with the order reversed.

| Workload per system | A · ordinary | B · adaptive | B finished sooner | Different replies out of 32 |
| --- | ---: | ---: | ---: | ---: |
| Windows · one slot per server | 4.100 s | 3.460 s | 8 of 8 | 0 |
| Windows · one slot, uneven work | 4.290 s | 3.874 s | 8 of 8 | 0 |
| Windows · two slots per server | 2.104 s | 1.855 s | 8 of 8 | 8 |
| Linux · one slot per server | 6.528 s | 6.529 s | 4 of 8 | 0 |
| Linux · one slot, uneven work | 7.918 s | 7.927 s | 3 of 8 | 0 |
| Linux · two slots per server | 3.452 s | 3.460 s | 2 of 8 | 0 |

[Windows records](../../evidence/auto-graph-crossover-4090.jsonl) · [Linux records](../../evidence/auto-graph-crossover-4070.jsonl)

**One slot on each Windows server.** Equal-length replies finished in 15.6% less time as a group. Time to the first complete answer fell from 2.04 to 1.60 s. The uneven requests took 9.7% less time overall, with first completion moving from 1.25 to 1.21 s. The average first token changed from 64 to 63 ms and 168 to 166 ms, respectively.

**Two simultaneous slots per Windows server.** Eight of 32 answers differed in token IDs or text between paired groups. The [same input schedule with plain llama.cpp](../../evidence/auto-graph-direct-4090.jsonl) also produced eight differences in 32 comparisons. This establishes variability in direct execution. It does not explain each difference or rule out an effect from pacing. We exclude this case from output-matched speedups.

## What happens on a fresh launch?

These runs start new servers for each scheduler. Each measurement averages the first two groups from each of two launches. The first group starts immediately after warmup. The first server may still need to return to VRAM. The direct column runs the same llama.cpp binaries without VRAMShift.

| Workload | Direct | Standard worker | Pacing build |
| --- | ---: | ---: | ---: |
| Windows · one slot per server | 2.737 s | 2.967 s | 2.407 s |
| Windows · one slot, uneven work | 3.367 s | 3.846 s | 3.983 s |
| Windows · two slots per server | 1.467 s | 1.464 s | 1.825 s |
| Linux · one slot per server | 6.763 s | 6.541 s | 6.573 s |
| Linux · one slot, uneven work | 8.137 s | 7.982 s | 8.006 s |
| Linux · two slots per server | 3.560 s | 3.507 s | 3.514 s |

[Windows launches](../../evidence/auto-graph-fresh-4090.jsonl) · [Linux launches](../../evidence/auto-graph-fresh-4070.jsonl) · [Extra Linux one-slot control](../../evidence/auto-graph-repeat-4070.jsonl)

The one-slot answers matched the same task and wave in both direct runs. Two standard-worker answers in the two-slot Windows comparison fell outside their direct references. The other managed replies matched. On Windows, direct one-slot group times varied from about 2.27 to 3.21 s across launches. The uneven comparison reversed direction relative to the same-process test. This is why the result depends on the comparison being made. The extra Linux control came from a launcher that omitted the uneven flag. We repeated the intended workload and verified prompt and completion counts separately.

## The scheduling rule

1. Only two already admitted processes with the same priority can signal each other. After eight closely spaced graph calls, a process advertises recent activity with a nonblocking OS range lock. The file contains no model data. Each slot uses a different offset range. A stale signal expires within 112 ms even if the process stops submitting.
2. Each process counts graph launches over at least 192 ms without waiting. A suitable launch rate permits a 512 ms trial. The two slots use alternating 64 ms windows. During the other slot's window the caller may wait once until the boundary if the peer is active and the ordinary queue is clear. It releases the host gate during the wait. Normal CUDA admission still runs afterward.
3. The trial includes all waiting time. Continuing requires at least 5% more graph launches per second locally. Otherwise the process backs off for two seconds. The metric estimates throughput only when successive graphs do similar work. The worker does not inspect model layers, rewrite kernels, adjust precision or assume a particular graph is an inference token.
4. A lock error disables the hint for that grant. An eligible delay never transfers memory, changes the lease or confers permission to execute. The [Lean model](../../VRAMShift/Pacing.lean) covers the requested delays, lock ranges and rate comparison. The OS, GPU driver and graph costs remain outside that proof. See [native checks](../../tests/auto_pacing_stub.c).

On Windows, [seven pressure and recovery controls](../../evidence/auto-graph-guard-4090.jsonl) still verified buffer contents and grant histories. [Muse Glimmer 1.5 30B and Qwen3 4B](../../evidence/auto-graph-pressure-4090.jsonl) still switched under memory pressure and matched the [independent reference replies](../../evidence/auto-join-pressure-4090.jsonl).

## Reproduce

24 December 2026. [Hardware and versions](45-polling.md#reproduce) match experiment 50. The standard control is the worker tested in `c696e51`. Build the optional libraries in a separate directory. Windows uses `bash experiment/build_windows_tool.sh --inference --graph-pacing` or `--graph-crossover` in place of `--graph-pacing`. These write `build/nvsb-pacing.dll`. On Linux use `bash packaging/linux-gate.sh OUT /lib/x86_64-linux-gnu/libcuda.so.1 --graph-pacing` or `--graph-crossover` with the correct absolute driver path. Keep each binary separately.

Use [the four-client harness](../../experiment/auto_fanout.py) and [the same model, seed and streaming settings](50-arrival.md#reproduce). The default test asks for 128 tokens per task. `--uneven` adds 48 queue submissions to the input and requests 64, 256, 96 and 160 tokens. The first server handles 160 tokens and its peer handles 416. Both servers retain 2,048 context tokens per slot.

```sh
python experiment/auto_fanout.py --server SERVER --model MODEL --servers 2 --library WORKER --delay-ms 0 --single-slot
python experiment/auto_fanout.py --server SERVER --model MODEL --servers 2 --library CROSSOVER --crossover ABBABAAB --single-slot
python -B -m tools.replay_pacing
```

For fresh launches use direct, standard, pacing, pacing, standard, direct. Replace `--library WORKER` with `--native` for direct execution. For crossover runs, keep the default 400 ms delay after warmup, prime both servers, wait 250 ms between groups and repeat with `BAABABBA`. Both processes acknowledge each group in their disposable logs. We retain the requested waits and digests. Use the same two orders with `--native` to measure natural variation. For both designs add `--uneven` to the one-slot command or remove `--single-slot` for the two-slot test. All checked-in timings exclude model startup and intentional gaps.
