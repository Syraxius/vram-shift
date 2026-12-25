# Reproduce the recorded GPU checks

[Experiment 55](../docs/experiments/55-return-window.md) traces the Windows handoff policy from the first trial to the alpha.6 release source. Run `python3 tools/replay_return_window.py` to check [the first 20 launches](auto-return-4090.jsonl), [12 follow-up launches](auto-return-followup-4090.jsonl), [12 alpha.6 candidate launches](auto-alpha6-return-4090.jsonl), [four pressure checks](auto-alpha6-pressure-4090.jsonl) and [20 release-source launches](auto-alpha6-final-4090.jsonl). Each line includes the 128 client arrival times, reference and timed output hashes, controller transitions and worker observations. Times are in milliseconds except the sampler progress pairs, which record step and elapsed seconds. The replay checks both clocks and the order of launches. The [streaming figure](../docs/media/return-window.svg) uses all four initial Glimmer pairs during image generation. The [three-file comparison](../docs/media/return-review.svg) uses the revised worker and fresh controls. The [short questions](../docs/media/alpha6-review.svg) use the final alpha.6 source build with separate direct controls.

[Experiment 54](../docs/experiments/54-alpha5.md) compares the released Windows worker with the direct driver on two repeated Wan workloads. The larger 480p run measures capacity and continuity only. Replay [short code reviews](auto-alpha5-queue-4090.jsonl), [multi-file reviews](auto-alpha5-source-4090.jsonl) and [the full video workflow](auto-alpha5-full-4090.jsonl) with `python3 tools/evaluate.py --os windows`. Read `automatic.alpha5` for the timings and the three states selected from the [memory trace](auto-alpha5-memory-4090.jsonl). The [natural sampler traces](auto-alpha5-sampler-4090.jsonl) and [split control](auto-alpha5-split-4090.jsonl) explain the 480p pixel difference. Run `python3 tools/benchmark_charts.py --check` to verify the figures.

[Experiment 37](../docs/experiments/37-lanes.md) covers three-server scheduling and measured profile selection. Run `python3 tools/replay_lanes.py` to check [the samples](lanes.json), or use `--study windows-trio` to generate a `tune balance` input.

[Experiment 36](../docs/experiments/36-windows-laptop.md) compares Qwen3 and Wan on an 8 GiB Windows laptop. Run `python3 tools/replay_release.py` to check the [saved results](windows-4070.json). The replay keeps initial setup failures separate from timed rounds and checks both the outputs and GPU handoffs.

[Experiment 35](../docs/experiments/35-release.md) uses the [published alpha.4 binaries](alpha4.json). Run `python3 tools/replay_release.py` to validate the comparisons, check [three empty Windows profiles](first-run-windows.json) and recompute the charts’ inputs. Run `python3 tools/benchmark_charts.py --check` to check the committed figures.

The [December 23 Windows study](matrix-d433ab5) is a separate development run. Use `python3 tools/matrix_report.py evidence/matrix-d433ab5`. All 320 trials finished and passed the output checks. Four Wan groups missed the uncontended timing target. Read both `complete` and `timing_pass`.

[Experiment 34](../docs/experiments/34-planning.md) records CPU layout, measured overlap and full GPU controls. Run `python3 tools/replay_planning.py` for the [Windows and Linux results](planning.json). Pass `--study split` or `--study gpu` to export one study for offline replay with `vramshiftctl tune pair -`.

