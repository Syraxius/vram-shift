# Sharing one NVIDIA GPU across local AI apps

## Can I keep llama.cpp and ComfyUI running together?

Use [automatic sharing](automatic.md) when your LLM should keep answering while ComfyUI keeps the same render job alive. It runs below the app APIs. Existing clients, endpoints and workflows stay in place. On Windows it manages supported CUDA allocations. On native Linux it uses compatible driver checkpoints. The separate saved launcher catalog still uses its earlier opt-in Linux interruption setting.

When memory is tight, [keep your model settings and test a handoff](experiments/52-agent-render.md). If your engines already fit together, time the same work directly and with sharing. For several assistants on one model, [use one multi-slot server](experiments/49-local-agents.md). VRAMShift handles contention with other processes, such as an image or video renderer.

For [a test without login changes](automatic.md#try-without-changing-login-settings), start with the portable kit. Check two outcomes separately. Can the agent respond while the same job is running? Does the whole workflow finish sooner? The [Windows handoff measurements](experiments/55-return-window.md#follow-up-measurements) and [earlier alpha.5 tests](experiments/54-alpha5.md) measure the wait for the first token, the complete reply and both finished outputs against the same two apps launched directly.

For a real workflow, [watch Codex CLI and Glimmer inspect a generated still and animate it](local-agent.md#watch-a-real-codex-session). For a longer answer, [compare a 26K-token coding session](experiments/25-coding.md) with the same question queued.

## When is native coordination enough?

For a single sequential tool call, try [Comfy MCP’s local LLM recipe](https://github.com/Comfy-Org/comfy-mcp#using-with-local-llms-vram-coordination) and [llama.cpp idle sleep](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#sleeping-on-idle). The host can wait for enough VRAM, run one job, collect its results and ask ComfyUI to free memory. This works well when the host controls all clients and model reloads are acceptable.

VRAMShift is most useful when the LLM also supervises the work. A second client might need an answer or the host might [raise an alarm](local-agent.md#wait-for-a-job-or-an-alarm) during a long render. Compare [user wait and render cost](qualification.md#320-trials-on-one-rtx-4090) before choosing interruption. On Linux, prefer the simpler option when waiting for idle already meets your needs.

## Can this help with CUDA out of memory?

Try each stage of the workflow alone, with the same context, resolution, batch size and model settings. If each stage works and keeping the LLM open leaves too little VRAM for image generation, [let the apps take turns](local-agent.md). VRAMShift can move tracked allocations to system RAM and restore them when the agent needs that app again.

If one stage fails even on an idle GPU, first reduce that stage’s memory demand. Options include a smaller context, lower resolution, a quantized model or the app’s own CPU offloading. The GPU still needs room for device-only allocations, the CUDA context and scratch space. On native Linux, [CUDA Unified Memory](linux.md#cuda-unified-memory-for-llamacpp) can oversubscribe VRAM for eligible managed allocations. The [Windows host extension](cli.md#windows-host-extension) can place part of an ordinary private allocation in system RAM. Test your own allocator and output before relying on either path.

## Model swapping, GPU queues or CUDA memory management?

Start with the behavior your applications need. Each project below has its own scope. The table describes interfaces and published workflows. See the [single-GPU comparison](comparison.md) for measurements with llama-swap, native offloading and VRAMShift.

| If you need to… | Where to start | What to verify |
| --- | --- | --- |
| Select models through a common API | [llama-swap](https://github.com/mostlygeek/llama-swap#readme) routes requests to compatible local servers and offers [ComfyUI passthrough](https://llama-swap.ai/docs/guides/upstreams/comfyui). | Your clients can use its endpoint and model names. |
| Queue Linux jobs and make room by unloading models or stopping services | [gpuq](https://github.com/spunwave/gpuq#readme) supports [ComfyUI queues](https://github.com/spunwave/gpuq/blob/main/docs/integrations.md#comfyui) and schedules jobs by priority and available VRAM. | Your job can wait or the service can safely unload. |
| Coordinate services and other GPU programs through leases | [Berth](https://github.com/T-Crypt/berth#readme) manages GPU access with leases and documents [cooperative yield](https://github.com/T-Crypt/berth/blob/main/docs/leasing.md) inside aware nodes. | Check each engine's release and restore behavior and whether it can wait for an idle boundary. |
| Experiment with CUDA process checkpointing directly | NVIDIA's [cuda-checkpoint](https://github.com/NVIDIA/cuda-checkpoint#readme) provides a utility and examples for the driver interfaces. | Verify the driver and process features on your own device. |
| Keep the original client endpoints and interrupt ComfyUI sampling for a local LLM | VRAMShift has measured handoffs on Windows with an [RTX 4090](qualification.md) and an [RTX 4070 Laptop](experiments/36-windows-laptop.md), plus [native Linux on the same laptop](linux.md#experimental-render-interruption). | Verify the actual allocator, process identities, spare host memory, response time and output identity on your own stack. On native Linux, use [alpha.2](install.md) or a newer verified build and enable interruption on the ComfyUI row. |

For one model split across GPUs in a single process, see the [experimental GPU group scheduler](gpu-groups.md). The performance comparisons here use a single card.

Choose a smaller model or a sequential workflow when both applications can wait and a handoff would cost more than the remaining render. A need for hard isolation, distributed multi-process scheduling, transparent attachment to an already running process or recovery from a driver reset rules out this alpha.

## How to compare fairly

Fix the model files, executable versions, context, KV reuse, render dimensions, seed, batch shape, device and driver. Compare at least the same four cases used by the [Windows harness](../experiment/matrix.py). Submit the same request after the same sampling step. Report time to first token, time to the next render step, total work completion, unloaded and restored bytes and failures. Verify output token IDs, all decoded frames and application lifetime. A single transfer benchmark cannot establish end-to-end latency. Publish the raw observations, including failed groups, before making relative performance claims.
