# Test llama.cpp and ComfyUI on your GPU

**Automatic sharing (alpha.6)** · [Verify two ordinary app launches](automatic.md#verify-your-apps) with their normal endpoints. No saved entries, test graph or catalog tools are required for setup.

## Separate catalog tests

A tiny CUDA check can pass while the real workflow fails. The [stack checker](../tools/check_stack.py) runs one approved API graph through your own installed servers. It keeps the job ID, checks each saved PNG, compares short greedy replies and checks for new GPU transfers and surviving server instances. The optional benchmark uses the same checker.

## Preview

Use a trusted checkout of `main` containing the checker and a [verified portable kit](agents.md#check-a-package). The installed controller is Rust. This extra test needs Python 3.10+ with aiohttp, Pillow and psutil 6+ for the live run. Preview only needs the standard library.

1. Choose two existing, stopped [shared entries](cli.md) with different IPv4 loopback ports. Give llama.cpp higher priority. Use a quiet test session, with each workload tested alone first.
2. Export a small, trusted ComfyUI workflow in API format. Select its KSampler node ID and a step before the last step. Use a fixed seed and one or more SaveImage PNG outputs. Check the graph's nodes, file writes and model sizes before submitting. This tool does not sandbox workflows.
3. Run the command below with your own paths and row IDs from `status`. On Windows use `python` and the full path to `vramshiftctl.exe`. For an authenticated llama.cpp row add `--key-file PATH` to the live command. Use a local file, never a key in your command history.

~~~sh
python3 tools/check_stack.py --ctl /path/to/vramshiftctl --llm LLM_ID --comfy IMAGE_ID --workflow approved.json --node 14 --steps 2
~~~

Preview reads the catalog summary, device and local files. It launches no models. Exit code zero with `preview: true` means the plan passed basic checks. It cannot validate weights, custom nodes or GPU capacity.

## Run once

Add `--run --report control.json` to the preview. Choose a new report file. With a verified idle device the checker runs the short GPU check if its pass record is absent. The default `sequential` mode waits for the render before asking llama.cpp. It checks the handoff without requiring mid-render support.

For the same settings, add `--mode interrupt --reference control.json --run --report interrupted.json` to the original preview command. Only use this on [supported Windows setups](qualification.md) or the [opt-in native Linux builds](linux.md#experimental-render-interruption). To exercise repeated interruptions, use `--steps 2 4 6` on **both** commands with an eight-step sampler. Leave enough steps between milestones for a full reply. The test refuses a missed milestone or incomplete round trip. A successful comparison requires identical decoded RGBA output hashes including dimensions, warmup and reply hashes. Match the executable, model, adapter and launch settings yourself when comparing different rows.

The third mode, `native`, needs two dedicated **standalone** rows. Set llama.cpp's `--sleep-idle-seconds 2` on that test row. The checker waits for VRAM to return before rendering and again after ComfyUI's `/free`. It refuses to proceed if free memory remains more than 2 GiB below its starting value. Never reuse these settings for an active session.

For an independent **concurrent** baseline, use `--mode concurrent` with two stopped standalone rows on a disposable setup. Leave native sleep and automatic unloading off. The checker asks at the same sampler steps and lets both apps use the GPU directly. It records `before_finish` for each request, including any that finish late. It never claims a scheduled handoff in this mode. This can exhaust VRAM if the two apps cannot coexist. On supported Linux systems, toggle **Use CUDA Unified Memory** on the standalone llama.cpp row to test its own `GGML_CUDA_ENABLE_UNIFIED_MEMORY=1` this way. Compare against the same sequential reference and verify both outputs and response times.

For a shared pair with [measured working sets](cli.md#adaptive-scheduling-on-a-single-gpu), use `--mode adaptive` with the same reference and steps. On Windows, ComfyUI can start on the CPU and wait for its first GPU request. The checker accepts an idle renderer with zero tracked and parked memory only when the controller has already admitted the pair and llama.cpp owns the GPU. It checks both owners at the first sampler step and at completion, and requires no intervening transfers. A direct simultaneous launch with `--mode concurrent` gives you a baseline when both apps fit.

## Interpret results

A live success requires a zero exit, `passed: true`, `same_instances: true` and `cleanup_complete: true`. Look for `matches_control: true` when comparing and one `round_trips` count per successful interruption. The tables in [the comparison](comparison.md) explain the timing boundaries. Sequential and native modes defer the requests. For an example with real models, see [Qwen3 and Wan on an 8 GiB Windows laptop](experiments/36-windows-laptop.md).

On Linux, `checkpoints` records the role, action and milliseconds for each new save and restore. An interruption must save the renderer, restore the LLM, save the LLM and restore the renderer, in that order. An uninterrupted control only needs the first two operations after rendering.

The host writes the job and instance IDs to stderr on submission. No client polls ComfyUI during sampling. `--timeout` defaults to 900 seconds for progress events. A lost socket, timeout or uncertain submission leaves the workers for inspection. Use [watch](local-agent.md#wait-for-a-job-or-an-alarm) on the original IDs for a shared row. Never retry the generation automatically. Stop only the instances you own after checking that they are idle. Use a new report path for each trial.

## Contribute another GPU

After a successful sequential and interrupted pair, prepare a compact summary locally.

~~~sh
python3 tools/hardware_report.py control.json interrupted.json
~~~

The [report tool](../tools/hardware_report.py) compares the revision, GPU, workflow, replies and frames, checks that the original servers survived, then prints only the build ID, hardware, counts and timings. No network connection is required. A matching pair documents a single setup. Repeat the pair on an idle GPU before making performance comparisons.

Results from 12 or 16 GiB Windows cards and additional native Linux drivers are particularly useful. Review the summary locally and share selected fields via the [hardware report form](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml). Include the revision, GPU, driver, OS, model builds, context, sampler, dimensions, step count and failures. Keep credentials, prompts, instance IDs, files and paths private. The checker uploads nothing.
