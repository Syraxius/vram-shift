# Experiment 36 · An 8 GiB Windows laptop, Qwen3 and Wan

**Qwen3 4B can answer questions while ComfyUI renders a Wan 2.1 video on Windows.** We used ComfyUI’s low-VRAM mode to run the text encoder on the CPU. That gave us two ways to keep the LLM available on an 8 GiB RTX 4070 Laptop. We could pause the render for each answer or keep both apps on the GPU together.

[Timing and output records](../../evidence/windows-4070.json) · [Replay checks](../../tools/replay_release.py) · [Video workflow](../../workflows/wan-4070.json) · [Windows setup](../install.md)

## Two runs per mode

With **priority handoffs**, Qwen3 started replying in a median of **0.88 s**. When we waited for the video to finish and asked ComfyUI to unload its models, the median wait from the same sampler steps was **7.24 s**. Both interrupted videos matched the control, frame for frame. All six replies arrived before the final frame. Finishing one video and three replies took **102.84 s** with handoffs and **95.64 s** with native unloading.

If both workloads fit, **try running them together first**. With a 2 GiB ComfyUI reserve, the direct launch finished in **95.17 s**. VRAMShift kept **1.69 GiB more VRAM free** at the lowest sample, with a total time of **114.95 s**. ComfyUI offloaded more of the video model under the shared budget.

![Time to first token, total time and lowest sampled free VRAM across five launch modes on Windows 11.](../media/alpha4-windows-laptop.svg)

| Mode | Median first token | Replies before last frame | First run, all outputs | Reverse order, all outputs |
| --- | ---: | ---: | ---: | ---: |
| VRAMShift waits | 6.75 s | 0 of 6 | 98.17 s | 95.55 s |
| VRAMShift interrupts | 883 ms | 6 of 6 | 100.66 s | 105.02 s |
| Native sleep and unload | 7.24 s | 0 of 6 | 95.78 s | 95.50 s |
| Standalone overlap | 62.5 ms | 6 of 6 | 95.05 s | 95.30 s |
| VRAMShift overlap | 31 ms | 6 of 6 | 114.86 s | 115.03 s |

We ran the five modes in the order listed in the table and then in reverse. Every run started fresh servers, loaded llama.cpp first and warmed it with one request. We submitted one video job and used sampler steps 5, 20 and 35 as the three request times. The LLM repeated the same short greedy completion, up to eight tokens, with prompt caching off. This measures responsiveness during sampling. Longer prompts and replies could change the outcome.

- **First token** measures the wait from the sampler milestone, including time spent in the queue. Each median covers six requests. On this laptop Python 3.12 used `GetTickCount64` for these ten runs, with a resolution of 15.625 ms. Treat small differences between the fastest modes as approximate.
- **All outputs** measures the interval from submitting the workflow until both the video and all three replies finished. It includes CPU text encoding and any handoffs. It excludes server startup, LLM warmup and checking the outputs.
- **Free VRAM** is the lowest sample from launch through cleanup, sampled about every 100 ms. Brief peaks can fall between samples.

### What changes between rows?

| Mode | What the controller and apps do |
| --- | --- |
| Native sleep and unload | Standalone llama.cpp sleeps after two idle seconds. ComfyUI finishes, receives `/free`, then llama.cpp wakes to answer. |
| VRAMShift waits | Both shared servers stay open. The three questions wait for the last frame. |
| VRAMShift interrupts | The higher-priority LLM takes the GPU at each milestone. The same ComfyUI job resumes after every reply. |
| Standalone overlap | Both servers run directly without CUDA interception. The questions go to llama.cpp as each milestone arrives. |
| VRAMShift overlap | Both servers run with explicit memory budgets. The checker verifies both apps hold GPU memory during sampling and at completion, with no intervening transfers. |

## How much VRAM should ComfyUI reserve?

ComfyUI reserves space *within* the GPU budget it sees. With 3,980 MiB available to the shared renderer and another 2 GiB reserved in ComfyUI, its log showed just 1,084 MiB of Wan weights on the GPU. It offloaded the other 1,622 MiB.

With a **256 MiB reserve**, ComfyUI kept all 2,706 MiB of Wan weights on the GPU. VRAMShift’s median time to all outputs fell from **114.95 s to 94.84 s**. That used about 1.71 GiB more VRAM. This smaller reserve worked on these short clips. Larger frames, more steps in a workflow or another app can change the peak. Leave space for temporary allocations and measure your own workload.

We tested the smaller reserve with `--reserve-vram 0.25` on both launch paths. We ran Standalone first, then VRAMShift, and reversed the order for the second pair. These four follow-ups used Python’s high-resolution performance counter on Windows. Each run used the same video and reply checks. Compare latency within each reserve setting because the original clock rounded short waits more coarsely.

