# Experiment 32 · Faster inference when experts run on the CPU

**With eight efficiency cores and a fixed GPU expert budget, 12 replies took 15.44 s instead of 21.06 s.** A second set of 12 fresh prompts took 10.37 s instead of 15.06 s. The seven-worker spread launch won all 24 comparisons and every generated token matched. Two independent settings account for the improvement. Basalt controls the CPU worker count. The [experimental VRAMShift launcher](../oversize.md#tune-cpu-offload) chooses which logical CPUs the application can use.

![Time for 12 replies with two worker counts and two CPU layouts, using a 4,096-slot GPU expert cache.](../media/cpu-inference.svg)

[Raw timings and token digests](../../evidence/inference-placement-4090.json) · [Offline replay](../../tools/replay_placement.py) · [Core discovery](../../experiment/cache_layout.py) · [Measured transfer volume](31-inference-scaling.md#why-the-cache-budget-matters)

## What changed?

On 23 December 2026 we used the [Windows inference fixture](30-inference.md#reproduce) on an i9-14900KF with 128 GiB RAM and an RTX 4090, Windows build 26300, driver 621.47. Basalt RTX40 v0.3.10 (`581ff0bab5`) ran Qwen4-35B-A3B-Unbound-NVFP4 with the development compact worker based on `d433ab5`. Each process ran below normal priority with an eight-efficiency-core limit. We kept CPU and GPU clock settings unchanged. The controller never handed the GPU to another app during these measurements.

The first eight eligible cores (16–23) shared two L2 caches. The spread choice (16, 17, 20, 21, 24, 25, 28, 29) shared four. Each L2 group on this CPU has 4 MiB. Changing CPU placement also changes which physical cores execute the work, so cache capacity alone cannot explain the difference. The launcher identified the same spread set from the [Windows CPU topology](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-system_cpu_set_information). The controlled runs used the same processor class. These results compare explicit configurations within a CPU limit. They do not measure a gain over unrestricted default Basalt.

| Change at 4,096 GPU expert slots | Original prompts | Fresh prompts |
| --- | ---: | ---: |
| Four to seven workers, first eight cores | 21.06 → 17.35 s | 15.06 → 11.91 s |
| Same seven workers, spread CPUs across twice as many L2 caches | 17.35 → 15.44 s | 11.91 → 10.37 s |
| Combined reduction in total request time | 26.7% | 31.1% |
| Combined reduction in summed first-token time | 24.6% | 31.8% |

The archive covers 252 timed requests across 21 completed launches. Each launch starts with one warmup. Totals exclude model loading and warmup. Every request had zero prompt reuse. The original suite alternates long prompts and short prompts. Decode rate for the six 192-token replies rose from 96.22 to 132.16 tokens/s, computed from 1,152 generated tokens divided by total engine-reported decode time. The fresh suite uses different inputs and shorter responses. Compare settings within each column.

The chart uses the repeat seven-worker spread runs. We also ran that profile before the four-worker controls. Those earlier totals were 15.37 and 10.44 s. These additional runs reuse the same inputs and controls. They check repeatability and launch order. They do not add new prompts. Only the comparison between two seven-worker runs isolates the layout change.

## Further tuning

- With the spread layout, five workers took 18.00 s, six 16.48 s and seven 15.37 s on the original suite. Going from six to seven reduced time by 6.8% on the original prompts and 6.9% on fresh ones. We left room for a host thread inside the eight-core budget.
- The [thread experiment](../../experiment/thread_layout.py) measured busy threads across warmup and assigned the busiest group to distinct CPUs. Hard affinity took 15.31 s and preferred-CPU hints took 15.93 s versus 15.37 s with normal scheduling. With six workers, isolating the startup leader on a separate L2 took 16.66 s with individual assignments and 16.96 s with a shared mask for the rest. None qualified. Two initial attempts stopped during warmup because the fixture requested an incorrect Windows access flag. Both were rerun after the fix. All assignments were limited to the disposable child.
- With 9,000 expert slots, six and seven workers took 5.96 and 5.89 s on the spread layout. A 1.2% reduction missed the 5% threshold. **Keep a larger GPU cache when it fits.** The 4,096-slot experiment models a workload with substantial CPU offload on the same hardware.
- At 2,048 expert slots, spreading the same seven workers reduced time from 26.340 to 22.455 s on the original prompts and from 17.396 to 14.525 s on fresh prompts. We reversed the launch order for the fresh suite. The spread layout won all 24 comparisons with matching tokens. We imposed this tighter cache limit on the same 4090.

The [Lean placement theorems](../../VRAMShift/TransferProofs.lean) assume the eligible CPUs are distinct and ordered as a permutation with one representative of each cache first. They show that the selected subset fits the supplied budget and covers every cache if enough CPUs are selected. OS enumeration, actual scheduling, measurements and speed remain empirical.

## Reproduce on hardware

Use the [Windows runner and setup](30-inference.md#reproduce) with an isolated engine and an idle GPU. For the main comparison, prefix the runner with the [cache launcher](../oversize.md#tune-cpu-offload). Use `--first` before the separator for the contiguous layout. On this machine `--eligible 16-31` and `--core-class efficiency` selected the same eligible cores. The local guard checked the effective CPU mask inside the child. Choose a count and class that match your hardware.

```powershell
& $python experiment/cache_layout.py --core-class efficiency --count 8 -- `
  $python experiment/basalt_inference.py --root $root --model $model --mode compact `
  --dll build/nvsb-apps.dll --slots 4096 --workers 7 --out build/placement.json --execute
```

Use a new output file each time. Repeat with the baseline and then with `--fresh` on both sides. Leave per-thread assignment off for the chart runs. For the diagnostic trials only, use `--placement fixed`, `hint`, `isolate` or `split`. These options use [Windows thread affinity](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadaffinitymask) or a preferred processor after warmup. The release binaries do not activate these experiments.

## Offline replay

```sh
python3 tools/replay_placement.py
mkdir -p build
for suite in combined combined-fresh seven seven-fresh layout layout-fresh small small-fresh large; do
  python3 tools/replay_placement.py --tune "$suite" > "build/placement-$suite.json"
done
vramshiftctl tune confirm build/placement-combined.json build/placement-combined-fresh.json
vramshiftctl tune confirm build/placement-seven.json build/placement-seven-fresh.json
vramshiftctl tune confirm build/placement-layout.json build/placement-layout-fresh.json
vramshiftctl tune confirm build/placement-small.json build/placement-small-fresh.json
vramshiftctl tune compare build/placement-large.json
```

Use a development CLI and its matching policy binary. A suggestion applies only to the same engine, CPU allowance, cache budget and other launch conditions. The CLI compares measurements without modifying your installation.
