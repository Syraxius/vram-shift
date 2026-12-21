# Multiple AI workloads. One GPU. Zero restarts.

[Watch the loop](media/walkthrough.gif?raw=true) · [Full-size MP4](media/walkthrough.mp4) · [Still](media/walkthrough.png) · [Interactive player](walkthrough.html) · [Measured Windows run](qualification.md)

The opening chat is an example. Use your own agent with [tools for calling ComfyUI](local-agent.md). The walkthrough follows one request for a balloon over an alpine lake. Open the HTML file locally for playback controls, a time slider and support for reduced motion. The player needs no server or network connection.

The prompt is typed into the agent chat. When Enter is pressed, the chat moves to the top left, with the image and video on the right. Read the middle diagram from left to right. A moving dot follows each request and reply. Blue highlights the user or agent. Mint follows llama.cpp, orange follows the image instance of ComfyUI and purple follows the video instance. The filled node marks the current step. Watch VRAMShift light up during a transfer, then follow the active app’s CUDA calls to the GPU.

Follow **Agent chat** and **Live preview** to see the conversation and files. **Request flow** shows which app the agent calls. **Memory handoff** shows why the apps take turns. In this example, **only one workload fits in VRAM at a time**. The active card fills the entire GPU slot. It shrinks back into its place in system RAM before the next card moves up. All three apps stay open.

The chat shows the agent invoking each ComfyUI workflow and viewing its output. A spinning ring means a tool is running, two bars mean it is paused and a check mark means it finished. The second question interrupts the video at 53%. The agent asks llama.cpp for an answer, returns it to the user and lets the same video job continue.

| Time | What to watch |
| --- | --- |
| 0–6 s | The user types a request for an image and a video, then presses Enter. |
| 6–10 s | The mint language model plans the shot. Its weights and conversation cache move into RAM. |
| 10–16 s | The orange image worker takes the GPU. CLIP encodes the prompt, the U-Net denoises a latent image and the VAE decodes [alpine.png](media/alpine.png). |
| 16–20 s | The language model returns and passes the still and a motion prompt to the video worker. |
| 20–26 s | The purple video worker uses T5 for text, a VAE for the input image and a diffusion transformer (DiT) to sample motion. The user asks for progress. |
| 26–30 s | The language model answers. Follow the amber **Interrupted · 53%** badge on the video card in RAM. |
| 30–39 s | When the card returns to VRAM, a checkmark appears beside **Resumed · 53%**. The progress bar continues to 100%. The agent views the clip and returns the picture and [alpine.mp4](media/alpine.mp4). |
| 39–54 s | The preview expands under the agent’s reply. The finished clip plays twice at full size before the chat fades back in. |

This walkthrough uses simulated timing for a supported Windows handoff. The apps stay open throughout. A card represents one worker’s tracked allocations. Its position shows where the memory is held. The bright rows identify components the application is using. Real allocations can be partial, and untracked memory can stay resident. The cards show neither capacity nor measured transfer times.

The example assumes an agent that can call the image and video workflows. VRAMShift schedules GPU access. It does not supply the agent, route prompts, select individual model layers or create output files. The original vector scene and its six-second clip were drawn for this explanation. For actual timing, hardware and output comparisons, see the [three-app trace](experiments/09-three-workers.md) and the [recorded handoff](media/handoff-4090.webm).

## Recreate the media

From `desktop` after installing the [desktop test dependencies](alpha.md#reproduce-the-desktop), run `node render-walkthrough.mjs --encode` with FFmpeg including libx264 on PATH. The renderer uses Chromium, a local canvas and CPU encoding. It writes preview frames, both sample outputs, the loop and the high-resolution video to `build/walkthrough`. Inspect them before updating `docs/media`. Use `--gif` to export just the loop and stills.

The first GIF frame and the reduced-motion player show a play button over the 26.7-second frame. The [full-resolution still](media/walkthrough.png) shows the same moment without the button. The MP4 starts with the typing sequence.
