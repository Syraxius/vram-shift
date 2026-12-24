# Experiment 43 · Sizing a cache under GPU memory pressure

**The same engine chose the same 5,880 MiB cache with and without a 1 GiB background allocation on Windows.** A launch-time reading of physical headroom gave it a reason to choose a smaller cache. This avoided a slowdown in two sets of six requests. Direct llama.cpp with the same settings achieved similar times.

## Where the time went

We used a 26.87 GiB Qwen3.5 35B A3B Q6_K model on one RTX 4090 with 24 GiB. An independent CUDA process kept a 1 GiB allocation active. Each column shows one launch, timed in seconds for six successive 96-token replies after startup and warmup.

| Prompts | Direct llama.cpp | Automatic worker | Sizing experiment | Direct, matching settings |
| --- | ---: | ---: | ---: | ---: |
| Original | 13.22 | 33.81 | 6.35 | 6.14 |
| Validation | 9.19 | 13.31 | 5.40 | 5.42 |

The experimental build let the engine choose 4,569 and 4,455 MiB respectively. All 48 measured token sequences and texts matched their direct controls. Startup took 8.87–10.88 s and the 32-token warmup took 0.48–1.74 s. The ordinary worker had a long stall in the first set. The slowdown also appeared in direct launches. A background allocation reproduces this kind of stall but does not establish what caused every [earlier outlier](40-sparse.md).

With the background process absent, direct llama.cpp took **5.85 s** and the experiment **5.93 s**. Their startup times were 8.99 s and 10.99 s. All 12 replies matched. There is no demonstrated gain on this idle control. A single launch per cell cannot estimate a typical speedup.

## What the driver reported

We kept a second CUDA context alive while a fresh process queried `cuMemGetInfo` before, during and after an independent 1 GiB allocation. Each number is the free byte count.

| GPU | Before | During | After |
| --- | ---: | ---: | ---: |
| Windows RTX 4090 | 24,154,996,736 | 24,154,996,736 | 24,154,996,736 |
| Linux RTX 4070 Laptop | 7,822,114,816 | 6,748,372,992 | 7,822,114,816 |

On this Linux machine the driver already accounted for the entire buffer. On Windows the [lab DLL](../../experiment/pressure_lab.h) samples [NVML](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceQueries.html) on the first successful query for the CUDA device, matched by UUID. The experiment is restricted to WDDM. For five seconds it reports the smaller of the observed physical headroom and the current driver answer, leaving total capacity unchanged. The sample can age as other processes allocate and free memory.

The [Lean model](../../VRAMShift/Automatic.lean) proves the resulting budget can only decrease under a positive, published, recent and smaller sample, and is the greatest feasible value under both readings in that window. It does not prove that a driver reading guarantees residency or that a framework will choose a numerically equivalent algorithm. [Earlier cache changes](39-fixed-input.md) changed outputs. The normal build continues passing through the driver's answer.

Other exploratory controls kept the full cache. Splitting large mappings at 64 MiB took 24.27 s. At 256 and 16 MiB, the load generator reached its cutoff before the trials ended. Those runs are excluded. Packing tiny allocations saved only 6 MiB in an idle launch and changed the allocation boundaries and buffer IDs visible through CUDA pointer queries. Neither change was enabled.

## Reproduction

24 December 2026. Windows build 26300, NVIDIA 621.47, i9-14900KF, 128 GiB RAM, llama.cpp build 13468. Linux Mint 22.3, kernel 7.0.0-44-generic, NVIDIA 595.112.07. The Linux result here tests memory reporting only. Use a clean shell on an idle machine with one visible card. Run `python -B experiment/pressure_driver.py` for the device comparison.

The baseline automatic DLL comes from `19d4372`. The sizing build uses the worker at `ad884f1` plus this experiment. With the [Windows build prerequisites](../../experiment/build_windows_tool.sh) run `bash experiment/build_windows_tool.sh --inference --pressure-lab` at the experiment revision. Keep `build/pressure-lab.dll` separate from all installed workers. The [recordings](../../evidence/pressure-4090.jsonl) identify both DLLs by SHA-256. Set `$server` and `$model` to the local executable and weights.

```powershell
$base = @('--server', $server, '--model', $model, '--pressure-mib', '1024')
python -B experiment/auto_pressure.py @base --suite original --library build/pressure-lab.dll
python -B experiment/auto_pressure.py @base --suite original --native
python -B experiment/auto_pressure.py @base --suite original --native --cache-mib 4569
python -B experiment/auto_pressure.py @base --suite original --library build/nvsb-apps.dll
```

For a new run replace 4569 with the actual first launch's `cache_mib`. Repeat with `--suite validation` in the order worker, lab, manual, native. Finish with the original set at `--pressure-mib 0` in the order native, lab. Use four threads, one slot, a 4,096-token context, 19 CPU expert layers and no prompt caching. The manual control also repeats the fitter's batch sizes, layer mode and CPU share for this build. The helper touches the buffer roughly every 100 ms and discards pressure trials that overrun its 52-second limit. No prompts or local paths enter the evidence. Run `python3 tools/replay_pressure.py` to check the controls, observations, prompt and reply digests and timings.
