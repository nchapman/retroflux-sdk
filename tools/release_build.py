"""Build release ZIPs from one trusted, extracted, vendored source archive."""

import argparse
from contextlib import ExitStack
import ctypes as c
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
import zipfile

import build_binaries as binaries
import pgo
import release_notices
import release_source
import release_targets
from build_binaries import ARMV7, LINUX, LINUX_ARM64
from package_core import NUMBER, SAVESTATE_FEATURES, regular


DC = "retroflux-dc"
NG = "retroflux-ng"
GENESIS = "retroflux-genesis"  # Original release tags
MD = "retroflux-md"
PICO = "retroflux-pico"  # Original release tags
P8 = "retroflux-p8"
PSX = "retroflux-psx"
LICENSES = {
    **{f"retroflux-{port}": "GPL-2.0-only" for port in ("gb", "gba", "nes", "snes")},
    DC: "GPL-2.0-only",
    NG: "FBNeo and Genesis Plus GX (non-commercial; see notices)",
    GENESIS: "Genesis Plus GX (non-commercial; see LICENSE-Genesis-Plus-GX.txt)",
    MD: "Genesis Plus GX (non-commercial; see LICENSE-Genesis-Plus-GX.txt)",
    PICO: "MIT",
    P8: "MIT",
    PSX: "GPL-2.0-or-later",
}


# Independent core archives don't contain Lab. Query the same libretro ABI as
# Lab's core-info command, in a child so Windows releases the DLL after use.
class SystemInfo(c.Structure):
    _fields_ = [("name", c.c_char_p), ("version", c.c_char_p), ("extensions", c.c_char_p),
                ("fullpath", c.c_bool), ("block_extract", c.c_bool)]


class Game(c.Structure):
    _fields_ = [("path", c.c_char_p), ("data", c.c_char_p), ("size", c.c_size_t),
                ("meta", c.c_char_p)]


def smoke(core, rom):
    frames = 0
    shutdown = False

    def environment(command, data):
        nonlocal shutdown
        if command == 7:  # RETRO_ENVIRONMENT_SHUTDOWN
            shutdown = True
        # SET_PIXEL_FORMAT, SET_SUPPORT_NO_GAME, SET_SYSTEM_AV_INFO, SET_GEOMETRY
        return command in (10, 18, 32, 37)

    def video(data, width, height, pitch):
        nonlocal frames
        if data and width and height and pitch:
            frames += 1

    # Keep all callback objects alive until deinit. Never offer a system directory.
    callbacks = {
        "environment": c.CFUNCTYPE(c.c_bool, c.c_uint, c.c_void_p)(environment),
        "video_refresh": c.CFUNCTYPE(None, c.c_void_p, c.c_uint, c.c_uint, c.c_size_t)(video),
        "audio_sample_batch": c.CFUNCTYPE(c.c_size_t, c.c_void_p, c.c_size_t)(lambda _, n: n),
        "input_poll": c.CFUNCTYPE(None)(lambda: None),
        "input_state": c.CFUNCTYPE(c.c_int16, *([c.c_uint] * 4))(lambda *_: 0),
    }
    for name, callback in callbacks.items():
        setter = getattr(core, "retro_set_" + name)
        setter.restype = None
        setter(callback)
    game = None
    if rom:
        data = Path(rom).read_bytes()
        game = Game(rom.encode(), data, len(data), None)
    core.retro_load_game.restype = c.c_bool
    core.retro_init()
    if not core.retro_load_game(c.byref(game) if game else None):
        raise ValueError("core rejected smoke input")
    for _ in range(3):
        core.retro_run()
    core.retro_unload_game()
    core.retro_deinit()
    if shutdown or frames != 3:
        raise ValueError(f"core smoke failed: {frames} frames, shutdown={shutdown}")


def inspect_core(path, product, rom):
    core = c.CDLL(path)
    for name in binaries.EXPORTS:
        getattr(core, "retro_" + name)
    for name in ("init", "deinit", "get_system_info", "run", "unload_game"):
        getattr(core, "retro_" + name).restype = None
    if core.retro_api_version() != 1:
        raise ValueError("expected libretro API version 1")
    info = SystemInfo()
    core.retro_get_system_info(c.byref(info))
    result = [info.name.decode(), info.version.decode(), info.extensions.decode(), info.fullpath]
    if product != PSX:  # PSX requires private firmware.
        smoke(core, rom)
    return result


