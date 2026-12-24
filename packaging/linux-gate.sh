#!/usr/bin/env bash
# Link against an absolute driver SONAME without shipping driver binaries
# or requiring an NVIDIA SDK on the build host. The loader resolves all
# other symbols against that dependency. Only libcuda.so.1 goes on the path.
set -euo pipefail
out=$1
driver=$2
[[ $driver = /* && $driver != *,* ]]
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
printf 'void link_only(void) {}\n' | cc -shared -fPIC -x c - \
    "-Wl,-soname,$driver" -o "$work/driver.so"
mkdir -p "$out"
cc -O2 -fPIC -shared -pthread -Wall -Wextra -Werror -DVRAMSHIFT_LIVE \
    -Wl,-Bsymbolic-functions -Wl,-soname,libcuda.so.1 -Wl,-z,nodelete \
    experiment/auto_linux.c -Wl,--no-as-needed "$work/driver.so" -Wl,--as-needed \
    -ldl -o "$out/libcuda.so.1"
readelf -d "$out/libcuda.so.1" | grep -F "[$driver]" >/dev/null
