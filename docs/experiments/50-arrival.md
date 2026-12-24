# Experiment 50 · Parallel requests while the GPU is busy

Four local coding tasks arrived as soon as the second model server finished warming up. The first server was parked and the second was busy. The previous scheduler looked for an idle interval to decide if the two servers could share VRAM. On the laptop, that interval never came during the test.

The updated worker can check the working set while its peer waits for a real request. Both servers stayed resident after the first restore on both systems. The test uses unmodified llama.cpp. The CUDA worker receives no prompts, model identities, slot counts or framework settings.

## How long until all four answers arrive?

Each row compares the same model, hardware and concurrency settings. Each cell is mean wall time over four groups of requests, with two groups per fresh launch. Timings start at the client barrier, after warmup. The direct column runs llama.cpp without VRAMShift. Previous refers to the [prior automatic worker](48-fanout.md). Each server has its own copy of Qwen3 4B Q4_K_M.

| System and request slots per server | Direct | Previous | Updated | Change vs previous |
| --- | ---: | ---: | ---: | ---: |
| [Linux · RTX 4070 Laptop · 2 slots](../../evidence/auto-arrival-live-4070.jsonl) | 3.545 s | 6.462 s | 3.503 s | 45.8% less time |
| [Linux · RTX 4070 Laptop · 1 slot](../../evidence/auto-arrival-queue-4070.jsonl) | 6.755 s | 11.420 s | 6.570 s | 42.5% less time |
| [Windows · RTX 4090 · 2 slots](../../evidence/auto-arrival-live-4090.jsonl) | 2.125 s | 2.185 s | 2.032 s | 7.0% less time |
| [Windows · RTX 4090 · 1 slot](../../evidence/auto-arrival-queue-4090.jsonl) | 4.147 s | 3.862 s | 3.971 s | 2.8% more time |

**Use one server when all tasks need the same model and can share a process.** [One server with four slots](49-local-agents.md) can batch the work and keep a single set of weights. Two processes are useful for separate server instances. Here we used the same model twice to control the comparison. These are measurements of local inference. They exclude agent coordination, tool execution and remote APIs.

### What changes for the person waiting?

With two slots per server, the first Windows group fell from 2.26 s to 1.95 s. The second stayed near 2.11 s because even the previous build had already established residency. On Linux the two groups fell from 6.46 s each to 3.56 and 3.44 s. The earlier worker had to restore both processes again.

| Two slots each | First token, previous → updated | First complete answer, previous → updated | Launch, warmup and both groups, direct / previous / updated |
| --- | ---: | ---: | ---: |
| Linux | 101 → 170 ms | 4.12 → 3.15 s | 9.69 / 16.77 / 10.84 s |
| Windows | 77 → 82 ms | 1.44 → 1.79 s | 7.87 / 8.35 / 8.01 s |

Windows illustrates a tradeoff. Sharing earlier helped the group finish sooner while the first answer took longer. With one slot each, the first completed Windows answer took 1.69 s versus 0.73 s previously. Startup still includes the first handoff. These few runs support a reduction in repeated handoffs on Linux. They do not establish a consistent advantage over direct execution when all the models fit.

## How admission works

1. The parked process keeps an interest signal. A second, short-lived OS lock identifies an actual request during its bounded wait for a free slot. An active probe requires both signals, a first owner holding both slots, a measurable allocation and no regular waiter.
2. The owner checks memory at two safe call boundaries at least 32 ms apart. It lets submissions proceed between checks. A potential allocation increase discards the earlier observation, even if the allocation fails. The worker allows one restart. Another increase, an unverified reading or drift above 32 MiB ends the attempt.
3. The ordinary safety checks still apply. Windows checks the CUDA context marker. Linux locks and unlocks the driver and reads memory again after unlocking. A successful check can release a single reservation in place. It cannot trigger a checkpoint, evict an app or authorize the returning process to submit work by itself.
4. The returning process must acquire its lease and slot. Each measured footprint and its temporary allocation allowance must fit in half the usable capacity after the 1 GiB margin. Each allowance is capped at 64 MiB. Larger or unsupported growth requires exclusive access. An ordinary queue retains priority.

