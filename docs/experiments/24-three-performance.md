# Experiment 24 · An LLM reply during two local ComfyUI renders

On a Windows RTX 4090 with 24 GiB of VRAM, Muse Glimmer started replying in **1.22 s** and finished a 24-token reply in **1.66 s**. These are medians from three fresh launches using the Windows Performance preset.

[Run records](../../evidence/three-performance.json) · [Offline checks](../../tools/replay_three.py) · [Windows fixture](../../experiment/performance_three.py) · [Earlier three-worker run](09-three-workers.md)

![Time from the request to the first token, reply completion and next image step](../media/three-performance.svg)

## What we measured

We warmed Glimmer once, started both ComfyUI servers, then submitted a 33-frame [Wan 2.1 video](../../workflows/wan.json). At video step 2 we submitted [Qwen Image 2.1](../../workflows/qwen.json). At image step 2 we sent Glimmer the same short text completion as in Experiment 09. The client also checked a follow-up completion after the image.

| Run | First token | Reply complete | Image step 3 | Video complete |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.250 s | 1.703 s | 3.391 s | 205.172 s |
| 2 | 1.203 s | 1.656 s | 3.328 s | 192.375 s |
| 3 | 1.218 s | 1.656 s | 3.328 s | 193.110 s |
| **Median** | **1.22 s** | **1.66 s** | **3.33 s** | **193.11 s** |

The first three timings start when the client sends the LLM request. Image step 3 is the next sampler event observed by the client. Video time starts with the video submission and includes both interruptions. It excludes startup, warmup and output verification.

The fastest first token was **1.203 s**. All three runs used fresh processes and retained those process identities through the renders. Each ComfyUI server reported one prompt ID from submission to success, with all eight image steps or twenty video steps in order. Every measured reply finished before image step 3. Each image finished before the original video job. All recorded replies matched the earlier text digest, and their token IDs matched across these runs. The decoded image and the 33 decoded frames matched the archived solo controls.

## Settings and interpretation

- Windows 11, RTX 4090, driver 621.47, 128 GiB system RAM. The [kit metadata](../../evidence/three-performance.json) identifies the executable, hook and policy digests from the same development package tested in [Experiment 23](23-windows-extension.md). The version label refers to the development build based on `f0b3b92`. The implementation landed in `dc33fe9`.
- Muse Glimmer 1.5 30B with vision and the mrfakename adapter, 16,384-token context, greedy decoding and a short 15-token input. The 16K setting specifies the context capacity.
- The LLM, image and video workers had high, normal and low priorities respectively. Each had a 19 GiB VRAM budget and automatic pinning. Wan used a 6.5 GiB reserve to reproduce the original graph. [Why the reserve matters](10-wan-pixels.md).
- All three used `VRAMSHIFT_TRANSFER=split,zero,gpu-check,delta,overlap,stream`. The [Performance configuration](18-word-check.md) verifies eligible data on the GPU. The transfer log confirms GPU checks for all three workers and overlapped restores. The host extension was disabled.

The [earlier 3.672 s result](09-three-workers.md) used parallel saves, a fixed 8 GiB pin limit per worker and the older harness. This rerun changed the controller, pinning and transfer settings together. The difference cannot isolate the effect of any one optimization. Both runs used one desktop. An initial configuration preview rejected a legacy pin variable before launching any worker. The three measured runs all used the supported automatic setting.

## Reproduction

Run `python3 tools/replay_three.py` from the repository root for the recorded comparisons. Use `python3 tools/benchmark_charts.py --check` to compare the chart with the underlying events.

To repeat the hardware test, use an idle Windows GPU and a disposable verified kit. The fixture expects the local model layout from [the original experiment](../../experiment/inference.py), a matching Python environment with aiohttp, Pillow and psutil, and the files listed in [the Qwen](../../workflows/qwen-models.json) and [Wan manifests](../../workflows/wan-models.json). Set `VRAMSHIFT_LLM_ROOT`, `VRAMSHIFT_COMFY_ROOT` and `VRAMSHIFT_WAN_MODELS` to those local roots. Run each trial separately.

```powershell
python -B experiment/performance_three.py --kit PATH_TO_KIT --execute
```

The fixture uses a new local catalog, loopback ports and output directories. It stops only instances it started and writes a local `result.json`. For different models or hardware, [check your own stack](../test-your-stack.md).
