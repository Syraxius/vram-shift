#!/usr/bin/env bash
# Separate artifacts so that a benchmark never overwrites a DLL in use by a server.
set -euo pipefail
cd "$(dirname "$0")/.."
include=${CUDA_INCLUDE:-'/mnt/c/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.3/include'}
mkdir -p build/restore
flags=(-target x86_64-windows-gnu -std=gnu11 -O2 -Wall -Wextra -Werror -I"$include")
zig cc "${flags[@]}" -Wno-unused-function experiment/restore_bench.c -o build/restore/bench.exe
zig cc "${flags[@]}" -Wno-unused-function experiment/compact_bench.c -lshell32 -o build/restore/compact.exe
if [[ -d build/minhook-c3fcafdc10146beb5919319d0683e44e3c30d537 ]]; then
    mh=build/minhook-c3fcafdc10146beb5919319d0683e44e3c30d537
    zig cc "${flags[@]}" -DNVSB_APP -DNVSB_INFERENCE -I"$mh/include" \
        -c experiment/live_windows.c -o build/restore/apps.obj
    zig cc -target x86_64-windows-gnu -O2 -shared build/restore/apps.obj \
        "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/restore/nvsb-apps.dll
fi
