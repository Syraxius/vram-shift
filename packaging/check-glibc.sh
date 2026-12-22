#!/usr/bin/env bash
# Check the extracted release. A working CLI alone cannot catch an incompatible
# library that the driver loads only when the user launches a managed app.
set -euo pipefail
export LC_ALL=C
cd "${1:?Expected an extracted Linux kit}"
failed=0
for file in VRAMShift vramshiftctl build/vramshift-policy build/*.so; do
    version=$(readelf --version-info "$file" | grep -oE 'GLIBC_[0-9.]+' | sort -V | tail -1)
    echo "$file $version"
    if dpkg --compare-versions "${version#GLIBC_}" gt 2.35; then
        echo "Cannot load $file on the glibc 2.35 baseline" >&2
        failed=1
    fi
done
exit "$failed"
