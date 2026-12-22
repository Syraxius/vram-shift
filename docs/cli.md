# Control VRAMShift Unified Memory without the tray

`vramshiftctl` is a local command-line interface for agents and scripts. It uses the desktop's catalog and controller. Changes appear in the launcher and the launcher can stay closed. App requests still go to the apps themselves.

## Find the command

Use a [verified kit](agents.md#check-a-package) as the same user who runs your AI apps. No service port, desktop automation, API key or administrator access is needed for the CLI.

| Platform | In the extracted kit | After per-user installation |
| --- | --- | --- |
| Windows | `.\vramshiftctl.exe status` | In the folder that contains `VRAMShift.exe` |
| Linux | `./vramshiftctl status` | `${XDG_DATA_HOME:-$HOME/.local/share}/vramshift/current/vramshiftctl` |

The [Rust controller](../runtime) runs without a Python installation. Each app still needs its own dependencies. For catalog development, run `cargo run --locked --manifest-path runtime/Cargo.toml -- status`. Use the complete kit for launches. Check `--help` for available commands.

Upgrades from older Linux packages can use the original nvsb directory. The tray and CLI share one check result per profile. Inspect the `gpu_check` object in status. A null result means no matching record for this package, GPU and driver. While running, wait for completion. On failure or interruption, resolve the cause before retrying. Run a new check for fresh measurements.

## Commands

Run these after the executable above. Each operation returns one JSON object on stdout. Check the exit code before reading `result`. A failed operation returns a nonzero exit code and `error`. Help text is for humans. Files contain UTF-8 JSON. Use `-` in place of FILE to supply JSON through stdin.

| Command | Effect |
| --- | --- |
| `status` | List IDs, names, priorities, configured ports, device readings, live instances and recent transfers. |
| `get ID` | Read one row and the current catalog revision. |
| `get ID --output NEW_FILE` | Also save a complete reusable definition without its ID. This file can contain private paths, arguments and environment settings. Use a private directory. Existing files are never overwritten. |
| `add FILE --revision REV` | Add one definition. Identical settings with the same name reuse that row. A name collision with different settings fails. |
| `preview FILE` | Preview a JSON array of additions, reuse and port conflicts. |
| `apply FILE --preview HASH` | Apply that exact batch in one write if the catalog is unchanged. |
| `update ID FILE --revision REV` | Change only supplied fields, preserving the ID and omitted settings. Changes take effect on the next launch. |
| `remove ID --revision REV` | Remove a stopped entry. Executables, models and outputs remain on disk. |
| `watch ID --instance INSTANCE --prompt PROMPT_ID --timeout SECONDS` | Return a [single job event](local-agent.md#wait-for-a-job-or-an-alarm) to the agent host. |
| `check` | Verify the local manifest, native library and Lean policy recovery offline. Append `--gpu --report NEW_FILE` to include the CUDA test and save its report. |
| `check-gpu` | Run the [three-worker check](../tray/README.md#check-gpu-sharing) on an idle GPU. Expect status passed, completed 5, workers 3 and 75,497,472 verified bytes. |
| `export-diagnostics` | Save local counters and the GPU check summary. Returns a local path. Review before sharing. |
| `start ID --revision REV` | Launch one row. Returns `pid`, `instance_id` and the legacy private `token`. |
| `resume ID --revision REV --checkpoint FILE --sha256 HASH` | Start a stopped [checkpoint-aware app](recovery.md#resume-an-app-checkpoint) with a verified file. Available from alpha.3. |
| `stop ID --instance INSTANCE` | Stop the observed instance only. A replacement process invalidates the old ID. The original `--token TOKEN` form remains supported. |

**REV** is the catalog revision returned by `status` or `get`. Read it again after writes. If it changes unexpectedly, compare the new row with the intended change before retrying. The **instance ID** identifies a particular launch. A stale stop must never be retried against a new instance without checking intent. A busy refusal means leave the app running.

On native Linux with [alpha.2](install.md) or a newer verified build, set `{"LinuxPreempt":"true"}` on the shared ComfyUI row to enable interruption at its next launch. See [scope and rollback](linux.md#experimental-render-interruption). Status reports `linux_preempt` for the catalog setting and `resume_pending` for an interrupted live job. Leave a pending render running.

On a shared Windows row, `VRAMSHIFT_PINNED_MIB` sets a host snapshot cap in MiB. Use `0` for pageable storage or `auto` for a headroom-based limit. An explicit numeric cap must fit the app’s GPU budget. The legacy spelling `NVSB_PINNED_MIB` is accepted. Supplying both is an error.

### Adaptive scheduling on a single GPU

Windows automatically considers standard shared llama.cpp and ComfyUI rows with explicit GPU budgets. It reserves an extra 2 GiB per row for workspace before the Lean headroom check. The budget covers tracked allocations. It cannot limit every allocation inside a third-party app. Unknown budgets, custom transfers, host extensions and multi-card groups skip automatic pairing. Set `Exclusive` to `"true"` for predictable turns, including for profiles with measured peaks. Use `"false"` to clear that preference. The CLI returns `admission_mib` on a running row and the desktop shows the current mode.

**Measured peaks.** On Linux enter a measured peak under **Memory, address and environment**. On either platform the explicit option below overrides the budget estimate. Measure each workload's peak first, including startup, its largest inputs and scratch space. Add `VRAMSHIFT_WORKING_SET_MIB=<peak>` on its own line in each stopped shared row's `Variables`. Replace `<peak>` with an integer from 256 to 20480. On Windows, match the row's explicit `BudgetMiB`. Preserve other settings. The first two eligible workers can run concurrently. When space is tight, normal priority scheduling applies. Check `result.adaptive.mode` in the `status` reply and the per-row `owner` flags. The mode can be `concurrent`, `draining` while waiting for a safe point, or `exclusive`. `low_samples` counts consecutive low readings and reaches 2 immediately in an emergency. Remove the variable and restart the affected workers to restore automatic scheduling. [Capacity rules, tradeoffs and tests](experiments/20-adaptive.md)

On a standalone Linux test row, [try managed allocation](linux.md#experimental-managed-allocation-for-standalone-apps) with `VRAMSHIFT_ALLOCATOR=managed`. This setting cannot be combined with shared checkpointing.

For the [native Linux managed-memory pilot](linux.md#cuda-unified-memory-for-llamacpp), add `VRAMSHIFT_CHECKPOINT=managed` to `Variables` on a stopped shared llama.cpp row. Preserve the other lines. Check `managed_memory` on the running instance. On events with this flag, `Saved` means a confirmed lock and `Restored` means an unlock. These times measure the handoff. CUDA can move pages later. Use the `sequence` field to follow the sliding event window within one session. A gap requires a new observation.

## Recover after an unexpected exit

Starting with alpha.3, VRAMShift exposes [recovery events](recovery.md#what-agents-should-watch) in `status` and **Activity**. The scheduler can restart independently while the supervisor keeps the current workers. If the same job is still running, continue watching its original identifiers.

If the tray closes, reopen it and inspect `status` before relaunching anything. The supervisor can keep serving requests independently. If the supervisor itself exits with active rows, the next `status` reports `recovery.affected`, `recovery.live_pids` and `recovery.blocked`. The launcher compares process lifetimes when available. It refuses a fresh session while an earlier worker is still present. Inspect the processes and save any recoverable work. Close them through their own controls. Never kill a process solely by its recorded PID.

After a driver failure, check ComfyUI history and output files for the original prompt ID. When idle, run Diagnostics again. Once `blocked` clears, use a fresh revision to start each required row and verify a new instance ID. Old Stop requests are invalid. VRAMShift never resubmits the prompt. Restart only missing work with the user's approval. GPU memory and unfinished work can be lost on driver or supervisor failure.

## Choose GPUs for an app

On multi-card systems, read `result.device.cards` from `status`. Each entry contains a full physical `uuid`, model, driver and independent memory readings. Top-level device readings still refer to the first inventory entry. Use the ordered UUIDs for a row's `CUDA_VISIBLE_DEVICES` setting in `Variables`. Preserve unrelated environment lines. Omit this setting to preserve the CUDA device order and reserve all visible devices. A live managed row reports `gpu_uuids` in CUDA order. Multiple rows can have `owner: true` when their sets are disjoint.

See [GPU groups](gpu-groups.md) for examples, priority behavior and test scope. The single-card results in this guide remain the hardware baseline.

## Example with an existing app

Run from a prepared kit in a POSIX shell with `jq`. Replace `APP_ID` with a stopped row from `./vramshiftctl status`. This example raises its priority for the next launch. Use the application's regular client to issue work.

```sh
set -eu
id=APP_ID
before=$(./vramshiftctl get "$id")
rev=$(printf '%s' "$before" | jq -er .result.revision)
printf '%s' '{"Rank":"3"}' | ./vramshiftctl update "$id" - --revision "$rev"
rev=$(./vramshiftctl get "$id" | jq -er .result.revision)
started=$(./vramshiftctl start "$id" --revision "$rev")
instance=$(printf '%s' "$started" | jq -er .result.instance_id)
./vramshiftctl get "$id"
# Once this instance has finished its work
./vramshiftctl stop "$id" --instance "$instance"
```

For PowerShell, this example reads an existing row and stops just that launch after it finishes. Set `$appId` to the intended row ID and keep the observed ID until cleanup.

```powershell
$row = .\vramshiftctl.exe get $appId | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Cannot read app' }
$instance = $row.result.row.instance_id
if (-not $instance) { throw 'No running instance' }
.\vramshiftctl.exe stop $appId --instance $instance
if ($LASTEXITCODE -ne 0) { throw 'Stop refused. Check status.' }
```

## Definitions and telemetry

See the [sample llama.cpp and ComfyUI definitions](agents.md#add-apps-from-a-file). Use a single object for `add`, an array for `preview` and `apply`, or a partial object for `update`. All definition values are strings. For example, `{"Name":"Image worker","Rank":"2"}` changes only the name and priority.

| Fields | Meaning |
| --- | --- |
| `Name`, `File`, `Folder` | Display name, absolute executable path and absolute working directory. Required on creation. |
| `Adapter`, `Arguments` | `llama`, `comfy`, `basalt` or experimental Windows `cuda`. Use one explicit `--port` for a shared server. |
| `Rank` | `3` high, `2` normal, `1` low. |
| `BudgetMiB`, `AutoPin` | `0` for automatic sizing or `256` through `20480`. Automatic pinning is opt-in. |
| `Variables` | Newline-separated `KEY=value` entries. Use `@file:ABSOLUTE_PATH` for supported private values. |
| `Url`, `CopyUrl` | Desktop shortcut and copy behavior. The URL does not reserve a port. |
| `LinuxPreempt` | Optional on shared Linux ComfyUI. Defaults to `false`. See [experimental interruption](linux.md#experimental-render-interruption). |
| `Standalone` | Defaults to `false`. Setting it to `true` explicitly opts out of sharing. |

`status` and `get` omit command lines, environment values and raw tokens. `shared` describes configuration. `owner` and `instance_id` describe the running process. Check `tracked_mib` and `parked_mib` where available. A missing reading is unknown. Device memory is in MiB. Transfers are recent history, so compare against the pre-test snapshot and check the same process IDs and job IDs. [Verify a real handoff](agents.md#verify-a-real-handoff) before counting a setup as working.

## Windows transfer counters

For shared rows, `status` shows how much optional backing is still in VRAM (`kept_bytes`), how much survived the last return (`last_kept_bytes`), and cumulative totals for host data prepared in advance (`prepared_bytes`) and protected or fingerprint-matched bytes skipped during saves (`reused_bytes`). Older runtimes and other platforms can return null or omit these fields. An app can be parked with zero bytes moved when its peer fits alongside it. Use instance IDs and the job result to confirm continuity. See [transfer behavior and limits](experiments/14-adaptive.md).

### Windows host extension

Experimental Windows source builds can give one shared CUDA app a larger allocation budget on **one GPU**. For a stopped row, open **Edit → Memory, address and environment**. Choose the device budget separately. Add the following lines to the environment, preserving other settings.

```text
VRAMSHIFT_TRANSFER=remote
VRAMSHIFT_HOST_MIB=4096
```

With a device budget of 16384 MiB this exposes a 20480 MiB budget through intercepted `cuMemGetInfo`. The physical GPU size reported through other APIs stays unchanged. The extension accepts an even number from 2 to 16384 MiB. It reserves headroom for locked system RAM in the scheduler and allocates it on demand. The controller checks available RAM and commit before launch. It also accounts for the regular snapshots and transfer buffers. Keep room for other applications.

A supported private `cuMemAlloc` request can span VRAM and RAM or use RAM alone. The RAM portion stays in place until freed. The device portion can be parked and restored at the original address. A preference for device-only scratch space can move the split earlier. Apps that require their own device handles, device-only pointer attributes, exported buffers, graph capture or async pools can still fail. Repeated access to RAM can be slow. Check the [tested scope](experiments/23-windows-extension.md) before using a new workload.

Using only `VRAMSHIFT_TRANSFER=remote` enables adaptive placement without increasing the reported total. It uses up to 256 MiB of the worker's pinned snapshot allowance for eligible blocks. Only two consecutive low-use turns with observable access qualify. An opaque kernel makes the next placement conservative. The permanent host extension and these adaptive blocks have separate budgets. Use this mode separately from other transfer options or file backing.

The CLI exposes `host_budget_mib` and the latest sampled `host_used_bytes` on a running row. Transfer events report `remote_bytes` for adaptive remaps. Agents should preview the row update, launch a disposable workload and compare its actual output, latency and peak RAM with a control. To revert, stop the row, remove the added lines, restore the previous device budget and start it again.

### Optional Windows transfers

In a stopped shared row, choose **Edit → Memory, address and environment → Environment variables**. Add one line, keeping existing entries. Agents can append the same line to the row's `Variables` field through the usual preview and apply flow. Restart that row to apply the change. Remove the line and relaunch to return to the original settings.

```text
VRAMSHIFT_TRANSFER=zero,split,overlap,stream
```

This example keeps byte-for-byte verification. Adaptive transfers on one Windows GPU now use paired 2 MiB staging slots by default within the same 32 MiB staging budget. Overlapping release remains optional. The setting is per row. Use `overlap` on both participants. The default without a line remains the [adaptive path](experiments/14-adaptive.md). Use comma-separated literal names without spaces. Unknown and duplicate options are rejected.

| Option | Operation | Assurance |
| --- | --- | --- |
| `inspect` | Compare each saved 2 MiB chunk with its previous RAM copy and count complete zero chunks. | Exact. Use separately from `zero`, `delta` and `gpu-check`. |
| `zero` | Scan every byte on the GPU and reconstruct entirely zero chunks locally. | Exact reduction and full readback with default verification. |
| `split` | Back large worker-owned reservations with independently movable 64 MiB mappings. | Same client base address. Application-owned CUDA VMM handles stay whole. |
| `stream` | Pipeline saves and restores with two slots per lane. With `overlap` and `stream` on both rows, large saves can release space in 512 MiB windows. | Exact unless you add `gpu-check` or `delta`. The [measured comparison](experiments/17-stream.md) includes both settings. |
| `overlap` | Start restoring the next worker into space already released, while the outgoing worker finishes saving. | Both submission gates remain closed during the transfer. |
| `delta` | Skip saves of chunks with matching GPU fingerprints and a valid prior backup. | **Probabilistic reuse.** A collision could reuse stale data even with full readback. |
| `gpu-check` | Compare device fingerprints after upload for tagged blocks. | **Probabilistic verification.** A collision could hide a restore error. |

Keep `delta` and `gpu-check` off for work that requires exact checks. You can select either independently. Both use the **same** fingerprint, so a missed change on save can also pass the restore check.

The [strengthened GPU scan](experiments/18-word-check.md) detects any one or two changed 32-bit words within a 64 KiB region, assuming correct reads and stable metadata. Larger changes can still match. This protects against accidental changes and provides no authentication. The [original transfer comparison](experiments/15-tiles.md) used the previous checks.

In the `transfers` history returned by `status`, `logical_bytes` is the logical snapshot size after retention and `bytes` is the primary copy payload. A zero-payload event can still represent a complete handoff. For a payload estimate, add `bytes` across both event types and `readback_bytes` on restores. Exclude the initial park for an interruption-only comparison. Metadata and driver traffic are outside these counters.

- Saves report `compared_bytes`, `unchanged_bytes`, `zero_bytes`, `fill_bytes` and `delta_bytes`. A zero chunk can also be unchanged. Only `fill_bytes` and `delta_bytes` are disjoint savings. Inspection uses exact comparisons. GPU scans count fingerprint matches on comparable chunks.
- Restores report `fill_bytes`, `gpu_checked_bytes`, `readback_bytes` and `preloaded_bytes`. The last is the logical prefix completed before the ordinary restore command. Its duration can overlap the preceding save. It does not measure simultaneous PCIe utilization.

### Optional Windows file backing

Set one source file per stopped, shared Windows row in **Edit → Memory, address and environment → Environment variables**. For example, if the correct model is already on a local fixed drive, use its absolute path and a free physical memory threshold in MiB.

```text
VRAMSHIFT_BACKING_FILE=D:\Models\model.gguf
VRAMSHIFT_BACKING_FREE_MIB=8192
```

Only the file line is required. The default threshold is 8,192 MiB. Remove both lines and relaunch to disable. No directories are searched. The worker never writes a swap file. Use a trusted local model you can leave untouched for the session. Once opened for backing, the file stays locked against normal writes, deletion and renaming until the worker exits.

Below the threshold, the worker looks for exact matches in unpinned snapshot memory. It decommits only full 2 MiB tiles it can recover from the locked source. Changed data stays in RAM. The check runs at a save and can also run during an idle period while parked. A source that cannot be locked, indexed or matched yields no savings. File opening, indexing, matching and reading can make a handoff slower. Leave this disabled when RAM is plentiful.

With `stream`, the worker can search the locked file in the background once the GPU mappings are released. It cancels and joins the search before restoring. A restore from file skips early preloading. Under critical RAM pressure, matching can still block the handoff. On Linux, use the [separate checkpoint settings](linux.md#experimental-streaming-storage).

Check `file_backed_bytes` on a parked row and `file_bytes` on the individual transfer events. These count snapshot bytes backed by the original file. Windows can cache file data in RAM. Actual available physical memory can change by a different amount. The controller still budgets for a complete writable snapshot before it starts an app. Keep automatic pinning off to maximize eligibility. Use `inspect` separately. See [the hardware test and limits](experiments/16-file-backing.md).
