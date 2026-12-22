# Recover a local AI workflow

These controls are available in [alpha.3](install.md) and later builds. Run `vramshiftctl --help` to check for `resume` before relying on the checkpoint command.

If the tray closes during a render, reopen it and look at **Activity**. For a script, read `vramshiftctl status`. Match the saved row ID, instance ID and application job ID before taking action. A server that reconnects with the same port can be a different process.

## What happens during a fault

| What happened | What VRAMShift does | What to do |
| --- | --- | --- |
| The scheduler exits or stops responding | The session supervisor reconnects a scheduler on a new private channel. The supervisor keeps the GPU assignments, snapshots and managed app guardians. A fresh scheduler sees the current inventory before making a selection. | Let the running job continue. Check that its instance ID is unchanged. |
| A command is incomplete or its reply cannot be written | The supervisor ignores malformed input and keeps workers running. A completed command has a receipt in the session state. The CLI checks it if the reply is lost. | If the outcome is still unknown, refresh status before deciding what to do. |
| The app is busy or memory is tight | The current owner can keep working until a safe handoff. A Windows mapping failure with a confirmed rollback leaves the snapshot parked for a later attempt. | Wait for progress. Check system RAM or the backing drive if the wait persists. |
| A completed copy has a verification mismatch | For eligible Windows restores and Linux streaming checkpoints, VRAMShift retries the affected data once from a retained source and compares the readback. An eligible Windows GPU scan also has to pass again. | A recovered event means the original process continued. No prompt needs to be sent again. |
| A transfer remains unverified | Windows can retire the affected worker. Linux reserves the group while a restore is uncertain. A confirmed rollback to the parked state can allow another attempt. | Check the affected app and its saved outputs. Do not force another GPU grant. |
| A process exits, the session supervisor dies or the driver resets | A process can lose unfinished work. If the supervisor disappears, the next status check looks for surviving workers and blocks a new session while they remain. | Inspect the original job and any saved files. Follow [recovery after an unexpected exit](cli.md#recover-after-an-unexpected-exit). |

## What agents should watch

- Save the `instance_id` from Start and the job ID returned by the app. For ComfyUI use [watch](local-agent.md#wait-for-a-job-or-an-alarm). A timeout or an `unconfirmed` event leaves the result unknown. Inspect history and outputs before considering a new submission.
- `scheduler.ready`, `generation` and `restarts` describe the scheduling process. Managed rows expose `guardian_pid` for diagnostics. Use instance IDs for control.
- `recovery.active` is keyed by service or `app:<row ID>`. When absent there is no reported active fault. A phase of `waiting` or `recovering` calls for observation. An `intervention` calls for inspection. Check `recovery.blocked` before launching after a lost session.
- `recovery.events` holds the last 32 changes, newest last. Deduplicate by `sequence` within the profile. The journal survives normal idle shutdown. It records codes and scopes, leaving prompts, paths and command arguments out. `recovered` clears that scope. A `restarted` event means a new process was launched and says nothing about the previous job.

## Resume an app checkpoint

A paused GPU worker normally resumes in its original process. Use this separate command only when a stopped application can continue from a file it saved itself. The file format and the decision to continue belong to the application.

1. Use a trusted application or wrapper that reads `VRAMSHIFT_RESUME_FILE` and verifies `VRAMSHIFT_RESUME_SHA256` on the bytes it consumes before loading anything. It must reject an invalid or incompatible checkpoint. Enable `VRAMSHIFT_ACCEPT_CHECKPOINT=1` in that row's environment. Ordinary starts omit both resume variables.
2. Confirm the earlier job is no longer running and that the user wants to continue it. Read the current revision, check `accepts_checkpoint`, and obtain the expected SHA-256 from a trusted record of the save.
3. Run the command once with an absolute path to a regular file. On Windows use `vramshiftctl.exe`.

```text
vramshiftctl resume ID --revision REV --checkpoint FILE --sha256 HASH
```

The CLI checks the digest before launch. The controller passes the path and digest to that child only. The executable, arguments and saved settings stay unchanged. Verify progress through the application's own interface using its new instance ID. A successful launch alone cannot confirm that a third-party app loaded the file.

VRAMShift does not generate application checkpoints or automatically replay prompts. This command does not reconstruct a lost CUDA context.

## How to check the behavior

On Windows, the [RTX 4090 hardware run](../evidence/windows-scheduler-recovery-4090.json) used three workers with 8 MiB of random data each. We terminated the scheduler twice while two workers were parked. After each replacement, every worker read its original allocation back through CUDA. All six byte comparisons passed with the original instance IDs. This exercises scheduler recovery independently of any model or application checkpoint.

To repeat it on an idle Windows machine with one NVIDIA GPU, use a source-built portable kit in place of `KIT` and an unused path for the report. The [test](../packaging/windows_recovery_gpu.py) creates an isolated profile, runs the GPU diagnostic, starts its own workers and terminates only its private scheduling processes.

```powershell
python packaging/windows_recovery_gpu.py KIT --gpu --report recovery-result.json
```

The [two-process test](../packaging/recovery_smoke.py) damages the command channel, kills a scheduler and verifies checkpoint continuation. The [Windows fixture](../packaging/gate_smoke.py) tests pressure rollback, stale acknowledgements and sibling isolation. The [Linux fixture](../packaging/linux_resume_smoke.py) corrupts transfers and checks that persistent mismatches keep the GPU reserved across scheduler replacement. Both use simulated GPU interfaces. The [Lean model](../VRAMShift/Recovery.lean) covers the decision rules under [explicit assumptions](verification.md#what-lean-verifies). The separate [hardware check](../tray/README.md#check-gpu-sharing) exercises real transfers on an idle NVIDIA GPU.
