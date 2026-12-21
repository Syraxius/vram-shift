#!/usr/bin/env bash
# Clean CI cross-build. The CUDA wheel supplies headers only.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build/tools
cat > build/tools/requirements.txt <<'REQ'
ziglang==0.14.1 --hash=sha256:6eb9d4d759b292c83810dbee2e9e8e3fbfbf01d864e6e9811bae711fd74e1c2f
nvidia-cuda-runtime-cu12==12.3.101 --hash=sha256:04604679ddca6acb96c76a7a9306282cddc16981f92e148e2dfe227078883cda
REQ
python3 -m pip install --only-binary=:all: --no-deps --require-hashes -r build/tools/requirements.txt --target build/tools
export PATH="$PWD/build/tools/ziglang:$PATH"
export CUDA_INCLUDE="$PWD/build/tools/nvidia/cuda_runtime/include"
case "${1:-all}" in
  windows) bash experiment/build_windows_tool.sh --inference ;;
  linux) bash experiment/build.sh && bash packaging/linux.sh ;;
  all) bash experiment/build.sh && bash experiment/build_windows_tool.sh --inference && bash packaging/linux.sh ;;
  *) exit 2 ;;
esac
