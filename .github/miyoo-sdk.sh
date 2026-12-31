#!/bin/sh
# Linux core releases need the handheld's headers and libraries. Extract the
# AArch64-hosted toolchain without running the image or mounting the checkout.
set -eu

out=target/miyoo
digest=5cb41af18e558c3098153c12e677cb3f23966c037a8414e20923cab6877e8b4b
image=ghcr.io/lessui-hq/union-miyoomini-toolchain@sha256:$digest
sdk=$PWD/$out/sdk-$digest
if [ ! -d "$sdk" ]; then
    mkdir -p "$out"
    (
        tmp=$(mktemp -d "$out/sdk.XXXXXXXX")
        container=
        trap 'rm -rf "$tmp"; if [ -n "$container" ]; then docker rm "$container" >/dev/null; fi' EXIT
        container=$(docker create --platform linux/arm64 "$image" /bin/true)
        docker cp "$container:/opt/miyoomini-toolchain/." "$tmp"
        mv -T "$tmp" "$sdk"
    )
fi
printf '%s\n' "$sdk"
