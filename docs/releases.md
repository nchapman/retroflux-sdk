# Core releases and packaging

This checkout provides tooling for **individual emulator cores**. It does
not announce an SDK release. For frontend downloads, application bundles and
historical CI recipes, see the [original release guide](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/releases.md).

## Emulator cores

These independent releases predate the SDK split. Use the linked instructions
and notices for the exact version you distribute.

| Core | System | Libretro download | Requirements and notices |
| --- | --- | --- | --- |
| [GB](https://github.com/nchapman/retroflux-gb/blob/v0.3.0/README.md) | Game Boy and Game Boy Color | [v0.3.0](https://github.com/nchapman/retroflux-gb/releases/tag/v0.3.0) | GPL-2.0-only. Keep the Blipper attribution. |
| [GBA](https://github.com/nchapman/retroflux-gba/blob/v0.3.0/README.md) | Game Boy Advance | [v0.3.0](https://github.com/nchapman/retroflux-gba/releases/tag/v0.3.0) | GPL-2.0-only. Keep the Blip Buffer attribution. |
| [NES](https://github.com/nchapman/retroflux-nes/blob/v0.3.0/README.md) | Nintendo Entertainment System | [v0.3.0](https://github.com/nchapman/retroflux-nes/releases/tag/v0.3.0) | GPL-2.0-only. |
| [SNES](https://github.com/nchapman/retroflux-snes/blob/v0.3.0/README.md) | Super Nintendo | [v0.3.0](https://github.com/nchapman/retroflux-snes/releases/tag/v0.3.0) | GPL-2.0-only. |
| [MD](https://github.com/nchapman/retroflux-md/blob/v0.3.0/README.md) | Mega Drive / Genesis, Sega CD, Pico, Master System, Game Gear and SG-1000 (`retroflux_md`, still named `retroflux_genesis` in v0.3.0) | [v0.3.0](https://github.com/nchapman/retroflux-md/releases/tag/v0.3.0) | [Genesis Plus GX terms](https://github.com/nchapman/retroflux-md/blob/v0.3.0/LICENSE-Genesis-Plus-GX.txt). No sale or commercial use. Sega CD needs a matching regional BIOS. |
| [PSX](https://github.com/nchapman/retroflux-psx/blob/v0.3.0/README.md) | PlayStation | [v0.3.0](https://github.com/nchapman/retroflux-psx/releases/tag/v0.3.0) | [GPL-2.0-or-later](https://github.com/nchapman/retroflux-psx/blob/v0.3.0/NOTICE-Beetle). Supply your own compatible US BIOS. |
| [P8](https://github.com/nchapman/retroflux-p8/blob/v0.2.0/README.md) | PICO-8 cartridge PNGs (`retroflux_p8`, formerly `retroflux_pico`) | [v0.2.0](https://github.com/nchapman/retroflux-p8/releases/tag/v0.2.0) | MIT. Uses a fallback font. See [FAKE-08 credits](https://github.com/nchapman/retroflux-p8/blob/v0.2.0/NOTICE-FAKE-08) and [Retroflux notice](https://github.com/nchapman/retroflux-p8/blob/v0.2.0/NOTICE-Retroflux). |
| [DC](https://github.com/nchapman/retroflux-dc/blob/v0.1.0/README.md) | Dreamcast (technical preview) | [v0.1.0](https://github.com/nchapman/retroflux-dc/releases/tag/v0.1.0) | GPL-2.0-only. Standalone CHD and compatible graphics driver required for games. |
| [NG](https://github.com/nchapman/retroflux-ng/blob/v0.1.0/README.md) | Neo Geo MVS (technical preview) | [v0.1.0](https://github.com/nchapman/retroflux-ng/releases/tag/v0.1.0) | [FBNeo](https://github.com/nchapman/retroflux-ng/blob/v0.1.0/LICENSE-FBNeo) and Genesis Plus GX terms. Noncommercial only. Supply a non-merged game ZIP and `neogeo.zip`. |

Back up saves before upgrading. PSX v0.3.0 can't load v0.2.1 snapshots;
keep your memory cards. For older NES and MD states, check the linked
core instructions for audio settings before loading a game.

When redistributing MD or NG, include complete source for the modified work
and its components (subject to the system exception). Preserve the notices,
including Musashi, Z80 and Blip Buffer.

Keep each library, metadata and notices together. For the releases above,
the matching `-source-vendored.tar.gz` contains tagged sources, locked
dependencies, notices and `REBUILD.txt` for offline builds. Provide that
archive with redistributed binaries. Automatic source links omit dependencies.

Each emulator has its own version and approval process. Record the full SDK
commit, core version, libretro API version and snapshot version separately.
Don't bump snapshot formats for packaging changes.

## Before tagging a core

1. From a clean candidate run `mise run check` and check the [starter](scaffold.md)
   against the checkout and its published pin. For ABI changes run
   `mise run bindings:check` against the vendored header. Record changed contracts.
2. Build each [emulator core](#emulator-cores) against the candidate in
   an isolated checkout. Until the revision is public, test overrides only
   in disposable workspaces. Never commit a path override or unreachable pin.
   Run the port tests, [compiled export checks](export-conformance.md), frozen
   acceptance and lifecycle checks, and compare the existing benchmarks.
3. Test the packaged binaries on each actual target, including input,
   audio, persistence and replay. Record OS, toolchain, hashes, results and skips.
4. Review native dependencies, notices, signing and source provenance. Keep
   private builds, recordings, firmware, saves and credentials out of source
   and archives. Prepare versioned archives, checksums and release notes;
   require explicit approval before pushing, tagging or publishing.

### Release platforms

New recipes build all six [platforms](core-packaging.md#create-the-zip)
unless the core opts out. For example, to omit the 32-bit Miyoo package
from a Dreamcast release, add this to the **tagged** `retroflux.toml`:

```toml
[release]
exclude_targets = ["linux-armv7"]
```

Use package names, not Rust triples. Missing configuration or an empty list
keeps every platform. Unknown names, duplicates and excluding all platforms
are errors. Update the pinned Lab **before** adding this table: older Labs
reject unknown project fields. The release workflow and its `recipe` must
also point to a revision that supports these settings. Rehearse the new
matrix before advertising new downloads in the player's catalog.

Only enabled packages count for PGO checks, rebuild instructions and
publication. Verification uses the archived configuration, not the set of
ZIPs that arrived. Android and ARMv7 require the Linux x86-64 runner for
cross-compilation. If either is enabled but `linux-x86_64` is excluded,
the runner still builds a private, unprofiled native probe for ABI metadata;
it doesn't ship that library. Excluding ARMv7 skips the Miyoo SDK entirely.

`linux-arm64` is native GNU/Linux (`aarch64-unknown-linux-gnu`), not Android.
The [ARM64 build script](../.github/linux-arm64-build.sh) runs the pinned Rust
toolchain in a digest-pinned manylinux 2.28 environment on an ARM64 runner.
It builds offline, checks the ELF architecture, glibc imports and library
search paths, then loads the core for ABI checks and the usual ROM-free smoke
test (ABI only for PSX). This doesn't prove performance or hardware support.
For a local rebuild on ARM64 Linux with Docker, first provision that image,
Rust 1.99.0 and, for profiled builds, `llvm-tools`. From the SDK checkout run:

```sh
mkdir dist
sh .github/linux-arm64-build.sh "$(rustc +1.99.0 --print sysroot)" \
  "$PWD/retroflux-nes-0.3.0" "$PWD/dist" retroflux-nes --version 0.3.0
```

Use a freshly extracted vendored source directory, its product and version,
and add `--pgo` if its rebuild instructions use play profiles. For GBA,
Docker first [provisions ARMv4T-capable Clang](../.github/linux-arm64-gba.Dockerfile)
from the checksummed Zig distribution. The actual build still runs without
network access.

### Publishing binaries

Follow the individual core's release procedure. The [reusable workflow](../.github/workflows/package-release.yml)
builds a tagged core, not the SDK. It checks out the packaging tools from
`nchapman/retroflux-sdk` at the `recipe` revision. Only switch a caller once
that revision is public. Pin the workflow and `recipe` to the same full commit.
Rehearse with `publish: false`; publishing requires separate approval.
The [local ZIP packager](core-packaging.md) does not publish or sign artifacts.

1. Validate the revision, workspace and lockfile, then archive the exact source
   with vendored dependencies. No private ROMs, firmware or local profiles.
2. Build offline from that archive. Check metadata and exports, run ROM-free
   smoke tests where possible and inspect cross-built libraries. A valid header
   doesn't establish hardware compatibility. See the [target list](core-packaging.md#create-the-zip).

   Core releases **ignore [play profiles](pgo.md) by default**. To opt in,
   set `pgo: true` under `with:` in the core’s reusable workflow call and run
   the [profile check](pgo.md#keep-it-current) before tagging. When packaging manually, pass `--pgo`
   to both [release_source.py](../tools/release_source.py) and
   [release_build.py](../tools/release_build.py) so `REBUILD.txt` matches
   the binaries.

   Opting in requires at least one committed profile that a release target
   uses. Keep profile paths lowercase: source packaging rejects case variants
   so that all runners agree on the filenames. Each target uses
   `libretro/pgo-<target-triple>.txt.gz` first, then
   `libretro/pgo-<architecture>.txt.gz`, then `libretro/pgo.txt.gz`.
   Without a matching profile the job logs that target and builds it without PGO.
   The full release requires a [freshness check](pgo.md#keep-it-current)
   on one representative target for every profile actually used. An override
   moves responsibility for the previous profile to its next consumer, if any.
3. [Verify the complete set](../tools/release_publish.py) and create
   `SHA256SUMS`. Distribute the reviewed
   corresponding source with the binaries. Never replace a published file with
   a different build under the same name.

## After the SDK commit is public

Update the starter and each port's manifest, lockfile, Lab launcher and pin
references together. Rerun the clean gates without overrides. The same core
binary must work in Retroflux and RetroArch on desktop; verify Android on an
ARM64 device in RetroArch. Include reviewed `.info` metadata, license texts,
notices and complete corresponding source including dependencies and build
instructions for each GPL binary. Validate source rebuilds independently.
An individual core can remain unreleased without holding back another.
On macOS ARM64, perform a [paired playback check](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/compatibility.md#paired-core-playback)
on the extracted library. Investigate a RetroArch failure as a possible SDK
or frontend defect even if the Retroflux run passed.

Use the [local packager](core-packaging.md) to assemble and verify a ZIP from
explicitly reviewed inputs. Official Core Downloader onboarding is separate
from downloadable archives.

## Rehearse an offline core build

Start with `git archive` of the exact approved core commit, extracted into an
empty staging directory. Record the revision alongside `Cargo.lock`. Don't
archive a working checkout: it can contain private configuration and content.
From the staged root, with no pre-existing Cargo configuration, run:

```sh
mkdir -p .cargo
cargo vendor --locked vendor > .cargo/config.toml
```

Keep Cargo's default directory names. The libretro host's [C build](../crates/retroflux-libretro/build.rs)
looks for `../retroflux-libretro-sys/libretro.h`. With `--versioned-dirs` the
export can build while a diagnostic or conformance example fails to compile.
Check that the generated configuration uses relative paths and the expected
Git revision. Add the SDK's root `LICENSE` from that revision separately;
vendoring individual crates doesn't include the repository-level notice.
Review the entire archive, including development and platform dependencies.

Include build instructions and toolchain versions. Extract the archive into a
new directory outside a checkout. Set `RETROFLUX_LAB` to the absolute path of
a trusted, separately provisioned Lab at the pinned revision. Use empty Cargo
and target directories and build from the extracted root. For example, for
NES on macOS ARM64:

```sh
export CARGO_HOME="$(mktemp -d)" CARGO_TARGET_DIR="$(mktemp -d)"
export CARGO_NET_OFFLINE=true
cargo build --frozen --release -p retroflux-nes-libretro
python3 -B tools/conformance.py --core "$CARGO_TARGET_DIR/release/libretroflux_nes_libretro.dylib"
```

Record hashes of the archive, library and generated metadata. This checks
rebuildability, not bit-for-bit reproducibility or permission to distribute
the archive.
