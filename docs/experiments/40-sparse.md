# Experiment 40 · Long contexts and automatic GPU handoffs

A short request can leave much of a long context window unused. Windows now checks which parts of the drained device memory actually contain data. **On a 32K Qwen server, private commit while parked fell from 7.99 to 3.55 GiB.** The worker reconstructs complete zero tiles on the GPU without storing a host copy. The app keeps its allocation addresses, token cache and launch settings.

## Two models sharing one GPU

We kept one llama.cpp server running Qwen3 4B at 32,768 tokens and a second running Muse Glimmer 1.5 30B at 131,072 tokens. We sent six requests in alternation, then six more in simultaneous pairs. The timed interval includes all switches required by those requests. The two processes stayed alive. We verified the generated token IDs and text against each model running alone under native CUDA with the same prompts in the same order.

| Time to finish | Previous automatic | Sparse snapshots | Time saved |
| --- | ---: | ---: | ---: |
| Six alternating replies | 18.08 s | 14.51 s | 19.8% |
| Three simultaneous pairs | 10.59 s | 9.07 s | 14.4% |
| All 12 replies | 28.68 s | 23.57 s | **17.8%** |

These are means over two launches per build, first in the original order and then reversed. In the first comparison the servers took six and five grants. In the reverse comparison both took six. We included all four runs, including the slower simultaneous pairs. The [native output reference](../../evidence/auto-mixed-4090.jsonl) ran one server at a time. It provides no concurrent native timing. These results compare two versions of VRAMShift.

## When both models fit

We also ran two copies of the same 32K Qwen server. The first four requests after warmup cover the exclusive turns the workers use to measure the workloads. After that both servers stayed resident at three grants each. Native CUDA could run both from the start.

| Mean total time | Native CUDA | Previous automatic | Sparse snapshots |
| --- | ---: | ---: | ---: |
| First four alternating replies | 0.32 s | 6.55 s | 4.32 s |
| Next six alternating replies | 0.50 s | 0.47 s | 0.48 s |
| Next three simultaneous pairs | 0.60 s | 0.58 s | 0.56 s |

The first four requests took **34.0% less time** than the previous automatic worker. Once both servers stayed resident, the timings were close. All [108 replies](../../evidence/auto-sparse-4090.jsonl) across six launches matched, including both warmups per launch. Private commit was sampled on the first process after the second server answered its warmup. It includes Windows and driver bookkeeping. It is distinct from physical RAM and from memory on the card.

## What changed

Only the automatic Windows handoff path scans for empty tiles. A drained block needs at least 16 MiB and a private, aligned mapping. A 256-thread CUDA kernel checks complete 2 MiB tiles. It borrows the readback buffer before the transfer workers start. A single set bit keeps a tile in the copy. A partial tail always gets copied. The worker reserves host space for the nonzero payload before unmapping anything. On restore it fills empty regions with zeros and reads back every byte, including the fills.

