# Experiment 49 · How should four coding tasks share a local GPU?

If the tasks use the same model, start with **one server and multiple request slots**. The inference engine can batch the requests, and the weights only need to be loaded once. If the tasks need separate processes, [VRAMShift can keep compatible servers resident](48-fanout.md).

These experiments exercise the local inference part of an agent workflow. They time four short requests for a code review, patch, tests and documentation. Real agents can spend additional time on tools, coordination and longer prompts. Remote model inference uses the provider's GPU.

## A single model with four incoming requests

All four requests arrive at once. A server with one slot handles them in a queue. A server with four slots can batch them. The table shows mean wall time until the last reply, over four bursts in two fresh launches per configuration. Each reply contains 128 generated tokens.

| Workload | Direct, 1 slot | Direct, 4 slots | VRAMShift, 1 slot | VRAMShift, 4 slots |
| --- | ---: | ---: | ---: | ---: |
| [Muse Glimmer 1.5 30B · Windows 4090](../../evidence/auto-fanout-glimmer-4090.jsonl) | 10.03 s | 2.95 s | 9.81 s | 2.97 s |
| [Qwen3 4B · Windows 4090](../../evidence/auto-fanout-queue-4090.jsonl) | 2.29 s | 0.87 s | 2.53 s | 0.93 s |
| [Qwen3 4B · Linux 4070 Laptop](../../evidence/auto-fanout-queue-4070.jsonl) | 6.44 s | 2.07 s | 6.44 s | 2.07 s |

**The batching gain belongs to llama.cpp.** VRAMShift leaves the engine's slot count alone. The smaller differences between direct and managed times varied between launches. With four Glimmer slots the first stream began around 305 ms with VRAMShift, compared with 99 ms at one slot. Faster group completion can cost first-token latency.

Each slot had 2,048 context tokens here, so four slots used a larger total context pool. A second control held the server at four slots and changed only request timing. With VRAMShift, sending Qwen requests one at a time took [2.23 s on Windows](../../evidence/auto-fanout-shared-4090.jsonl) and [6.57 s on Linux](../../evidence/auto-fanout-shared-4070.jsonl). Overlapping the requests took 0.78 s and 2.07 s. Direct timings were 2.46 to 0.92 s and 6.56 to 2.07 s, respectively.

### Output checks

The harness verifies the requested slot, token count and stream completion. It compares hashes of the token IDs and text for the same task, wave and batching configuration. Changing the batch can change greedy decoding even in direct runs.

- In the queue comparison all 64 managed Qwen replies matched at least one of the two corresponding direct results. Two Windows task outputs varied between direct four-slot runs. The fixed-four-slot timing control matched all 64 managed replies.
- For Glimmer, 16 of 16 managed one-slot replies and 15 of 16 managed four-slot replies matched a direct result. One task also varied between the two direct four-slot launches. The cause of the unmatched reply remains open. Use this comparison for timing only. These short completions are not a coding quality score.

## Keep total context capacity fixed

We repeated the queue comparison with the same total KV cache limit for both configurations. The multi-slot server used a single shared pool. A startup check required the server to report both the requested slot count and the full per-request context limit. Concurrent requests compete for that pool. Four slots do not quadruple the available memory.

| Workload | Total tokens | Direct, 1 slot | Direct, 4 slots | VRAMShift, 1 slot | VRAMShift, 4 slots |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Glimmer with vision projector and adapter · Windows](../../evidence/auto-fanout-pool-4090.jsonl) | 131,072 | 12.59 s | 3.48 s | 10.44 s | 3.35 s |
| [Qwen3 4B · Linux](../../evidence/auto-fanout-pool-4070.jsonl) | 16,384 | 6.42 s | 2.00 s | 6.43 s | 1.99 s |

These are short text prompts. We did not test four long conversations filling the pool. Each one-slot time covers two bursts in a single launch. Each four-slot time includes six bursts in three launches, counting the [Windows repeats](../../evidence/auto-fanout-pool-variance-4090.jsonl) and [Linux repeats](../../evidence/auto-fanout-pool-variance-4070.jsonl). The gain from batching appears with both launch methods. The one-slot samples are too few to attribute a difference to VRAMShift.

