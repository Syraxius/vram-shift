# Can a coding assistant reply while Wan renders?

A developer asks Glimmer for a Rust regression test while ComfyUI is busy. With a video in progress the **full 256-token response arrived in 8.89 seconds**, about 143 seconds sooner than waiting for the render to finish. The video took 12.44 seconds longer. The two tasks together took 3.77 seconds longer.

## One matched pair per workload

Windows 11, RTX 4090 24 GiB, driver 621.47. Muse Glimmer 1.5 30B ran through llama.cpp with 131,072 context. The [packaged controller](https://github.com/Syraxius/vramshift-unified-memory/tree/7277b96a2abe73bbb749179e03fcda0f4ca863ed) and both servers stayed running during each trial.

| Render | When to answer | First token | 256 tokens | Render | Both finished |
| --- | --- | ---: | ---: | ---: | ---: |
| Wan 2.1, 33 frames | After the render | 146.41 s | 151.56 s | 168.67 s | 177.34 s |
| Wan 2.1, 33 frames | At step 2 of 20 | **3.74 s** | **8.89 s** | 181.11 s | 181.11 s |
| Qwen Image 2.1 | After the render | 6.83 s | 11.98 s | 13.09 s | 22.64 s |
| Qwen Image 2.1 | At step 2 of 8 | **4.16 s** | **9.30 s** | 26.74 s | 26.74 s |

Both reply clocks start at step 2, including time waiting in the queue. Render and combined times start at submission. Both arms use the same VRAMShift build. The control delays sending the question until ComfyUI finishes. For short image jobs, letting the render finish first can make sense. Here it saved four seconds overall.

The 26,020-token input included six Rust source files and a request to protect a replacement worker from a stale Stop command. **25,978 tokens were cached.** This measures a follow-up in an open coding session. A cold first prompt has additional prefill cost. All four responses had the same token and text digests. The test checks inference continuity and timing. It does not compile or grade the generated code.

The same ComfyUI job ID continued at step 3 after the interruption. Decoded image and video pixels matched the [reference renders](../../evidence/three-way-4090.json). Each run also checked a busy Stop refusal, an independent Stop and a follow-up call. The sample is too small to estimate tail latency.

## Reproduce

[Inspect the four traces](../../evidence/coding-4090.json) or run `python tools/evaluate.py --os windows` offline. The checker recomputes times from the submitted job, sampler and inference events, validates their order and compares hashes.

The [Windows fixture](../../experiment/tray_check.py) requires a provisioned [maintainer host](../release.md#windows-checks). Use the same verified kit and model files for every arm. For the recorded input, supply the six Rust modules from `7277b96` in a disposable copy of the current harness. The module list is in the fixture. Check the recorded prefix digest before comparing results. Never substitute a private working tree. Keep the GPU idle between runs.

~~~powershell
foreach ($workload in 'qwen','wan') {
    foreach ($mode in 'defer','interrupt') {
        & $python -B .\experiment\tray_check.py --package $kit --workload $workload --coding $mode
        if ($LASTEXITCODE) { throw 'Review the trial before continuing' }
    }
}
~~~
