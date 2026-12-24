---
name: vramshift-setup
description: Install a verified VRAMShift release, check an idle NVIDIA GPU, enable automatic CUDA sharing for this account and verify or undo it on Windows and native Linux.
---

# Set up VRAMShift Unified Memory

Work as the user who launches GPU apps. Use a trusted checkout of https://github.com/Syraxius/vramshift-unified-memory on the target OS. Follow the requested tag. For this guide the tag is `v0.1.0-alpha.5`. Never silently switch to an earlier tag or substitute development artifacts. Installation needs no model, account with an AI provider, saved app list, or priority rules.

## Install and verify

1. Check [compatibility](../../compatibility.json), native x64 OS, NVIDIA driver, device, free VRAM, system RAM, disk, profilers and GPU jobs. Use `nvidia-smi`. Check the [installed controller](../../docs/automatic.md#install-once) first. Preserve any explicit Off choice, existing app settings and active sessions. Don’t close other processes, change drivers or install models.
2. For a matching verified installation, reuse it. Otherwise consult [installer instructions](../../docs/install.md). Record the full commit of the trusted tag using `git rev-parse HEAD`. With Python 3.10+ and an authenticated GitHub CLI from the checkout run `python tools/prepare_kit.py NEW_FOLDER --release v0.1.0-alpha.5 --revision FULL_SHA --installer`. Use `python3` on Linux. For portable or per-user Linux installation omit `--installer`. Check the exit code, exact revision, asset and `github_attestation_verified: true`. On failure stop installation and explain the missing prerequisite. Never bypass provenance checks. Windows packages lack Authenticode signatures.
3. For a fresh Windows install, run the verified Setup with `--install` and wait for exit code zero. Locate the installed controller beside the target of the Start menu shortcut. Windows desktop requires WebView2. On native Linux prefer per-user portable `./install` or install the verified DEB if authorized. Headless use needs no tray. Use a stable location for all automatic setups. Follow [upgrade steps](../../docs/automatic.md#what-changes) if an older build is active. Record the previous version, path, enabled state and rules. Never replace a kit under live workers.
4. From the final kit folder, check `.\vramshiftctl.exe auto status` on Windows or `./vramshiftctl auto status` on Linux. Inspect the exit code and parse JSON `result`. When the GPU is idle, run `auto setup` with that controller. This runs the five GPU checks or reuses a matching pass. Inspect `result.gpu_check` for `status=passed`, five completed steps, three workers, 75,497,472 bytes and at least nine switches. A failed or interrupted check needs diagnosis and a separate `check-gpu` retry. Leave unrelated work and CUDA tool settings intact.
5. Verify `auto status`. Expect `enabled`, `login` and `this_install` true on a fresh automatic installation. A saved Off choice stays off. If upgrading a previously enabled installation that was disabled for the upgrade, restore its prior state with `auto enable` after the check. Check `live_swapping` separately. Report a scheduling-only installation accurately. For Linux GUI, SSH and systemd, follow [session inheritance](../../docs/linux.md#automatic-sharing). Don’t change SSH or boot settings unless requested.
6. Report the installed tag, folder, GPU check, automatic status and what to reopen. On Windows reopen launching terminals and editors. On desktop Linux sign out and back in once. Explain that `auto disable` stops registration for new processes. A previously enabled version may need to be turned on again after [rollback](../../docs/install.md). This completes setup. No app questionnaire is needed.

## Optional checks

- For an isolated trial without changing login settings, use the [disposable CUDA test](../../docs/automatic.md#try-without-changing-login-settings) from the matching tagged checkout.
- Only when requested, [discover existing apps](../vramshift-discover/SKILL.md) and [verify a real workload](../../docs/automatic.md#verify-your-apps). Keep prompts and paths local. Distinguish a GPU self-test, process registration and actual handoffs. Don’t submit or retry a workflow without authorization. No apps yet is fine.
- Use [operations](../vramshift-operate/SKILL.md) for later changes. The separate [catalog test](../../docs/test-your-stack.md#separate-catalog-tests) applies only to explicit saved profiles. For an explicitly requested development build, follow [development verification](../../docs/agents.md#check-a-package).
