# Control VRAMShift without the tray

`vramshiftctl` is a local command-line interface for agents and scripts. It uses the desktop's catalog and controller. Changes appear in the launcher and the launcher can stay closed. App requests still go to the apps themselves.

## Find the command

Use a [verified kit](agents.md#check-a-package) as the same user who runs your AI apps. No service port, desktop automation, API key or administrator access is needed for the CLI.

| Platform | In the extracted kit | After per-user installation |
| --- | --- | --- |
| Windows | `.\vramshiftctl.exe status` | Beside the target of the VRAMShift Start menu shortcut |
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
| `stop ID --instance INSTANCE` | Stop the observed instance only. A replacement process invalidates the old ID. The original `--token TOKEN` form remains supported. |

**REV** is the catalog revision returned by `status` or `get`. Read it again after writes. If it changes unexpectedly, compare the new row with the intended change before retrying. The **instance ID** identifies a particular launch. A stale stop must never be retried against a new instance without checking intent. A busy refusal means leave the app running.

Linux builds from `main` accept the optional `LinuxPreempt` field on shared ComfyUI rows. See [scope and rollback](linux.md#experimental-render-interruption). Status reports `linux_preempt` for the catalog setting and `resume_pending` for an interrupted live job. Leave a pending render running.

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
