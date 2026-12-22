# Install VRAMShift Unified Memory

Choose a package for your machine. The installers include VRAMShift and its command line tools. They use your existing NVIDIA driver and AI apps. No model, workflow or plugin is installed.

| Platform | Open this file | Destination |
| --- | --- | --- |
| [Windows x64](#windows) | `VRAMShift-Setup-x64.exe` | Your account |
| [Debian, Ubuntu or Mint x64](#linux) | `vramshift-linux-amd64.deb` | System applications |
| [Portable](agents.md#check-a-package) | Windows ZIP or Linux tarball | A folder you choose |

Use the installer links in a [published release](https://github.com/Syraxius/vramshift-unified-memory/releases) when available. Before publication, use [verified development packages](#verify-a-development-download). If a build predates the installers, its portable archives are still usable.

## Windows

Open **VRAMShift-Setup-x64.exe**, confirm the per-user installation and open **VRAMShift Unified Memory Preview** from Start. You need WebView2. The installer checks the embedded files, installs a versioned copy and updates the shortcut. Windows builds currently lack an Authenticode publisher signature. Verify GitHub provenance before opening a public download.

The unattended form waits for the installer without opening the tray.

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

Leave the GPU idle for the [diagnostic test](../tray/README.md#check-gpu-sharing). Open [Compatibility](../tray/README.md#check-compatibility), then add existing apps yourself or use the [discovery skill](../skills/vramshift-discover/SKILL.md). It lists candidates locally and asks which to add. A handoff test uses only the selected apps and a workflow you approve. [Watch an existing run](media/handoff-4090.webm) if you have no suitable pair.
