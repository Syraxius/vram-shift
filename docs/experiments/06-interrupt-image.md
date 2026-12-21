# Experiment 06 · Interrupting Qwen Image for Glimmer

19 December 2026 · Windows x64 · One RTX 4090 · One paired trial

**Passed.** ComfyUI finished the original prompt after a higher-priority Glimmer request interrupted sampling. The interrupted and solo renders matched in all 327,680 RGBA pixels. The PNG files also matched byte for byte.

## What happened

The [test controller](../../experiment/interrupt_render.py) used the [Experiment 05](05-local-inference.md) environment and the exact same prompt, seed 42, 640 × 512 resolution, eight-step Qwen Image 2.1 graph and model files. Each trial used a new ComfyUI process with a clean queue. The solo worker ran without interception or another model. The managed trial warmed up Muse Glimmer 1.5 30B with a 16,384-token context and used the existing 20 GiB tracked limit.

The controller watched ComfyUI's own WebSocket for progress on KSampler node 14 of the submitted prompt. When step 2 completed it sent an ordinary HTTP completion request directly to llama.cpp. The controller never inserted a pending job into the broker or forced a switch. Both requests for GPU access came from intercepted CUDA operations.

| Seconds since step 2 | Observation |
| ---: | --- |
| 0.00 | The controller sent Glimmer a short prompt. |
| 0.02 | The image worker drained and signaled further demand. |
| 3.63 | The worker had unmapped 312 blocks, freeing 16.21 GiB in tracked mappings. |
| 3.64 | ComfyUI still listed the original prompt as running with nothing pending. |
| 15.30 | Glimmer regained the GPU after restoration and full readback. |
| 16.06 | Glimmer returned 24 tokens. |
| 17.84 | The broker finished parking Glimmer. |
| 28.23 | The image worker regained the GPU after restoration and full readback. |
| 28.81 | ComfyUI reported step 3 on the same prompt. |
| 30.72 | The original prompt finished successfully after step 8. |

Both histories contained exactly one job. Each produced one PNG and reported steps 1 through 8 once in order. Neither managed process needed to restart. This was a pause in a running sampling job. The native worker drained GPU work in flight before unmapping. The test makes no claim about suspending a kernel mid-instruction.

## Cost and correctness

| Measurement | Result |
| --- | ---: |
| Solo ComfyUI prompt execution | 12.765 s |
| Managed prompt execution including initial handoff and interruption | 44.843 s |
| Additional time in this pair | 32.09 s |
| Glimmer restore including verification | 11.66 s |
| ComfyUI restore including verification | 10.39 s |
| Total requested bytes compared to snapshots | 34,512,833,924 |
| Maximum absolute error in any RGBA channel | 0 |

Prompt times come from ComfyUI. The event timeline uses local observations on the controller clock, with roughly 16 ms resolution. The 16.06 s LLM request overlaps the interruption. The two restore commands include remapping, host-to-device copying and complete device-to-host verification. This trace cannot separate those costs. Instrumenting them separately would help explain the 22.05 seconds spent restoring.

The first solo run completed, but the initial comparator expected RGB. The actual output includes a varying alpha channel. The paired trial repeated the baseline with the corrected comparator and retained all four channels.

## Evidence and limits

Both original PNG files have SHA-256 `bde9f9a19c8c57edce00e4398652e40c7528c85cf3db258b7454d57cba9f839e`.

[Offline checks](../../experiment/interrupt_evidence.py) reject skipped or repeated steps, a changed job ID, missing automatic demand, an unexpected lease sequence and a premature step 3. [Regression tests](../../tests/test_interrupt.py) cover negative cases. The [Lean theorem](../../VRAMShift/Residency.lean) `image_preemption_round_trip` composes the executable lease transitions for any initial epoch when the LLM is pending first, then yields with the image waiting and no new LLM request. It assumes successful, truthful notifications. Driver behavior, copies, queue observation, latency and image equivalence were tested empirically.

This single pair does not establish safety for ordinary tray launches, long contexts, repeated interruptions, other workflows or broker failure. The harness restored the normal Glimmer service after the test. The laptop and tray configuration did not change.
