# Troubleshooting

## Automatic sharing

Use **Applications** or run [`vramshiftctl auto status`](cli.md#find-the-command) from the installed kit.

| What you see | What to do |
| --- | --- |
| Diagnostics stays open | Leave the GPU idle, check the reported step and use **Retry check**. [What the five checks cover](../tray/README.md#check-gpu-sharing) |
| An empty table | Run a request that uses CUDA. Look for the GPU worker, which can be a different process from the app window. |
| A missing app | Check `enabled`, `login`, `this_install` and exclusions. Relaunch the parent editor or terminal on Windows. For Linux, check the [desktop, SSH or service environment](linux.md#automatic-sharing). |
| A process stays resident | Inspect `live_swapping`. Some driver or allocation paths need the first app to finish. Let its job complete before closing it. On Windows, [check the ComfyUI allocator](automatic.md#windows-comfyui). [Check a handoff](automatic.md#verify-your-apps) |
| You want to undo setup | Turn off sharing in **Applications** or run `vramshiftctl auto disable`. Existing processes keep their settings. [Remove or roll back](install.md) |

## Workloads and saved launch profiles

| Symptom | First check | Safe next step |
|---|---|---|
| Port in use | Look at the configured `--port` in Arguments. Two recipes may share it. | Stop only the row owning the port when idle, or choose a free port and update the app URL. External processes cannot join an active lease. |
| Running and parked | The process is alive and its tracked buffers are in RAM. | Send the request to the same endpoint. Watch the owner and the wait time. |
| Waiting for a safe point | A call, capture or GPU operation is in progress, or new work arrived during the [completion check](experiments/13-safe-handoff.md). | The app can keep working. The controller retries automatically. A continuous workload may delay another turn. |
| Unsupported CUDA path | The worker has used an unsupported operation, or the Windows driver cannot confirm context completion. | Finish its work and stop that row. Check the app allocator settings. Standalone mode is an explicit choice on the next launch. |
| GPU, host commit or pinned RAM shortfall | Check the reported deficit, other processes, and the app's explicit cap or pin allowance. | Free resources, choose a workload with lower demand or reduce the pin allowance. Lowering a budget below the working set can cause an allocation failure. |
| Different video pixels | Check whether ComfyUI changes guidance batches as free VRAM fluctuates. This can happen during standalone sampling. | Keep graph, precision and seed fixed. Compare both modes with the same reserve. On the [tested 4090 Wan graph](experiments/10-wan-pixels.md), 6.5 GiB left too little margin under pressure. An 8.5 GiB reserve kept predictions paired in one standalone retest and moved more weights to RAM. |
| Slow response despite high priority | Check handoff duration and compare time until the app first asks for CUDA. | CPU work such as tokenization runs before the GPU sees the request. Priority applies once the request arrives. |
| A development run is waiting | Check for a running tray session, low free VRAM or a hot GPU. | Let the GPU cool. See the [maintainer checkpoint procedure](experiments/09-three-workers.md). |
| No CUDA connection | Verify the executable is the CUDA worker and look for a child process or an incompatible driver. | Use the hardware check on an idle GPU. The tray cannot retrofit a running process. |
| Unexpected exit during handoff | Preserve an allowlisted report. Check the exact package and driver. | Check that work is saved before stopping anything. Avoid repeatedly restarting while a worker is still present. Report a minimal example. |

Diagnostics saves a local JSON report under LocalAppData in VRAMShift/diagnostics. No prompts, command lines, API keys, URLs or application names are collected there. Application logs are separate and may contain private data.
