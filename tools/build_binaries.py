"""Shared native and cross-build helpers for libretro core archives."""

import os
from pathlib import Path
import shutil
import subprocess

from package_core import ANDROID_RUSTFLAGS, TARGETS, check_library


LINUX = "x86_64-unknown-linux-gnu"
LINUX_ARM64 = "aarch64-unknown-linux-gnu"
ANDROID = "aarch64-linux-android"
ARMV7 = "armv7-unknown-linux-gnueabihf"
# First enabled consumer of a profile checks freshness, in this order.
PLATFORMS = {
    LINUX: "linux-x86_64",
    "aarch64-apple-darwin": "macos-arm64",
    "x86_64-pc-windows-msvc": "windows-x86_64",
    ANDROID: "android-arm64",
    LINUX_ARM64: "linux-arm64",
    ARMV7: "linux-armv7",
}
HOSTS = {triple: name for triple, name in PLATFORMS.items() if triple not in (ANDROID, ARMV7)}
EXPORTS = set("""
    api_version init deinit get_system_info get_system_av_info set_environment
    set_video_refresh set_audio_sample set_audio_sample_batch set_input_poll
    set_input_state set_controller_port_device reset run serialize_size serialize
    unserialize cheat_reset cheat_set load_game load_game_special unload_game
    get_region get_memory_data get_memory_size
""".split())


def run(*args, cwd, env=None, timeout=120):
    # A cold core build (particularly under emulation) can take many minutes.
    if args[0] == "cargo":
        timeout = 2700
    subprocess.run(args, cwd=cwd, env=env, check=True, timeout=timeout)


def build_env(root):
    env = os.environ.copy()
    for key in ("RUSTFLAGS", "CARGO_BUILD_TARGET", "CARGO_TARGET_DIR"):
        env.pop(key, None)
    mappings = [(Path.home(), "/home/build"), (root, "/src")]
    # rustc applies the last matching prefix first. Preserve paths with spaces.
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
        f"--remap-path-prefix={path}={alias}" for path, alias in mappings
    )
    return env


def library(source, stem, out, target):
    name = stem + TARGETS[target]
    original = name if target == "windows-x86_64" else f"lib{stem}{Path(name).suffix}"
    dest = out / name
    shutil.copy2(source / original, dest)
    if target == "macos-arm64":
        run("install_name_tool", "-id", f"@rpath/{name}", dest, cwd=out)
        run("codesign", "--force", "--sign", "-", dest, cwd=out)
    check_library(dest.read_bytes(), target)
    return dest


def probe_name(port):
    return "conformance.sfc" if port == "snes" else f"conformance.{port}"


def android_env(env, tools):
    cc = str(tools / "aarch64-linux-android24-clang")
    # Cargo ignores the target's own RUSTFLAGS variable when this one is set.
    flags = "\x1f".join([env["CARGO_ENCODED_RUSTFLAGS"], ANDROID_RUSTFLAGS])
    return dict(env, CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER=cc, CARGO_ENCODED_RUSTFLAGS=flags,
                CC_aarch64_linux_android=cc, AR_aarch64_linux_android=str(tools / "llvm-ar"))


def check_exports(exports):
    functions = {fields[-1] for line in exports.splitlines()
                 if len(fields := line.split()) >= 2 and fields[-2] == "T"}
    missing = {"retro_" + name for name in EXPORTS} - functions
    if missing:
        raise ValueError(f"missing libretro exports: {sorted(missing)}")
