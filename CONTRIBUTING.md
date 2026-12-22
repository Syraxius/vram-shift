# Contributing to VRAMShift Unified Memory

Start with a reproducible failure or one supported workload. Especially useful changes include deterministic fixture reductions, additional card reports, coverage of a CUDA call, or a smaller and clearer proof.

- Run `./check.sh` from the repository root for Lean, documentation links, evidence replay and CPU tests. For desktop changes run `npm run build` then `npm test` from `desktop`. Use `./tray/build.ps1` on Windows for changes to the legacy tray.
- [Build the kits](docs/release.md) for controller, CLI, native or packaging changes. Each package runs [a headless round trip](packaging/agent_smoke.py) in a disposable catalog. See the [repository map](docs/README.md#repository-map).
- Pair policy changes with a theorem over the executable definition, a positive test and a rejected input. Include an adversarial ordering for protocol changes.
- Document the exact OS, driver, card, app build, launch order, workflow and commit for hardware claims. Include samples and failures. Label simulations and historical observations.
- Review every file before sharing. Exclude secrets, prompts, model files, snapshot memory, local configuration, personal paths and unrelated app logs. Use the [security instructions](SECURITY.md) for sensitive reports.

Contributions are accepted under [Apache 2.0](LICENSE). Keep third-party notices intact. The experimental alpha is undergoing qualification. See the [support guide](docs/support.md) and [identity guidelines](docs/identity.md).
