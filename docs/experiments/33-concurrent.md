# Experiment 33 · When two GPU jobs finish sooner together

**Qwen3.5 35B in llama.cpp and Qwen Image 2.1 in ComfyUI finished 38.9% sooner** when both requests were ready up front. When the question came at step 2 of an eight-step render, overlap saved 26.6%. Both jobs ran on one Windows RTX 4090. Giving the LLM a GPU expert cache changed the result and the development controller declined overlap for that configuration.

[Measurements](../../evidence/concurrent-4090.json) · [Replay](../../tools/replay_joint.py) · [Windows runner](../../experiment/joint_windows.py) · [Rust controller](../../runtime/src/concurrent.rs) · [Lean proofs](../../VRAMShift/Concurrent.lean)

![Mean time per mid-render question and image. The image takes a little longer but both outputs arrive 1.84 seconds sooner on average.](../media/concurrent-inference.svg)

## How much time did we save?

Each pair starts when the client submits an image. Time ends when **both** the full 64-token reply and ComfyUI's saved image are ready. In sequence, the client submits the LLM request after image completion. With overlap it sends the same request at the trigger. Both modes keep the same two VRAMShift workers resident, with no handoffs during the timed requests. The comparison measures the benefit of overlapping client work when the memory footprints fit. It does not compare against unmanaged simultaneous execution.

| Request trigger | Pairs | In sequence | Overlap | Time saved |
| --- | ---: | ---: | ---: | ---: |
| Image execution starts, original inputs | 4 | 27.79 s | 17.49 s | 37.0% |
| Image execution starts, fresh inputs | 4 | 27.94 s | 16.57 s | 40.7% |
| **Independent jobs** | **8** | **55.72 s** | **34.06 s** | **38.9%** |
| Step 2, original inputs | 4 | 27.24 s | 20.92 s | 23.2% |
| Step 2, fresh inputs | 4 | 27.32 s | 20.30 s | 25.7% |
| Step 2, four unseen inputs after a measured launch | 4 | 28.49 s | 19.72 s | 30.8% |
| **Mid-render questions** | **12** | **83.05 s** | **60.95 s** | **26.6%** |

The totals sum complete pairs, each timed independently. We ran sequential first on the original inputs and overlap first on fresh inputs. The independent comparison reuses the first eight prompt and seed combinations from the step 2 comparison with a different trigger. The fresh and original sets use different text requests and image seeds. Each pair repeats the exact workflow. We compared SHA-256 digests of the decoded RGBA bytes and of the generated token IDs and text. All matched within each comparison.

**Where the time went.** For the 12 mid-render pairs, median wait from step 2 to the first token fell from 2.716 s to 0.651 s. Measured from HTTP submission alone, median first-token latency rose from 0.497 s to 0.650 s. Sending the request earlier more than offset the added contention. Images took 3.67 s on average with overlap versus 3.27 s in sequence. All 12 first tokens arrived during the render. In the independent test two replies finished before the image, so taking just the LLM duration would have overstated the savings.

**Resource use.** During the independent run we sampled at least 3,138 MiB free on the 24,564 MiB card. During the mid-render run the minimum was 3,056 MiB. That corresponds to sampled board usage of 21,426 and 21,508 MiB, including the Windows desktop. Available system memory stayed above 55 GiB on the 128 GiB machine. NVML and psutil sampled approximately every 50 ms. These figures can miss short peaks.

## What if the LLM has priority?

We ran the same eight calibration cases with exclusive scheduling, also sending the question after step 2. The next sampler step arrived after the full LLM reply in every case. With concurrent scheduling, sampling continued while the LLM generated its reply.

| Scheduling the same eight pairs | Time to both outputs, summed | Median wait from step 2 to first token |
| --- | ---: | ---: |
| Submit after the image | 54.56 s | 2.68 s |
| Interrupt for an exclusive reply | 57.87 s | **0.61 s** |
| Allow concurrent work | **41.23 s** | 0.79 s |

Overlap saved **28.8%** versus interruption. Giving the LLM exclusive access gave the fastest first token. All outputs matched. The priority control reported a single GPU owner and no copy events. The budgets allowed retained data, so these timings do not include a full swap through RAM.

## When to keep the jobs separate

The same eight calibration prompts and seeds gave a different result when llama.cpp used a 1,536 MiB GPU expert cache and kept all 40 expert layers on the host. Overlapping the jobs lost **all eight** comparisons. Image generation took long enough to outweigh the earlier reply.

| GPU cache test | In sequence | Overlap |
| --- | ---: | ---: |
| Time until both outputs, eight pairs | 46.11 s | 50.23 s |
| Image time, eight pairs | 27.05 s | 48.63 s |
| Median wait for a reply from step 2 | 2.85 s | 1.05 s |

The LLM completed its part faster in the sequential control. The paired result was **8.9% slower** with overlap, despite more than 2 GiB of free VRAM. The output digests matched within the profile. Changing the offload strategy changed some text outputs between profiles, so use each profile's own sequential control.

## What the controller decides

The [existing adaptive scheduler](20-adaptive.md) decides whether two working sets fit. This experiment adds an optional performance check at the second launch. The agent measures the actual workload and supplies the report. VRAMShift neither reads prompts nor automatically times application requests.

1. The [Rust reader](../../runtime/src/concurrent.rs) validates two rounds, each containing 3–128 matched cases. Cases use distinct IDs across the report. The sequential reply must start at or after the background finish. The overlapping request must start before that finish. The elapsed time for each pair is the later completion. Wait time starts at the common workflow event in each run.
2. The [Lean policy](../../VRAMShift/Concurrent.lean) requires a strict majority of wins, at least 5% less total time, matching results, no individual increase above 10% in pair time or wait, no increase in summed wait, and at least 512 MiB free during overlap. Both rounds must pass. Rust counts mismatches and outliers and computes the sums.
3. The guardian checks the ordered launch definitions against the measured key and re-evaluates both rounds. It checks the current device, driver, memory bounds and free space. A favorable study can never override the existing admission gate. Live pressure handling still applies. A rejected measurement keeps the normal priority scheduler. The agent can choose to submit work in sequence if that was faster.

