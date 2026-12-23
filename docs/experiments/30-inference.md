# Experiment 30 · Does compact mode speed up inference?

**The engine used 208 MiB less tracked GPU memory. Reply speed was essentially unchanged.** The [small-buffer benchmark](29-compact.md) spent most of its time allocating and freeing memory. During generation, the model kept its working set resident across requests. No VRAMShift handoff occurred.

[Experiment 31](31-inference-scaling.md) follows up with a smaller GPU expert cache, measured CUDA copy volume and a CPU placement comparison.

[Measurements](../../evidence/inference-4090.json) · [Offline replay](../../tools/replay_inference.py) · [Windows runner](../../experiment/basalt_inference.py)

## Results

Two rounds ran the same 12 requests with a fixed 9,000-slot expert cache. The second round reversed the order. The first two timing columns sum wall time for all 12 replies in each round. The next column averages the two sums of time to first token. Decode throughput uses the six 192-token replies in each round, dividing their combined token count by total engine-reported decode time.

| Mode | First round | Reverse order | First tokens per round | Decode tokens/s |
| --- | ---: | ---: | ---: | ---: |
| Basalt alone | 6.164 s | 6.165 s | 1.581 s | 324.43 |
| Standard worker | 6.203 s | 6.152 s | 1.558 s | 325.03 |
| Compact worker | 6.156 s | 6.154 s | 1.551 s | 325.87 |

- Standard and compact produced identical token sequences on **24 of 24** paired requests. Compact finished sooner on 4 of 12 and then 6 of 12. Its mean suite time fell 0.36%, and the advantage reversed in round two. The tuning policy kept standard.
- All three modes matched on the 192-token replies. Some shorter outputs from long prompts varied. Basalt alone differed from the standard worker on one prompt in round one and three in round two. Two replies also changed between native runs. Use the native full-suite times for context only.
- After every measured request, the worker reported **39 reclaimable mappings** with compaction and **143** without. Tracked mapping charges fell by 208 MiB on each pair. These counters exclude untracked device memory and do not measure peak usage.
- With automatic sizing, native Basalt chose 10,240 expert slots, the standard worker 9,091 and compact 9,178. Native took 6.588 s, standard 5.696 s and compact 5.856 s. Respectively 10 and 8 of the 12 managed replies differed from native. We excluded these runs from the speed comparison.

## Where the time went

Two additional compact processes used a profiling DLL. Subtracting the warmup counters gave 25.34 and 24.03 ms across the measured sections in 6.147 and 6.111 s of replies. The first run recorded 82,676 CUDA submissions after warmup. Gate entry and exit accounted for 10.83 ms, context checks 7.05 ms, mapping and freeing 6.22 ms and snapshot setup, memory queries and polling another 1.24 ms. Both recorded zero time in save and restore. These counters include some CUDA calls and polls outside request timing. They cover selected CPU intervals, so their sum cannot establish total overhead or a recoverable speedup.

We screened 11 additional launch configurations on the fixed compact worker. The [CUDA queue settings](https://docs.nvidia.com/cuda/cuda-programming-guide/05-appendices/environment-variables.html#cuda-device-max-connections) used one or four connections, or 16 with double queue scaling. We also varied speculative windows, suffix lookup, prompt processing and CPU participation in prefill. No setting passed the existing policy.

- Disabling the short-prompt path reduced summed first-token time from 1.547 to 1.247 s, but four outputs changed. Disabling CPU participation in prefill changed six. Equal output length alone would have missed all four short-prompt differences.
- Requesting speculative windows of 4, 6, 8 and 10 produced reported values of 6, 8, 8 and 8 respectively. Check the engine's effective configuration before attributing a change to a launch flag.
- An explicit short-read cutoff of 64 repeated the engine default. A fresh set of 12 prompts also matched with that explicit setting and the default, with a 1.2% difference in total time. This repeat used a different prompt set from the main comparison.

For a faster single-app path, measure waits for streamed weights and the work per generated token. Separate prompt processing from generation and preserve the model's precision, cache budget and output checks. A faster allocator alone gave little benefit here.

## Reproduce

On 23 December 2026 we ran Windows 10.0.26300, RTX 4090 24 GiB, driver 621.47, Core i9-14900KF, 128 GiB RAM, Basalt RTX40 v0.3.10 (`581ff0bab5`) and the Qwen4-35B-A3B-Unbound-NVFP4 pack (34,384,265,959 bytes). The worker came from a development tree based on `d433ab5`. The archive includes executable digests, launch order, counters and all 288 timed requests from 24 processes. The last profile run checked a change to how the profiler reads the query counter. The normal worker DLL was byte-identical across the rebuild.

Run the offline checks without models or a GPU. The last two commands use a development CLI with its Lean policy. The distinct case IDs identify separate rounds of the same prompts.

```sh
python3 tools/replay_inference.py
mkdir -p build
for suite in a b settings; do
  python3 tools/replay_inference.py --tune "$suite" > "build/infer-$suite.json"
done
vramshiftctl tune confirm build/infer-a.json build/infer-b.json
vramshiftctl tune compare build/infer-settings.json
```

For a hardware rerun, build the Windows workers with `bash experiment/build_windows_tool.sh --inference --costs` in the [development environment](../alpha.md#reproduce-the-desktop). Use the engine's Python environment with psutil and its CUDA runtime on PATH. Set the following PowerShell variables to the trusted engine root and local pack. Use a fresh private output directory. The companion logs can contain local paths.

```powershell
$root = 'C:\bench\basalt'
$model = 'C:\bench\model.basalt'
$python = Join-Path $root '.venv\Scripts\python.exe'
foreach ($run in 'native-a','original-a','compact-a','compact-b','original-b','native-b') {
    $mode = $run.Split('-')[0]
    & $python -B experiment\basalt_inference.py --root $root --model $model --execute `
        --mode $mode --dll build\nvsb-apps.dll --out "build\$run.json"
    if ($LASTEXITCODE -ne 0) { throw "Failed $run" }
}
```

For other runs use the archive's `mode`, `--slots`, `--setting` and optional `--fresh`. Only the two profile runs use `build\nvsb-costs.dll`. The recorded processes used below-normal priority on logical CPUs 16–23 under a local CPU guard. The runner leaves CPU affinity and priority to the caller. It needs one idle GPU with over 20 GiB free, over 48 GiB free system RAM and no existing Basalt process. It launches an isolated engine over pipes and keeps the worker active throughout.

Each process warmed up with one 48-token reply. The main sequence alternated prefill fixtures of 256, 1,024, 2,048, 512, 1,536 and 3,072 tokens with the engine's conversation, structured and prose fixtures, cycling twice. Long prompts allowed 96 new tokens and short prompts 192. The separate fresh set used other offsets and allowed 64 new tokens. All runs disabled prompt caching and checked zero reused tokens. Wall time spans submission through DONE, excluding model load and status polling. The first token is the first token received on the pipe. SHA-256 covers the complete comma-separated sequence of generated decimal token IDs without a trailing newline. No prompts or replies are stored in the archive.
