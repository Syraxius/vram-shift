# Alpha qualification

[**v0.1.0-alpha.6**](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.6) is an experimental prerelease. See [installation and verification](install.md) and [the checklist](release.md) for outstanding qualification. The project uses [Apache 2.0](../LICENSE). [Agent setup](agents.md) uses the same controller as the desktop.

## Validation status

Alpha.6 adds [partial parking and longer turns for returning Windows workloads](experiments/55-return-window.md). See the [Windows upgrade checks](qualification.md#tested-configurations) and [ten paired app tests](experiments/55-return-window.md#alpha6-source-build). The [alpha.5 checks](experiments/54-alpha5.md#installation-and-recovery) cover the previous release and recovery tests.

The packaged [Rust controller](../runtime) passed [local GPU and agent event tests](qualification.md#agent-wake-up-tests-with-rust) on both platforms. Earlier results cover the versions named in each report. Use the [release checklist](release.md) with the exact candidate archive and keep simulated handoffs separate from CUDA results.

The [earlier comparison](qualification.md) covers local Windows and Linux kits built from **9486f4e**. The original private workflow also completed. Its separately built artifacts passed checksum, inventory, controller and WebView startup checks. The local hardware runs identify their own manifests. Keep these separate when reproducing results.

The [public build procedure](release.md#opening-the-source-and-verifying-the-first-public-build) requires GitHub attestations for the Windows ZIP and Linux tarball plus the [native installers](install.md). Private CI checks the same archive digests and skips issuance. [Agent setup](agents.md#check-a-package) checks provenance before extraction.

The Windows kit supports optional Authenticode signing via the build parameters `-SigningThumbprint` and `-TimestampUrl` with SignTool available. Signing happens before hashing the desktop, workers and DLL. The installer is signed after embedding the manifest digest. The builder verifies signatures and fails on a signing or timestamp verification error. Current private builds are unsigned. The signing path still needs a certificate-backed test.

## Reproduce the desktop

Use Node 22, npm, Rust 1.91 or newer with Cargo and the [pinned Lean version](../lean-toolchain). Linux needs a C compiler, GTK 3, WebKitGTK 4.1, Ayatana AppIndicator, librsvg, pkg-config, dpkg-dev, OpenSSL development files and system Python with psutil. The Windows desktop needs WebView2. The Windows build uses PowerShell, .NET Framework, Python 3.10+ on PATH and the Lean download pinned in the [build script](../packaging/windows.ps1). Python is used for building, packaging and tests. The installed [Rust controller](../runtime) does not need an interpreter.

Run these from a clean Linux checkout to exercise the UI and build the portable runtime.

~~~sh
./check.sh
./packaging/desktop.sh
(cd desktop && npx playwright install chromium --only-shell && npm test)
./packaging/native.sh
(cd build && sha256sum -c vramshift-linux-x64.tar.gz.sha256 vramshift-linux-amd64.deb.sha256)
~~~

To recreate the launcher example after the desktop build, run `VRAMSHIFT_DOC_SCREENSHOT="$PWD/../build/desktop.png" npm test -- launcher-example` from `desktop` in Linux. This renders the actual interface with per-app memory readings from the [three-worker trace](../evidence/three-way-4090.json), sample system totals and a stopped Basalt entry. It leaves the installed app list alone.

The Linux build also packages the tested tree into a DEB. It compares the extracted files and runs the installed CLI offline without a system install. To refresh the compatibility example, set `VRAMSHIFT_COMPAT_SCREENSHOT` to an absolute PNG path for `npm test -- desktop.spec.ts`.

On Windows run the following from the checkout with the native DLL and MinHook notice from the matching Linux build in build/. The default Rust target on the Windows runner is MSVC.

~~~powershell
Push-Location desktop
npm ci
npm run build
cargo build --locked --release --features tauri/custom-protocol --manifest-path src-tauri/Cargo.toml
Pop-Location
./packaging/windows.ps1 -Revision (git rev-parse HEAD)
~~~

The Windows build produces `VRAMShift-Setup-x64.exe` alongside the ZIP. Run the installer with `--test` for an isolated install, shortcut, rollback and removal check. This mode does not change the installed app.

The locally tested Windows preview was cross-compiled with the Rust GNU Windows target and MinGW. When cross-compiling, generate desktop-notices.json beside the executable using packaging/notices.py with the matching Rust target and build `runtime/Cargo.toml` with the same target, then pass the paths with `-DesktopExe` and `-ControllerExe`. Keep WebView2Loader.dll next to the GNU executable. Recheck the native runner separately.

## Historical local preview record

| Kit from **43ed770** | SHA-256 |
| --- | --- |
| nvsb-windows-x64.zip | aa9b0bbeeef3c21ea82455feb60356ca81df663bb16e118f11d6acf2f3d856df |
| nvsb-linux-x64.tar.gz | 0a2a53e1054ca15e66d2d3a3e7432d7b5eaad48e10dbc1a215d081c6a294e995 |

These digests are for local packages. CI has its own manifests. Content verification includes the staged files and outer checksum. Both the archive and sidecar must come from a trusted source. The desktop dependency inventory includes declared licenses and available top-level notices. Those historical builds lacked six top-level license texts. New kits bundle the missing texts from pinned upstream sources and reject incomplete inventories. The historical hashes above refer to the earlier NVSwitchboard packages.

The Windows desktop passed a WebView2 startup check with an isolated copy of the five-entry XML catalog. Each original field matched the JSON copy. The installed controller also launched two disposable standalone processes, refused a mismatched Stop token and stopped the selected instance independently. A disposable installation switched from the previous W4 kit, rolled back and uninstalled. The live launcher then switched versions with the original XML and current JSON preserved. The Linux desktop passed a WebKit launch under Xvfb, including on the native laptop, plus installation, version switching, rollback and unlink in a temporary data directory. A logged-in Linux indicator menu still needs a manual check.

The native Linux package passed two independent [llama.cpp and ComfyUI launches](linux.md#reproduce-the-laptop-comparison) in opposite orders and a separate [Basalt round trip](linux.md#native-basalt-pilot). Windows package installation and UI checks passed. The independent Windows comparison uses an earlier frozen runner. That historical package is no longer the candidate.

## Conditions for a draft

Use the recorded comparisons and the actual packaged applications. Record the 24-hour stability runs separately. A stopped run is incomplete.

~~~sh
python3 tools/evaluate.py --os linux
python3 tools/evaluate.py --os windows
python3 tools/alpha_check.py --revision "$(git rev-parse HEAD)" --artifacts /path/to/kit-and-results --matrix /path/to/matrix
~~~

The offline checker reads the two packages, adjacent SHA-256 sidecars, the comparison directory and JSON result summaries named linux-pair-normal, linux-pair-reverse, linux-basalt, windows-glimmer, windows-basalt-qwen, windows-basalt-deepseek, windows-image and windows-video with a .json extension. Each summary must identify the packaged revision, exact manifest digest and a passing result. The checker verifies packaged controller and native component digests in the comparison, Windows interruption order, reference outputs, Basalt round trips and Linux startup orders. Keep the underlying traces and independently review the workload, device, timing, output identity and process lifetime. A passing summary alone cannot verify these facts. The checker has no publishing action.

**Earlier failed comparison on Windows.** The [first 131K Wan group](../evidence/windows-wan-131k-mismatch.json) in the 320-trial comparison failed exact output equality. All three managed runs matched. [Experiment 10](experiments/10-wan-pixels.md) reproduced the standalone output by briefly reducing free VRAM at three sampling steps. The sampler can change batch shape even with identical model placement and a fixed 6.5 GiB reserve. Keep the failed comparison. The [repeat using 8.5 GiB](qualification.md#320-trials-on-one-rtx-4090) passed all 320 observations for the earlier development build. For a fresh qualification use a separate directory, the same reserve in every mode, stock ComfyUI and the original exact pixel check. Diagnostic replays do not count toward qualification.

## Native Linux continuation on the larger desktop

The 8 GiB test used reduced video dimensions and a smaller LLM. For the full comparison, boot the 24 GiB desktop into native Linux when convenient. Preserve the running Windows trial checkpoint first. Confirm a single idle GPU, sufficient host RAM for the snapshots, and the same model hashes as the Windows test. Record kernel, driver, CUDA and application versions. Use a separate XDG_CONFIG_HOME and private loopback ports. Run the Linux package checks and small two-server test in [the Linux guide](linux.md) before trying the large models.

Test Glimmer at 16K and 131K, Qwen Image, full 33-frame Wan and each native Basalt model separately. Record a standalone reference and a shared run in both launch orders. Check the same PIDs and instance tokens after each round trip, decoded frame hashes, output tokens, actual GPU memory reclaimed and time to first token. Keep a capacity refusal in the evidence. Verify the first application still answers after refusal. Stop the test rows before switching OS. Do not treat a Windows engine launched through WSL or Wine as native Linux evidence.
