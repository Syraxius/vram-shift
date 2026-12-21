#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../desktop"
npm ci
npm run build
cargo build --locked --release --features tauri/custom-protocol --manifest-path src-tauri/Cargo.toml "$@"
