#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
include=${CUDA_INCLUDE:-'/mnt/c/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.3/include'}
rev=c3fcafdc10146beb5919319d0683e44e3c30d537 # MinHook v1.3.4
sha=31757833475be039c16359d4e276e718db6ba2ba61a6b870053a112106015822
mh=build/minhook-$rev
archive=build/minhook.tar.gz
if [[ ! -f "$archive" ]]; then
    curl -fsSL --retry 2 "https://codeload.github.com/TsudaKageyu/minhook/tar.gz/$rev" -o "$archive.tmp"
    mv "$archive.tmp" "$archive"
fi
echo "$sha  $archive" | sha256sum -c -
tar -xzf "$archive" -C build
cp "$mh/LICENSE.txt" build/MinHook-LICENSE.txt
zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
    -I"$mh/include" -c experiment/windows_tool.c -o build/windows_tool.obj
zig cc -target x86_64-windows-gnu -O2 -shared build/windows_tool.obj \
    "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-test.dll
zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
    -I"$mh/include" -c experiment/live_windows.c -o build/live_windows.obj
zig cc -target x86_64-windows-gnu -O2 -shared build/live_windows.obj \
    "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-live.dll
if [[ " $* " == *" --inference "* ]]; then
    zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
        -DNVSB_INFERENCE -I"$mh/include" -c experiment/live_windows.c -o build/inference.obj
    zig cc -target x86_64-windows-gnu -O2 -shared build/inference.obj \
        "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-inference.dll
    if [[ " $* " == *" --graph-pacing "* || " $* " == *" --graph-crossover "* ]]; then
        test_flags=(-DVRAMSHIFT_GRAPH_PACING)
        if [[ " $* " == *" --graph-crossover "* ]]; then
            test_flags+=(-DVRAMSHIFT_GRAPH_CROSSOVER)
        fi
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP "${test_flags[@]}" -I"$mh/include" -c experiment/live_windows.c -o build/pacing.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/pacing.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-pacing.dll
    fi
    if [[ " $* " == *" --trace-copies "* ]]; then
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP -DVRAMSHIFT_TRACE_COPIES -I"$mh/include" -c experiment/live_windows.c -o build/trace-copies.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/trace-copies.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-trace-copies.dll
    fi
    if [[ " $* " == *" --fixed-input "* ]]; then
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP -DVRAMSHIFT_FIXED_INPUT -I"$mh/include" -c experiment/live_windows.c -o build/fixed-input.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/fixed-input.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/fixed-input.dll
    fi
    if [[ " $* " == *" --pressure-lab "* ]]; then
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP -DVRAMSHIFT_PRESSURE_LAB -I"$mh/include" -c experiment/live_windows.c -o build/pressure-lab.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/pressure-lab.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/pressure-lab.dll
    fi
    if [[ " $* " == *" --volume "* ]]; then
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP -DVRAMSHIFT_TRACE_VOLUME -I"$mh/include" -c experiment/live_windows.c -o build/volume.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/volume.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-volume.dll
    fi
    if [[ " $* " == *" --costs "* ]]; then
        zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
            -DNVSB_INFERENCE -DNVSB_APP -DNVSB_COSTS -I"$mh/include" -c experiment/live_windows.c -o build/costs.obj
        zig cc -target x86_64-windows-gnu -O2 -shared build/costs.obj \
            "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-costs.dll
    fi
    zig cc -target x86_64-windows-gnu -std=gnu11 -O2 -g0 -Wall -Wextra -Werror -I"$include" \
        -DNVSB_INFERENCE -DNVSB_APP -DVRAMSHIFT_RETURN_WINDOW -I"$mh/include" -c experiment/live_windows.c -o build/apps.obj
    zig cc -target x86_64-windows-gnu -O2 -shared build/apps.obj \
        "$mh"/src/{buffer,hook,trampoline,hde/hde64}.c -lshell32 -o build/nvsb-apps.dll
    # Keep the old pressure-test filename as an alias of the packaged worker.
    if [[ " $* " == *" --return-window "* ]]; then
        cp build/nvsb-apps.dll build/nvsb-return-window.dll
    fi
fi
