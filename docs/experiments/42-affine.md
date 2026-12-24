# Experiment 42 · Reuse in quantized dot products

**Can we rewrite a repeated calculation to suit existing GPU instructions?** We tested the integer portion of a matrix-vector product using actual Qwen3 4B weights and generated signed-byte inputs. Two opportunities emerged. A frequently reused matrix benefits from a different layout. Several ready inputs can also share reads of the same weights. The second opportunity accounts for most of the throughput gain.

These are isolated CUDA kernel results. The experiment ends before floating-point scaling, accumulation into the final rows, attention and sampling. It measures neither tokens per second nor performance against an inference engine. The automatic worker does not replace application kernels.

## One input at a time

We ran 128 successive products, cycling through eight input vectors. The GPU converted the weights once inside the timed interval for each transformed case. The table gives median microseconds per invocation, including preparation of the input sums. Each matrix has 9,728 rows and 2,560 columns.

| Card | Matrices read per invocation | Original layout | Reordered weights | Reordered with signed digits | Time saved with digits |
| --- | ---: | ---: | ---: | ---: | ---: |
| RTX 4090, Windows | 1 | 7.656 | 7.020 | 6.980 | 8.8% |
| RTX 4070 Laptop, Linux | 1 | 23.172 | 16.812 | 16.316 | 29.6% |
| RTX 4090, Windows | 8 | 130.488 | 133.892 | 133.808 | −2.5% |
| RTX 4070 Laptop, Linux | 8 | 480.660 | 492.252 | 492.224 | −2.4% |

Reordering accounts for most of the improvement on one repeatedly accessed matrix. With eight matrices, the original layout wins. The second copy occupies another 13.36 MiB or 106.88 MiB respectively. The timings include the conversion kernel and exclude allocation, JIT compilation and graph construction. The eight-matrix test streams the same volume as eight gate projections with precomputed independent inputs. It does not execute eight dependent transformer layers.

## Several ready inputs

For each row below, the same eight matrices process the same inputs. Compare the last three columns to isolate the extra benefit after grouping. A batched inference engine can already share reads. An autoregressive decoder cannot use a future token before it exists.

| Card | Ready inputs | Separate calls | Grouped, original layout | Grouped, reordered | Grouped, reordered with digits |
| --- | ---: | ---: | ---: | ---: | ---: |
| RTX 4090 | 1 | 132.05 µs | 132.05 µs | 132.28 µs | 132.50 µs |
| RTX 4090 | 2 | 261.85 µs | 138.39 µs | 140.11 µs | 140.13 µs |
| RTX 4090 | 4 | 521.87 µs | 155.44 µs | 163.73 µs | 159.55 µs |
| RTX 4090 | 8 | 1,043.88 µs | 214.16 µs | 222.89 µs | 210.68 µs |
| RTX 4070 Laptop | 1 | 482.22 µs | 482.22 µs | 484.90 µs | 485.16 µs |
| RTX 4070 Laptop | 2 | 962.45 µs | 508.10 µs | 510.31 µs | 510.23 µs |
| RTX 4070 Laptop | 4 | 1,923.79 µs | 584.66 µs | 579.86 µs | 572.92 µs |
| RTX 4070 Laptop | 8 | 3,846.09 µs | 861.16 µs | 743.55 µs | 722.28 µs |

At eight inputs, throughput reached **4.95× on Windows and 5.32× on Linux** relative to separate calls. Compared with the already grouped control, the transformed calculation saved **1.6% and 16.1%** of the time respectively. These steady-state comparisons exclude the initial weight conversion, which averaged 342 µs and 1,040 µs. Queueing to form groups would add latency. This test assumes all inputs are ready.

## The calculation