| ComfyUI reserve | Launch | Median first token | All outputs, run 1 | All outputs, run 2 | Lowest free VRAM |
| --- | --- | ---: | ---: | ---: | ---: |
| 2 GiB | Standalone overlap | 62.5 ms | 95.05 s | 95.30 s | 1,812 MiB |
| 2 GiB | VRAMShift overlap | 31 ms | 114.86 s | 115.03 s | 3,542 MiB |
| 256 MiB | Standalone overlap | 48.5 ms | 94.28 s | 93.99 s | 1,812 MiB |
| 256 MiB | VRAMShift overlap | 48.5 ms | 94.85 s | 94.83 s | 1,790 MiB |

Both ways of running the apps together delivered the first token in a median **48.5 ms** with the smaller reserve. The two shared runs took an average of 0.70 s longer than the direct runs. Across both reserve settings, all 126 decoded frames and 42 replies in the 14 timed runs matched the control. Two runs per configuration describe this setup. They give little information about rare failures.

## What needed adjustment

Package and GPU checks on an empty profile took 8.25 seconds. Three small workers exercised 11 switches and checked 72 MiB. The catalog stayed empty. Testing the actual models uncovered several issues.

1. With normal ComfyUI memory management, the shared run exhausted memory during a 1.96 GiB text-encoder allocation. Splitting large GPU allocations also failed. The split run reached just 29 MiB of available Windows commit, even though over 8 GiB of physical RAM was available. This laptop had no active page file.
2. The Standalone run rendered all nine frames. Free VRAM stayed more than 2 GiB below the starting level after `/free`, so the checker stopped before collecting the replies.
3. We added `--lowvram --cache-none` to ComfyUI and limited its OpenMP and MKL thread counts to six for every timed comparison. ComfyUI ran the 6.4 GiB text encoder on the CPU and used the GPU for denoising and decoding. This took longer to prepare the video and left enough memory for both applications. We kept the Windows settings unchanged.
4. The original adaptive check expected two GPU owners before submitting the job. The renderer had been admitted but was still idle. The [updated checker](../../tools/check_stack.py) allows that startup state on Windows and verifies ownership on actual sampler progress. The initial check submitted no job.

The [archive](../../evidence/windows-4070.json) keeps all four setup outcomes separate from the timings.

## Reproduce

This project test used the [published alpha.4 Windows kit](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.4) at `75f6cc34b185b1cacffe9bb5ed85ebb5e250ca35`. The Windows and [Linux](35-release.md#linux-video) studies used the same physical laptop with different launch settings.

- **Host** — Windows 11 Home build 26300, RTX 4070 Laptop GPU with 8,188 MiB, NVIDIA driver 621.40, i9-13900H, 32 GB RAM, AC power.
- **llama.cpp** — Windows build 13468, Qwen3-4B-Q4_K_M.gguf, `-c 2048 -np 1 -ngl 99 -fa on -t 4 -tb 4 --cache-ram 0 --fit off`. The executable SHA-256 was `878a29c04350baa0b5df0d6908173527c234df1002ee368098e1a8497ff10081`.
- **ComfyUI** — 0.49.0 at `d165b10a4d38dd71a2e3202429fe8ce187b2cfb5`, Python 3.12.10, PyTorch 2.11.0+cu128. Use the native CUDA allocator, offline mode and `--disable-all-custom-nodes --disable-cuda-malloc --disable-dynamic-vram --disable-async-offload --disable-pinned-memory --preview-method none --lowvram --cache-none --reserve-vram 2`.
- **Workflow** — Wan 2.1 T2V 1.3B FP16 with UMT5 XXL FP8 and Wan VAE, nine 320 × 192 frames, 50 UniPC steps, seed 42. The four model files total about 12.3 GB. Their hashes are in the archive.

Follow [Test your stack](../test-your-stack.md) with `--node 14 --steps 5 20 35` and a fresh report path for each run. Set llama.cpp to high priority and ComfyUI to normal. Use `Exclusive` with automatic budgets for `sequential` and `interrupt`. For `adaptive`, clear exclusive mode. Set both `BudgetMiB` and `VRAMSHIFT_WORKING_SET_MIB` to 3,136 for llama.cpp and 3,980 for ComfyUI. These estimates apply to this workload. [Measure your own peaks](../cli.md#adaptive-scheduling-on-a-single-gpu) before enabling overlap.

To check the saved comparisons offline, run `python3 tools/replay_release.py` and look for `windows.laptop_video`. The replay checks the release manifest, workflow digest, handoff order, first-token waits, server continuity flags and hashes of each reply and decoded RGBA frame.
