#!/bin/sh
# Offscreen software-driver coverage, not a substitute for sdk:graphics.
set -eu
test "$(uname -s)" = Linux || { echo 'Requires Linux and Mesa' >&2; exit 1; }

# Mesa packages may qualify the manifest with an architecture suffix.
if test -z "${VK_DRIVER_FILES:-}"; then
    set -- /usr/share/vulkan/icd.d/lvp_icd*.json
    if test "$#" != 1 || ! test -f "$1"; then
        echo 'Set VK_DRIVER_FILES to one installed lavapipe ICD manifest' >&2
        exit 1
    fi
    export VK_DRIVER_FILES="$1"
fi
export LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=surfaceless
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export XDG_RUNTIME_DIR="$work"

# Cargo accepts filters matching no tests. Require a passing test per filter,
# including in the separate process with the Vulkan driver disabled.
probes() {
    cargo test --locked -p retroflux-libretro --features gpu,gl,gles,vulkan --lib -- \
        --ignored --test-threads=1 --format pretty "$@" >"$work/results" || {
        tail -100 "$work/results" >&2
        exit 1
    }
    tail -100 "$work/results"
    for probe do
        if ! grep -q "^test .*::$probe.* ok$" "$work/results"; then
            echo "Missing Mesa probe: $probe" >&2
            exit 1
        fi
    done
}

probes software_devices_are_opt_in optional_features_are_reported discarded_resize \
    vulkan_negotiation_and_gpu_round_trip hardware::gles::tests:: hardware::tests:: \
    resize_retires_framebuffer resized_frames_publish hardware::native::tests:: \
    vulkan::native::pipeline::pixels:: vulkan::native::scene::pixels::

# Run the no-ICD fallback in a fresh process: both Vulkan and EGL cache state.
MESA_GL_VERSION_OVERRIDE=2.1 MESA_GLES_VERSION_OVERRIDE=2.0 VK_DRIVER_FILES=/dev/null \
    probes auto_prefers_available_gles

# Build and load only this checkout's matching cdylib. The parity test checks
# each backend, including the actual frame format to catch pixel fallback.
apis=gl,vulkan,gles30,gles31,gles32
cargo build --locked -p retroflux-pulse-libretro --features "$apis"
cargo test --locked -p retroflux-pulse-libretro --features "$apis" --test graphics -- \
    --ignored --nocapture --test-threads=1
