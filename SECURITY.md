# Reporting a security problem

Use [Report a vulnerability](https://github.com/Syraxius/vramshift-unified-memory/security/advisories/new) when private vulnerability reporting is enabled. Otherwise contact the repository owner privately. Avoid public issues for sensitive details. Include the affected commit, component, impact and the smallest safe reproduction. Use disposable data.

Run only trusted local applications and inspect their executable, working folder and environment. The selected CUDA worker loads native code into its own process. The launcher runs with your user permissions. It cannot sandbox a program. Keep credentials in separate access-controlled files and use file references in presets. Configuration XML and ordinary server logs can contain private information.

Diagnostics use an allowlist of platform and numeric counters. The hardware kit writes a local report and uploads nothing. Inspect the report before sending it. Never share raw logs, environment blocks, credentials, prompts, memory dumps or snapshots. Stop using the affected build if process identity, memory integrity or package provenance is uncertain.