The [concurrent job measurements](concurrent-4090.json) include both outputs, sampling steps, timestamps and resource readings. Run `python3 tools/replay_joint.py` to check them and [replay the controller decisions](../docs/experiments/33-concurrent.md#offline-replay) without a GPU.

The [placement study](inference-placement-4090.json) includes controls for CPU layout, worker count, per-thread affinity and GPU expert capacity. Run `python3 tools/replay_placement.py` or [replay a pair through the policy](../docs/experiments/32-inference-placement.md#offline-replay).

The [CPU scheduling comparison](inference-scaling-4090.json) includes native controls, worker counts, CPU layouts, adaptive swaps and request-level CUDA copy counters. Use `python3 tools/replay_inference_scaling.py` for [experiment 31](../docs/experiments/31-inference-scaling.md).

The [Basalt inference runs](inference-4090.json) record token digests, timings and worker counters. Use `python3 tools/replay_inference.py` to reproduce the [fixed-cache comparison and settings sweep](../docs/experiments/30-inference.md).

The [compact allocation trials](compact-4090.json) cover two resident runs, one run with two save and restore cycles, and isolated CPU measurements. Run `python3 tools/replay_compact.py` for the full comparison. See [experiment 29](../docs/experiments/29-compact.md) for the workloads and proof scope.

The [optimizer trials](optimizer-4090.json) include rejected profiles, per-request first-token and total timings, cold clips, prompt changes and a measured transfer trace. See [experiment 28](../docs/experiments/28-optimizer.md) for replay.

The [single-app measurements](solo-4090.json) record one process at a time. See [experiment 27](../docs/experiments/27-single-app.md) for the native controls, cold clips, output checks and offline replay commands.

Run `vramshiftctl tune compare evidence/paired-handoffs.json` with a development kit to replay [paired Windows handoffs](../docs/oversize.md#comparing-transfer-settings). The input contains timings for each reply and clip, plus their output digests. No model files or GPU are required.

Run `python3 tools/evaluate.py --os windows` to check the [Codex session](agent-4090/codex-session.json) against the [uncut capture](../docs/media/agent-session.mp4) and replay [four coding trials](coding-4090.json). The live dashboard recorded from the experimental harness uses the packaged controller at `7277b96`. [Experiment 25](../docs/experiments/25-coding.md) covers the 26K-token follow-up.

Run `python3 tools/replay_three.py` for [three live Windows workers using Performance mode](three-performance.json). The replay checks the sampler events, reply timing, output hashes and restore counters. [Experiment 24](../docs/experiments/24-three-performance.md) explains the differences from the earlier setup.

The [Windows host extension record](windows-host-extension.json) separates the 25 GiB synthetic allocation from the lower-budget Glimmer and ComfyUI run. See [Experiment 23](../docs/experiments/23-windows-extension.md) for reproduction and limits.

Run `python3 -B experiment/host_matvec.py --replay` for the [RTX 4090 timing samples](windows-host-matvec.json). [Experiment 22](../docs/experiments/22-host-matvec.md) separates the PyTorch benchmark from the packaged Glimmer and ComfyUI checks.

Run `python3 -B -m unittest discover -s tests -p test_host_residency.py` to replay the [mixed RAM and VRAM result](windows-host-residency.json) on CPU. [Experiment 21](../docs/experiments/21-host-residency.md) covers the live Windows test and the copy counts.

Run `python3 tools/replay_unified.py` to check the [Windows transfer and Linux managed-memory trials](unified-memory.json). The [experiment notes](../docs/experiments/19-unified-memory.md) describe which builds and settings to compare.

**Historical measurements.** The initial public snapshot includes development reports collected before publication. Original revision labels, file names, input hashes and failed trials are retained for audit. Those commit IDs refer to private development history and cannot be checked out from the public repository. The included records support offline replay. They do not qualify a newly built release.

Run `python3 tools/evaluate.py --os windows` to replay the [strengthened GPU checks](windows-word-check-4090.json) and [earlier streaming comparison](windows-stream-4090.json). The `windows_stack.word_check` section reports individual times, means and first-token waits in milliseconds. The `staged-new` and `new` groups drive the [two README charts](../README.md#benchmarks). The reference rows for Conservative, native coordination and llama-swap come from `windows_stack.streaming`. [See the protocols and sample counts](../docs/benchmarks.md#three-replies-and-one-image).

Run `python3 tools/benchmark_charts.py --check` to check all three figures against the saved data. Omit `--check` to regenerate the SVG files.

Replay the [320 matched Windows trials](matrix-9486f4e) with `python tools/matrix_report.py evidence/matrix-9486f4e`. The [timings and interpretation](../docs/qualification.md#320-trials-on-one-rtx-4090) apply to the development harness at `9486f4e`. The replacement reserve was 8.5 GiB for Wan. The original mismatches remain in the archive.

Run these commands from the repository root with Python 3.10 or newer. They validate saved inputs, outputs and event order without downloading weights or launching an app.

```sh
python3 tools/evaluate.py --os windows
python3 tools/evaluate.py --os linux
python3 tools/evaluate.py --os wsl2
```

A successful command validates the archive. It does not establish compatibility with a new machine. The OS flag filters the returned `profiles`. Each entry in [compatibility.json](../compatibility.json) links to the relevant data, status and limits. Read [how to compare workloads](../docs/choosing.md#how-to-compare-fairly) before drawing performance conclusions.

| Question | Inspect |
| --- | --- |
| Can disk replace a RAM copy? | [Windows file backing](windows-file-4090.json) · [test and assumptions](../docs/experiments/16-file-backing.md) |
| What changed between interruptions? | [Windows transfer counters](windows-tiles-4090.json) · [scope and comparison](../docs/experiments/15-tiles.md) |
| How much of a workload stayed in VRAM? | [Adaptive transfer runs](windows-adaptive-4090.json) · [scope and comparison](../docs/experiments/14-adaptive.md) |
| When did the Windows worker find a safe handoff? | [Two late and two on-time replies](windows-safe-handoff-4090.jsonl) · [method and limitations](../docs/experiments/13-safe-handoff.md) |
| Did the same apps and job survive? | [Windows launcher events](alpha-9486f4e/windows-image.json) and [three-process trace](three-way-4090.json) |
| Did the output change? | [Qwen cases](windows/qwen-16k), [Wan mismatch](windows-wan-131k-mismatch.json) and [standalone replay](windows-wan-replay.json) |
| Can Linux pause a live render? | [Native Linux trials](linux-interrupt-4070) on public commit `2b5ef67` and [test method](../docs/linux.md#experimental-render-interruption). File 0 is the control. Files 1 and 2 each include three interruptions. |
| Did the launch order matter? | [Linux text first](linux-pair-normal-4070.json), [image first](linux-pair-reverse-4070.json) and [standalone](linux-solo-4070.json) |
| What can be recovered? | [Windows recovery](windows-recovery-4090.json) and [Linux checkpoint](linux-checkpoint-4070.json) |
| How long do transfers take? | [Raw restore samples](restore-4090.jsonl) and [transfer analysis](../docs/experiments/07-restore-performance.md) |

Keep recorded inputs and their hashes together. Retain failed trials. New results should identify the exact commit and package, GPU, driver, model hashes, workload and launch order. Use the [hardware report form](https://github.com/Syraxius/vramshift-unified-memory/issues/new?template=hardware.yml) and remove identifying data before sharing.
