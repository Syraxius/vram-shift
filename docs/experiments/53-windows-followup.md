# Experiment 53 · A code review during a Windows video render

**Development build.** The [published alpha.5 repeat](54-alpha5.md) included extra handoffs on two of three managed launches with this prompt. Its median was slower than direct execution. Use the new study for the downloadable build.

We ran the same local llama.cpp and ComfyUI servers with and without automatic GPU sharing. After warmup we asked Muse Glimmer to review a Python work queue while Wan was sampling. VRAMShift gave the LLM a turn and restored the renderer. Both methods kept their original processes alive.

![Comparison of full answer and video times](../media/windows-followup.svg)

## What changed

Direct execution streamed sooner (2.20 s to the first token, compared with 4.13 s). With VRAMShift, the full 128-token answer arrived in 6.44 s instead of 12.35 s. Time to both outputs fell from 33.81 s to 29.76 s. These are separate clocks. First token and complete answer start at the question. The clock for both outputs starts at video submission. It includes generation before the question and ends when the ComfyUI job finishes. Model startup, frame download and agent tool time are outside the measurement.

| Launch order | First token | Answer | Both outputs |
| --- | ---: | ---: | ---: |
| 1 · VRAMShift | 4.13 s | 6.44 s | 29.50 s |
| 2 · Direct | 2.20 s | 13.05 s | 35.17 s |
| 3 · Direct | 1.70 s | 11.83 s | 33.81 s |
| 4 · VRAMShift | 4.14 s | 6.46 s | 29.90 s |
| 5 · VRAMShift | 3.81 s | 6.14 s | 29.76 s |
| 6 · Direct | 2.20 s | 12.35 s | 33.28 s |

Medians use three fresh launches per method on the same machine. In each launch the client sent the same question before and during rendering. It ran a reference video, started another video, sent the question at step 6 of 24 and checked the same job was still in progress when the answer finished. All 12 answers matched on generated token IDs and text. The 18 short control completions matched. All 108 decoded RGB frames across the 12 videos matched their respective reference frames.

[All six launches in order](../../evidence/auto-muse-followup-4090.jsonl) · [Validation logic](../../tools/replay_agent_render.py) · [Render client](../../experiment/auto_render.py)

## Settings

- Windows build 26300, one NVIDIA GeForce RTX 4090 with 24 GiB VRAM, driver 621.47 and 128 GiB system RAM. The automatic worker came from development build [8bd71e6](https://github.com/Syraxius/vramshift-unified-memory/commit/8bd71e6). Its SHA-256 starts with `49f13145`. The Python client used a temporary profile, the ordinary CUDA registration path and High priority for llama.cpp. No app catalog or API proxy.
- llama.cpp (server SHA-256 starts with `878a29c0`), Muse Glimmer 1.5 30B INT4 Q4_K, one slot, 131,072 tokens reserved, three CPU threads and full GPU offload. The [review prompt](../../experiment/auto_fanout.py) used **197 input tokens**. This measured a short question with a long context reservation. The client used a fixed 128-token output, greedy decoding, seed 42 and no prompt cache.
- ComfyUI `d165b10`, PyTorch 2.11.0+cu128, Wan 2.1 T2V 14B FP8, 320 × 192, nine frames and 24 steps, seed 42. Both methods used the same [graph](../../workflows/wan.json), PyTorch native allocator, disabled dynamic VRAM, disabled async offload and disabled host pinning. These are explicit settings for this test. The script disables third-party nodes, uses local weights and starts isolated servers.

## Which setting should I try?

Keep the settings that work for your apps. On this ComfyUI build the default asynchronous allocator made the automatic worker stay resident, so the next LLM call timed out. With `--disable-cuda-malloc` alone, Qwen3 4B and Wan could hand off. The [automatic guide](../automatic.md#windows-comfyui) explains that check. For the 30B model we also tested the fixed memory settings above, called `--windows-static` in this benchmark.

The number of requests and allocator matter. We picked one follow-up for a repeated comparison **after** testing four simultaneous requests. Here are the exploratory four-request results. They use the same video dimensions and four 8K context slots. Times are seconds to all four replies and to the last output. These were one launch each. They are separate from the six launches above.

| Server and ComfyUI configuration | Direct | Automatic |
| --- | ---: | ---: |
| Qwen3 4B · native allocator | 1.76 / 13.65 | 2.44 / 16.29 |
| Glimmer 30B · native allocator, High priority | 7.01 / 19.78 | 55.28 / 69.96 |
| Glimmer 30B · fixed memory settings, High priority | 15.06 / 36.25 | 15.66 / 37.24 |

With Glimmer and the native allocator alone at equal priority, the video finished before the last reply. In the completed comparisons above all frames matched. Some simultaneous completions varied from warmup even in direct execution. The [exploratory records](../../evidence/auto-burst-render-4090.jsonl) contain hashes and times in execution order. The first record is an additional Qwen automatic run with fixed memory settings (3.53 / 24.64). The next six are Qwen automatic, Qwen direct, Glimmer direct, Glimmer automatic, Glimmer fixed automatic, and Glimmer fixed direct. The exploration preceded the reusable Windows runner, which now checks active job and process identity directly. If your apps already fit and your priority is parallel throughput, compare the [direct path and shared-server batching](49-local-agents.md) first.

## Reproduce

On an idle Windows PC use a trusted kit, the ComfyUI environment with `psutil`, Pillow and aiohttp, and the local models above. Set `$python`, `$llama`, `$model`, `$comfy`, `$paths` and `$ctl` to full paths for the Python interpreter, server executable, GGUF, ComfyUI source folder, extra model paths YAML and installed controller. Make the server's CUDA dependencies available on PATH. Run these commands at the repository root with new output files.

```powershell
$common = @('--server', $llama, '--model', $model, '--comfy', $comfy, '--paths', $paths,
            '--slot-context', '131072', '--agents', 'single', '--windows-static')
$direct = @('--native-driver', "$env:WINDIR\System32\nvcuda.dll")
$shared = @('--controller', $ctl)
$index = 0
foreach ($method in @('shared','direct','direct','shared','shared','direct')) {
    $index++
    $options = if ($method -eq 'direct') { $direct } else { $shared }
    & $python -B experiment/auto_render.py @common @options --result "run-$index-$method.json"
    if ($LASTEXITCODE) { throw "Inspect launch $index" }
}
```

Replay the checked-in measurements without a GPU with `python tools/evaluate.py --os windows`. Inspect `automatic.followup`. The replay checks method order, timing, the context reservation, the worker identity, job progress, turn counts, token and frame digests.