If the directory cannot be allocated or the scan is unavailable, the worker uses an ordinary snapshot. If the payload cannot be reserved, the worker keeps the original device mappings. Data patterns can change at every handoff. A busy cache may have few or no empty tiles. The [proofs and tests](../verification.md#sparse-snapshots-in-automatic-windows-sharing) describe the exact guarantees and assumptions.

## Dense data and contention

With two 12,544 MiB buffers on the 24 GiB 4090, four timed turns averaged **11.81 s before and 11.65 s after**. The small difference fits within the variation between rounds. The test writes a repeating byte pattern, with a new value every 4 MiB. Some chunks are zero even in this control. The kernel inverts the data each turn. The harness checks a marker each time and compares every byte at the end. The [new measurements](../../evidence/auto-sparse-dense-4090.jsonl) used the [earlier test procedure](38-automatic.md#faster-handoffs-under-memory-pressure), with the same two builds as the model comparison.

We also forced the empty regions to exchange places with the payload on every turn. Both [Windows](../../evidence/auto-sparse-pressure-4090.jsonl) and [Linux](../../evidence/auto-sparse-pressure-4070.jsonl) passed the same 101 MiB checks, including a tail shorter than one tile, growth, a third client, early process exit, sustained allocation churn and recovery. Use the [hardware and fault tests](../verification.md#sparse-snapshots-in-automatic-windows-sharing) to reproduce. The GPU kernel produced all 8,288 expected votes on each machine. Linux still uses CUDA's checkpoint and restore API and leaves the internal snapshot format to the driver.

## Single-server controls

The scanner stays idle during single-server inference. We ran [the single-server test](38-automatic.md#one-server-no-competing-work) with six greedy 96-token replies in each process. Timings exclude startup and warmup. All warmup and measured token IDs and text matched within each configuration.

| Workload | Native CUDA | Previous automatic | Current automatic |
| --- | ---: | ---: | ---: |
| [Windows, Qwen3.5 35B A3B Q6_K with llama.cpp expert cache](../../evidence/auto-sparse-solo-4090.jsonl) | 5.68 s | 22.86 s | 10.00 s |
| [Linux, Qwen3 4B Q4_K_M](../../evidence/auto-sparse-solo-4070.jsonl) | 7.25 s | Unchanged worker | 7.23 s |

**The 35B model stalled under Windows memory pressure.** The previous worker needed 40.13 s and 5.60 s. The current worker needed 14.37 s and 5.64 s. Direct CUDA needed 5.72 s and 5.64 s. One reply alone took 33.68 s on the previous build. We saw under 0.5 GiB free on the card during the slow runs. The log showed a 5,880 MiB expert cache. The worker never switched processes or ran a tile scan in this test. The observations do not establish what caused the stalls. Both workers had slower worst cases than direct CUDA.

Use `--suite original` and the default four threads and 4K context. On Windows add `--cpu-experts 19 --fit` to every launch. Run native, previous, current, current, previous, native. On Linux use native, current, current, native with llama.cpp 13533 on Linux Mint 22.3, kernel 7.0.0-44-generic, RTX 4070 Laptop 8 GiB and driver 595.112.07. The Linux gate hash still starts with `333f50b2`. These short runs check for regressions. They do not establish a speedup for one model.

### Other approaches we tested

* Batching copies of isolated host buffers did not improve on direct copies in the initial Windows and Linux trials.
* Parallel staging from a mapped file looked promising with immutable inputs. Requiring an idle CUDA stream ruled out nearly all eligible transfers in the 35B test. A callback variant caused the server to hold the GPU indefinitely under the existing safety policy. We discarded the variant. No automatic path pins an application's file or reads its host pointers early.
* Doubling or quadrupling the transfer tile size did not improve the 24.5 GiB Windows test. We kept the 32 MiB staging pool and its existing 2 MiB tiles.
* One initial 32K prototype created extra GPU turns. We moved the scan before the capacity observation and reused an idle buffer. In the final matched 32K test both builds needed three grants per server. External device usage and runtime allocations can still change admission.

## Reproduction

24 December 2026. Windows 10.0.26300, GeForce RTX 4090 24 GiB, driver 621.47. Development worker `19d4372` compared with `8ca7682`. Use the inference worker from each revision with the current [pair harness](../../experiment/auto_inference.py). The recorded DLL hashes start with `049de267` and `18f19a4b`, respectively. Use an idle machine and a clean test shell. The harness launches private instances of llama.cpp build 13468 on loopback, with all layers offloaded, one slot, three CPU threads, a fixed seed and 16 greedy tokens per reply. Startup and the first reply per server are excluded from timing. Prompt numbers and digests are in the recordings.

Provide existing local files. Set `$server`, `$qwen`, `$glimmer`, `$previous` and `$current` to the llama-server executable, Qwen3 4B Q4_K_M, Muse Glimmer 1.5 30B INT4 Q4_K, and the two DLL paths.

```powershell
$common = @('--server', $server, '--model', $qwen, '--context', '32768', '--pairs', '3')
$mixed = @('--other-model', $glimmer, '--other-context', '131072')
python -B experiment/auto_inference.py @common @mixed --native --reference-only
foreach ($dll in $previous, $current, $current, $previous) {
    python -B experiment/auto_inference.py @common @mixed --library $dll
}
python -B experiment/auto_inference.py @common --prime 2 --native
foreach ($dll in $previous, $current, $current, $previous) {
    python -B experiment/auto_inference.py @common --prime 2 --library $dll
}
python -B experiment/auto_inference.py @common --prime 2 --native
```

Run `python3 tools/replay_automatic.py` to check the recorded orders, output digests, timings, contexts and coverage offline. The Qwen model has SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`.
