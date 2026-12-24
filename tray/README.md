# VRAMShift Unified Memory desktop

Open **VRAMShift Unified Memory** from the installed shortcut, or run `VRAMShift.exe` on Windows or `VRAMShift` on Linux from the extracted kit. On Windows, click the tray icon to bring the window back. On Linux, use the indicator menu or start the launcher again. Closing the window hides it. **Quit launcher** exits the interface. A running session has its own controller.

## Automatic GPU sharing

**Source builds after alpha.4.** On first launch, [Diagnostics](#check-gpu-sharing) runs a GPU check. Once it passes, automatic sharing turns on by default. Start your CUDA programs from your usual editor, terminal or shortcuts. Restart existing apps to include them. There’s no saved app list to set up. After a successful check, reopening the tray always takes you to **Applications**. Processes appear when they use CUDA and disappear when they exit. **Activity** keeps the last 32 changes observed while the tray is open. The desktop shows process names, PIDs, current GPU turns and Windows tracked memory. You can close or quit the tray. The switch and optional rules persist.

![Automatic GPU sharing showing three CUDA processes and an optional priority rule](../docs/media/automatic.png)

This example uses per-app memory readings from the [three-worker trial](../docs/experiments/09-three-workers.md). Process names, IDs, turns and system totals show a sample session.

When two apps repeatedly fit together, both can show **Using GPU** without taking further turns. VRAMShift [checks their memory use](../docs/experiments/38-automatic.md#keeping-a-warm-pair-resident) during earlier handoffs. New allocations or another app can bring back exclusive scheduling.

- **Windows** uses the current user’s CUDA tool setting. Restart open editors and terminals to pick up the new environment. Sign out and back in if necessary. When a second app needs the GPU, VRAMShift can park supported allocations in RAM and restore them at the same virtual addresses. Higher priorities get longer turns. If a process uses unsupported memory or a host callback, it can stay resident until it exits.
- **Linux** supports [live switching](../docs/linux.md#automatic-sharing) on compatible x86-64 desktops. For desktop launches, sign out and back in once. [SSH and boot services](../docs/linux.md#ssh-and-boot-services) work without a graphical login. When another app needs the GPU, VRAMShift waits for a safe CUDA boundary, saves the current workload in RAM and restores it on its next CUDA call. **Stays resident** means a process cannot pause safely. Other apps may wait for it to close.
- **Exclusions and priorities** apply to future processes by executable name. Choose **Exclude next time** beside a live process or enter a name under **Exclusions and priorities**. For Python, use the interpreter name shown in the table. Excluding it covers every script that uses that name. Excluded apps manage their own memory and can compete with scheduled apps.
- **Turn off** to stop new registrations. VRAMShift remembers your choice across restarts and upgrades. Existing clients retain their state and finish under the original policy. Close them before running a GPU check or starting a separate catalog session. Disable before upgrading or removing this kit. Sign out to clear inherited settings in older launchers.

Use a trusted kit in a stable location. This optional mode sets `CUDA_INJECTION64_PATH` for the current user. It applies at initialization of compatible 64-bit CUDA processes. Windows skips elevated processes and requires one visible GPU for swapping. Linux skips privileged processes and existing preload environments. Keep profilers, multi-GPU groups, services, isolated containers and applications with custom CUDA loaders in separate environments. The driver and unrelated allocations still consume memory. Leave physical RAM available for snapshots.

[JSON commands for agents](../docs/cli.md) · [Live test and policy checks](../docs/verification.md#automatic-startup-checks)

## Check GPU sharing

Leave the GPU idle with at least 1,500 MiB free. **Diagnostics** checks the installed files, Lean policy, driver and GPU headroom. The other tabs stay locked until all five steps pass. If a check fails or is interrupted, resolve the reported issue and choose **Retry check**. You can export a local report from Diagnostics. A successful `vramshiftctl check-gpu` from your agent counts too. Changing the build, GPU or driver requires a fresh check.

![Diagnostics showing five passed steps and a summary of 11 switches and 72 MiB verified](../docs/media/automatic-check.png)

Three workers use 8 MiB of test data each, plus CUDA context memory. On Windows each worker reads back its original random bytes, then verifies them again after each of three restores. On Linux the test runs a GPU kernel in a managed arena and compares the restored results with a CPU reference. The check verifies 72 MiB across nine restores. Run a separate [real app test](../docs/agents.md#verify-a-real-handoff) to check model compatibility.

## Check compatibility

Open **Diagnostics** for the GPU, driver, live utilization, free VRAM per card and available system RAM. These readings update independently of the last check. A pass verifies small worker transfers. Your models and plugins can have different requirements. In the alpha.4 downloads, the hardware readings appear on **Compatibility**.

Applications shows CUDA processes as they join. If an app is missing, verify the executable name, exclusions and the launcher's environment. Confirm the engine is actually using CUDA. A CPU fallback will not register.

## Published alpha.4 launcher

The following instructions apply to the older desktop in the alpha.4 downloads. The newer dashboard above replaces the manual list. Existing entries are preserved for [CLI use](../docs/cli.md).

![The alpha.4 launcher with three active workers and a saved entry](../docs/media/desktop.png)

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
