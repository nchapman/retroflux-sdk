#!/bin/sh
# Run the native build and libretro probe on the handheld glibc baseline,
# not the newer Ubuntu runner. Mount the runner's pinned Rust (and LLVM tools).
set -eu

rust=$1
source=$2
output=$3
product=$4
shift 4
recipe=$(cd "$(dirname "$0")/.." && pwd)
image=quay.io/pypa/manylinux_2_28_aarch64@sha256:b646bdac16619cbb3eb9aa48439b707942ec821a51803d12df3478cb1c2739cb

if [ "$product" = retroflux-gba ]; then
    image=$(docker build -q --platform linux/arm64 --build-arg BASE="$image" - \
        < "$recipe/.github/linux-arm64-gba.Dockerfile")
fi

exec docker run --rm --platform linux/arm64 --network none --user "$(id -u):$(id -g)" \
    -v "$rust:/rust:ro" -v "$recipe/tools:/recipe/tools:ro" \
    -v "$source:/source:ro" -v "$output:/dist" \
    -e HOME=/tmp -e CARGO_NET_OFFLINE=true -e GITHUB_ACTIONS \
    --entrypoint /bin/bash "$image" -ec '
        export PATH=/rust/bin:/opt/python/cp313-cp313/bin:$PATH
        exec python -B /recipe/tools/release_build.py --source /source --output /dist "$@"
    ' build --product "$product" "$@"
