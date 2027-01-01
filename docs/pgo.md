# Build a core around recorded play

A **play profile** records which code a core runs while its frozen suites
replay. The compiler then keeps hot code together and moves rare cases out
of the way. This is profile-guided optimization (PGO). It doesn't change
what the core computes, but verify the optimized build all the same.

It helps most on handheld CPUs with small instruction caches:

| Core | Measured on | Change in frame time |
| --- | --- | --- |
| PSX | Cortex-A53, Linux, six games | 11–14% less |
| SNES | Apple M4 Max, three games | 5–6% less |

PSX was recorded on a Mac and timed on the ARM Linux board. Three of its
games were also timed with a profile that didn't include them, and gained
13–14%. Measure each core before quoting a number for it.

## Choose a build

PGO is optional for libretro core builds. A committed profile does **not**
change ordinary Cargo builds, exports or release packages. In a new
[starter](scaffold.md), use Python 3.12+ and install LLVM tools once:

```sh
rustup component add llvm-tools
mise run pgo:check
RETROFLUX_PGO=1 mise run build:export
RETROFLUX_PGO=1 mise run verify       # requires trusted local acceptance suites
RETROFLUX_PGO=1 mise run bench:suite -- --suite ntsc
```

Use `mise run pgo:record` to record a shared profile as described below.
For a cross-build, use `sh tools/pgo.sh build --target TRIPLE` with the
target's usual linker settings. Native builds aren't affected.

For existing projects without the starter tasks, run
the [PGO tool](../tools/pgo.py) from a trusted SDK checkout, with the core
repository as your working directory. Use Python 3.12+ and the Rust version
pinned by the core. Only the PGO path needs `rustup component add llvm-tools`.

```sh
# Set SDK to the absolute path of the trusted Retroflux SDK checkout.
python3 -B "$SDK/tools/pgo.py" build
python3 -B "$SDK/tools/pgo.py" build --target aarch64-linux-android
```

The tool prints the library path. A missing profile for this target gives
a normal release build and an explicit message. For [release packaging](releases.md#publishing-binaries),
opt in with `pgo: true` in the core workflow. The release must include at
least one profile, but targets with neither a matching nor a shared profile
still build normally.

## Record a profile

Only use trusted local suites, native cores and an explicitly authorized
`retroflux.local.toml`. Recording replays frozen inputs; it doesn't generate
gameplay. From a core's checkout:

```sh
python3 -B "$SDK/tools/pgo.py" record   # replay every acceptance case
python3 -B "$SDK/tools/pgo.py" build
sh tools/lab.sh --local retroflux.local.toml verify
git add libretro/pgo.txt.gz
```

`record` replaces `libretro/pgo.txt.gz`: function names, branch counts
and common call targets, usually under 100 KB. It holds no game data, inputs
or paths. To choose other cases, add `suite run` options, as in
`python3 -B "$SDK/tools/pgo.py" record --suite ntsc`. Cover
ordinary play, including menus and video, because code that never ran is
treated as rare.

## How it works

By default, opted-in targets share a profile. Function names contain an ID for each
crate, and it changes with the target, so the tool stores names without IDs.
Before each build it does a quick unoptimized one to read the IDs, then puts
them in. Builds take about twice as long.

**Some targets use less of it.** The compiler skips functions whose branches
differ from the recorded build. For a PSX profile recorded on an ARM64 Mac:

| Target | Recorded work used |
| --- | --- |
| Android ARM64 | 95% |
| Linux and Windows x86-64 | about 85% |
| Linux ARMv7 | 57% |

On ARMv7 the skipped functions include pixel drawing and sound mixing.
Leaving the same functions out of a Cortex-A53 ARM64 build cut the average
gain from 12.6% to 6.4%. ARMv7 itself hasn't been timed.

**Such a target can have its own profile**, which replaces the shared one:

```sh
python3 -B "$SDK/tools/pgo.py" instrument --target armv7-unknown-linux-gnueabihf
# Replay the suites with that core on the target, or in an emulator, with
# LLVM_PROFILE_FILE=/some/folder/%4m.profraw set.
python3 -B "$SDK/tools/pgo.py" import --target armv7-unknown-linux-gnueabihf /some/folder/*.profraw
```

This writes `libretro/pgo-armv7-unknown-linux-gnueabihf.txt.gz`, which only
that target uses. Add `--architecture` to `import` to cover every target with
the same architecture instead. A profile recorded on x86-64 Linux then becomes
`libretro/pgo-x86_64.txt.gz`, which Windows uses too. A target's own profile
comes first, then its architecture's, then the shared one. Use the exact
lowercase paths written by the tools. Opted-in releases reject mixed-case
names before extraction so every build host sees the same profiles.

Build with the same linker and CPU settings as a release; the source
archive's `REBUILD.txt` lists them. Emulation is fine for recording,
because a profile counts branches rather than time. Refresh each affected
profile when hot code changes. Use `--architecture` again when replacing an
architecture profile.

Instrumentation and profile use set fat LTO
and one codegen unit for those builds only, so function names stay stable.
Set extra compiler flags in the environment, not in a Cargo config file: a
profiled build can't add to those, so it stops instead of dropping them.

## Keep it current

The compiler ignores the profile for any function whose branches changed.
Builds still work, but get slower without a warning.

```sh
python3 -B "$SDK/tools/pgo.py" check
```

The percentage counts all recorded work, including functions that can no
longer be named in the new build. A check requires at least 90% nameable
work. Of the original total, at least 90% must match on ARM64 or for a
profile recorded for that target or architecture; the shared threshold
elsewhere is 75%.

Opted-in releases enforce the match threshold once per profile in use.
After [platform exclusions](releases.md#release-platforms) and profile
overrides, the first target using each file checks it, in this order:
Linux x86-64, macOS ARM64, Windows x86-64, Android ARM64, Linux ARM64,
Linux ARMv7. Other consumers still require 90% nameable work but only report the
match percentage. For example, if Linux and Windows share `pgo-x86_64.txt.gz`,
Linux checks it. If Linux has an exact-target override, Windows checks the
architecture profile instead. The build log names the selected file and
reports the nameable share, match percentage and whether that match is
required or informational.

If x86-64 and ARM64 both have architecture profiles, Linux ARMv7 may be the
only target left using the shared profile. The 57% example above would fail
its 75% threshold. Record a profile for ARMv7 or remove the shared profile
to build that target without PGO.

When comparing changes to hot code, record a profile for each side or build
both without one.