Five of eight Glimmer outputs and six of eight Qwen outputs varied across the three concurrent direct launches. Comparing each managed reply with all direct replies for its task and wave, 24/24 Glimmer and 16/24 Qwen outputs matched. These results do not establish output equivalence in concurrent batches. All one-slot replies matched.

Keeping four shared slots configured but sending one request at a time restored exact matches for all eight replies per device. [Windows](../../evidence/auto-fanout-pool-serial-4090.jsonl) took 14.27 s direct and 14.38 s managed. [Linux](../../evidence/auto-fanout-pool-serial-4070.jsonl) took 6.41 and 6.44 s. This isolates the variation to overlapping requests in these runs. It does not identify the numerical cause or rule out an effect from scheduling.

## When requests need independent processes

With one slot on each of two Qwen servers, two of the four requests must wait. On [Linux](../../evidence/auto-fanout-single-4070.jsonl) the updated worker reduced the mean from 12.10 s to 6.50 s. Direct took 6.75 s. On [Windows](../../evidence/auto-fanout-single-4090.jsonl) the mean changed little, from 3.10 to 3.06 s. Direct took 3.17 s. The 96 timed outputs matched the direct references.

**Immediate startup matters.** We also ran the two-server, two-slot test once per configuration with no idle interval after warmup. [Windows](../../evidence/auto-fanout-immediate-4090.jsonl) averaged 2.10 / 2.65 / 1.89 s for direct, previous and updated. [Linux](../../evidence/auto-fanout-immediate-4070.jsonl) averaged 3.58 / 6.51 / 6.52 s. The Linux servers had no quiet interval to qualify before the first burst and took turns through both bursts. Applications need no artificial delay. The worker waits for evidence before sharing. [Experiment 50](50-arrival.md) checks the working set during active requests and repeats this comparison in both orders.

The original alternating [Windows](../../evidence/auto-fanout-alternating-4090.jsonl) and [Linux](../../evidence/auto-fanout-alternating-4070.jsonl) cases still reached two resident servers after one restore. The [larger Glimmer and Qwen pair](../../evidence/auto-fanout-pressure-4090.jsonl) still switched on the 4090 and matched the [independent reply history](../../evidence/auto-join-pressure-4090.jsonl). [Two 4,352 MiB buffers](../../evidence/auto-fanout-pressure-4070.jsonl) still took turns on the 8 GiB laptop and verified all 8.5 GiB.

## Reproduce

24 December 2026. Use [experiment 48's setup](48-fanout.md#reproduce), worker `80ca6fa` and previous worker `6884943`. The base Glimmer file was `Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf`, SHA-256 `ded20b3bb3e98b9872a53e6e4c59b4b2e4c77d793c9559ac5c534d415addeb91`. No adapter or projector was attached for the first table. The Qwen file and driver versions are [listed here](45-polling.md#reproduce).

- Queue test. Run `experiment/auto_fanout.py` with `--servers 1 --single-slot` and then `--servers 1`. Repeat this pair in direct, updated, updated, direct order.
- Fixed four slots. Use `--servers 1 --serial` then `--servers 1` in the same order.
- Fixed total context. Add `--context-pool 131072` on Windows or `--context-pool 16384` on Linux with `--servers 1`. Use `--single-slot` or `--shared-kv`. The latter requires a server build with `--kv-unified-per-slot`. The Windows check used the Glimmer b4db4eb runtime with its matching vision projector and adapter via `--mmproj` and `--lora`. The Linux check used the same Qwen build as above. Both used flash attention and disabled the CPU prompt cache. Run direct four, direct one, managed one, managed four. Repeat four slots in direct, managed, managed, direct order. Finally use `--shared-kv --serial` once per launch method.
- Separate servers. Follow experiment 48 with `--single-slot`. For the immediate control, remove `--single-slot`, add `--delay-ms 0` and run direct, previous, updated.
- Follow [experiment 47](47-join.md) for the alternating and pressure checks. Run `python -B -m tools.replay_fanout` to validate the recordings and recompute timings.
