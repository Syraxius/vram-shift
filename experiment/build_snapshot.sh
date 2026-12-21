#!/usr/bin/env bash
# Windows x64 microbenchmark only. No changes to either app kit.
set -euo pipefail
cd "$(dirname "$0")/.."
cuda=${CUDA_ROOT:-'/mnt/c/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.3'}
nv=${NVCOMP_ROOT:?Set NVCOMP_ROOT to the nvidia/nvcomp directory of the Windows 4.2.0.14 wheel}
out=build/snapshot
test -f "$nv/nvcomp.dll"
mkdir -p "$out/nvcomp"
# The Windows wheel ships ans.h but omits these two generated includes.
# The batched C interface needs only the import qualifier.
printf '#define NVCOMP_EXPORT __declspec(dllimport)\n' > "$out/nvcomp_export.h"
: > "$out/nvcomp/version.h"
cat > "$out/nvcomp.def" <<'EOF'
LIBRARY nvcomp.dll
EXPORTS
nvcompBatchedANSCompressGetMaxOutputChunkSize
nvcompBatchedANSCompressGetTempSize
nvcompBatchedANSDecompressGetTempSize
nvcompBatchedANSCompressAsync
nvcompBatchedANSDecompressAsync
EOF
zig dlltool -m i386:x86-64 -d "$out/nvcomp.def" -l "$out/nvcomp.lib"
zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -Wall -Wextra -Werror \
    -Wno-unused-function -Wno-macro-redefined -municode \
    -I"$cuda/include" -I"$nv/include" -I"$out" experiment/snapshot_bench.c \
    "$out/nvcomp.lib" "$cuda/lib/x64/nvrtc.lib" -o "$out/snapshot_bench.exe"
