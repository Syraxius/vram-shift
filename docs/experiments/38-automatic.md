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

## Keeping a warm pair resident

Two compatible processes can keep their CUDA contexts resident together after each has demonstrated a stable working set. This is automatic in source builds. Neither process names nor model metadata enter the decision.

We repeated the Qwen3 setup above with [four extra alternating requests](../../experiment/auto_inference.py) before the twelve measured replies. Run with `--prime 2`. Compare native CUDA, the shorter-wait build at `9fe5279`, then the pair build, and reverse the order. The mean of the two rounds includes the same requests for each build. The sixteen-reply column includes the four extra requests. Neither column includes starting the servers or their initial warmup.

| Platform | Mode | First four | Next twelve | All sixteen |
| --- | --- | ---: | ---: | ---: |
| [Windows RTX 4090](../../evidence/auto-pair-4090.jsonl) | Native CUDA | 0.33 s | 0.91 s | 1.24 s |
| | Automatic, exclusive | 3.47 s | 7.13 s | 10.60 s |
| | Automatic, warm pair | 3.15 s | 0.92 s | 4.08 s |
| [Linux RTX 4070 Laptop](../../evidence/auto-pair-4070.jsonl) | Native CUDA | 0.82 s | 2.45 s | 3.28 s |
| | Automatic, exclusive | 6.39 s | 14.65 s | 21.04 s |
| | Automatic, warm pair | 5.57 s | 2.39 s | 7.96 s |

All 192 replies, including the first four per run, matched their native text and token IDs on the same device. In both rounds the pair stayed at three grants per process during the last twelve replies. The exclusive control continued to eight and seven grants. Avoiding repeated transfers accounts for the improvement. Native CUDA finished the sixteen requests sooner on both machines. The first few switches are still expensive. Two rounds cannot resolve small differences in warm throughput.

### Admission and pressure

