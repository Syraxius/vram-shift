# Experiment 31 · Scheduling CPU work during GPU inference

**A local 35B model finished 23.2% sooner on the original prompts and 25.3% sooner on fresh prompts when much of its expert work ran on the CPU.** We kept the same eight-core budget. Using six expert workers and spreading the available CPUs across four L2 caches helped when the GPU expert cache held 4,096 slots. At 9,000 slots the same changes did not qualify.

[Experiment 32](32-inference-placement.md) compares a seventh worker, automatic core discovery and per-thread placement on the same machine.

[Raw observations](../../evidence/inference-scaling-4090.json) · [Offline comparison](../../tools/replay_inference_scaling.py) · [CPU layout launcher](../../experiment/cache_layout.py) · [Windows fixture](../../experiment/basalt_inference.py)

## Separate the two effects

We chose eligible efficiency cores on one i9-14900KF. The first eight shared two 4 MiB L2 caches. Taking two cores from each of four groups gave the process access to four caches. The operating system still schedules individual threads. The program has no exclusive claim on those caches.

Every row below used one RTX 4090, the same 4,096-slot cache, the same eight logical CPU allowance and the same 12 requests per suite, excluding warmup and startup. The original suite includes six 192-token replies. Decode throughput divides their combined 1,152 generated tokens by the engine's total reported decode time for those replies. The fresh suite uses 12 other prompts with up to 64 generated tokens.

| Engine and launch | Expert workers | Original | Decode tokens/s | Fresh |
| --- | ---: | ---: | ---: | ---: |
| Basalt alone, first eight | 4 | 21.147 s | 95.38 | — |
| Basalt alone, first eight | 6 | 18.269 s | 110.57 | — |
| VRAMShift compact, first eight | 4 | 21.323 s | 95.68 | 14.817 s |
| VRAMShift compact, first eight | 6 | 18.318 s | 110.03 | 12.608 s |
| VRAMShift compact, spread | 4 | 20.289 s | 99.69 | — |
| VRAMShift compact, spread | 6 | **16.387 s** | **123.72** | **11.068 s** |

- **Worker count** is an engine setting. Going from four to six improved the original managed run by 14.1%. Basalt alone saw a similar gain. These are explicit counts under a CPU limit. We did not time the engine's unconstrained default.
- **CPU placement** is independent of the engine. Holding the six-worker setting fixed, spreading the eight logical CPUs cut time by 10.5% on the original requests and 12.2% on fresh ones. Every reply finished sooner, with identical token hashes. The automatic launcher then repeated the original suite in reverse order, taking 16.339 s spread and 18.200 s contiguous. Repeating the contiguous fresh run after the spread run took 12.558 s.
- **Combined**, the six-worker spread profile beat the four-worker baseline on all 24 requests. Time to first token summed across each suite fell from 6.026 to 4.739 s and from 8.382 to 6.239 s. This compares two managed launches. Any engine can try the CPU layout independently of VRAMShift. The experiment cannot isolate cache capacity from effects of CPU placement such as contention and clock speed.

## Why the cache budget matters

The same model and precision ran with a 6,913 MiB expert cache at 4,096 slots and a 15,189 MiB cache at 9,000 slots. These were explicit limits on the same card. Compare output digests within each budget. Basalt can round CPU and GPU work differently.

| Slots | Prompts | GPU hit rate during decode | Host-to-device requests in MiB |
| ---: | --- | ---: | ---: |
| 4,096 | Six short prompts with long replies | 72.69% | 12.06 |
| 4,096 | Six long prompts | 58.25% | 26,705.48 |
| 9,000 | Six short prompts with long replies | 99.33% | 12.05 |
| 9,000 | Six long prompts | 94.61% | 9,886.02 |