After the first eight mid-render pairs, the Windows controller accepted both rounds. We stopped only the disposable ComfyUI worker and started the same row with `--pair`. Its response reported `pair_mode=concurrent`. We warmed the new renderer and ran four unseen cases, overlap first. The original llama.cpp process stayed up. The independent and GPU-cache decisions can be replayed offline.

The proofs cover the numerical conditions for accepting a study and the conditional memory bounds. They assume honest inputs and accurate budgets. They cannot guarantee OS scheduling, future speed, hook coverage or correct output from a third-party model.

## Test setup

- 23 December 2026, Windows build 26300, NVIDIA driver 621.47, RTX 4090, Core i9-14900KF. The two processes shared an eight-efficiency-core allowance at below-normal priority. The local benchmark guard also watched for hardware errors. We used a development build based on `d433ab5`. The archive lists package manifest, DLL, engine and workflow digests.
- llama.cpp build `b4db4eb` with Qwen3.5-35B-A3B Q6_K (27,516 MiB). The primary runs use `-ngl 99 -ncmoe 39 -c 4096 -np 1 -t 6 -tb 6 -b 256 -ub 256 -fa on --fit off -lm none`. Generation uses greedy decoding, fixed seed, a 64-token limit with EOS ignored and prompt reuse disabled. The LLM starts first, then ComfyUI.
- Pinned ComfyUI revision `d165b10a4d38dd71a2e3202429fe8ce187b2cfb5`. The [Qwen Image 2.1 workflow](../../workflows/qwen.json) uses the same positive prompt, LoRA, 640 × 512 dimensions and eight steps. Each trial changes the seed. All eight progress events and the matching prompt's success must arrive. The runner checks the saved PNG dimensions before hashing. Warm runs can reuse the image text conditioning.
- The working set declarations and Windows device budgets are 5,120 MiB for llama.cpp and 15,360 MiB for ComfyUI. The apps manage their own CPU offload within that configuration. Use your own measured limits. The physical card still needs enough space for device work and untracked allocations.
- The archive includes 84 timed jobs per application. The initial Glimmer and Qwen runs and GPU cache control used the previous development controller. The primary, independent and priority runs used the new controller. The CUDA worker binary was the same. Some preliminary cases overlapped CPU-only verification work. No CPU build ran during the primary or priority timing runs.
- Both processes warm up before the timer starts. Startup, output comparison, harness checks, cleanup and time between cases are excluded. The samples measure concurrent completion of requests in two processes. They do not establish that GPU kernels executed simultaneously.

## Preliminary runs

- Muse Glimmer 1.5 30B with ten layers offloaded and 48-token replies finished two pairs in 57.96 s versus 61.82 s sequentially. Both images and replies matched. Neither first token arrived before its image finished. Two cases are below the minimum for a recommendation.
- The first Qwen comparison took 63.395 s versus 105.604 s on eight pairs with default model loading. The first sequential pair alone took 29.16 s. Subsequent replies sped up substantially. We changed to `-lm none` and used shorter fresh prompts in the main runs to avoid attributing that startup effect to overlap.
- To repeat the Glimmer pilot use `--cases 2 --suites original` without Qwen flags, with the default ten layers and 48 tokens. To repeat the initial Qwen control omit `--preload` and `--confirm` from the main command.
- A first harness check required both apps to own the GPU before ComfyUI made its first allocation. We moved the two-owner check after warmup. An idle-GPU preflight declined a busy sample. The tested llama.cpp build rejected `--no-mmap`, so we used its supported `-lm none` option. These attempts stopped before any timed comparison.

## Reproduce on Windows

Use an idle test system, a trusted development kit and the [local fixture paths](../../experiment/local_fixtures.py). The test needs the existing [Qwen image files](../../workflows/qwen-models.json), the local llama.cpp server and the Q6_K GGUF in `VRAMSHIFT_MODELS`. Use the ComfyUI environment's Python with psutil, Pillow and aiohttp. Each command creates a new disposable catalog, uses loopback ports, and stops only its own instances. Keep the same CPU affinity, power settings and priorities across runs. To reproduce the core limit on compatible hybrid CPUs, prefix each command with `python experiment/cache_layout.py --core-class efficiency --count 8 --`.

```powershell
$common = @("--execute", "--kit", $kit, "--qwen", "--layers", "99", "--tokens", "64", "--cases", "4")
python experiment/joint_windows.py @common --preload --confirm
python experiment/joint_windows.py @common --preload --independent
python experiment/joint_windows.py @common --cache
python experiment/joint_windows.py @common --preload --exclusive
```

## Offline replay

```sh
python3 tools/replay_joint.py
for profile in trigger independent cache; do
  python3 tools/replay_joint.py --study "$profile" | vramshiftctl tune pair -
done
```

The JSON contains a `key` and a `rounds` array of two arrays. Each case contains a distinct `case` ID and two measurements named `serial` and `concurrent`. Each measurement uses integer microsecond offsets from the background submission for `ready_us`, `sent_us`, `first_us`, `reply_us` and `background_us`. It includes `free_mib` and `outputs`, an ordered pair of SHA-256 hex digests for the background and foreground results. Use the example only for offline checks. For a live run, collect local data and use the [ordered pair key and launch instructions](../cli.md#measured-concurrent-execution).
