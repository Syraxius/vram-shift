# Working with VRAMShift

VRAMShift lets supported local AI apps take turns on a single NVIDIA GPU. On Windows, selected CUDA workloads can pause mid-render. Native Linux waits for idle by default. The [opt-in Linux path](docs/linux.md#experimental-render-interruption) lets a higher-priority llama.cpp request interrupt ComfyUI on a tested RTX 4070 Laptop. The alpha.1 candidate only switches at idle. Applications keep their normal clients. Check [compatibility.json](compatibility.json) for tested hardware, limitations and the evidence for each profile.

## Operate a user's installation

| Request | Start here |
| --- | --- |
| Evaluate fit | [Comparison](docs/choosing.md) and [measured results](docs/benchmarks.md). Run `python3 tools/evaluate.py --os windows` or `--os linux` to verify archived evidence offline. |
| Install and test an existing stack | [Setup skill](skills/vramshift-setup/SKILL.md), then [add the requested apps](skills/vramshift-add-app/SKILL.md) and [test a real handoff](docs/agents.md#verify-a-real-handoff). |
| Have a local LLM use ComfyUI, inspect the image or continue to video | [Workflow skill](skills/vramshift-workflow/SKILL.md) and [single-GPU example](docs/local-agent.md). |
| Inspect, edit, start, stop or remove | [Operations skill](skills/vramshift-operate/SKILL.md) and [JSON CLI](docs/cli.md). No tray interaction is needed. |

From a verified portable kit, run `.\vramshiftctl.exe status` on Windows or `./vramshiftctl status` on Linux. Parse `result` only on success. Use the current revision for writes and the observed instance ID for a stop. Prefer partial updates. Keep secrets and local settings private.

For a trusted API graph and two stopped llama.cpp and ComfyUI entries, [preview the stack test](docs/test-your-stack.md) before launching. Keep the prompt ID if the outcome is uncertain. A preview or synthetic GPU check alone cannot establish compatibility.

For long workflows, [wait on the exact ComfyUI job](docs/local-agent.md#wait-for-a-job-or-an-alarm) with `vramshiftctl watch`. Return completion, failure or a time alarm to the agent. Keep job IDs across tool calls and never retry a generation just because the watcher timed out.

Use the user's existing programs and weights. The maintainer fixtures under tray and experiment depend on a particular development machine. Keep them out of user profiles. Preserve unrelated processes, ports and saved entries. For tests, stop only disposable instances you created. Honor explicit requests to operate existing rows. Distinguish hardware checks, app readiness and verified handoffs.

## Develop the repository

Follow [CONTRIBUTING.md](CONTRIBUTING.md). Run `./check.sh` for Lean, Rust, the Python suite and offline evidence replay. The packaged controller and CLI live in [runtime](runtime). The Python controllers in `experiment` are historical references and development fixtures. From `desktop` run `npm run build` then `npm test`. See [build dependencies](docs/alpha.md#reproduce-the-desktop). The [documentation index](docs/README.md) maps code, tests, experiments and release checks.