The [volume profiler](../../experiment/copy_volume.py) counts bytes requested through intercepted one-dimensional CUDA copy calls. The table covers entire requests, including prefill. Internal graph traffic, mapped CPU reads, two-dimensional copies and driver migrations are outside that count. The hit rates use total hits divided by total lookups. We saw the same copy counts and byte totals per prompt group for four and six workers at 4,096 slots. Feeding the CPU expert pool more effectively helped even though little explicit upload traffic appeared during the short-prompt requests.

At 9,000 slots, four workers and the first eight cores took 6.115 s. Spreading the four-worker case took 6.079 s and one reply changed. Increasing to six workers on the first eight cores took 5.891 s and one reply changed. Keep the high-residency baseline. The smaller cache is useful for studying offload, and reducing an already working 9,000-slot cache to 4,096 would slow down this model.

Two further comparisons at 9,000 slots tested moving experts and scheduling GPU prompt work. Basalt's adaptive tier reported about 2,047 MiB of incoming swaps, and the suite ran in 5.925 s versus 6.207 s with fixed placement. Eight replies differed. Processing prompts in 1,024-token chunks took 6.266 s versus 6.115 s with automatic chunks. Three replies differed. We also tried disabling CUDA graphs. Basalt explicitly rejected that setting with its CPU expert pool before serving requests. No time is assigned to that attempt.

## Reproduce

The [previous experiment](30-inference.md#reproduce) documents the hardware, engine, input fixtures and measurement boundaries. The same machine, 34,384,265,959-byte pack, driver, worker DLL and settings applied here on 23 December 2026, except for the recorded changes. All GPU runs used Windows. The archive gives launch order and digests for 22 completed processes with 264 timed requests, plus the reason the direct-launch test stopped before inference. One status poll during the fixed-placement timing run returned zero memory counters. We use no memory totals from that run.

The development launcher reads the [Windows cache relationships](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-cache_relationship) or Linux sysfs. It uses each shared L2 group once before picking another logical CPU from the same group. Supply eligible, equivalent cores on the same NUMA node and avoid SMT siblings. It checks the current affinity mask and requires a single processor group on 64-bit Windows. It can run any trusted command. Keep the main app configuration unchanged during an affinity comparison. A launch without this helper restores normal scheduling.

The commands below assume the lab CPU numbering. Choose a suitable list for your own system. Use Python with psutil. Omitting a child command prints a preview. The lab used a separate below-normal Windows job with a hardware error guard. The helper alone changes only the CPU affinity of its own process and passes it on to the child.

```powershell
python experiment/cache_layout.py --eligible 16-31 --count 8 --first
python experiment/cache_layout.py --eligible 16-31 --count 8
python experiment/cache_layout.py --eligible 16-31 --count 8 -- python experiment/basalt_inference.py `
  --root $root --model $model --dll build/nvsb-apps.dll --mode compact `
  --slots 4096 --workers 6 --execute --out build/spread-6.json
```

Repeat with `--first` before the command separator for a contiguous baseline. Use a new output file for every run. Add `--fresh` to the fixture for the new prompts. For the trace runs, build with `bash experiment/build_windows_tool.sh --inference --volume` and use the separate `build/nvsb-volume.dll` with `--setting timing`. Each idle status request samples cumulative counters. The first sample follows warmup. The normal worker has no volume counters.

## Replay and verify

```sh
python3 tools/replay_inference_scaling.py
mkdir -p build
for suite in original fresh layout6 fresh6 combined combined_fresh large; do
  python3 tools/replay_inference_scaling.py --tune "$suite" > "build/$suite.json"
done
vramshiftctl tune confirm build/original.json build/fresh.json
vramshiftctl tune confirm build/layout6.json build/fresh6.json
vramshiftctl tune confirm build/combined.json build/combined_fresh.json
vramshiftctl tune compare build/large.json
```

The [Lean results](../../VRAMShift/TransferProofs.lean) prove that combining two separately qualifying measurement sets preserves the total-time, majority, output, regression and phase thresholds. A passing combined total alone can hide a failing round. These proofs assume the supplied measurements. They do not establish hardware speed or equivalence for unseen prompts.