[Lean](../../VRAMShift/Automatic.lean) proves the decision rules, timing condition, growth latch and combined capacity bound for two histories of temporary allocations. The [verification notes](../verification.md) cover assumptions about the driver and native code. The Linux fixture also checks a busy driver, drift before and after the lock, a cancelled request and another waiter arriving during the drain.

## Controls and output checks

All 128 timed managed answers across the two-server comparisons matched the token IDs and text from a direct run for the same machine, task and group. The two direct Windows runs with two slots differed on one of eight answers. All other direct pairs agreed. The two additional launches with a 400 ms pause on [Windows](../../evidence/auto-arrival-rested-4090.jsonl) and [Linux](../../evidence/auto-arrival-rested-4070.jsonl) matched all 16 earlier reference answers. The replay checks each task separately.

With one process, four slots and **serial** requests, the busy-pair code is inactive. [Linux](../../evidence/auto-arrival-single-4070.jsonl) averaged 6.55 / 6.54 / 6.54 seconds per group for direct, previous and updated. [Windows](../../evidence/auto-arrival-single-4090.jsonl) averaged 3.00 / 2.65 / 2.38 s. Even the two previous Windows launches differed by about 0.75 s. All 64 managed answers matched the direct controls. We attribute no single-server speedup to this change.

The [Windows](../../evidence/auto-arrival-guard-4090.jsonl) and [Linux](../../evidence/auto-arrival-guard-4070.jsonl) controls checked byte integrity through concurrent polling, a third process, memory growth, process exit, recovery, churn and scratch exhaustion. The [8 GiB laptop](../../evidence/auto-arrival-pressure-4070.jsonl) still took turns with two 4,352 MiB buffers and checked all 9,126,805,504 bytes. The [24 GiB desktop](../../evidence/auto-arrival-pressure-4090.jsonl) alternated Muse Glimmer 1.5 30B at 131,072 tokens and Qwen3 4B at 32,768. The replies matched their [separate reference histories](../../evidence/auto-join-pressure-4090.jsonl).

## Interrupting a real video job on Linux

The laptop ran Qwen3 4B alongside ComfyUI and Wan 2.1 1.3B for [eight independent trials](../../evidence/auto-arrival-render-4070.jsonl). At step 6 of 24 the client asked Qwen a question. On every run, the reply arrived while the same prompt ID was still in progress. Both original server processes survived. All 144 decoded frames matched their corresponding positions and all 32 replies matched in both generated text and token IDs, including the [earlier references](../../evidence/auto-render-4070.jsonl).

| Four launches per worker | Uninterrupted first render | Mid-render reply | Second render including interruption |
| --- | ---: | ---: | ---: |
| Previous | 16.34 s | 2.94 s | 16.68 s |
| Updated | 16.66 s | 2.91 s | 16.85 s |

The main result here is continuity. The two servers still took turns under pressure. The first render includes cold work, so subtracting it from the second would give a misleading interruption cost.

Use the [mixed workflow procedure](../verification.md#linux-mid-render-test) with isolated profiles. The controller and kit came from `c696e51`. For the earlier worker, we staged a separate test kit with the three CUDA library copies from `0cade07`, verified all other files against the new kit and generated its own development manifest. An initial staging attempt failed package validation before launching CUDA. We ran updated, previous, previous, updated, then reversed that order of workers for the last four runs. The replay checks both order and worker identities.

## Reproduce

24 December 2026. Use the [hardware, server builds and Qwen file](45-polling.md#reproduce) and [private launch procedure](48-fanout.md#reproduce). Use the worker from `0cade07` for the previous version. Keep 2,048 context tokens per slot, three CPU threads per server, a 32-token warmup and four 128-token streamed completions per group. The harness sends a review, patch, test and documentation task with greedy sampling, seed 42 and no prompt cache. Run direct, previous, updated, updated, previous, direct. Substitute `--native` for `--library WORKER` for direct runs. Use `--single-slot` for the queued comparison. For the single-process control use `--servers 1 --serial` and omit `--delay-ms 0`.

```sh
python experiment/auto_fanout.py --server LLAMA_SERVER --model MODEL --servers 2 --delay-ms 0 --library WORKER
python -B -m tools.replay_arrival
```

The replay checks the archived server and worker hashes, model identity, context sizes, task order, output digests, grant history and elapsed times without a GPU.