The [Q4_K format](https://github.com/ggml-org/llama.cpp/blob/master/ggml/src/ggml-common.h) stores 256 four-bit codes with eight six-bit slopes and offsets, and two half-precision factors. We keep both integer terms separate for each block. For group `g` of 32 positions, `q` is the unsigned code and `x` the signed activation.

```text
S[g] = sum_j x[g,j]
A    = sum_g slope[g]  * sum_j (q[g,j] * x[g,j])
B    = sum_g offset[g] * S[g]
```

The input sums are common to every output row. All variants compute them once per input. Write each sum as `low + 256 × high`, with signed bytes in both places. The sum lies between −4,096 and 4,064. The upper digit fits between −16 and 16. We can evaluate `B` with two four-byte dot products on each plane and one final rescaling. The [CUDA code](../../experiment/block_math.cu) uses [NVIDIA's mixed unsigned and signed DP4A instruction](https://docs.nvidia.com/cuda/parallel-thread-execution/index.html#integer-arithmetic-instructions-dp4a). No activation or weight loses precision.

A separate change puts the corresponding 16-byte pieces of 32 rows next to each other. A warp can then use one thread per block. The original layout control uses eight cooperating lanes per block. The recordings also include one-, two- and four-lane single-input controls and a direct signed-digit variant. Several inputs use the same weight block with distinct accumulators and output addresses.

The [Lean proofs](../../VRAMShift/Affine.lean) cover the two signed digits, distribution of the offset term, equality of both integer results for every input in a group, accumulator bounds and the invertible layout permutation. The proof assumes decoded four-bit codes, six-bit coefficients and signed-byte activations. It does not verify a CUDA compiler, driver or arbitrary floating-point reordering. The test compares every output against the direct GPU control. For each of three activation sets, 516 block results also pass an independent scalar CPU decoder. Reversing the permutation recovers every original byte, including both scale factors.

## When to pay for a conversion

For fixed costs in nanoseconds, the smallest profitable use count is `floor(setup / (direct − transformed)) + 1` when the transformed call is cheaper. Otherwise there is no such count. Lean proves both directions, including ties. Prices estimated from samples can change.

The [replay](../../tools/replay_block_math.py) compares the quickest original eight-lane sample with the slowest reordered sample of each kind, including the slowest setup estimate. It chooses the better reordered option from the first seed and reports the cost ratio using the second seed. For one input and one matrix this gave 58 calls on Windows and 37 on Linux. For one input streaming eight matrices it declined conversion on both. The 128-call test used a third seed and measured the whole sequence separately. These counts are specific to the measurements.

## Hardware, controls and reproduction

24 December 2026, experiment based on `2e55988`. Windows build 26300 used an RTX 4090 24 GiB with driver 621.47. Linux Mint 22.3 used an RTX 4070 Laptop 8 GiB with driver 595.112.07. Both ran identical PTX compiled by NVRTC 12.3.103 for compute capability 8.9. The [fixture](../../experiment/block_math.py) checks the exact model digest before reading the first eight feed-forward gate matrices. No model bytes are distributed here.

Two earlier Linux runs with eight matrices failed the first scalar check with zero results in the direct control. We found a missing ordering dependency. A [pageable upload can return before the device transfer completes](https://docs.nvidia.com/cuda/cuda-driver-api/api-sync-behavior.html). We moved uploads and destination initialization onto the consumer stream and explicitly waited for the inputs. Both seeds then passed on both systems, as did a third seed for the reuse test. We changed both operations together, so these results do not isolate the cause further.

Use an idle test GPU and clean 64-bit Python without injection. Supply the matching Qwen3 4B Q4_K_M file and a local NVRTC library. Only use PTX compiled from trusted source.

```sh
python3 -B experiment/block_math.py --model "$MODEL" --nvrtc "$NVRTC" --ptx "$PTX" --matrices 8 --seed 12345
python3 -B experiment/block_math.py --model "$MODEL" --ptx "$PTX" --matrices 1 --seed 12345
python3 -B experiment/block_math.py --model "$MODEL" --ptx "$PTX" --matrices 1 --seed 67890
python3 -B experiment/block_math.py --model "$MODEL" --ptx "$PTX" --matrices 8 --seed 67890
python3 -B experiment/block_math.py --model "$MODEL" --ptx "$PTX" --matrices 1 --seed 24680 --reuse
python3 -B experiment/block_math.py --model "$MODEL" --ptx "$PTX" --matrices 8 --seed 24680 --reuse
```

Each CUDA graph contains 12 repetitions or 128 successive products for the reuse test. The harness warms each graph, then times five shuffled orders and their reverses with CUDA events. The grouped table averages the two seed medians. Input sums are recomputed on every call. Capturing these fixed tests avoids timing Python launch gaps. Preprocessing happens inside the reuse graph and outside the steady-state graph.

Run `python3 tools/replay_block_math.py` to validate the [12 recordings](../../evidence/affine-blocks.jsonl), including cross-platform digests and the 10 timings per variant. Run `./check.sh` to check the Lean and CPU tests. No code in this experiment intercepts an application. Adopting any such transformation in the general worker would require a known operation, stable operands, compatible arithmetic and observable dependencies. An opaque kernel launch alone provides too little information.