def probe(core, product, src, work, env):
    rom = ""
    if product not in (MD, GENESIS, PSX, DC, NG):
        port = product.removeprefix("retroflux-")
        rom = work / ("conformance.p8.png" if product in (P8, PICO) else binaries.probe_name(port))
        if port == "gba":
            binaries.run(sys.executable, "tools/mkrom.py", "tests/probes/conformance.s", rom, cwd=src)
        else:
            binaries.run("cargo", "run", "--frozen", "--release", "--example", "conformance",
                        "--", rom, cwd=src, env=env)
    code = "import json, sys, release_build as r; print(json.dumps(r.inspect_core(*sys.argv[1:])))"
    return json.loads(subprocess.check_output(
        [sys.executable, "-B", "-c", code, core, product, rom],
        cwd=Path(__file__).resolve().parent, timeout=120))


def render_info(meta, product, version, target, abi):
    name, actual, extensions, fullpath = abi
    # These ports' initial core-info files omit the optional license field.
    if product in (DC, NG):
        meta = {"license": LICENSES[product], **meta}
    legacy = product == PICO and release_notices.legacy_pico(version, meta["license"])
    if (meta["id"] != product.replace("-", "_") or name != meta["expected_name"]
            or name.lower().replace(" ", "-") != product or actual != version
            or (not legacy and meta["license"] != LICENSES[product])):
        raise ValueError("unexpected core identity, version or license")
    # Pre-CD Genesis tags take cartridge bytes and have no firmware entries.
    sega_cd = product in (MD, GENESIS) and "chd" in extensions.split("|")
    if (not re.fullmatch(r"[a-z0-9]+(?:\|[a-z0-9]+)*", extensions)
            or fullpath != (product in (PSX, DC) or sega_cd) or meta["savestate"] is not True
            or meta["supports_no_game"] is not (product in (MD, GENESIS, "retroflux-gba", DC, NG))):
        raise ValueError("unexpected core capabilities")
    features = meta.get("savestate_features", "basic")
    if features not in SAVESTATE_FEATURES:
        raise ValueError("invalid savestate_features")
    if product in (DC, NG) and extensions != ("chd" if product == DC else "zip"):
        raise ValueError("unexpected core extensions")
    if product in (P8, PICO) and extensions != "png":
        raise ValueError("unexpected PICO-8 extensions")
    firmware = meta.get("firmware", [])
    if product == PSX:
        if (len(firmware) != 1 or firmware[0]["name"] != "scph5501.bin"
                or firmware[0]["required"] is not True):
            raise ValueError("expected required PSX firmware scph5501.bin")
        # Linux supplies the ABI for both cross builds. Validate it before
        # removing the directory-based formats unavailable on Android.
        if target in ("linux-x86_64", "linux-arm64", "linux-armv7", "macos-arm64", "android-arm64"):
            if extensions not in ("chd|cue|bin", "chd|cue|bin|m3u"):
                raise ValueError("unexpected PSX extensions")
            if target == "android-arm64":
                extensions = "chd|bin"
        elif extensions != "chd|bin":
            raise ValueError("unexpected PSX extensions")
    elif product == NG:
        # The board self-test needs no BIOS. Cartridge ZIPs require neogeo.zip.
        firmware = meta.get("firmware", [dict(name="neogeo.zip", required=False,
                                               description="Neo Geo MVS BIOS (required for games)")])
        if len(firmware) != 1 or firmware[0]["name"] != "neogeo.zip" or firmware[0]["required"] is not False:
            raise ValueError("expected optional NG firmware neogeo.zip")
    elif sega_cd:
        expected = {"bios_CD_U.bin", "bios_CD_J.bin", "bios_CD_E.bin", "ggenie.bin",
                    "areplay_32k.bin", "areplay_64k.bin", "sk.bin", "sk2chip.bin"}
        if (len(firmware) != len(expected) or {f["name"] for f in firmware} != expected
                or any(f["required"] is not False for f in firmware)):
            raise ValueError("expected optional Sega CD BIOS and lock-on ROMs")
    elif firmware:
        raise ValueError("unexpected firmware")

    fields = dict(display_name=meta["display_name"], corename=name, display_version=actual,
                  categories="Emulator", systemname=meta["systemname"])
    for key in ("manufacturer", "systemid", "license", "authors", "database"):
        if key in meta:
            fields[key] = meta[key]
    fields.update(supported_extensions=extensions.split("|"), needs_fullpath=str(fullpath).lower(),
                  supports_no_game=str(meta["supports_no_game"]).lower(), savestate="true",
                  savestate_features=features, firmware_count=len(firmware))
    for i, item in enumerate(firmware):
        fields[f"firmware{i}_path"] = item["name"]
        fields[f"firmware{i}_desc"] = item["description"]
        fields[f"firmware{i}_opt"] = str(not item["required"]).lower()
    lines = []
    for key, value in fields.items():
        if key == "firmware_count":
            lines.append(f"{key} = {value}\n")
            continue
        parts = value if isinstance(value, list) else [value]
        if not parts or any(not v or v.strip() != v or not v.isprintable() or re.search(r'["\\#|]', v)
                            for v in parts):
            raise ValueError(f"invalid .info value for {key}")
        joined = "|".join(parts)
        lines.append(f'{key} = "{joined}"\n')
    return "".join(lines).encode()


