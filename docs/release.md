# Development and release checklist

Use the [compatibility matrix](../compatibility.json) to see the currently observed scope. Each result must identify the tested revision and platform. An unknown or missing result keeps its gate open.

## Build and reproduce

For the current desktop, follow the [alpha build and verification procedure](alpha.md) first. The following hardware instructions also cover historical controller fixtures. The original .NET tray is retained for regression testing.

1. Run `./check.sh` in Linux with the [pinned Lean toolchain](../lean-toolchain). Use `./packaging/native.sh` to produce the Linux archive, its checksum and the native Windows DLL. See [Linux instructions](linux.md).
2. On Windows, place the DLL and MinHook notice under `build` and run `./packaging/windows.ps1 -Revision <commit>` with Windows PowerShell. The build verifies pinned downloads, produces the native policy executable, tests the tray and runs the installer against a disposable directory. No tray installation is performed by the build.
3. For downloaded packages [verify the build before extraction](agents.md#check-a-package). For a local build compare the ZIP with its SHA-256 sidecar and extract it. Run `.\vramshiftctl.exe check` inside the extracted directory for the offline check. Use HardwareCheck.exe for a local GPU report. The Actions workflow retains development packages for seven days. Record the source commit, Actions run, SHA-256, manifest and test report together.
4. To install, open Setup.exe and choose Yes. For unattended use, wait for Setup.exe --install or Setup.exe --remove to exit and check for exit code zero. The versioned installation under LocalAppData gets its own **VRAMShift Unified Memory Preview** Start shortcut. Existing apps.xml is preserved. To roll back, close the preview and its workers, then run Setup from the older verified ZIP and choose Yes. To remove one build, run Setup from that build and choose No. Uninstall preserves app configuration and diagnostics. Keep the original ZIP.
5. Portable mode runs VRAMShift.exe inside the extracted package. It shares the user catalog. The active catalog is apps.v1.json, imported on first launch from apps.xml if present. First use on a clean account starts with an empty list. Keep the controller files together.

## Windows checks

Run **HardwareCheck.exe** first on an idle GPU. **StabilityCheck.exe** is a separate, opt-in 24-hour test. Start it only when you can leave the computer awake. It uses two workers with 8 MiB each, divided across the visible CUDA devices. It checks the same bytes after each handoff and records 721 rounds about two minutes apart. The Stop button ends the test. A stopped or missed interval leaves the duration gate open. Neither test uploads results.

Reports live in `%LOCALAPPDATA%\VRAMShift\diagnostics`. Review the `.progress.jsonl` file if interrupted. For a completed run, verify the revision, `passed`, at least 86,400 active seconds, 1,443 switches, 1,442 restores and 12,096,372,736 bytes checked. Check RSS and handle counts over time, including after warmup. An increasing trend needs investigation even if every comparison passed. The interval check detects pauses visible to the monotonic clock. Avoid sleep and hibernation.

For targeted tests, run the following on the **24 GiB / 128 GiB Windows test host** from an extracted kit. Set `$checkout` to the matching source directory. The CPU gate fixture simulates worker events and uses the packaged Rust broker with the real Lean executable. Run the model tests only on an idle card. The local application tests also need the model files and interpreter described in [Experiment 08](experiments/08-handoff-cost.md).

```powershell
& python -B "$checkout\packaging\gate_smoke.py" $PWD
& .\vramshiftctl.exe check --gpu --report "$env:TEMP\vramshift-hardware.json"
$python = "$env:VRAMSHIFT_COMFY_ROOT\.venv\Scripts\python.exe"
& $python -B "$checkout\experiment\row_smoke.py" --package $PWD
& $python -B "$checkout\experiment\tray_check.py" --package $PWD
```

Use `experiment/tray_check.py --package KIT --workload wan` for the video. Both real-render checks verify that the host receives a deadline alarm and then completion for the same job. Run `experiment/packaged_basalt.py --package KIT --alias unbound --require-restore --out windows-basalt-qwen.json` and repeat with `--alias deepseek --out windows-basalt-deepseek.json` using the test interpreter. The two Basalt tests use a disposable local credential and an isolated catalog. DeepSeek uses a 24 GiB test cache. The qualification option uses a 2 GiB tensor peer and reserves the available budget for each worker to exercise a physical restore in each direction. A smaller peer can leave all the model data resident. That run tests continuity but cannot satisfy the two-restore check.

The package build exercises inventory verification, both shortcut targets, rollback, removal of each target, and preservation of unrecognized files in a disposable directory. It uses the same payload in both slots. For two different **trusted** kits, use the [upgrade fixture](../packaging/UpgradeSmoke.cs). It executes each kit's installer methods with a temporary shortcut and profile. It does not exercise the Windows confirmation dialogs or create an account.

```powershell
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /warnaserror+ /platform:x64 /target:exe /out:build\UpgradeSmoke.exe packaging\UpgradeSmoke.cs
& .\build\UpgradeSmoke.exe $previousExtractedKit $newExtractedKit
```

### Local Windows package tested on 20 December 2026

The extracted preview at **95d7e1e** passed its file checks, [short paced run](../evidence/windows-paced-4090.json), all ten CUDA guard cases, eight failure cases, independent row stops, and the [131K real renderer test](../evidence/tray-131k-4090.json). An interrupted short timer run left an incomplete report as expected. The upgrade fixture passed between local builds 57fab71 and 95d7e1e. The **remote build** ran the automated checks independently. These hashes identify the local build only.

| Local artifact | SHA-256 |
|---|---|
| Windows ZIP | `14c6ad4a3337df20374389ae3fb0f922ac1fbbb99bfffaf9be7438727459054b` |
| Package manifest | `0e9d4e5599845333d945e266f6d2ec404952f332281b1ec8447114ebc705f3f5` |
| CUDA DLL | `243fe4bf4fc24a8d9b435ddece40b79427e1c9c2dfa91450a31970e5a745a42b` |

### Windows controller and transfer preview

[W4-Priority](../evidence/windows-recovery-4090.json) was activated on the development desktop after local checks. The corresponding local Windows ZIP has SHA-256 `7c5d39d6cae7f68e36a6871d2dbb74f5deb152de5b45c2417f09ffc82f004dd7`. The rollback fixture covered W3-Transfers → W4-Priority → W3-Transfers with a disposable shortcut and catalog. The [three-app trace](../evidence/three-way-4090.json) identifies the DLL and policy by SHA-256. The Windows package job is configured to exercise two distinct package manifests and the extracted controller on a fresh runner. The [clean-account check](../packaging/clean_windows.py) now exercises the installer dialogs, Start menu shortcut, headless setup, desktop connection and removal on the disposable Windows runner. An independent desktop installation remains useful.

Use [qualify.ps1](../packaging/qualify.ps1) only on a host provisioned for the development fixtures in [Experiment 09](experiments/09-three-workers.md). [activate.ps1](../packaging/activate.ps1) is the local maintainer's explicit upgrade command for an existing development shortcut and catalog. It checks inventory, refuses a live managed session, preserves the prior build and signals only the matching tray. Use Setup.exe for ordinary installs.

## Candidate review

See the [preview draft](preview.md), [current measurements](qualification.md) and [alpha checks](alpha.md). Before wider distribution, run `python tools/history_audit.py` from a complete clone. The scanner reports object IDs and categories. Review binary artifacts, commit identities, other refs, false positives and any outstanding findings separately. The [recorded scan](../evidence/alpha-9486f4e/history-audit.json) covers historical development history only.

The matrix uses the development harness and the candidate’s native DLL and Lean executable. It does not exercise the packaged Rust controller. Run the packaged hardware and real-app checks separately. Keep an in-progress matrix on its original build.

For the current Windows comparison use `packaging/qualify.ps1 -Stage $kit -Python $python -Action Matrix` on the provisioned host. The defaults use ten repetitions, an 8.5 GiB Wan reserve and pageable snapshot storage. Read the lab counters in CLI status. To pause, follow the [checkpoint procedure](experiments/09-three-workers.md). Pass `-Resume RUN_ID` with the same stage to reuse the frozen sources, settings and observations. A stopped or failed group remains incomplete. Run `python tools/matrix_report.py RUN_DIRECTORY` to inspect it without changing the trial.

### Mixed workload endurance

Use a provisioned Windows development host with a free 24 GiB GPU, 128 GiB RAM and room for the private test outputs. Keep external GPU jobs stopped. Run the three-job probe first to check an image, a video and a second image in the same processes. It uses the packaged controller with a 131K Glimmer server, a Qwen Image server and a Wan video server. Each renderer has its own settings and uses `--cache-none` so a repeated prompt goes through all sampler steps.

~~~powershell
./packaging/qualify.ps1 -Stage $kit -Python $python -Action MixedProbe
~~~

Keep the image row at its default reserve and the video row at 8.5 GiB. With a shared 8.5 GiB reserve on the Windows test host, ComfyUI offloaded part of Qwen while the standalone control loaded it fully. Their decoded image hashes differed. Keeping two independent server configurations restored the reference outputs without relaxing the check.

Inspect the printed worker log and its test directory. The [runner](../experiment/windows_soak.py) writes a line per completed job to `turns.jsonl` and a final `report.json`. For a separate day-long run, use `-Action MixedDay` on the same idle host. The runner freezes the harness, uses the lab lock and accepts the [stop marker](experiments/09-three-workers.md) between jobs. An interrupted duration test must start over.

The mixed test sends a request after sampler step 2. A step can finish while the LLM waits for the GPU. The report counts replies before step 3 separately from those where step 3 arrives before the first token and step 4 follows the reply. Both require the original job to resume. Two steps while waiting, progress during the reply or a missing restore fail the check. The separate latency benchmark and candidate launcher checks still require a reply before step 3.

The day test schedules 300 images and 100 videos over at least 86,400 seconds. It checks the original supervisor and all three worker identities, token digests, all decoded pixels and job continuity. Each job must restore at least 1 GiB for each of three transfers to answer, resume and follow up. It rejects missing event sequences and missed scheduling windows. Require a completed day, cleanup and at least 1,000 verified restores. Review per-process memory and handle counts after warmup, free disk, waits and retry counts before accepting a result. Output files intentionally consume disk over the run. Keep the raw traces private. The short probe, 320-trial comparison and paced hardware check answer separate questions.

## Opening the source and verifying the first public build

1. Review all published refs, commit identities, tracked media, notices, Actions logs and retained artifacts for private material. Complete the candidate review above. Check the default branch contains the reviewed code, license and setup guide. Changing visibility is a separate owner decision.
2. Run `python tools/public_settings.py` to inspect readiness. Once public, review [the rules](../.github/trusted-branches.json) and use `python tools/public_settings.py --apply` to enable private vulnerability reporting and protect both trusted branches against deletion, force pushes and untested updates. Existing rules are preserved. Confirm the reporting link in SECURITY.md. Submit a fresh reviewed change through a tested branch to `release/alpha-1` after the visibility change. Older private artifacts have no public attestation. Only pre-merge checks are required by the ruleset. Provenance runs on the resulting push.
3. Check the [workflow](../.github/workflows/check.yml). Only upstream pushes on `main` and `release/alpha-1` can enter the provenance job. It runs after the checks and builds, downloads the two portable archives and two installers without running them and compares their hashes. On public pushes it issues one [GitHub attestation](https://github.com/actions/attest) for all four files and verifies each against the signed bundle. Public signing records are permanent and public. A skipped signing step on a private run only demonstrates the checksum checks.
4. On both operating systems, use the [agent setup command](agents.md#check-a-package) on that release commit without the private option. Require `github_attestation_verified` to be true. Test that a changed archive and an incorrect source SHA both fail. For a manual test, use the following command on each original archive and again on a disposable altered copy. Replace ARCHIVE and FULL_SHA with the path and full commit.

~~~sh
gh attestation verify ARCHIVE --repo Syraxius/vramshift-unified-memory --signer-workflow Syraxius/vramshift-unified-memory/.github/workflows/check.yml --source-ref refs/heads/release/alpha-1 --source-digest FULL_SHA --predicate-type https://slsa.dev/provenance/v1 --deny-self-hosted-runners
~~~

Keep the original archive bytes and matching checksum for any longer-lived download. Repacking changes the digest. Record successful public retrieval and verification before promoting binaries. Confirm the hardware evidence names the actual tested build.

## Stage a GitHub prerelease

Use the trusted checkout for the exact tested commit. Replace FULL_SHA with its full SHA. These commands require Python 3.10+ and GitHub CLI. Use a new folder for each attempt.

- `python tools/stage_release.py ../preview --revision FULL_SHA --unattested-private` rehearses staging on the private repository. No upload or tag is possible in this mode.
- `python tools/stage_release.py ../review --revision FULL_SHA` retrieves the portable kits and standalone installers from one successful release branch push, verifies all four attestations and both portable inventories, and writes a local preview of the notes and a review report. Inspect both before creating a draft. Review changed components against the tested package digests. An older hardware run does not qualify a different build.
- After approval, `python tools/stage_release.py ../draft --revision FULL_SHA --draft` repeats verification and creates a **draft prerelease** for `v0.1.0-alpha.6`. The two portable kits, Windows installer, Linux DEB and their checksum files are attached. Check the returned URL, target and eight asset digests. The notes link directly to both installers under the version tag. A branch predating installer packaging needs a new build and qualification before staging. If an upload is interrupted, inspect the partial draft before retrying.
- Publication is manual. After publishing, repeat the [tagged setup](agents.md#check-a-package) on Windows and Linux. Keep the prerelease separate from stable releases. Review independent hardware results before updating [compatibility claims](../compatibility.json).

## Before assigning a beta tag

- [ ] Record dedicated 24 GiB and second 12 or 16 GiB hardware reports with a fitting pair in both orders and one deliberate capacity refusal. Check that the existing worker and its contents survive refusal.
- [ ] Review [paired results](experiments/08-handoff-cost.md) for the short and long workloads, including initial launch, 16K and long 131K context, cache reuse, image equality, token correctness, first-token latency and slowdown. Review full Basalt and video results separately before making support claims.
- [ ] Check known CUDA paths, cancellation during each transition, worker death and supervisor loss. Validate unsupported subprocess, graph capture, stream, pool, VMM and multi-context behavior under load. Preserve failure data.
- [ ] Run 24 hours and 1,000 or more switches with stable handle and memory observations. Review the actual traces. A successful stress fixture only establishes its recorded duration.
- [ ] Verify clean-account installation, upgrade, rollback, uninstallation, diagnostics and user profile preservation on supported hardware. Keep personal application templates optional.
- [ ] Record uncut end-to-end demonstrations. Seek five independent install reports across two capacities and track elapsed time and failures with consent. Seek an independent real-workload reproduction.
- [ ] Verify the private channel, notices, release manifest and package hashes. Do not replace an installed tray automatically. Confirm the Apache 2.0 notice, history review, signing and distribution decisions.

## Known failure boundaries

The supervisor can rebuild the Lean policy from acknowledged transitions. Starting with alpha.3, VRAMShift also [replaces a failed scheduler](recovery.md) while the supervisor retains the live workers and GPU assignments. Losing the supervisor, a worker or the driver can still cost unfinished work. A GPU group stays reserved when a restore cannot be confirmed. Foreign CUDA allocations and contexts still consume VRAM. The memory budget estimates available capacity and reserves headroom. Hardware isolation remains outside its scope.
