# Install VRAMShift Unified Memory

Choose a package for your machine. The installers include VRAMShift and its command line tools. They use your existing NVIDIA driver and AI apps. No model, workflow or plugin is installed.

| Platform | Open this file | Destination |
| --- | --- | --- |
| [Windows x64](#windows) | `VRAMShift-Setup-x64.exe` | Your account |
| [Debian, Ubuntu or Mint x64](#linux) | `vramshift-linux-amd64.deb` | System applications |
| [Portable](agents.md#check-a-package) | Windows ZIP or Linux tarball | A folder you choose |

[Download alpha.5](https://github.com/Syraxius/vramshift-unified-memory/releases/tag/v0.1.0-alpha.5) or let the [setup agent](agents.md) fetch the package for your platform. Use [development builds](#verify-a-development-download) for changes newer than the prerelease.

## Verify a release download

To download and verify an installer in one step, use Git, Python 3.10+ and an authenticated GitHub CLI. Run these commands in PowerShell or Bash, using `python3` on Linux. Start in a directory where the checkout and download folders do not already exist.

~~~sh
git clone --branch v0.1.0-alpha.5 --depth 1 https://github.com/Syraxius/vramshift-unified-memory.git
cd vramshift-unified-memory
python tools/prepare_kit.py ../VRAMShift-download --release v0.1.0-alpha.5 --revision "$(git rev-parse HEAD)" --installer
~~~

Check that the command exits successfully and returns `github_attestation_verified: true` before opening the installer it downloaded. Omit `--installer` to verify and extract the portable kit instead. The helper checks the published tag, SHA-256 checksum and GitHub build provenance. [Verification details](agents.md#check-a-package)

## Automatic sharing

[First launch, agent setup and how to switch off](automatic.md) · [Try it with two disposable CUDA workers](automatic.md#try-without-changing-login-settings)

The installer leaves your account settings alone. Open the desktop from its permanent location with the GPU idle. [Diagnostics](../tray/README.md#check-gpu-sharing) runs first. Once all five steps pass, [automatic GPU sharing](../tray/README.md#automatic-gpu-sharing) turns on by default for this account. If the check fails, the other tabs stay locked until a successful retry. An explicit **Off** choice is preserved. Check for an existing profiler if sharing stays off after a pass.

Restart existing CUDA apps and their launchers on Windows. On Linux, [sign out and back in](linux.md#automatic-sharing). Compatible Linux driver layouts use a per-user environment file and a private CUDA library directory. [SSH and boot services](linux.md#ssh-and-boot-services) can run without a graphical login. The login setting points to this specific kit. Turn sharing off and close automatic CUDA clients before moving or removing the kit. If you switch versions this way, use **Applications** to turn sharing back on after the new check passes.

## Windows

Open **VRAMShift-Setup-x64.exe**, confirm the per-user installation and let Setup open the desktop. You can reopen **VRAMShift Unified Memory Preview** from Start. You need WebView2. The installer checks the embedded files, installs a versioned copy and updates the shortcut. Windows builds currently lack an Authenticode publisher signature. Verify GitHub provenance before opening a public download.

The unattended form waits for the installer without opening the tray. On an idle machine, run `vramshiftctl.exe auto setup` from the installed directory to perform the same first-use check and enable sharing. A saved Off choice is preserved.

~~~powershell
$setup = Start-Process -FilePath .\VRAMShift-Setup-x64.exe -ArgumentList '--install' -WindowStyle Hidden -Wait -PassThru
if ($setup.ExitCode -ne 0) { throw 'VRAMShift installation failed' }
~~~

The Start shortcut points at the installed directory containing `vramshiftctl.exe`. Run the matching installer with `--remove` to remove only its version or use the previous installer to switch back. Close the managed apps and tray before switching versions. The user catalog is preserved.

## Linux

Use an x86-64 desktop with glibc 2.35 or newer and the [Linux desktop dependencies](linux.md#launch-local-servers). Check the library version with `getconf GNU_LIBC_VERSION`.

Open **vramshift-linux-amd64.deb** in the software installer, review dependencies and click Install. Launch VRAMShift Unified Memory from Applications. The package manager handles system permissions and dependencies. For an authorized system installation from a terminal use `sudo apt install ./vramshift-linux-amd64.deb`. Remove it with `sudo apt remove vramshift`. The package contains no post-install launch scripts and keeps settings in your account.

For a per-user installation use the [portable Linux build](linux.md#launch-local-servers) and run `./install`. This avoids system changes and provides a rollback command. Choose one installation method. A per-user menu entry can take precedence over a system entry.

## Verify a development download

Follow [package preparation](agents.md#check-a-package) to select the latest successful upstream commit of `main`. From that checkout with Python 3.10+ and an authenticated GitHub CLI, run the following in PowerShell or Bash. Use `python3` on Linux.

~~~sh
python tools/prepare_kit.py ../VRAMShift-download --main --installer --revision "$(git rev-parse HEAD)"
~~~

The helper selects the current platform, verifies the checksum and GitHub attestation, and saves the installer in a new folder. Read the JSON only on exit code zero. Require `github_attestation_verified` to be true and use the returned `installer` path. It never launches the installer or elevates permissions. For a trusted release tag, replace `--main` with `--release TAG`. The helper verifies the tag against the exact commit.

If the installer artifact is missing or expired, try a verified portable kit or [build from source](alpha.md#reproduce-the-desktop). Stop on a failed signature or checksum verification.

## First launch

Leave the GPU idle for the [five checks](../tray/README.md#check-gpu-sharing). After a pass, **Applications** shows an empty table until a new process uses CUDA. Start an app normally and send one request. Look for its GPU process in the table or run [`auto status`](cli.md#find-the-command). No saved entries or model downloads are required.

[Verify an existing workflow](automatic.md#verify-your-apps) · [Check a missing process](troubleshooting.md#automatic-sharing) · [Watch a recorded handoff](media/handoff-4090.webm)