NOTICE = re.compile(r"(?:^|[-_.])(?:UNLICENSE|LICENSE|COPYING|NOTICE|COPYRIGHT|OFL|ATTRIBUTION|AUTHOR)S?(?:$|[-_.])", re.I)


def notices(src, product):
    required = release_notices.required(src, product)
    if product == NG:
        required += ("notices/NOTICE-Z80", "notices/NOTICE-YM2610")
    for name in (*required, "notices/retroflux/LICENSE", "notices/DEPENDENCIES.txt"):
        regular(src / name)
    files = {"REVISION": src / "REVISION"}
    for name in release_notices.PROVENANCE.get(product, ()):
        files["notices/" + name] = src / name
    for path in src.rglob("*"):
        rel = path.relative_to(src)
        if rel.parts[0] in (".git", "target") or not path.is_file():
            continue
        if not (rel.parts[0] == "notices" or "LICENSES" in rel.parts or path.name == "libretro.h"
                or (NOTICE.search(path.name) and path.suffix != ".rs")):
            continue
        if path.is_symlink():
            raise ValueError(f"unexpected symlink: {rel}")
        dest = rel if len(rel.parts) == 1 or rel.parts[0] == "notices" else "notices" / rel
        if dest.as_posix() in files:
            raise ValueError(f"duplicate notice: {dest}")
        files[dest.as_posix()] = path
    regular(src / "vendor/retroflux-libretro-sys/libretro.h")
    return files


def install(product, version, target, core):
    text = f"# {product} {version} ({target})\n\nExtract into a new directory. "
    text += (f"Load {core} with a matching libretro frontend. "
             "For RetroArch, install the library in Cores and the .info file in Core Info. "
             "Supply your own game files.\n")
    if target == "linux-arm64":
        text += "Use a 64-bit AArch64 Linux host with glibc 2.28 or newer, not Android.\n"
    if target == "linux-armv7":
        text += ("Linux ARM 32-bit: use an ARMv7 hard-float libretro host (Miyoo Mini / Cortex-A7). "
                 "Not x86 or Android. Static checks only.\n")
    if target == "android-arm64":
        text += "Use an arm64-v8a host (API 24+). Static checks only; not an APK.\n"
    if product == PSX:
        text += "Provide your own US PlayStation BIOS scph5501.bin (512 KiB) in the system directory. See COPYING.\n"
    if product == DC:
        text += ("Use a Dreamcast CHD and a compatible graphics driver. No BIOS is needed. "
                 "Port of Flycast by flyinghead and contributors, derived from Reicast. "
                 "GPL-2.0-only, without warranty. See LICENSE and notices/ for attribution.\n")
    if product == NG:
        text += ("Leave the non-merged game ZIP intact. Provide your own neogeo.zip BIOS next to "
                 "the game or in the system directory. The built-in self-test needs neither.\n"
                 + release_notices.NG_TERMS + "\n")
    if product in (MD, GENESIS):
        text += ("Non-commercial only. No sale or commercial use. Redistribute with complete "
                 "corresponding source including components, subject to the system exception. "
                 "Retain the notices and see LICENSE-Genesis-Plus-GX.txt for full conditions.\n")
    return (text + "\nSee REVISION for the source commit and notices/ for dependency terms. "
            f"Use the accompanying {product}-{version}-source-vendored.tar.gz from the same release "
            "and follow its REBUILD.txt to rebuild with Rust 1.99.0.\n").encode()


