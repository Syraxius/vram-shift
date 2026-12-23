# Verification and development

## Run the checks

Run from the repository root in Ubuntu or WSL2. The default command needs Lean and Lake at the version in [lean-toolchain](../lean-toolchain), Python 3.10 or later, and either a system C compiler with development headers or Zig. It runs without CUDA or a GPU.

```sh
./check.sh
```

The script builds the executable with warnings as errors, replays project modules in Lean's kernel, [audits axiom dependencies](../tests/Audit.lean), checks [example terms](../tests/Policy.lean), runs [protocol cases](../tests/protocol.py) and discovers the Python tests. [GitHub Actions](../.github/workflows/check.yml) runs the same command on pushes and pull requests.

The optional GPU runs add Zig 0.14.1, NVIDIA's `cuda.h`, a GPU supporting CUDA virtual memory management, and the fixture's PTX kernel (SM 7.0 or later). Windows tests use WSL interop and Windows Python. Set `CUDA_INCLUDE` to the Linux-visible directory containing the header if necessary. The local scripts also look for Lean and Zig in the user's private cache.

```sh
./check.sh --multi --rounds 3
./check.sh --multi --rounds 32 --bursts
./check.sh --windows --multi --rounds 32 --bursts
./check.sh --transparent --multi --rounds 32 --bursts
```

