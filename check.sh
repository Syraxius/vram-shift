#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
# Local, unprivileged toolchains are optional. No changes to the login shell.
version=$(sed 's/.*:v//' lean-toolchain)
if [[ -x "$HOME/.cache/lean-local/lean-$version-linux/bin/lake" ]]; then
  export PATH="$HOME/.cache/lean-local/lean-$version-linux/bin:$PATH"
fi
if ! command -v zig >/dev/null; then
  export PATH="$HOME/.cache/nvsb-tools/zig-x86_64-linux-0.14.1:$PATH"
fi
lake build vramshift-policy VRAMShift.Transfer VRAMShift.TransferProofs VRAMShift.UnifiedProofs VRAMShift.Remote VRAMShift.Affine
lake env leanchecker --verbose VRAMShift Main VRAMShift.Transfer VRAMShift.TransferProofs VRAMShift.UnifiedProofs VRAMShift.Remote VRAMShift.Affine
lake env lean -DwarningAsError=true tests/Audit.lean
lake env lean -DwarningAsError=true tests/Policy.lean
lake env lean -DwarningAsError=true --run tray/Generate.lean | diff -u tray/Policy.g.cs -
lake env lean -DwarningAsError=true --run experiment/Eligibility.lean | diff -u experiment/eligible.h -
lake env lean -DwarningAsError=true --run experiment/Automatic.lean | diff -u experiment/automatic.h -
cargo fmt --manifest-path runtime/Cargo.toml --check
VRAMSHIFT_TEST_LEAN=1 cargo test --locked --manifest-path runtime/Cargo.toml
python3 -B tests/protocol.py
python3 -B tools/three_way_chart.py | diff -u docs/media/three-way.svg -
python3 -B tools/benchmark_charts.py --check
python3 -B tools/evaluate.py --os windows >/dev/null
python3 -B -m unittest discover -s tests -v
if [[ ${1:-} == --live ]]; then
  shift
  bash experiment/live-check.sh "$@"
elif [[ $# -gt 0 ]]; then
  bash experiment/build.sh "$@"
  python3 experiment/run.py "$@"
fi
