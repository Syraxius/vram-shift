# Experiment 01 results

19 December 2026 · NVIDIA GeForce RTX 4090 · 24,564 MiB · driver 621.47 · Windows WDDM and Ubuntu on WSL2

## Two processes and one mapped payload

The final run exercised identical single-buffer CUDA workloads on both platforms. Each process held its own virtual address and its own 8 MiB logical budget. At most one test payload was mapped at a time by the protocol. This limit excludes CUDA contexts, module memory and other programs on the card.

| Worker platform | Request pattern | Grants | Owner changes | Save and restore cycles | Bytes compared | Result |
|---|---|---:|---:|---:|---:|---|
| WSL2, Linux preload | One LLM arrival | 8 | 2 | 6 | 48 MiB | Pass |
| WSL2, Linux preload | Repeated LLM bursts | 66 | 65 | 64 | 512 MiB | Pass |
| Windows, explicit DLL | One LLM arrival | 8 | 2 | 6 | 48 MiB | Pass |
| Windows, explicit DLL | Repeated LLM bursts | 66 | 65 | 64 | 512 MiB | Pass |

Every device pointer remained valid through each restore. All byte comparisons and private budget checks passed. The final grant for each worker lets it check the last result and release its buffer. The terms LLM and video indicate scheduling classes. Neither worker ran an AI model. The test checks the transfer mechanism at small scale and makes no inference about performance at 20 GiB.

All 11 named Lean theorems passed with only standard Lean axioms (`propext`, `Quot.sound` and `Classical.choice` across the suite). The executable passed 126 protocol commands including invalid releases, repeated grants and all permutations of distinct classes.

## Memory estimates without interception

With a separate llama-server process running, a fresh CUDA context queried `cuMemGetInfo_v2` between two calls to `nvidia-smi`. Both probes ran without the experimental library and used GPU 0.

| Context | CUDA total MiB | CUDA free MiB | Device free before / after MiB |
|---|---:|---:|---:|
| WSL2 | 24,563.5 | 21,906.8 | 1,471 / 1,471 |
| Windows | 24,563.5 | 22,002.8 | 1,519 / 1,519 |

The estimates differed by about 20 GiB on this machine. This observation does not establish why the driver returned those values or how much a client could allocate. [NVIDIA documents the limits of the free-memory estimate](https://docs.nvidia.com/cuda/cuda-driver-api/cuda_driver_api/group__CUDA__MEM.html). A scheduler should track its own grants, check device-wide headroom and handle actual allocation failures.

To repeat these readings from WSL2, run the following commands from the project directory.

```sh
python3 experiment/baseline.py
python.exe "$(wslpath -w "$PWD/experiment/baseline.py")"
```
