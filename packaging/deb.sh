#!/usr/bin/env bash
# Reuse the verified portable tree. No maintainer scripts, post-install launch,
# user configuration or network traffic during installation.
set -euo pipefail
stage=$(realpath "$1")
output=$(realpath -m "$2")
repo=$(git rev-parse --show-toplevel)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
root=$tmp/package
app=$root/opt/vramshift
install -d "$app" "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/applications" "$tmp/debian"
cp -a "$stage/." "$app/"
ln -s /opt/vramshift/vramshiftctl "$root/usr/bin/vramshiftctl"
ln -s /opt/vramshift/VRAMShift "$root/usr/bin/VRAMShift"
install -Dm644 "$repo/desktop/src-tauri/icons/icon.png" "$root/usr/share/pixmaps/vramshift.png"
cat > "$root/usr/share/applications/io.github.syraxius.vramshift.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=VRAMShift Unified Memory
Comment=Share one NVIDIA GPU across local AI apps
Exec=/opt/vramshift/VRAMShift
Icon=vramshift
Terminal=false
Categories=Utility;
EOF
version=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"].replace("-", "~"))' "$stage/manifest.json")
revision=$(git rev-parse --short=12 HEAD)
stamp=$(git log -1 --format=%ct)
cd "$tmp"
cat > debian/control <<'EOF'
Source: vramshift
Section: utils
Priority: optional
Maintainer: VRAMShift Unified Memory contributors <noreply@github.com>

Package: vramshift
Architecture: amd64
Description: Local GPU sharing for NVIDIA workloads
EOF
# Derive versioned library dependencies for the actual distribution used to build.
deps=$(dpkg-shlibdeps -O "$app/VRAMShift" "$app/vramshiftctl" "$app"/build/{activity.so,managed.so,allocator.so,libnvsb.so,vramshift-policy} | sed -n 's/^shlibs:Depends=//p')
test -n "$deps"
cat > "$root/DEBIAN/control" <<EOF
Package: vramshift
Version: $version~dev$stamp.$revision
Architecture: amd64
Section: utils
Priority: optional
Maintainer: VRAMShift Unified Memory contributors <noreply@github.com>
Homepage: https://github.com/Syraxius/vramshift-unified-memory
Depends: $deps, libayatana-appindicator3-1
Description: Share an NVIDIA GPU across local AI apps
 Run supported CUDA workloads on one GPU. Includes the desktop launcher,
 agent CLI and scheduling policy. Requires an existing NVIDIA driver.
EOF
dpkg-deb --root-owner-group -Zxz --build "$root" "$output"
# Inspect the finished artifact without touching the system package database.
dpkg-deb --extract "$output" "$tmp/check"
test "$(dpkg-deb -f "$output" Architecture)" = amd64
for name in VRAMShift vramshiftctl; do
    test "$(readlink "$tmp/check/usr/bin/$name")" = "/opt/vramshift/$name"
    test -x "$tmp/check/opt/vramshift/$name"
done
diff -r "$stage" "$tmp/check/opt/vramshift"
"$tmp/check/opt/vramshift/vramshiftctl" check
cd "$(dirname "$output")"
sha256sum "$(basename "$output")" > "$output.sha256"
