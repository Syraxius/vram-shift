# Experiment 34 · Planning for two jobs on one GPU

With CPU offload on an 8 GiB RTX 4070 Laptop, distributing the same eight CPU cores differently and overlapping two independent requests cut total time by **32.1%**. The all-GPU control finished fastest on this model. There, overlap saved no time and the controller declined it.

[Measurements](../../evidence/planning.json) · [Replay](../../tools/replay_planning.py) · [Linux runner](../../experiment/joint_linux.py) · [Windows runner](../../experiment/joint_windows.py) · [CLI](../cli.md#plan-a-shared-launch) · [Proofs](../../VRAMShift/Planning.lean)

![Time to both replies using 18 GPU layers on the background server.](../media/linux-planning.svg)

## Linux results

Two llama.cpp servers used the same Qwen3 4B model. One generated 32 tokens, the other 64. Each had four efficiency cores. The first ran with 18 GPU layers to exercise CPU offload. The second used full GPU offload. At 80 ms we either submitted the second request or waited until the first reply finished. All times are sums across complete pairs. Model startup and warmup are excluded. The stopwatch stops at the later reply.

| Core layout | Wait for the first reply | Overlap | Time saved by overlap |
| --- | ---: | ---: | ---: |
| One shared L2 cache per server | 62.01 s | 55.94 s | 9.8% |
| Both servers use both L2 caches | 48.54 s | 42.10 s | 13.3% |

- **One request at a time.** The 32-token replies alone took 51.90 s on the first layout and 38.29 s on the second. Both servers stayed warm. The other server waited.
- **Both optimizations.** The 21.7% gain from CPU placement and the further 13.3% from overlap compound to 32.1%. Overlap made the background reply take longer. With the spread layout, its total went from 38.29 to 42.10 s.
- **New input.** Each controller admitted both of its calibration rounds. We restarted the second row with the measured study and checked a seventh prompt pair. Across two repeats this went from 9.10 s sequentially on the first layout to 6.03 s with both changes. All matched comparisons produced identical token IDs and text. These four held-out comparisons are excluded from the table.
- **All-GPU control.** With both servers at `-ngl 99`, six pairs finished in 7.79 s sequentially and 7.85 s concurrently. Five of six overlapping requests lost time. Both rounds failed the speed threshold. This is a separate six-pair run. Prefer full GPU offload when it fits and performs best.

We used six distinct pairs in each layout, then repeated in the opposite order. The run order was spread, grouped, grouped, spread, then the full GPU control. For the first three pairs in a run we timed sequential first, then reversed the order for three fresh inputs. Case labels are local to each run. Both modes used the same servers, precision, thread counts, context, batch sizes and inputs. The isolated catalogs had two shared rows with 3,300 MiB declared for each. The harness checks CPU affinity at launch and checks both owners and process identities around each trial. Free memory readings bracket the requests, so short peaks may be missed.

## Windows results

We used the larger-than-VRAM Qwen3.5 35B Q6_K model and Qwen Image 2.1 workflow from [experiment 33](33-concurrent.md). For a 4,000 MiB fixed allowance and a 15,360 MiB peer, the planner reported 5,890 MiB available to the first app at a 21,762 MiB free reading. Each complete expert layer costs 630 MiB. The preview proposed three on the GPU and 37 on the host. We measured 4,286 MiB tracked after warmup with this split. The trial used a 5,850 MiB app budget and checked the actual working sets at launch. Treat the preview as an upper bound conditional on the inputs, and allow a margin when choosing settings.

| CPU placement, eight mid-render questions each | In sequence | Overlap | Saved |
| --- | ---: | ---: | ---: |
| Six cores for llama.cpp, two for ComfyUI | 55.11 s | 42.55 s | 22.8% |
| Eight cores shared over four L2 groups, seven llama.cpp threads | 53.64 s | 42.22 s | 21.3% |

Both runs kept the two GPU grants, reported no handoffs during the recorded pairs and produced matching RGBA bytes and replies. Neither beat the 41.23 s earlier overlapping control with more host layers. The two layouts also differ in thread count and background CPU activity, so the small difference between them cannot establish a gain from affinity alone. Keep the faster measured configuration. During warmup an initial parent job policy prevented a narrower CPU mask. The runner caught the mismatch and stopped its worker before timing. The Windows controller now reads back the effective mask before resuming a configured worker. The second run included that check.

## Hardware and limits

We ran on 23 December 2026 using local alpha.4 builds based on `d433ab5101452e3cc934abb6b2a55f2eb100078c`. The [archive](../../evidence/planning.json) identifies the exact local package manifests. These timings predate the hosted release builds.

- **Linux Mint 22.3**, driver 595.112.07, RTX 4070 Laptop 8 GiB, i9-13900H, AC power. llama.cpp 1e74fb875, Qwen3 4B Instruct AWQ GGUF, SHA-256 `7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5`. The two L2 groups were 12–15 and 16–19. We also verified a 5 GiB allocation after a second process filled another 5 GiB with only 2,339 MiB initially free. This [managed memory test](../../experiment/managed_pressure.py) exercises the NVIDIA driver. The opt-in [allocator check](../../experiment/torch_allocator_probe.py) produced the same PyTorch output digest on native and managed allocations.
- **Windows build 26300**, driver 621.47, RTX 4090 24 GiB, i9-14900KF. llama.cpp b4db4eb, ComfyUI d165b10a4d38dd71a2e3202429fe8ce187b2cfb5, eight steps, 640 × 512, greedy 64-token replies. We used below-normal priority and eight efficiency cores. The second run overlapped local build checks. The two Windows trials measure sequential versus concurrent requests within each configuration.
- **Restoring data.** Linux passed 11 GPU switches and a separate device test of the transfer pipeline using full, zero, mixed and short tiles. One 2 MiB tile containing 91 nonzero bytes stored a 64 KiB payload. The new sparse representation applies only to custom streaming checkpoints without file matching. This laptop lacks the CUDA 13.5 custom checkpoint completion API. The isolated device test used a private GPU buffer. Full process checkpointing with custom storage requires a supporting driver. The default Linux checkpoint path is unchanged.
- **Scope.** Lean proves the selection and capacity rules under supplied assumptions and the page encoding model. CUDA correctness, external app behavior and future performance require separate checks. The timings measure complete jobs. They do not identify simultaneous CUDA kernel execution.

## Reproduce

Use disposable profiles and a verified kit on an idle single GPU. Keep the model, engine, CPU allowance, prompt set, context and power settings fixed. Supply the test paths through the shell. The Linux command is for this CPU topology. Choose eight equivalent physical cores on your system.

```sh
python3 experiment/joint_linux.py --execute --kit "$KIT" --server "$SERVER" --model "$GGUF" \
  --cpus 12,13,14,15,16,17,18,19 --spread --out spread.json
```

Omit `--spread` for the grouped control. Repeat in reverse order with fresh output files. Add `--layers 99` to the spread run for the full GPU control. On Windows use the [same procedure as experiment 33](33-concurrent.md#reproduce-on-windows), with these two commands and the indicated CPU allowance. The second line uses CPUs 16,17,20,21,24,25,28,29 throughout the parent process.

```powershell
python experiment/joint_windows.py @common --preload --host-experts 37 --llm-mib 5850 --llm-cpus "16,17,18,20,21,22" --image-cpus "19,23"
python experiment/joint_windows.py @common --preload --host-experts 37 --llm-mib 5850 --threads 7 --llm-cpus "16,20,24,28,17,21,25,29"
```

To replay without a GPU, run `python3 tools/replay_planning.py`. Pipe `python3 tools/replay_planning.py --study split` into `vramshiftctl tune pair -` and repeat with `gpu`. The zero key is for offline replay only. Live launches require local measurements and the actual ordered pair key.
