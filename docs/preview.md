# VRAMShift Unified Memory preview notes

Experimental alpha for Windows and Linux. [Verify the archive](agents.md#check-a-package) before opening it. Windows binaries lack an Authenticode signature.

## Release summary

VRAMShift lets supported local AI apps take turns on one NVIDIA GPU. You launch them from a shared desktop list and keep using their original clients. In our Windows test, ComfyUI reached image step 2, Glimmer answered a request, and the same prompt continued at step 3. [Watch the live measurement](media/handoff-4090.webm) and [check the numbers](qualification.md).

The preview includes the Windows and Linux desktop, per-app priority and controls, a model-free hardware check, an offline verifier, a [JSON CLI](cli.md) and [agent skills](agents.md) for setup and local workflows. Bring your own executables, models and workflows. No administrator account is required for a portable kit on a machine with the prerequisites installed.

[GPU groups](gpu-groups.md) are experimental. **Limits** include fresh app launches, sufficient host RAM and specific supported CUDA paths. A transfer takes time. On Linux, supported servers wait for idle by default. [Opt in](linux.md#experimental-render-interruption) for interruption on tested llama.cpp and ComfyUI pairs. Wan sampling can change with available memory. Use disposable inputs. A driver reset or loss of the supervisor can lose work.

For an existing installation, close idle test rows and exit the old launcher before switching versions. Profiles remain in the compatible data location. Keep the previous kit for [rollback](release.md). See the [license](../LICENSE), [credit](../AUTHORS.md) and component notices included with each kit.

## Share a reproduction

Can you reproduce the text response and the resumed image on your own hardware? Start with the [hardware check](../README.md#quick-start). Record your GPU, driver, OS, build digest, app versions and time from extraction to a first verified handoff. Include workload size, launch order, first-token time, job continuity and whether the output matched a solo run. A failed start or unexpected wait is useful too. The [hardware report form](../.github/ISSUE_TEMPLATE/hardware.yml) lists the fields. Inspect reports locally before sharing and keep personal paths, credentials, prompts and raw logs private.

## Maintainer review before use

- Confirm the qualified revision, operating systems, workflow run and hashes. Keep the two platforms' hardware results separate.
- Verify the release artifacts against the tested manifests or requalify changed payloads. Record actual signature status and exact checksums.
- Check publication approval, the history scan, license files and source references. Open availability and update the README branch, package instructions and badge together.
- Track independent reproductions and longer stability tests separately from developer observations. Update the [compatibility data](../compatibility.json) only with measured capabilities.
