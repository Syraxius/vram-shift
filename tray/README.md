# VRAMShift Unified Memory desktop

Open **VRAMShift Unified Memory** from the installed shortcut, or run `VRAMShift.exe` on Windows or `VRAMShift` on Linux from the extracted kit. On Windows, click the tray icon to bring the window back. On Linux, use the indicator menu or start the launcher again. Closing the window hides it. **Quit launcher** exits the interface. A running session has its own controller.

![Glimmer running in llama.cpp, two ComfyUI workers parked in RAM and a saved Basalt entry, each with its own controls](../docs/media/desktop.png)

This example uses per-app memory readings from the [three-worker trial](../docs/experiments/09-three-workers.md) and sample system totals. A clean installation starts empty. All rows use the same editor and actions.

## Check GPU sharing

On a fresh profile, **Diagnostics** checks the installed files, Lean policy, driver and GPU headroom before you add apps. Leave the card idle with at least 1,500 MiB free. If another job is busy, wait for it to finish and click **Check GPU**. A successful check from your agent counts too.

![Diagnostics showing five passed steps and a summary of 11 switches and 72 MiB verified](../docs/media/diagnostics.png)

Three workers use 8 MiB of test data each, plus CUDA context memory. On Windows each worker reads back its original random bytes, then verifies them again after each of three restores. On Linux the test runs a GPU kernel in a managed arena and compares the restored results with a CPU reference. The check verifies 72 MiB across nine restores. Run a separate [real app test](../docs/agents.md#verify-a-real-handoff) to check model compatibility.

## Check compatibility

Open **Compatibility** to see the detected GPU, driver, free VRAM and available system RAM. The CUDA result is from Diagnostics. A pass verifies small worker transfers. Your models and plugins can have different requirements.

![Compatibility showing device memory, a hardware result and a handoff suggestion for two configured servers](../docs/media/compatibility.png)

This example uses a simulated catalog. The guidance follows the configured integrations, ports, priorities and Linux interruption setting. When a suitable pair exists, try your own small workflow and [verify the handoff](../docs/test-your-stack.md). The page never downloads weights or starts an app.

## Add your first app

1. Click **Add app**. Browse to the program that runs the CUDA work. For Python servers, choose the interpreter and put the script in **Arguments**.
2. Set the working folder and copy your normal arguments. Choose **High**, **Normal** or **Low**. The priority applies to shared GPU requests.
3. Choose the integration for your application. Server integrations read the port from the **Arguments** field. The optional address only controls **Open** or **Copy URL**.
4. Save and click **Start** in that row. Once the app is ready, point your usual client at its normal endpoint. Start another row on a different port.
5. Use **Stop** beside an app to end that instance. Edit settings at any time for the next launch. Stop the app before removing its entry.

| Status | Meaning |
| --- | --- |
| Stopped | This row has no live instance. |
| Port in use | Another process or row owns the configured port. Existing servers cannot join retroactively. |
| Starting | The controller is launching or checking the server. |
| Running or resident | The app is alive. The green dot identifies the active GPU owner. |
| Parked | The process is alive and GPU state is in host memory. Its next request may wait. |
| Waiting | An outstanding request needs a GPU turn. |
| Running independently | The row was explicitly launched in Standalone mode. Its memory use is outside the sharing policy. |

## Share VRAM or take turns

The footer shows **Sharing VRAM** when both apps can run together, **Waiting for a safe pause** while one yields, and **Taking turns** when priority decides which app runs next.

On one Windows GPU, VRAMShift considers a pair of shared llama.cpp or ComfyUI rows with explicit VRAM budgets. It allows an extra 2 GiB for each app’s workspace. On Linux, enter each app’s measured peak including workspace under **Memory, address and environment**. Measure at the largest context, resolution and batch size you plan to use. Unknown sizes keep the apps taking turns.

To keep a workload on its own, edit its row and select **Always take turns on this GPU**. Restart the affected row when idle. [Scheduling options and limits](../docs/cli.md#adaptive-scheduling-on-a-single-gpu)

If a supervisor exits unexpectedly, the launcher blocks new starts while its workers are still present. Save recoverable work, check the original job in ComfyUI and close remaining workers through their own controls. [Recovery steps](../docs/cli.md#recover-after-an-unexpected-exit)

## Restore memory

On Windows, open **Edit → Memory, address and environment**. Leave **GPU budget in MiB** at `0` for automatic sizing. **Automatically budget pinned RAM** lets the controller reserve host pages for faster transfers. Pinned pages reduce the RAM available to other programs. Leave this off until you have measured a handoff and checked free system memory. [See the restore benchmarks](../docs/experiments/07-restore-performance.md).

## Configuration and privacy

The Windows runtime reads the existing XML catalog on the first launch and creates a versioned JSON copy next to it. Linux uses the XDG configuration directory. The old XML stays intact for rollback. Changes to one format do not propagate to the other.

| Platform | Active catalog | Local logs |
| --- | --- | --- |
| Windows | %LOCALAPPDATA%\\VRAMShift\\apps.v1.json | %LOCALAPPDATA%\\VRAMShift\\logs |
| Linux | $XDG_CONFIG_HOME/vramshift/apps.v1.json, normally ~/.config/vramshift/apps.v1.json | The same vramshift directory |

Arguments and environment variables are stored as plain text. Use one NAME=value per line, with NAME=@file:/absolute/path for a value read at launch. Keep credentials out of arguments. **Diagnostics → Export diagnostics** writes a local summary without raw commands or application logs. Review it before sharing.

**Activity** lists recent GPU transfers. Existing installations keep using their original NVSwitchboard or nvsb directories so updates and rollbacks see the same apps and active sessions.

## Compatibility

- Windows uses a per-process CUDA tool for a limited single-context API set. Use **CUDA executable** for a direct worker or a server integration for readiness checks. Launching a wrapper that starts an unrelated GPU process can defeat tracking.
- **Basalt bridge** on Windows requires the compatible external server layout and launch script. The optional test profiles in [default-apps.json](default-apps.json) illustrate that layout. No engine, model or key is bundled. Cache resizing remains an isolated experiment.
- Linux uses native driver checkpointing for [tested loopback servers](../docs/linux.md). To let a higher-priority llama.cpp request pause a render, use [alpha.2 or a newer verified Linux build](../docs/linux.md#experimental-render-interruption) and enable the option in the shared ComfyUI row before launching. Otherwise switches wait for idle.
- Choose **Standalone** explicitly when you need an independent launch. A failure to enroll a shared worker will be reported.

Under **Memory, address and environment**, Windows supports a per-app GPU budget of 256 to 20480 MiB or 0 for automatic selection. New rows use pageable snapshot storage. Existing rows keep their saved choice. Enable automatic pinned memory in the editor to trade initial allocation time for potentially faster transfers. The allowance is bounded by current headroom, one eighth of physical RAM per app, and one quarter across reservations. To set an explicit per-app cap, use `VRAMSHIFT_PINNED_MIB=4096`. Existing profiles using `NVSB_PINNED_MIB` still work. Set only one of these names. A value of 0 disables pinned snapshot storage. The transfer engine also reserves 32 MiB of scratch space per worker.

## Development

The shared frontend is in [desktop](../desktop). The earlier .NET tray in this folder remains a development fixture and rollback reference. See the [build and hardware checks](../docs/release.md).
