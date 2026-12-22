# When should an agent interrupt a render?

**If every reply determines what happens next, measure the time to finish the entire workflow.** If the replies can wait, batching them after rendering saves work. We tested both cases on one Windows RTX 4090 with llama.cpp, ComfyUI and the same eight-step Qwen Image workflow.

**Latest results** · [Three replies and one image](benchmarks.md#three-replies-and-one-image) took **29.18 s** on average with the Performance configuration. See [per-request waits](benchmarks.md#three-questions-during-one-render) for the continuous job. The tables below preserve the earlier baseline.

Each row is **one observation**. These tests compare scheduling choices for a particular workload. Startup, initial warmup and installation are excluded. All times below are seconds.

## Three required replies

The agent must have the expected answer at steps 2, 4 and 6 before it can submit the next two steps. All three methods use the same four ComfyUI graphs. They write and reload the same intermediate state. Time starts at the first submission and ends at the last successful ComfyUI history entry. It includes all three model round trips, any unloading, process replacement, checkpoint I/O and reloading along the way.

| Method and raw run | Wait for first token at 2 / 4 / 6 | All work done | Both original servers survived |
| --- | ---: | ---: | --- |
| [Native sleep and unload](../evidence/agent-4090/staged-native.json) | 7.14 / 7.14 / 7.14 | 73.14 | Yes |
| [llama-swap v285](../evidence/agent-4090/staged-llama-swap.json) | 7.34 / 8.36 / 8.34 | 90.84 | No |
| [VRAMShift](../evidence/agent-4090/staged-interrupt.json) | 4.30 / 4.42 / 4.56 | 41.48 | Yes |

This is a cooperative workflow. Each method gets explicit checkpoints through KSamplerAdvanced, SaveLatent and LoadLatent. The gate checks the same short answer three times to hold the generated image constant. These replies do not change the prompt. All three methods returned the same three replies and the same decoded image in this test.

## One continuous render with three incoming questions

Here the client submits **one** unmodified ComfyUI graph. Each question becomes ready at a sampling milestone. In three of the runs, the client waits for the render to finish and sends the questions back to back. This gives them **one** return to the LLM. In the last run VRAMShift saves and restores the renderer **three** times. It answers all three questions before that same job finishes.

| Method and raw run | Replies during render | Wait for first token at 2 / 4 / 6 | Render done | All work done |
| --- | ---: | ---: | ---: | ---: |
| [Native sleep and unload](../evidence/agent-4090/native.json) | 0 | 10.22 / 9.89 / 9.42 | 12.83 | 21.38 |
| [llama-swap v285](../evidence/agent-4090/llama-swap.json) | 0 | 9.74 / 9.30 / 8.88 | 12.05 | 20.08 |
| [VRAMShift, deferred](../evidence/agent-4090/sequential.json) | 0 | 6.88 / 6.45 / 6.03 | 14.33 | 19.42 |
| [VRAMShift, three interruptions](../evidence/agent-4090/interrupt.json) | 3 | 4.70 / 4.27 / 3.75 | 40.14 | 40.14 |

Time starts at submission. In these records `sent_ms` marks when the **client observes the step**, including for questions held back. Wait includes that deferral. The finish time is the later of the render's WebSocket success and the last completed reply. Do not add the three wait times together. They can overlap. The request triggers follow sampling progress, so they occur at different wall-clock times across runs. The last row buys responsiveness at a substantial cost on this short render. The deferred rows cannot satisfy the dependency in the first test.

The four single-job runs matched each other pixel for pixel. **Splitting the workflow changed its output.** Comparing the two native controls, 216,785 of 327,680 pixels differed. Mean absolute RGB channel difference was 0.45 on a 0–255 scale, with a maximum of 53. Compare pixel hashes within each table only. The first test measures coordinated switching. The second checks whether the original job survived.

## Reproduce

Windows 11, RTX 4090, driver 621.47, [Windows kit 8246145](https://github.com/Syraxius/vramshift-unified-memory/actions/runs/50706433463), llama.cpp build b4db4eb, Muse Glimmer 1.5 30B Q4_K with vision and adapter, 131,072 context, ComfyUI d165b10, [Qwen Image 2.1](../workflows/qwen.json), seed 42, 640 × 512, Euler. Each completion is greedy with up to eight tokens and prompt caching disabled. All arms warm up the LLM first. These are small repeated prompts on one machine, with different worker lifetimes, no randomized ordering and no confidence intervals.

- The native arm uses [llama.cpp idle sleep](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md#sleeping-on-idle) after two seconds and ComfyUI's `/free` with both unloading and memory release. The client checks free VRAM before proceeding. This is similar to [Comfy MCP coordination](https://github.com/Comfy-Org/comfy-mcp#using-with-local-llms-vram-coordination). No MCP server was timed. Changing the sleep timer can change the outcome.
- The [llama-swap v285](https://github.com/mostlygeek/llama-swap/releases/tag/v285) arm uses one-at-a-time replacement with no idle TTL, the ComfyUI route to start the renderer, direct ComfyUI job tracking and the upstream route for completions. It collects the output before swapping away from a completed process. Other configurations may behave differently.
- The VRAMShift arms leave both processes alive. The host verifies instance IDs and requires fresh save and restore events for both rows on every round trip. Repeated interruptions count only when all three replies arrive during rendering.

Use the [stack checker](test-your-stack.md) with your own rows. For the provisioned developer machine the [fixture](../experiment/compare_stack.py) accepts `--package KIT --mode native --steps 2 4 6`. Repeat with `--mode interrupt` or `--mode sequential` and `--reference NATIVE_REPORT`. Run [the proxy fixture](../experiment/swap_check.py) with `--exe TRUSTED_LLAMA_SWAP --control NATIVE_REPORT`. For the required-reply table, add `--barriers` to the native and interrupt fixtures and use the new native report for both comparisons. The proxy selects the matching protocol from the report. [Segment construction](../experiment/step_barriers.py) keeps the noise seed fixed and adds noise only once. Use `python tools/evaluate.py --os windows` to replay the archived checks without a GPU.

### Earlier attempts

A first checker rejected a valid initial LLM save before the first interrupt. The checker now distinguishes startup from the three handoffs. With prompt caching enabled, a repeated reply differed from warmup. That also occurred with standalone servers. We reran all comparisons with prompt caching disabled. The published runs all use that same setting. No failed attempt contributes to the timing rows.