def write_zip(path, files, rollback):
    with zipfile.ZipFile(path, "x") as archive:
        rollback.callback(path.unlink)
        for name, source in sorted(files.items()):
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(entry, source if isinstance(source, bytes) else source.read_bytes(),
                             compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError(f"failed ZIP verification: {path.name}")


def validate_source(src, output, product, version):
    if not re.fullmatch(rf"{NUMBER}\.{NUMBER}\.{NUMBER}", version):
        raise ValueError("expected --version X.Y.Z")
    for directory in (src, output):
        if not directory.is_absolute() or not directory.is_dir():
            raise ValueError("expected existing absolute --source and --output directories")
    for name in ("Cargo.lock", ".cargo/config.toml", "REBUILD.txt", "REVISION"):
        regular(src / name)
    revision = (src / "REVISION").read_bytes()
    if not (src / "vendor").is_dir() or not re.fullmatch(rb"[0-9a-f]{40}(?:\r?\n)?", revision):
        raise ValueError("expected vendored source and full REVISION")
    manifest = tomllib.loads((src / "Cargo.toml").read_text(encoding="utf-8"))
    if (manifest["workspace"]["package"]["version"] != version
            or manifest.get("package", {}).get("name") != product):
        raise ValueError("wrong source product or version")


def armv7_env(env, sdk):
    # Use the handheld's headers and libraries, not the runner's newer glibc.
    root = sdk.resolve()
    sysroot = root / "arm-linux-gnueabihf/libc"
    if not (sysroot / "usr/include").is_dir():
        raise ValueError("missing Miyoo ARMv7 sysroot")
    flags = ["-Ctarget-cpu=cortex-a7", "-Cstrip=symbols", "-Clink-arg=--target=arm-linux-gnueabihf",
             f"-Clink-arg=--sysroot={sysroot}", f"-Clink-arg=--gcc-toolchain={root}",
             "-Clink-arg=-fuse-ld=lld"]
    return dict(env, CC_armv7_unknown_linux_gnueabihf="clang", AR_armv7_unknown_linux_gnueabihf="llvm-ar",
                CFLAGS_armv7_unknown_linux_gnueabihf=f"--sysroot={sysroot} -mcpu=cortex-a7",
                CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER="clang",
                CARGO_ENCODED_RUSTFLAGS="\x1f".join([env["CARGO_ENCODED_RUSTFLAGS"], *flags]))


def check_linux_arm64(core):
    # The native runner is newer than the handheld runtime. Check the linked
    # artifact too, so a host-library leak can't silently raise the baseline.
    info = subprocess.check_output(["readelf", "-W", "-d", "-V", core], text=True,
                                   env=dict(os.environ, LC_ALL="C"), timeout=30)
    needed = set(re.findall(r"\(NEEDED\).*\[([^\]]+)\]", info))
    versions = re.findall(r"Name: GLIBC_([^\s]+)", info)
    if ("libc.so.6" not in needed or any("/" in lib for lib in needed)
            or "(RPATH)" in info or "(RUNPATH)" in info or not versions):
        raise ValueError("expected Linux ARM64 glibc dependencies without embedded search paths")
    for version in versions:
        if not re.fullmatch(r"\d+(?:\.\d+)+", version) or tuple(map(int, version.split("."))) > (2, 28):
            raise ValueError(f"Linux ARM64 requires glibc 2.28 or older imports, found GLIBC_{version}")


def profile_checks(src, targets=None):
    """Map profiled targets to whether they must enforce the match threshold."""
    # Each runner sees the same source archive, but builds only part of the
    # release. Pick the first consumer of each file across the full matrix.
    seen = set()
    checks = {}
    for triple in release_targets.selected(src) if targets is None else targets:
        path = pgo.profile_path(src, triple)
        if path.is_file():
            checks[triple] = path not in seen
            seen.add(path)
    return checks


def build_files(src, output, product, version, ndk, work, miyoo_sdk=None, use_pgo=False):
    validate_source(src, output, product, version)
    src = src.resolve()
    selected = release_targets.selected(src)
    use_pgo = release_source.pgo_enabled(src, use_pgo, selected)
    instructions = (src / "REBUILD.txt").read_text(encoding="utf-8")
    if use_pgo != (release_source.PGO_BUILD in instructions):
        raise ValueError("--pgo setting must match the source archive's REBUILD.txt")
    rust = subprocess.check_output(["rustc", "-vV"], cwd=src, text=True, timeout=30).splitlines()
    host = next((line[6:] for line in rust if line.startswith("host: ")), None)
    if host not in binaries.HOSTS or "release: 1.99.0" not in rust:
        raise ValueError("expected Rust 1.99.0 on a supported desktop host")
    if (miyoo_sdk or ndk) and host != LINUX:
        raise ValueError("cross targets require a Linux core build on x86-64")
    targets = {host: binaries.HOSTS[host]}
    if miyoo_sdk and ARMV7 in selected:
        targets[ARMV7] = selected[ARMV7]
    if ndk and binaries.ANDROID in selected:
        tools = ndk.resolve() / "toolchains/llvm/prebuilt/linux-x86_64/bin"
        targets[binaries.ANDROID] = selected[binaries.ANDROID]
    if host not in selected and len(targets) == 1:
        raise ValueError("no enabled release targets for this build host")

    common = notices(src, product)
    env = binaries.build_env(src)
    if product in (P8, PICO):
        # Never embed a locally supplied reference font in public builds.
        env.pop("PICO_FONT", None)
    env.update(CARGO_HOME=str(work / "cargo"), CARGO_NET_OFFLINE="true",
               CARGO_TARGET_DIR=str(work / "target"))
    env["CARGO_ENCODED_RUSTFLAGS"] += f"\x1f--remap-path-prefix={work}=/build"
    if host.endswith("msvc"):
        env["CARGO_ENCODED_RUSTFLAGS"] += "\x1f-Clink-arg=/PDBALTPATH:%_PDB%"
    stem = product.replace("-", "_") + "_libretro"
    packages = ["--lib", "-p", product + "-libretro"]
    meta = tomllib.loads((src / "libretro/core-info.toml").read_text(encoding="utf-8"))

    checks = profile_checks(src, selected) if use_pgo else {}
    # Build native first. Cross builds borrow desktop metadata; never load them.
    for triple, target in targets.items():
        folder = work / target
        folder.mkdir()
        files = common.copy()
        build_env = env
        if triple == ARMV7:
            build_env = armv7_env(env, miyoo_sdk)
        elif triple == binaries.ANDROID:
            build_env = binaries.android_env(env, tools)
        if triple in checks:
            build_env = pgo.profile_env(build_env)
            profile = pgo.rustflags(src, triple, build_env, work)
            pgo.check(src, build_env, work, triple, required=checks[triple])
            flags = "\x1f".join([build_env["CARGO_ENCODED_RUSTFLAGS"], *profile])
            build_env = dict(build_env, CARGO_ENCODED_RUSTFLAGS=flags)
        elif use_pgo and triple in selected:
            print(f"{triple}: no matching play profile; building without PGO", flush=True)
        binaries.run("cargo", "build", "--frozen", "--release", "--target", triple,
                    *packages, env=build_env, cwd=src)
        release = work / "target" / triple / "release"
        core = binaries.library(release, stem, folder, target)
        if triple == LINUX_ARM64:
            check_linux_arm64(core)
        if product == NG and (src / "src/m68k/NOTICE").read_bytes() not in core.read_bytes():
            raise ValueError("missing embedded Musashi notice")
        files[core.name] = core
        if triple in (binaries.ANDROID, ARMV7):
            nm = tools / "llvm-nm" if triple == binaries.ANDROID else "llvm-nm"
            symbols = subprocess.check_output(
                [nm, "-D", "--defined-only", "--extern-only", core],
                text=True, timeout=30)
            binaries.check_exports(symbols)
        else:
            abi = probe(core, product, src, work, env)
            if triple not in selected:
                # Cross packages still need the native ABI, not a native ZIP.
                continue
        files[stem + ".info"] = render_info(meta, product, version, target, abi)
        if target == "macos-arm64":
            binaries.run("codesign", "--verify", "--strict", core, cwd=folder)
        files["INSTALL.md"] = install(product, version, target, core.name)
        yield target, files


def build(src, output, product, version, ndk, work, miyoo_sdk=None, use_pgo=False):
    with ExitStack() as rollback:
        for target, files in build_files(src, output, product, version, ndk, work, miyoo_sdk, use_pgo):
            archive = output / f"{product}-{version}-{target}.zip"
            write_zip(archive, files, rollback)
            print(archive.name)
        rollback.pop_all()


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--product", required=True, choices=LICENSES)
    parser.add_argument("--version", required=True)
    parser.add_argument("--android-ndk", type=Path)
    parser.add_argument("--miyoo-sdk", type=Path)
    parser.add_argument("--pgo", action="store_true", help="use matching core play profiles")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        build(args.source, args.output, args.product, args.version, args.android_ndk, Path(tmp).resolve(),
              args.miyoo_sdk, args.pgo)


if __name__ == "__main__":
    main()
