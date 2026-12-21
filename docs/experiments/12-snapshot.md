# Experiment 12 · Can we skip a transfer or compress it?

**Reuse won on protected data.** Eight matched rounds per input on one Windows RTX 4090. Each cycle parks 512 MiB, unmaps it, maps fresh memory at the original address, restores it and reads every byte back for comparison. The [224 observations](../../evidence/windows-snapshot-4090.jsonl) cover 112 GiB of verified restores. A separate 64 MiB Glimmer smoke test passed before measurement.

## Median cycle time in milliseconds

| 512 MiB input | Raw pinned | Reuse if safe | Scan for zero | Warm file | GPU ANS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Muse Glimmer Q4_K | 82.8 | 61.6 | 83.5 | 90.3 | 130.0 |
| Qwen Image INT8 | 84.7 | 64.0 | 84.6 | 93.4 | 130.2 |
| Wan 2.1 FP8 | 83.1 | 64.1 | 87.0 | 92.3 | 125.0 |
| Qwen VAE BF16 | 84.7 | 61.4 | 85.8 | 90.0 | 123.6 |
| Glimmer with alternating zero tiles | 91.0 | 80.6 | 67.8 | Ineligible | 101.0 |
| Same with a final set byte in each zero tile | 84.7 | 83.9 | 83.1 | Ineligible | 101.5 |

The first four rows are read-only slices from model files. The last two are **synthetic mutable controls**. Median cycle time uses each round's park plus restore. Time savings below use the median of the eight paired fractions, each calculated against that round's raw cycle. Timing includes driver synchronization, mapping changes and verification. Initial loading, compilation, allocation, priming and an additional independent reference check are outside the timer.

- **Reuse** saved 22.5–28.2% across the four protected inputs and won all 32 pairs. It avoided the save copy. Restore still uploaded and verified the full 512 MiB. The test starts with a valid snapshot and makes the device mapping read-only. The mutable controls deliberately invalidate the old data and require a full save. Their reuse and raw modes perform the same transfers. Differences between them show the noise in this small experiment.
- **Zero detection** on the mixed input reduced both payload transfers to 256 MiB each and saved 24.5% of the cycle. Every odd tile was exactly zero. Setting only its last byte made every tile ineligible. The kernel scans every word, then copies a small flag array back. Full readback remains enabled even for GPU-filled zeros. No complete zero tiles were found in the four original slices.
- **File restore** skipped the save but lost 7.4–9.9% overall. The warm file view used pageable host memory and staging. The benchmark knows the exact file offset and controls the original upload. Arbitrary application allocations have no such guarantee.
- **[NVIDIA nvCOMP](https://docs.nvidia.com/cuda/nvcomp/) ANS** cut the two payload sizes by 10.1–21.6% on the original slices, yet cycles took 46.8–57.6% longer. This implementation synchronizes each lane for a compressed length and uses one chunk per codec call. A larger codec batch or a different implementation may behave differently. The laboratory program keeps the independent raw reference and preallocates worst-case payload storage. It measures encoded bytes, **not** a reduction in process RAM. The codec also needs 41.7 MiB of device scratch and descriptors here.

The experiment does not measure model inference, a live application's fraction of unchanged allocations or Linux checkpoint speed. No shipping defaults changed. A useful next measurement is the fraction of eligible bytes in real handoffs. Do not infer immutability from a model name, a matching sample or permission at just one instant. [Basalt](11-basalt.md) can overwrite expert slots. The [Lean results](../../VRAMShift/Transfer.lean) cover the all-zero decision given a correct reduction. They do not verify the GPU kernel, driver or codec implementation.

## Reproduce

Tested on 21 December 2026 with Windows 11 Pro build 26300, RTX 4090, driver 621.47, PCIe 4 ×16 maximum, CUDA Toolkit 12.3, Zig 0.14.1 and the Windows x64 nvCOMP 4.2.0.14 wheel. The [standalone probe](../../experiment/snapshot_bench.c) uses the [same copy lanes](../../experiment/transfer.h) as the worker at 2880aff, with a single virtual mapping split into 128 full 4 MiB tiles. The measured executable SHA-256 was `b649852a379f316cb9958d7ca61ef4b390312af626f974fca1ea11d756fd9977`.

On Windows, install the optional benchmark dependency in a separate directory. The published runtime has no dependency on it.

```powershell
python -m pip install --no-deps --target build/nvdeps nvidia-nvcomp-cu12==4.2.0.14
```

From the same checkout in WSL with Zig on PATH, build the probe.

```sh
NVCOMP_ROOT="$PWD/build/nvdeps/nvidia/nvcomp" bash experiment/build_snapshot.sh
```

On Windows with the GPU idle, set the four variables to paths of existing local model files. Inputs are Muse Glimmer 1.5 30B INT4 Q4_K (SHA-256 prefix `ded20b3bb3e9`), [Qwen Image and its VAE](../../workflows/qwen-models.json) and [Wan 2.1 14B FP8](../../workflows/wan-models.json). The slice begins at the midpoint of the available starting positions rounded down to 64 KiB. Files are opened read-only. Each invocation warms every mode once, then alternates forward and reverse order. Use separate outputs. The archived rows add a short sample name.

```powershell
$env:Path = "$(Resolve-Path build/nvdeps/nvidia/nvcomp);$env:CUDA_PATH\bin;$env:Path"
$bench = 'build/snapshot/snapshot_bench.exe'
& $bench $glimmer 512 8 file
& $bench $qwen 512 8 file
& $bench $wan 512 8 file
& $bench $vae 512 8 file
& $bench $glimmer 512 8 mixed
& $bench $glimmer 512 8 tail
```

A nonzero exit means the run failed or was skipped. Payload counters exclude metadata and readback. Run `python3 -B -m unittest discover -s tests -p test_transfer.py` to check the recorded trial order, bytes and zero-tile controls offline.
