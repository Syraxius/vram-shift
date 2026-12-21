# Experiment 05 · Local Glimmer and ComfyUI

19 December 2026 · Windows x64 · One 24 GiB RTX 4090

**Result** — One full Muse Glimmer 1.5 30B Q4_K process and one Qwen Image 2.1 ComfyUI process took turns on the same GPU. The first process stayed alive while parked, answered a health request and resumed to review the actual image. The second was restored and its queue queried. Two complete readbacks matched 34,510,736,772 saved bytes in total.

## Sequence

1. After checking the ordinary Glimmer instance was idle, the controller stopped it. An existing CUDA process cannot join this experiment in place. A private Codex CLI session used the loopback Glimmer provider. Glimmer chose the camera, medium, light and setting for a red teapot and ivory cup. The [adapter](../../experiment/vision_client.py) accepted bounded scene choices. The [planner](../../experiment/scene_plan.py) built the prompt and validated the graph.
2. The first ComfyUI startup rejected `--normalvram` before any submission. The controller restored the ordinary server. With that option removed, the successful run used a fresh managed Glimmer process, a warmup inference and the saved composition. The same managed process survived the entire subsequent render and review.
3. A CUDA request from the new ComfyUI process caused the broker to park the idle LLM. The [controller](../../experiment/inference.py) posted one graph to ComfyUI's own local endpoint. ComfyUI reported **15.67 seconds** of prompt execution. This excludes service startup, handoff and visual review.
4. Codex CLI attached the output PNG to a request for the parked Glimmer server. Its GPU demand caused ComfyUI to park and Glimmer to resume. Glimmer identified both objects, the rainy harbor and a slight ambiguity in the origin of the steam.
5. The controller explicitly requested the final switch back to ComfyUI and checked its queue. There was no second generation. The controller closed the test workers and restarted Glimmer in mrf mode with vision, a 131,072-token context and a 4,096 image-token limit. Existing presets stayed unchanged.

## Tracked CUDA allocations

| State saved before the switch | Blocks | Mapping bytes released | Bytes restored and checked |
| --- | ---: | ---: | ---: |
| Glimmer before ComfyUI | 10 | 17,121,148,928 | 17,112,607,104 |
| ComfyUI after generation | 311 | 17,406,361,600 | 17,398,129,668 |
| Glimmer after visual review | 15 | 17,238,589,440 | Session ended with Glimmer parked |

The first two mapping sizes total 32.16 GiB at **different points in time**. Each working set fit inside the 20 GiB tracked budget. Mapping sizes include allocation rounding. The [native worker](../../experiment/live_windows.c) retained virtual addresses, copied requested bytes into host RAM and probed each unmapping. On restore it mapped at the reserved addresses and compared a complete GPU readback with the snapshot in 1 MiB chunks. The report records the latest park per client, so the second Glimmer park supersedes the first in that file.

## Local setup and artifacts

These measurements predate the public snapshot. The current harness uses the [bundled graph](../../workflows/qwen.json), writes trial files under the ignored build directory and requires an idle GPU. It leaves other servers alone.

- The isolated Windows folder `%VRAMSHIFT_COMFY_ROOT%` contains ComfyUI at revision `d165b10a4d38dd71a2e3202429fe8ce187b2cfb5`, a Python 3.12 environment with PyTorch 2.11.0+cu128, and the four model files verified against the repository's SHA-256 manifest. Both inference services used loopback. The test disabled custom nodes, API nodes, dynamic VRAM, asynchronous offload, pinned memory and the asynchronous CUDA allocator.
- Glimmer used the local GGUF, projector and mrf adapter with a **16,384-token** test context and **1,024** image tokens. The isolated build from `bash experiment/build_windows_tool.sh --inference` permits 4,096 blocks and 20 GiB of tracked mappings per worker. The normal live test retains its small limits.
- The [one-shot test](../../experiment/inference.py) runs a CPU preflight by default. Its `--execute` mode requires the compiled Lean scheduler path via `--lean`, the local Windows environment and a fresh output location. It refuses to overwrite this project's image. It is separate from the tray launcher.
- The image used seed 42, 640 × 512, eight Euler steps, Turbo LoRA, CFG 1 and CPU cache. The staged recipe, saved graph and PNG metadata agreed on all 11 nodes. Both PNG copies had SHA-256 `bde9f9a19c8c57edce00e4398652e40c7528c85cf3db258b7454d57cba9f839e`.

## Remaining limits

The Lean proofs cover the existing broker decisions and transition order under the [documented assumptions](../verification.md#what-lean-verifies). This run exercised real driver operations and copies outside those proofs. The budget excludes CUDA contexts, modules and untracked memory. A fatal broker or pipe failure can still terminate a worker.

An interrupted, in-flight diffusion step, further GPU work after the last image restore, full-context Glimmer, arbitrary custom nodes, Basalt and video remain unqualified. A useful next test is a fixed-seed comparison against a solo baseline with a higher-priority Glimmer request arriving mid-sampling. Measure switch latency and require the original image job to finish without resubmission.
