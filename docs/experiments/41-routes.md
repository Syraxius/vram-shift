# Experiment 41 · Rewriting repeated uploads

**Lab result, 24 December 2026.** A GPU cache served 37.4% of the requested bytes in an oversized model test. The best plan took **43.54 s** for 18 replies versus **43.91 s** for pinned memory alone. That is one comparison with a difference under 1%. It does not justify reserving almost 4 GiB or changing the automatic worker.

## What we tried

The same bytes can appear in different transfers. We turned 23,949 uploads from six prompts into a plan for the next six prompts, using only offsets and lengths within one immutable file. A cache that requires an entire request to hit would have served 2.03 GiB from the first plan. Splitting requests at page boundaries let it serve 11.29 GiB.

The [planner](../../experiment/route_plan.py) ranks complete 1 MiB pages by the number of bytes requested, including partial reads. It keeps up to 4,096 pages in address order. We tried two ways to deliver each request. The first issues one copy per contiguous run of pages from the same source. The second uses a [GPU kernel](../../experiment/route_gather.ptx) to read from a table of pointers to host or device memory. Each thread copies an aligned 16-byte vector.

The third plan prices every extra copy as 1 MiB of traffic. It can keep a less frequently used page when that avoids splitting many requests. For each page, keep the best score ending in RAM and the best ending in VRAM. Charge for a change of source at the boundary, once for each request crossing it. Subtract a common price per resident page and search over prices, retaining a feasible placement and an upper bound. The final partial page stays in RAM.

| Six validation prompts | Uploaded bytes | From cache | Whole requests served from cache, by size | Commands |
| --- | ---: | ---: | ---: | ---: |
| Direct | 26.44 GiB | 0 | 0 | 14,031 |
| Ranked pages, split | 26.44 GiB | 11.29 GiB | 2.03 GiB | 25,068 |
| Ranked pages, gather | 26.44 GiB | 11.29 GiB | 2.03 GiB | 14,031 |
| Priced boundaries, split | 26.44 GiB | 9.90 GiB | 8.46 GiB | 14,758 |

The total is the logical upload volume for these ranges. Cache reads still require device bandwidth. The command count excludes populating the cache. Direct counts come from the recorded requests. Its cache counters are zero with routing disabled.

## Real inference

We used [the fixed-input setup](39-fixed-input.md#how-we-measured) on Windows 10.0.26300, driver 621.47, RTX 4090 24 GiB, i9-14900KF and 128 GiB RAM. The model was Qwen3.5 35B A3B Q6_K on llama.cpp build 13468 with four CPU threads, 19 CPU expert layers, one slot and 4,096 context. The engine's own expert cache was off. These timings compare ways to serve a single pinned file in disposable lab workers derived from `37dea4c`. Direct used the corresponding DLL with the cache disabled. See [separate native and automatic controls](39-fixed-input.md) for the effect of registration itself.

Each server started fresh, warmed up with one 32-token reply, then streamed 96 tokens per request with greedy decoding and no prompt cache. The pilot measured six validation requests once per server. Ranked copies took 16.16 s, direct 15.69 s and gather 16.98 s. The longer test repeated those six requests three times per server. Each figure below sums request times. Startup and warmup are separate in the records. The cache fills once on demand. No fill time was subtracted.

| Run order | DLL prefix | First six | Next six | Last six | All 18 | Copy or kernel commands |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Direct | b4d31fbe | 16.14 s | 13.85 s | 13.96 s | 43.95 s | 42,093 |
| Gather | b4d31fbe | 16.65 s | 14.25 s | 14.20 s | 45.10 s | 42,093 |
| Ranked split | 6b2e89d8 | 17.24 s | 14.46 s | 13.97 s | 45.68 s | 75,204 |
| Priced split | 6b2e89d8 | 15.93 s | 13.80 s | 13.81 s | 43.54 s | 44,274 |
| Direct | 6b2e89d8 | 15.98 s | 14.06 s | 13.88 s | 43.91 s | 42,093 |

All 108 measured token and text digests and eight warmups matched the [native control](../../evidence/auto-fixed-4090.jsonl). All eight successful servers acknowledged release. The validation prompts are separate from the planner's training data. They guided the experiments, so a deployment decision would need new prompts and multiple process orders.

## Correctness and scope

The [Lean proofs](../../VRAMShift/TransferProofs.lean) cover byte identity given equal immutable sources, aligned vector bounds, maximum byte coverage under equal page costs, the two-state recurrence's upper bound and the price relaxation. If the price is nonnegative and we may keep at most K pages, the best score after subtracting the price per page plus K times that price bounds every feasible score. The 4,089-page plan scored 18,344,331,904 against an upper bound of 18,372,108,912, a gap under 0.16% on the training objective. This is a bound on a weighted count. It gives no guarantee about latency, future requests or driver behavior.

Three earlier disposable gather attempts reported CUDA error 700 at the preload fence. We changed both pointer-table publication and host registration. The final version uploads the table on the preload stream and explicitly requests a device mapping of the read-only view. We did not isolate which change resolved the error. The isolated kernel passed 102 comparisons covering 201,329,520 bytes and both destination guards on each of the Windows machine and a Linux Mint 22.3 RTX 4070 Laptop, driver 595.112.07. The Linux test covers the kernel only.

The test owner kept the entire file view mapped and immutable through the final drain. A repeated pointer alone gives no such assurance. The application-specific test harness and trial DLLs are outside the product. The repository includes the planners, kernel, tests and receipts for offline verification. The live interception prototype is excluded.

## Replay

Run `python3 tools/replay_routes.py` to rebuild both plans from [relative ranges](../../evidence/auto-ranges-4090.csv) and check the [timings and counters](../../evidence/auto-routes-4090.jsonl). Sample 0 is training and 1 is validation. Units are 128 bytes. Repeated ranges are counted in order of first appearance, which preserves the tie break and total coverage. Timing order cannot be reconstructed from that histogram. It contains no file paths, pointers, model bytes or prompts.

On an idle test GPU, run `python3 experiment/route_test.py` in a clean 64-bit environment without CUDA injection. It checks all-host, alternating and all-device sources against independent CPU data. The [unit tests](../../tests/test_route_plan.py) exhaust small placements and reject damaged receipts.
