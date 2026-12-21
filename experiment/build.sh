#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
include=${CUDA_INCLUDE:-/usr/local/cuda/include}
if [[ ! -f "$include/cuda.h" && -x "$(command -v wslpath || true)" ]]; then
  include=$(wslpath -u "$(printenv CUDA_PATH || true)" 2>/dev/null || true)/include
  if [[ ! -f "$include/cuda.h" ]]; then
    include='/mnt/c/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.3/include'
  fi
fi
[[ -f "$include/cuda.h" ]] || { echo "Set CUDA_INCLUDE to the directory with cuda.h" >&2; exit 1; }
flags=(-std=gnu11 -O2 -Wall -Wextra -Werror -shared -I"$include" experiment/slot.c)
zig cc -target x86_64-linux-gnu.2.31 "${flags[@]}" -fPIC -ldl -o build/libnvsb.so
zig cc -target x86_64-windows-gnu "${flags[@]}" -o build/nvsb.dll
if [[ " $* " == *" --transparent "* ]]; then
  CUDA_INCLUDE="$include" bash experiment/build_windows_tool.sh
fi
