#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash experiment/build_windows_tool.sh
model=build/nvsb-micro.gguf
sha=2eda49203f2f044f3dddf29a7dd7cc861ef5a0340f518a19613d73ba6d9c06b6
if [[ ! -f "$model" ]]; then
    tmp=$(mktemp build/stories.XXXXXX)
    trap 'rm -f -- "$tmp"' EXIT
    curl --fail --location --silent --show-error --max-time 120 --retry 2 \
        https://huggingface.co/ggml-org/models/resolve/main/tinyllamas/stories15M-q8_0.gguf -o "$tmp"
    echo "$sha  $tmp" | sha256sum -c -
    mv -n -- "$tmp" "$model"
fi
echo "$sha  $model" | sha256sum -c -
python.exe -B "$(wslpath -w "$PWD/experiment/live.py")" \
    --lean "$PWD/.lake/build/bin/vramshift-policy" --distro "$WSL_DISTRO_NAME" "$@"