Each GPU command runs the single-buffer control first. `--multi` adds three workers with different layouts. The last command uses the CUDA 12.3 SDK demo suite and downloads a pinned, checksum-verified copy of MinHook on the first build. See [the device check](experiments/02-windows-interception.md#reproduce) for the separate llama.cpp diagnostic.

The harness checks for at least 1,500 MiB free and at most 20% utilization before startup. Between the regular and multi-buffer runs it allows up to 30 seconds for headroom to return. These checks do not reserve resources. Each worker needs additional GPU memory for its own CUDA context and module.

The live experiment uses separate processes and a dedicated control channel. Run `./check.sh --live --rounds 3` for that Windows test. See [the live protocol](experiments/04-live-handoff.md#how-a-handoff-works) and [the live broker tests](../tests/test_residency.py).

## What happens during a synthetic test turn

1. A [single-buffer](../experiment/driver_client.py) or [multi-buffer](../experiment/multi_client.py) process requests device memory. The [interposer](../experiment/slot.c) reserves a virtual address range, then waits for a numbered grant before mapping it.
2. The [supervisor](../experiment/run.py) asks the [Lean executable](../Main.lean) to choose among pending clients. The highest priority is LLM, followed by image and video. The scheduler accepts requests only from the current owner with the current grant number.
3. For each allocation the scheduler chooses the earliest fitting gap and charges a multiple of 256 bytes. The worker returns the base address plus the chosen offset. A free synchronizes the context before returning space. Each client can observe only its own charges through the intercepted memory query.
4. At a checkpoint the worker drains the context, copies its arena to host RAM and unmaps the GPU backing. It reports a save only after those calls succeed. On its next grant it maps fresh storage at the same virtual address, restores all bytes and resumes. The last free ends that worker's test.
5. In the default schedule, higher classes arrive after video's first checkpoint. Each available higher class runs to completion in priority order. With `--bursts` the harness makes one request per higher class available after each video step. This arrival pattern exercises many handoffs. Strict priority can starve a lower class under sustained load.

WSL2 uses `LD_PRELOAD` with process-global driver symbols. `--windows` selects an explicit DLL. `--transparent` uses CUDA's per-launch tooling mechanism for the supplied Windows programs. The SDK sample yields before kernel launch and uses the same allocator as the Python fixtures. These synthetic fixtures use a single application thread and one context per client. Experiment 04 adds a control thread and a gate around selected submissions.

## What Lean verifies

| Guarantee | Where to look |
|---|---|
| The placement fits the declared limits and no larger uniform count fits. With a peer and accurate upper bounds, both reservations fit the original sample. CPU selection has exactly the requested number of distinct, eligible IDs. Timing checks respect both optional limits. Zero-run encoding preserves every byte in the page model. | [Planning](../VRAMShift/Planning.lean) |
| For any choice of one running app per lane, total use fits the computed reservation under the declared peak and parked bounds. A lane’s bound is attainable. A native Linux save under the narrower rule preserves the modeled host reserve for bounded payloads. | [Lanes](../VRAMShift/Lanes.lean) · `tight`, `allSwitches`, `headroom`, `insertion`, `checkpointHeadroom` |
| The chosen measured combination fits the supplied budgets, has zero reported mismatches and minimizes the supplied ideal overlap cost among feasible rows. The longest individual duration bounds the modeled overlap per case. The proof assumes valid input measurements and a complete list of candidates. | [Balance](../VRAMShift/Balance.lean) · `optimal`, `noneFit`, `parallelBound` |
| Restoring omitted zero pages and coalescing contiguous spans reconstruct the modeled byte sequence. The compact placement rule compares snapshot growth first. | [Planning](../VRAMShift/Planning.lean) · `reconstruct`, `coalesce` · [Compact](../VRAMShift/Compact.lean) · `preferGap`, `complements` |
| Two measured rounds and live headroom are required for measured overlap. The finish time includes both outputs. | [Concurrent](../VRAMShift/Concurrent.lean) |
| Given a valid permutation with one representative of each L2 group first, the selected CPUs remain in the allowed set, use exactly the requested count without duplicates and reach every group when the budget permits. OS topology discovery and measured speed are tested separately. | [CPU placement](../VRAMShift/TransferProofs.lean) · `CachePlacement.budget`, `first_round`, `covered` |
| Managed handoff requires the current running lease, matching epoch, idle worker, closed gate, successful synchronization and driver lock. Given a counted probe and fewer than 2³² extra reads, the compiled idle guard rejects any extra receive, including across wraparound. | [Unified memory](../VRAMShift/Unified.lean) · `no_extra_reads`, `authorized`, `release_iff` |
| Windows [adaptive placement and extension](experiments/23-windows-extension.md) require two complete low-use samples. Counted bytes saturate at the block length. The scratch preference preserves combined capacity, each modeled split fits both budgets and each offset has one location. | [Remote memory](../VRAMShift/Remote.lean) · `selected_iff`, `usage_exact`, `light_bound`, `scratch_fits`, `scratch_preserves_capacity`, `single_location` |
| In the [mixed placement experiment](experiments/21-host-residency.md), writes to host-backed pages survive promotion. Completed traces agree with flat memory even if a launch writes outside its expected region. This assumes truthful drain, mapping and rollback reports. | [Remote writes](../VRAMShift/Remote.lean) · `remote_promotion`, `safe_finish`, `trace_refines` |
| Interleaving page moves with lease-checked writes preserves the logical store for any modeled history. A parked worker’s reads stay unchanged. A subsequent valid grant uses a fresh epoch. | [Trace refinement](../VRAMShift/UnifiedProofs.lean) · `trace_refinement`, `parked_isolation`, `fresh_after_release` |
| Arbitrary sequences of coherent page moves preserve logical reads. In the Windows staging model, eight slots keep their lane, and the 128-byte prefix and tail cover the requested length. The proofs assume correct CUDA migration, hook coverage, synchronization, vector operations and driver state reports. | [Memory and staging](../VRAMShift/Unified.lean) · `migration_trace`, `save_slot`, `staged_partition` |
| The [GPU group scheduler](gpu-groups.md) gives a process its entire requested set or none of it. No two live grants share a physical device across any sequence of modeled grants and releases. | [GPU groups](../VRAMShift/Groups.lean) · `group_atomic`, `one_busy_card_blocks`, `busy_priority_wait`, `exclusive_history` |
| The modeled split-worker gate requires completion on every context. An accepted restore preserves every chunk's original UUID, context, address, size, permissions and bytes. The Windows worker uses the generated gate table. | [GPU groups](../VRAMShift/Groups.lean) · `all_contexts_drained`, `gate_index`, `resume_preserves_placement`, `crossed_restore_denied` |
| The [Windows controller](experiments/14-adaptive.md) bounds optional retention and only trims between leases. Early layer submission requires a complete declaration whose blocks are ready. | [Desktop policy](../VRAMShift/Desktop.lean) · `retain_bounded`, `reuse_sound`, `trim_idle`, `layer_index`, `layer_safe` |
| A completed CUDA event covers the entire admitted prefix only if the counter stays unchanged and the final safety checks pass. The [Windows worker](../experiment/safe_point.h) uses the generated table. Correct event coverage, hook coverage and lock behavior are assumptions. | [Desktop policy](../VRAMShift/Desktop.lean) · `seal_native_index`, `sealed_prefix`, `intervening_call_retries` |
| The generated decision table excludes live VMM handles from the reclaimable set. Only complete local mappings with released handles pass the direct allocation check. | [Desktop policy](../VRAMShift/Desktop.lean) · `native_index`, `snapshot_iff`, `stays_backed`, `partition_bound`, `park_safe` |
| The device, commit and page-lock budgets must all fit. An overdue FIFO request gets a turn within its number of predecessors plus one safe opportunity, assuming completed transfers, monotone ages and new arrivals at the tail. | [Desktop policy](../VRAMShift/Desktop.lean) · `fits_iff`, `overdue_first`, `finite_wait` |
| Private pages may be released only after exact comparison with a stable source. File bytes reconstructed from that unchanged source match the saved bytes. | [Transfers](../VRAMShift/Transfer.lean) · `source_requires_exact`, `source_roundtrip` |
| Replacing the scheduler preserves the current lease and saved image. Stale decisions and reused command permits are rejected. A failed exact check keeps the lease reserved. Admission requires a matching worker, device, address and byte sequence. The model assumes distinct capabilities, accurate reports and exact equality. It does not model OS process lifetimes, driver internals, file races or GPU scan collisions. | [Recovery model](../VRAMShift/Recovery.lean) · `single_use`, `restart_fence`, `replacement_cannot_displace`, `failed_copy_preserves`, `admission_requires_verified_image` |
| A qualifying round has a strict majority of wins, at least 5% lower combined time, no flagged outlier or changed output, no increase in summed wait and at least 512 MiB sampled free. Measured admission needs both votes and the existing live headroom conditions. | [Concurrent](../VRAMShift/Concurrent.lean) · [Rust aggregation](../runtime/src/concurrent.rs). Input measurements, output hashes, correspondence to the workload and future performance are empirical. |
| Given accurate working set bounds, admission preserves headroom at launch. Retained bytes cover the incoming budget together with its reduced reserve. Two low readings trigger a release request. The extra cooldown exempts higher priority requests and waits of at least 1.5 seconds. | [Adaptive policy](../VRAMShift/Adaptive.lean) · `headroom`, `coverage`, `hysteresis`, `transient`, `bounded` |
| Reordering an unpublished suffix preserves the published prefix and all elements. The heat score stays bounded. Host weights stay within the modeled pin and cold budgets. Native code and device operations are tested separately. | [Adaptive transfer model](../VRAMShift/Adaptive.lean) · `published`, `heat_bound`, `cold_budget` |
| For a 64 KiB region, the two unsigned sums fit in 64 bits and are invariant under reordering of offset/value pairs. They identify changes in up to two 32-bit words. Adding these fields preserves the previous checks. | [Word comparisons](../VRAMShift/TransferProofs.lean) · `moments_fit`, `moments_perm`, `one_word_exact`, `two_words_exact`, `risk_refines` |
| An accepted mismatching allocation implies a collision in an opted-in chunk. Exact mode reconstructs all bytes. Releasing a failed speculative restore leaves the retained mappings and drops the grant. | [Reconstruction and rollback](../VRAMShift/TransferProofs.lean) · `allocation_or_collision`, `strict_allocation`, `rollback_after_preload` |
| Only explicit opt-in and a valid prior backup allow fingerprint reuse. A preload is bounded by released space. Segment steps preserve total coverage. | [Transfers](../VRAMShift/Transfer.lean) · `strict_tile`, `reuse_requires_backup`, `preload_bound`, `partition_step` |
| A complete all-zero reduction permits exact reconstruction by zero fill. One nonzero final byte prevents this shortcut. | [Transfers](../VRAMShift/Transfer.lean) · `zero_fill_exact`, `nonzero_tail` |
| Each chunk belongs to one of four lanes. If every lane checks all its slices, every requested byte in a block matches its snapshot, including a partial tail. | [Transfers](../VRAMShift/Transfer.lean) · `unique_lane`, `block_checked`, `failed_compare` |
| After a completed image-to-LLM switch and return, the image worker runs with an epoch advanced by two, assuming no further LLM demand at the second grant. | [Live protocol](../VRAMShift/Residency.lean) · `image_preemption_round_trip` |
| Live workers cannot be granted a second lease before release. Running requires restoration, copying requires drain and unmapping requires copy completion. | [Live protocol](../VRAMShift/Residency.lean) · `claim_spec`, `authenticated`, `only_after_restore`, `only_after_drain`, `only_after_copy`, `only_after_unmap_or_rollback` |
| In the strict-priority laboratory policy, every choice is pending and has highest priority. An empty choice implies no pending job. | [Policy](../VRAMShift.lean) · `choice_is_pending`, `choice_is_highest`, `no_lost_request` |
| A grant requires an idle slot. Grant numbers increase. Stale and foreign requests fail. A live layout cannot be marked finished. | [Session](../VRAMShift/Managed.lean) · `fresh_grant`, `no_early_regrant`, `stale_denied`, `foreign_denied`, `live_finish_denied` |
| After any request history, live ranges have positive sizes, fit, and do not overlap. | [Session](../VRAMShift/Managed.lean) · `history_valid` and [allocator](../VRAMShift/Pool.lean) · `member`, `nonoverlap` |
| Placement finds an available gap, obeys alignment, accounts for its charge and preserves earlier allocations. | [Allocator](../VRAMShift/Pool.lean) · `first_fit`, `alloc_complete`, `alloc_spec` |
| Free removes exactly the matching block. An immediate second free fails. An allocation followed by a free restores the exact layout. | [Allocator](../VRAMShift/Pool.lean) · `free_spec`, `reject_double_free`, `alloc_free` |
| Handoffs and other clients' requests preserve a client's layout and budget. Abstract snapshots survive interleaved writes. | [Session](../VRAMShift/Managed.lean) · `layout_isolation` and [state model](../VRAMShift.lean) · `State.isolation`, `State.private_budget` |

The Linux guardian asks the compiled policy to [admit a request](../VRAMShift/Desktop.lean) only for the running lease at the current epoch after the host has reported the driver state and observed the receive gate. The `interrupt_iff` theorem also requires an enabled row, a matching running lease and a strictly higher request priority. `interrupt_stale` rejects an earlier epoch. The proof covers those inputs. It cannot establish that a driver or a server reported them correctly.

**Trust boundary** — `vramshift-policy --managed` and `vramshift-policy --live` execute the same Lean transition functions the proofs cover. Proofs assume the pending set, sender identity and completed save notifications are truthful. The parser, compiler, supervisor, IPC, native library, OS, NVIDIA driver and physical copying remain outside the guarantees. The model reasons about the byte content of snapshots abstractly. Hardware tests check actual bytes.

## Developing with verification

- For each scheduling or allocation change, state the property in Lean and prove it against the executable function. Include a rejection case, the corresponding success case and a regression test for the previous behavior.
- Exercise the compiled protocol in [test_managed.py](../tests/test_managed.py). Its deterministic bitmap oracle is independent of the Lean gap search. Use [test_supervisor.py](../tests/test_supervisor.py) for process boundaries and [test_native.py](../tests/test_native.py) for C error handling.
- Run `./check.sh` during development. For CUDA or ABI changes, run the applicable hardware controls and record exactly which workload, environment and failure cases were exercised. Label any unverified assumption explicitly.
- When upgrading Lean, update the toolchain file and CI archive digest together. The audit allows only `propext`, `Classical.choice` and `Quot.sound` as axiom dependencies in imported project declarations.

### Compact mappings

[Compact.lean](../VRAMShift/Compact.lean) proves that admitted slices are disjoint, that releasing a base address preserves all other live slices, and that the prefix ending at the last live byte covers every such slice. Exact restoration of that prefix preserves every live read. The model takes a proposed offset as input. The C search and actual driver behavior have separate [differential and GPU tests](experiments/29-compact.md).

### Windows transfer experiments

The native action table is generated from Lean and checked by `check.sh`. The controller asks the Lean executable for the maximum size of a private preload. The proofs assume that driver operations, byte counters, mapping ownership and host backups reflect reality. No theorem treats a matching fingerprint as proof of equal data. Enabling either probabilistic option changes the assurance described above. [Experiment 15](experiments/15-tiles.md) documents coverage and rollback.

### Streaming transfers

[TransferProofs.lean](../VRAMShift/TransferProofs.lean) checks that the modeled window acknowledgement matches its epoch and limit, that increasing the limit excludes a replay of an earlier reply, and that cumulative capacity stays bounded. It also proves index separation for live slots and batch ranges, preservation of bytes on cancellation, and the coverage condition for completing an operation. These are properties of the model. The C workers, Rust controller, CUDA driver, file integrity and actual event ordering remain outside the proof. See [Experiment 17](experiments/17-stream.md) for the integration tests and their limits.
