# VRAMShift Unified Memory controller

`vramshiftctl` runs the [agent CLI](../docs/cli.md), the desktop's JSON requests and the supervisor that owns launched apps. The supervisor starts on demand. It closes shortly after the last app exits. Closing the desktop leaves the supervisor running.

## Build and test

Use Rust 1.91 or newer. From the repository root run `./check.sh` to build the pinned Lean policy, check proofs and exercise the Rust implementation and reference tests. For a quick local build use `cargo build --locked --manifest-path runtime/Cargo.toml`. Use a [complete kit](../docs/alpha.md#reproduce-the-desktop) for managed launches. The policy and native libraries are resolved relative to the controller executable.

| Component | Responsibility |
| --- | --- |
| [Catalog](src/catalog.rs) and [CLI](src/cli.rs) | Versioned app definitions, XML migration, revision checks, batch previews and redacted status |
| [Session](src/session.rs) | Per-user command serialization, child ownership and instance-specific stop requests |
| [Policy](src/policy.rs) | Ask the compiled Lean process for decisions and replay acknowledged transitions after a policy exit |
| [Windows](src/windows.rs) and [process creation](src/spawn.rs) | Child-specific control pipes, memory reservations, safe-point handoff, transfer counters and pressure retries |
| [Linux](src/linux.rs) | Receive counters and driver checkpoints for idle loopback servers |
| [Service probes](src/server.rs) | Verify the listener belongs to the launched process and check readiness and idle state |
| [Kit checks](src/kit.rs) and [Linux installation](src/install.rs) | Inventory, isolated test workers, version switching and rollback |

The Lean proofs cover the [policy model](../VRAMShift). Rust process management, I/O, CUDA driver calls and the native interception library are tested separately. Policy replay does not resend CUDA commands or reconstruct a lost supervisor.

The [desktop fixture](../packaging/controller_smoke.py) and [CLI fixture](../packaging/agent_smoke.py) use isolated profiles. The [Windows protocol test](../packaging/gate_smoke.py) uses simulated CUDA events and a local HTTP server. Hardware qualification also needs [real app requests](../docs/agents.md#verify-a-real-handoff) against the exact build.

Python remains a development dependency for the build scripts, test harnesses, historical comparisons and optional PyTorch experiments. The Windows [Basalt adapter](../experiment/basalt_host.py) runs inside Basalt's own Python environment and forwards the handles to its engine. The kits ship no Python interpreter. Existing Python controllers in `experiment/` support reference tests and are excluded from the kits.
