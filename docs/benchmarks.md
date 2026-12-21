# GPU sharing benchmarks for local AI

**Three required LLM replies and a finished Qwen image** took 41.02 seconds with exact verification, 73.53 seconds with native sleep and unload, and 88.70 seconds with llama-swap v285. [See both runs per method and the separate continuous-render test](experiments/17-stream.md).

**[Watch a 35-second handoff](media/handoff-4090.webm)** · [Raw events and timings](qualification.md) · [Compare approaches](choosing.md) · [Three LLM requests during one image](comparison.md)

On an RTX 4090, the packaged launcher started Glimmer with a 131K context and ComfyUI. After image step 2, Glimmer returned its first token in 4.31 seconds. The same render resumed at step 3 and matched the solo pixels. The recording shows live test telemetry from both servers being ready through the final checks. It captures one run.

## Three live apps on one RTX 4090

In [one Windows trial](experiments/09-three-workers.md), Wan was sampling a video when a second ComfyUI process started a Qwen image. Glimmer answered during the image job. Both render jobs resumed under their original prompt IDs. The image and all 33 video frames matched archived solo outputs. The test used an explicit 6.5 GiB ComfyUI reserve for Wan and a 16K Glimmer context.

![Measured GPU grants for three simultaneous servers](media/three-way.svg)

The [raw trace](../evidence/three-way-4090.json) includes the cost of switching. Glimmer took 4.125 seconds to answer. The next image step arrived 8.047 seconds after the request. The [earlier attempt](../evidence/three-way-late-4090.json) missed its timing window. Run `python tools/evaluate.py --os windows` to replay these checks offline.

## What has actually worked?

Download [the interactive trace from Experiment 06](trace.html) and open the HTML file locally to follow the handoff between llama.cpp and ComfyUI.

On Windows 11 with one RTX 4090, Muse Glimmer 1.5 30B answered a request during a ComfyUI render. The **same render resumed at step 3**. Qwen Image matched the solo render pixel for pixel in both startup orders. These are single observations per order with a 16K context. They show the cost of a switch and how it affects response time.

| Request after step 2 | First token if deferred | First token if interrupted | Extra render time vs deferred |
|---|---:|---:|---:|
| [Qwen Image, Glimmer started first](../evidence/windows/qwen-16k) | 7.80 s | 5.50 s | 10.64 s |
| Qwen Image, ComfyUI started first | 7.63 s | 5.31 s | 9.98 s |
| [Wan video, Glimmer started first](../evidence/wan-4090) | 144.05 s | 7.42 s | 10.98 s |

**Wan can produce different pixels when available VRAM changes.** The [default configuration](experiments/08-handoff-cost.md) and the [131K comparison with a 6.5 GiB reserve](../evidence/windows-wan-131k-mismatch.json) both failed exact standalone equality. In the latter comparison, all three managed runs agreed across 33 frames. [Standalone replays](experiments/10-wan-pixels.md) reproduced the outlier pixel for pixel when ComfyUI split the two guidance predictions at just three steps. The release check still requires exact equality. The [16K replay and larger reserve trial](qualification.md#why-pixel-equality-is-still-a-gate) explain why we repeated the comparison. The [320-trial run with an 8.5 GiB reserve](qualification.md#320-trials-on-one-rtx-4090) passed all 80 matched comparisons. See the [earlier interruption trace](experiments/06-interrupt-image.md) and [synthetic 16 GiB restore measurements](experiments/07-restore-performance.md).

The [4090 hardware checks](experiments/08-handoff-cost.md#hardware-observations-on-20-december-2026) completed **1,001 Windows switches** and **1,004 WSL2 switches** with small synthetic CUDA workers. Both runs used the same physical RTX 4090.

On **native Linux with an 8 GiB RTX 4070 Laptop**, llama.cpp served Qwen3 4B while ComfyUI ran Qwen Image 2.1 and a reduced Wan 2.1 video workflow in sequence. Both [text first](../evidence/linux-pair-normal-4070.json) and [image first](../evidence/linux-pair-reverse-4070.json) preserved the same server instances during each run. All ten short text responses matched. One image and nine video frames matched across the two orders. The test checks output consistency across launches. An [incoming prompt during generation](../evidence/linux-overlap-4070.json) waited 14.471 s and completed after the renderer reached idle. The [standalone run](../evidence/linux-solo-4070.json) matched the shared text, image and all nine frames. These earlier tests used idle handoffs.

With [Linux interruption enabled on main](linux.md#experimental-render-interruption), all 12 requests returned during sampling. First tokens took 2.34–2.52 seconds. Waiting for idle finished the combined work sooner on both small workflows. The recorded times include all three replies.

On that laptop, [native Basalt RTX40](../evidence/linux-basalt-4070.json) also yielded the GPU to llama.cpp and returned the same short answer after a 1.241 s restore. This single test used Qwen4 35B at a 1,024-token context with SSD-backed experts. [Reproduction details](linux.md#native-basalt-pilot).

In a separate test, two PyTorch processes took turns with **4.5 GiB of synthetic weights each**. Six restores preserved all 27 GiB of checked weights and reproduced the linear layer outputs. Median driver restore time was 0.75 s before verification. [See the measurements and limits](linux.md#native-results).

## Should I try it?

| Your workload | Current evidence |
|---|---|
| Windows 11 x64, one NVIDIA GPU, local llama.cpp and ComfyUI, enough host RAM | Experimental candidate. See the [Qwen results](../evidence/windows/qwen-16k) and the [small Windows handoff test](../evidence/windows-4090.json). |
| Linux x86-64, NVIDIA CUDA VMM | [Run the Linux kit](linux.md). The native tests cover [three small clients](../evidence/linux-4070.json) and [two PyTorch workers](../evidence/linux-checkpoint-4070.json). The [launcher pilot](linux.md#launch-local-servers) detects incoming work on the configured server port. |
| Glimmer 131K with Qwen Image | The [tray controller test](../evidence/tray-131k-4090.json) reused 65,538 cached tokens and resumed a busy renderer. A [separate near-limit test](experiments/08-handoff-cost.md) needed a pretokenized request to meet its timing window. |
| Basalt RTX40 | Both [Qwen](../evidence/basalt-qwen-4090.json) and [DeepSeek](../evidence/basalt-deepseek-4090.json) resumed after a small worker ran. [Qwen released 3.45 GiB of mappings](experiments/11-basalt.md) and DeepSeek needed a smaller test cache. Use between requests. |
| Wan video, 12 or 16 GiB GPUs | Wan's unrestricted pixel comparison failed. The 12 or 16 GiB test is pending. |
| Arbitrary CUDA programs, distributed or multi-GPU serving, SSD spill, attaching to running apps | Outside the current scope. |

For a machine-readable answer, use [compatibility.json](../compatibility.json). Run `python3 tools/evaluate.py --os windows` or select `linux` or `wsl2`. This replays saved event checks and recalculates measured transfer medians offline. It makes no changes and downloads nothing.
