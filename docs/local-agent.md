# Let a local LLM use ComfyUI on the same GPU

Your local LLM can write an image prompt, but keeping it open leaves too little VRAM for the renderer. You could close the LLM, render the image, then start the LLM again to inspect it. With VRAMShift, your agent can do the whole loop while both servers stay open.

> Render a red ceramic teapot and an ivory cup in a rainy harbor. Look at the finished image and tell me whether the steam is coming from the teapot or the cup. Keep everything on this computer.

## Example setup for Codex and ComfyUI

Use this example if you already have the models and a way for Codex to call ComfyUI. [VRAMShift manages the GPU apps](agents.md#which-apps-should-i-launch). You keep your usual Codex workspace and tools.

1. **Serve Muse Glimmer 1.5 with llama.cpp.** Use a vision-enabled launch profile. Start llama.cpp and ComfyUI through VRAMShift on separate ports. Give llama.cpp higher priority if you want it to answer during a supported render.
2. **Connect Codex to the local LLM.** Point your [Codex model provider](https://developers.openai.com/codex/config-reference/) at the llama.cpp server’s local API. Check that your build handles a Responses API request, a tool call and an image input before starting a long job.
3. **Generate the still with Qwen Image 2.1.** Give Codex access to a trusted local ComfyUI tool or client. Have it submit the [image workflow](../workflows/qwen.json) with your installed weights, track the returned job ID and send the finished PNG to Glimmer for review.
4. **Animate the approved still with Wan 2.1.** Use a [Wan 2.1 image-to-video workflow](https://comfyanonymous.github.io/ComfyUI_examples/wan/) with matching I2V weights. Pass the reviewed PNG as the starting image. Have the agent track the video job and return the output path.

The [recorded run below](#from-a-still-to-a-video) used a dedicated test client and Wan 2.2 TI2V. The [separate Wan 2.1 test](experiments/09-three-workers.md) measured three apps sharing a GPU.

## From a still to a video

[![The still Glimmer reviewed before animating it](../evidence/rust-pilot/teapot.png)](media/teapot.mp4)

[Watch the two-second result](media/teapot.mp4) · [Review the run](../evidence/agent-4090/image-to-video.json) · [See the video graph](../workflows/i2v.json)

On a Windows RTX 4090, two servers stayed open for three models. Muse Glimmer 1.5 30B ran in llama.cpp at 131K context. A single ComfyUI server ran Qwen Image 2.1 and Wan 2.2 TI2V 5B. The Windows kit was built from `8246145`. Timing began after both servers were ready.

| Elapsed | Event |
| ---: | --- |
| 5.75 s | Glimmer chose the scene. The host submitted one Qwen job. |
| 29.27 s | The host verified the 640 × 512 PNG. |
| 42.63 s | Glimmer finished reviewing the still. |
| 46.03 s | Glimmer chose the motion. The host submitted a Wan job using the reviewed file as its start image. |
| 78.28 s | All 33 frames passed the graph and input checks. |
| 83.36 s | Glimmer returned a [description of the last frame](../evidence/agent-4090/final.txt). |

Each job triggered an early alarm. Both times the model chose to keep waiting. The host only accepted predefined choices. It checked the input SHA-256 against ComfyUI's embedded LoadImage hash in **every frame**. The initial verifier rejected this extra metadata, so the rerun required it explicitly. The MP4 was encoded separately at 16 fps. The final review used the last frame.

The [maintainer fixture](../experiment/tray_check.py) requires the same provisioned Windows stack as the test below. To add video, use `--video-models DIRECTORY` pointing to the [pinned Wan 2.2 files](../workflows/i2v-models.json). The optional `python workflows/fetch.py DIRECTORY --i2v` downloads and verifies missing weights. Review the [model requirements](https://docs.comfy.org/tutorials/video/wan/wan2_2) and budget about 18 GB for a new directory. The fixture saves private PNGs and does not download models automatically.

## One job, two wake-ups

<img src="../evidence/rust-pilot/teapot.png" width="384" alt="Qwen rendered a red enamel teapot, an ivory cup and wisps of steam in front of a greenhouse">

**One local run on Windows 11, RTX 4090, 131K Muse Glimmer 1.5.** Both servers were ready when timing began. The host gave Glimmer a choice of camera angle, medium, lighting and setting. Only validated choices could affect the graph. The model never supplied shell commands.

| Elapsed | What happened |
| ---: | --- |
| 5.94 s | Glimmer returned its plan. The host submitted one Qwen Image graph and kept its prompt ID. |
| 6.98 s | A deliberately early one-second alarm fired. The host confirmed the job was still queued or running and asked Glimmer whether to wait or alert the operator. |
| 13.33 s | Glimmer chose to wait. The host resumed watching the same job. |
| 29.36 s | Completion woke the host. It checked the PNG dimensions and embedded graph, then sent the actual image to Glimmer. |
| 43.39 s | Glimmer finished its [visual review](../evidence/rust-pilot/review.txt). Both server instances survived. |

[Recorded events and hashes](../evidence/rust-pilot/agent-loop.json) · [Host implementation](../experiment/agent_loop.py) · [Qwen workflow](../workflows/qwen.json)

This used a local Windows GNU development kit and one image. The alarm tests the decision path while the renderer is busy. It does not demonstrate a real hang or automatic recovery. The [developer fixture](../experiment/tray_check.py) uses an isolated catalog and local model paths. On a provisioned test host run `python experiment/tray_check.py --package KIT --agent-loop`. For your own models follow the workflow below.

## What the agent needs

- A local LLM endpoint such as llama.cpp and a vision-capable model for image review. A text-only model can still plan the shot and read job status.
- A way to run a known local ComfyUI workflow, for example a tool in your existing project or a client for the ComfyUI API. VRAMShift handles GPU access. Your agent chooses when to call each tool.
- One supported NVIDIA GPU. Test each workload on its own. Their combined VRAM demand can exceed the card’s capacity if each fits in turn and the computer has enough free RAM for the others.

[Set up the two apps](agents.md) through VRAMShift on different ports. Make sure the LLM and the renderer both point to this computer. A managed local ComfyUI instance cannot redirect a tool that still targets a remote server.

## Follow one request

| Step | What your agent does | What happens on the GPU |
| --- | --- | --- |
| Plan | Ask the local LLM for the composition, then let the response finish. | The LLM uses the GPU. |
| Render | Submit one workflow to the local ComfyUI server. Keep its prompt ID. | VRAMShift parks tracked LLM data in system RAM so the renderer can use the GPU. |
| Inspect | Wait for that prompt to finish and pass its actual image to the vision model. | ComfyUI gives up the GPU and the LLM resumes. |
| Continue | Ask for a revision or send the selected image to an installed image-to-video workflow. | The next worker gets a turn. Existing processes stay open. |

Use [the workflow skill](../skills/vramshift-workflow/SKILL.md) to run the loop with your own tools. A higher-priority LLM can also answer during supported sampling jobs on Windows and [opted-in Linux builds](linux.md#experimental-render-interruption). With the default Linux configuration, let each stage finish before requesting the next. Avoid keeping an inference request open while it waits for another app to use the GPU.

## Wait for a job or an alarm

A parked LLM cannot wake itself. The **agent host** is the program that runs tools and starts the next model turn. Let it wait on the CPU while ComfyUI has the GPU. The host can subscribe to other alarms at the same time.

1. Save the ComfyUI row ID and its current `instance_id` from `vramshiftctl status`. Submit the approved graph **once** through the usual ComfyUI endpoint. Persist the returned `prompt_id` alongside the two IDs and the next step.
2. End the planning turn. Have the host run this command as a background tool and use its return as a wake-up event. The example sets a ten-minute alarm. On Windows use `vramshiftctl.exe`.

```sh
./vramshiftctl watch "$row" --instance "$instance" --prompt "$prompt_id" --timeout 600
```

3. Check the exit code and match all three IDs. Pass the event to the agent as tool output. Let the agent choose the next action.

| `result.event` | Next action |
| --- | --- |
| `completed` | Read that prompt’s output metadata. Fetch and check the actual image or video before starting the next stage. |
| `failed` | Inspect the job error locally. Preserve the original job ID and report what needs attention. |
| `timeout` | Check the queue and last progress for this ID. If it’s still advancing, watch the same ID again. If it appears stuck, alert the user or ask the LLM to diagnose. |

A timeout means the deadline passed without a confirmed outcome. It does **not** prove a hang. On a nonzero exit, check the server, connection and instance identity. Never resubmit, cancel, or restart a job solely because of an alarm or a watcher error. A restarted host can resume watching the saved IDs. Deduplicate any subsequent action by instance and prompt ID.

The watcher reads only the managed loopback server’s `/history/PROMPT_ID` about every two seconds. Its JSON contains the event and identifiers. It neither runs commands from a workflow nor makes an inference call. Choose 1–86,400 seconds. Linux pauses these checks while the renderer is parked to avoid waking it with a health probe. The deadline still runs. For step-level inactivity alarms, let the submitting client track progress on its existing ComfyUI WebSocket and reset a separate timer only for that prompt’s events.

## What we measured

In [the local Glimmer test](experiments/05-local-inference.md), Muse Glimmer 1.5 30B planned the scene. A fresh managed Glimmer process stayed alive while ComfyUI rendered with Qwen Image 2.1. Glimmer then inspected the actual PNG and flagged ambiguity about the steam.

| App on a 24 GiB RTX 4090 | GPU mappings released at its handoff |
| --- | ---: |
| llama.cpp with Glimmer before the render | 15.95 GiB |
| ComfyUI before Glimmer reviewed the image | 16.21 GiB |

These readings come from different moments. Each app had a 20 GiB tracked budget. [See the exact bytes saved and restored](experiments/05-local-inference.md#tracked-cuda-allocations).

A [separate three-process test](experiments/09-three-workers.md) ran Glimmer, Qwen Image and Wan video generation. Both ComfyUI jobs kept their original IDs. The [walkthrough](walkthrough.md) shows how an agent could chain the tools. The repository’s [Wan test graph](../workflows/wan.json) uses text-to-video. To animate a specific PNG, use [the image-conditioned example](#from-a-still-to-a-video).

[Check a real handoff](agents.md#verify-a-real-handoff) · [Diagnose a memory shortage](choosing.md#can-this-help-with-cuda-out-of-memory) · [Control apps without the tray](cli.md)