The first grant is exclusive. Two exclusive observations of a nonzero footprint must agree within 32 MiB on the same capacity. The larger sample must fit in half the device after reserving 1 GiB. Windows considers global usage and tracked allocation spans. Linux uses the [NVIDIA Management Library](https://docs.nvidia.com/deploy/nvml-api/group__nvmlDeviceQueries.html) on a single GPU, matched by PCI bus ID. Unavailable measurements keep the exclusive policy. This estimate includes unrelated usage and can reject pairs that would fit.

Each reader needs a shared lease and its own OS-locked slot. A separate lock serializes admission. Windows rechecks free space before mapping. Linux rechecks after CUDA has unlocked. A failed restore retains its grant while retrying. An observed allocation that might increase the working set requires exclusive access, either by securing both slots or by parking and returning as a writer. The two clients serialize CUDA stream capture regions. External allocations, hidden driver use and CUDA entry points outside the interception surface are outside the memory bound. A process that cannot safely park can delay a waiting peer.

[Windows pressure tests](../../evidence/auto-pressure-4090.jsonl) and [Linux pressure tests](../../evidence/auto-pressure-4070.jsonl) used `auto_performance.py --mib 64 --pairs 3` with each of `--scenario growth`, `--scenario exit` and `--scenario third`. We requested simultaneous growth, killed one reader before its peer grew and killed a cold third process after both warm clients parked. All surviving buffers matched. In a separate exclusive run with `--pairs 2`, two 12,544 MiB allocations on Windows and two 4,352 MiB allocations on Linux each received four grants. We verified 24.5 GiB and 8.5 GiB respectively after alternating. Those are sums across two processes.

Two development failures informed the final design. Initializing NVML inside a checkpoint blocked the Linux worker in the CUDA driver. The [driver fixture](../../tests/auto_driver.c) now aborts on that ordering. Escalating every graph capture to exclusive access also reproduced the expensive original switching pattern. The final tests use a capture guard instead. Replay the recorded comparisons with `python3 tools/replay_automatic.py`.

## Faster handoffs under memory pressure

On the same Windows RTX 4090, two ordinary CUDA processes each allocated 12,544 MiB. Together they required 24.5 GiB on a 24 GiB card. Both versions kept exclusive turns. We changed the save and restore pipeline, leaving the kernel and verification rules alone.

| Automatic worker | Four alternating turns, round 1 | Round 2 | Mean |
| --- | ---: | ---: | ---: |
| Serial save at `98dfa81` | 13.54 s | 13.77 s | 13.66 s |
| Four save workers, two slots each | 11.40 s | 11.41 s | 11.41 s |

The new path took **16.5% less time** across the two rounds. Each worker can overlap a CUDA transfer in one slot with host work on the other. Eight pairs of 2 MiB upload and readback buffers use the previous 32 MiB staging budget. Serial fallback remains available if pinned storage runs out. The automatic worker continues to compare the restored bytes before admitting calls.

Reproduce with `python experiment/auto_performance.py --library PATH --mib 12544 --clients 2 --pairs 2` on an idle card with enough host memory. Run the previous and current DLLs in both orders. Each timed turn includes the handoff, a kernel that inverts the allocation, synchronization, a marker check and the command round trip. Initialization, the first untimed step per client and a final independent check of every byte are outside that timer. Both processes received four grants in every run. See the [four samples and DLL hashes](../../evidence/auto-transfer-4090.jsonl) or run `python3 tools/replay_automatic.py`. The percentage applies to switches between two large buffers.

A related correctness change on both platforms counts a memory observation once per successful handoff. On Linux a busy driver can return to the same lease several times before parking. On Windows a failed host allocation can do the same. The Linux fixture forces a retry and confirms that the client still holds an exclusive grant.

## Linux driver call overhead

The original Linux gate took a mutex on entry and return, then read the clock for each CUDA call. Ordinary calls now use one of 16 independent counters. The scheduler samples activity and closes every counter to new readers before a checkpoint. Growth, graph capture, symbol lookup and calls with opaque lifetimes still pass through the mutex. An app needs no configuration to use this path.

Each [trial](../../experiment/auto_dispatch.c) measures wall time divided by completed calls. The single thread checks the actual current context 500,000 times. Four host threads each make 500,000 calls and verify that their own threads have no current context. The kernel test launches 20,000 dependent, single-thread increments on the same stream, synchronizes, then reads and checks the final counter. We ran each build twice in opposite orders on the Linux RTX 4070 Laptop. The table reports the median of ten samples per build after one warmup per process.

| Median elapsed ns per call | Native CUDA | Automatic at `1f73829` | Automatic with striped counters |
| --- | ---: | ---: | ---: |
| Context query, one host thread | 5.04 | 49.09 | 20.71 |
| Context query, four threads combined | 2.54 | 236.74 | 7.96 |
| Kernel launch including the final synchronization amortized across the batch | 1,571.35 | 1,571.55 | 1,455.91 |

The four-thread figure measures aggregate throughput. Direct CUDA remains the lowest overhead for context queries. Kernel timings overlapped and varied by run. We make no inference speed claim from this test. See the [samples and gate hashes](../../evidence/auto-dispatch-4070.jsonl). Reproduce with `python3 experiment/auto_dispatch.py BEFORE/libcuda.so.1 AFTER/libcuda.so.1` on an idle Linux GPU. Replay with `python3 tools/replay_automatic.py`.

The new build matched all 16 native Qwen replies in a follow-up, including the four priming requests. It also passed the growth, third arrival, process exit and 8.5 GiB checks above, plus 26 full-buffer checks with three clients and an abrupt owner exit. A [CPU stress test](../../tests/auto_readers_stub.c) covers 33 threads sharing 16 counters, counter saturation, cancellation and 4,096 drain races.

## One server, no competing work

A fast driver call helps only when it changes request time. We tested stock llama.cpp with one server, one slot, four CPU threads, 4,096 tokens of context and an empty prompt cache. Each process warmed up with one 32-token reply. All measured requests used greedy decoding with 96 generated tokens. We compared the returned token IDs and text for each prompt within each configuration, including warmup. Startup and warmup have separate timings in the recordings.

| Workload | Replies per run | Native CUDA | Automatic sharing | Sum of first-token times, native / automatic |
| --- | ---: | ---: | ---: | ---: |
| [Windows, Qwen3.5 35B A3B Q6_K, 26.87 GiB](../../evidence/auto-solo-4090.jsonl) | 6 | 16.397 s | 16.093 s | 5.541 / 5.383 s |
| [Same configuration plus llama.cpp expert cache fitting](../../evidence/auto-solo-fit-4090.jsonl) | 6 | 5.686 s | 5.634 s | 1.805 / 1.797 s |
| [Linux, Qwen3 4B Q4_K_M](../../evidence/auto-solo-4070.jsonl) | 12 | 14.640 s | 14.638 s | 0.699 / 0.685 s |

Each row averages two runs per build in opposite orders. Native and automatic matched on all 120 measured replies across the three tests, including the previous Linux gate (14.640 s). The differences in total time are small. **The cache setting belongs to llama.cpp.** Changing that setting changed two of the six outputs even on native CUDA. Compare across columns within a row. The Windows model exceeded VRAM through llama.cpp's own CPU expert placement. The server reported full layer offload with expert tensors placed separately.

Reproduce with the existing local model and server builds listed above. Run the [solo harness](../../experiment/auto_solo.py) once for each library. On Windows use the [35B GGUF](../oversize.md#llamacpp-expert-placement) and llama.cpp build 13468. Compare native, automatic, automatic, native. Repeat with an additional `--fit` on every invocation. On Linux use build 13533 and the same Qwen3 4B model as in the pair test. Use native, previous, current, current, previous, native. The [requests](../../experiment/oversize_probe.py) include Python, SQL, translation, structured data and log analysis.

```sh
python experiment/auto_solo.py --server SERVER --model GGUF --native --suite original --cpu-experts 19
python experiment/auto_solo.py --server SERVER --model GGUF --library DLL --suite original --cpu-experts 19
python3 experiment/auto_solo.py --server SERVER --model GGUF --native --suite short
python3 experiment/auto_solo.py --server SERVER --model GGUF --library SO --suite short
```

The Windows worker here is the transfer build at `1f73829`. The Linux comparison covers that revision and `fde3dea`. Use `python3 tools/replay_automatic.py` to verify the run order, timing bounds, settings, prompt fingerprints, token counts and response digests. Every automatic process stayed on a single grant.

## Returning to shared residency after growth

One temporary allocation used to force a warm client into exclusive turns for the rest of its life. Both workers now discard the old measurement on the next exclusive grant. After growth, each fresh measurement requires an exclusive grant with no further observed growth. Two consecutive eligible measurements can restore shared residency, subject to the same capacity, admission and restore checks as before. Observed growth, unavailable measurements or an invalid sample break the streak. A client cannot use the old measurements to rejoin.

Two clients each kept a 256 MiB buffer. After warming up, both requested an extra 4 MiB, wrote and checked it, then freed it. We timed eight alternating pairs of kernel calls, including all handoffs needed to qualify again. Each step checks a changing marker. Full readback follows timing. Values are the mean sum of the eight pairs in two opposite run orders.

| GPU | Native CUDA | Previous worker | Requalifying worker | Less time vs previous |
| --- | ---: | ---: | ---: | ---: |
| [Windows RTX 4090](../../evidence/auto-recovery-4090.jsonl) | 11.52 ms | 2,345.49 ms | 837.02 ms | 64.3% |
| [Linux RTX 4070 Laptop](../../evidence/auto-recovery-4070.jsonl) | 45.52 ms | 6,312.29 ms | 2,385.78 ms | 62.2% |

This isolates a scheduling cost with small CUDA buffers. Native CUDA can hold both buffers from the start. Neither initial qualification nor the simultaneous growth itself is in the timed interval. Keeping the clients resident avoided all further transfers by the fourth pair on both platforms. In a negative control with 64 MiB buffers and a new allocation on **every** turn, both clients continued to alternate exclusively through the final readback.

Run the [harness](../../experiment/auto_performance.py) with `--mib 256 --pairs 3 --scenario recovery`. Use `--native`, then `--library WORKER` with the previous and new libraries, then reverse the three runs. The previous Windows build was `1f73829` and the previous Linux build was `fde3dea`. Repeat once with the new library and `--mib 64 --pairs 3 --scenario churn`. Run `python3 tools/replay_automatic.py` to check the grant sequences, timing coverage and byte counts.

Both new workers also passed the simultaneous growth, third arrival and peer exit checks. A follow-up with the real models above matched the native tokens and text on all 16 two-server replies per machine, six single-server replies on Windows and twelve on Linux. Both pairs remained at three grants per process after priming. Those inference checks establish output agreement on these prompts. The percentage savings in the table apply only to the allocation test.

## A local LLM answers during a ComfyUI video job

We tested the original automatic worker and the new one on the same 8 GiB RTX 4070 Laptop. Each trial started two fresh processes. First, llama.cpp answered a short deterministic question. Then ComfyUI rendered a nine-frame reference clip. The LLM answered again. During a second render, **at step 6 of 24**, we sent the same question to the LLM. It returned all 16 tokens before the video finished. ComfyUI resumed the original prompt ID, then the LLM answered once more. We checked that both original processes were still running.

Across eight trials, **all 32 replies matched in text and token IDs**. All 16 clips matched the nine reference frames after RGB decoding, including all eight interrupted renders. Both processes regained the GPU. This comparison tests interruption and restoration when sharing a small card. It does not measure simultaneous GPU execution.

| Automatic worker | Reference render | Reply during render | Interrupted render including reply |
| --- | ---: | ---: | ---: |
| Earlier, `b9bc9735` | 16.70 s | 2.93 s | 16.54 s |
| Updated, `7f453115` | 15.58 s | 2.96 s | 16.91 s |

Each cell is the mean of four launches. We kept all observations, including the first 20.19 s reference render. The new worker averaged 28 ms longer to answer and 374 ms longer to finish the interrupted render. Reference times varied by several seconds. We count the matched results as a correctness check and make no speedup claim for this workload. The first render in each process includes model setup. Comparing the two render columns would confound interruption with warmup.

### Reproduction and timing

- Linux Mint 22.3 x86-64, NVIDIA driver 595.112.07, one visible GPU. The [original gate](../../evidence/linux-automatic-4070.json) shipped in the earlier local development kit. The candidate used the same controller and fresh Linux gates built on the laptop from `ddeedec`. [Results in run order](../../evidence/auto-render-4070.jsonl) identify both libraries by SHA-256.
- llama.cpp b13533, Qwen3 4B Q4_K_M, high priority, 2K context, one slot, three CPU threads. ComfyUI d165b10, normal priority, PyTorch 2.11.0+cu128, Wan 2.1 1.3B FP16, 320 × 192 pixels, seed 42, no custom nodes or workflow caching. See [environment and commands](../verification.md#linux-mid-render-test).
- Run [auto_render.py](../../experiment/auto_render.py) with `--result FILE.json` and a fresh output file per trial. Use earlier, updated, updated, earlier, then reverse the worker labels and repeat. The harness uses a temporary profile and removes its own servers and outputs. The result file contains timings, grant counts and digests.
- Measure from submitting the prompt to successful history retrieval, polling every 200 ms. Frame download and decoding happen afterward. The reply timer covers the entire HTTP completion request and is part of the second render time. Run `python3 tools/replay_automatic.py` to check both orders, progress steps, grant histories, token counts and digests.
