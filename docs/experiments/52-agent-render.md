# Experiment 52 · Four coding requests during a local video render

An 8 GiB RTX 4070 Laptop ran llama.cpp with Qwen3 4B and ComfyUI with Wan 2.1. The client sent four tasks at step 6 of 24. One request reviewed code, another proposed a patch, a third wrote tests and the fourth wrote documentation. This tests the inference behind parallel agent tasks. It leaves out editor, tool and orchestration time.

## When the LLM leaves too little VRAM for ComfyUI

Increasing the context reservation to **8,192 tokens per slot** changed which workloads could run. These were still short prompts. We tested the larger KV cache reservation, without filling all 32,768 tokens.

| Four requests together | First video | Replies during the next video | Both jobs |
| --- | --- | ---: | ---: |
| VRAMShift · first launch | Completed | 5.43 s | 24.94 s |
| Direct · three attempts | Failed in `CLIPTextEncode` | No second video | — |
| VRAMShift · second launch | Completed | 6.28 s | 27.51 s |

The first direct attempt reported an error in the text encoder. Two diagnostic repeats reported `VRAM grow failed: 2100297728 bytes` (1.96 GiB). The [archived results](../../evidence/auto-agent-wide-4070.jsonl) include both managed runs and the two direct failure records. The first error classifier returned `unknown` for that message. The second recognized the exact byte count. Reproduction uses `--slot-context 8192 --agents parallel`.

With VRAMShift, all eight answers arrived during the second video and matched the corresponding direct responses from **before** ComfyUI started. All 36 decoded frames matched the reference, and the original processes remained alive. This is a capacity result. A direct run that never finished its first video provides no time to beat.

## When both frameworks can already make room

With **2,048 tokens per slot** the two applications ran together directly. Direct execution was faster here. Each group uses the same four requests, each generating 128 tokens. Reply timings start when the client releases the first request. The last column starts at video submission and ends when the client has both the completed video job and all four answers. It excludes process startup and downloading the frames.

| Launch | Requests | First token | First complete reply | All four replies | Both jobs |
| --- | --- | ---: | ---: | ---: | ---: |
| Direct | One at a time | 0.12 s | 3.69 s | 10.03 s | 16.60 s |
| Direct | Together | 0.41 s | 4.53 s | 4.53 s | 12.37 s |
| VRAMShift | One at a time | 2.90 s | 4.46 s | 16.61 s | 29.16 s |
| VRAMShift | Together | 2.97 s | 4.90 s | 4.90 s | 19.70 s |

These are two fresh launches per row, in parallel, serial, serial, parallel order [with VRAMShift](../../evidence/auto-agent-render-4070.jsonl), then the same order [directly](../../evidence/auto-agent-direct-4070.jsonl). Direct controls check that both processes mapped the system CUDA driver. The server already had four slots in both modes. The client changed only the request timing.

**The batching gain comes from llama.cpp.** With VRAMShift, the simultaneous prompts also avoided a second round of GPU transfers. The group of four took 70% less time and the two jobs together took 32% less time than with serial requests under the same worker. The first full reply took longer. A scheduler that parks these two processes still pays for switching when the frameworks can coexist on their own.

All four responses arrived before the original ComfyUI job finished in all four managed trials and both parallel direct trials. In the two serial direct trials, ComfyUI had already finished by the time the fourth reply arrived. The client checks progress through the same ComfyUI prompt ID. It checks both original process IDs after each trial.

## What matched?

- Across those eight launches, all 144 decoded frames matched their corresponding reference frame, as did all 24 short control replies. The eight managed and eight direct serial coding replies matched the expected token IDs and text for their tasks.
- In the simultaneous groups, five of eight managed replies and seven of eight direct replies matched the warmup on the very same server. Greedy decoding and a fixed seed did not make the concurrent batches deterministic. These timings compare fixed token counts and are unsuitable for a claim of identical outputs.
- To isolate batching variation, we [repeated the same group](../../evidence/auto-agent-repeat-4070.jsonl) 24 times per launch method without ComfyUI. Mean completion was 2.045 s direct and 2.047 s managed. Direct execution produced three distinct answers for the review, one for the patch, three for the tests and two for the documentation. Of 96 managed answers, 94 appeared in the corresponding direct results. The two remaining answers were the same variant of the test-writing task. Seven of the eight managed mid-render answers appeared in the direct reference set. The unmatched results remain unexplained.

## Reproduce

Use the [Linux test setup and model paths](../verification.md#linux-mid-render-test), a separate result file for each launch and the ordinary worker from `8bd71e6`. The 4070 ran Linux Mint 22.3 and driver 595.112.07 with llama.cpp b13533, Qwen3 4B Q4_K_M, ComfyUI d165b10 and Wan 2.1 1.3B FP16. The video uses nine 320 × 192 frames and seed 42. Caching is disabled in the workflow. The private session sets the LLM to high priority and leaves ComfyUI at normal priority.

Add `--agents parallel --slot-context 2048 --result NEW.json` to the [render command](../verification.md#linux-mid-render-test). Use `--agents serial` for the serial group. For a direct run, replace `--controller /path/to/vramshiftctl` with `--native-driver /path/to/system/libcuda.so.1`. The runner checks the per-slot context size and number of slots at the server. It times each streamed group from one start signal until the last completion and measures video completion by polling history every 200 ms.

For the standalone repetitions run the [fanout harness](../../experiment/auto_fanout.py) with `--server LLAMA_SERVER --model MODEL --servers 1 --repeat-first 12` in direct, managed, managed, direct order. Use `--native` or `--library WORKER`. [Replay all archived measurements](../../tools/replay_agent_render.py) with `python3 -B -m tools.replay_agent_render`.
