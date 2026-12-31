# Retroflux SDK

Write an emulator in Rust, test it without a display or audio device, and export
**the same machine** as a libretro core. Retroflux Lab can then replay the same
inputs against two builds and show you the first pixel or audio sample that differs.

[Write a core](CORE_SDK.md) · [Start a project](#start-your-own-core) · [Port an emulator](docs/port-verification.md) · [Compare builds](#find-the-first-difference)

Looking to play games? Get the [Retroflux player](https://github.com/nchapman/retroflux).
You don't need to install it to build or test a core.

## Quick start

[Pulse](cores/pulse/src/lib.rs) is a tiny example machine that draws a moving
bar and generates a stereo tone. No ROM, firmware or external core is needed.

These examples use macOS or Linux. Install [mise](https://mise.jdx.dev/), Git,
a C/C++ toolchain with C11 support and a linker. Review [mise.toml](mise.toml)
before trusting it. mise installs the pinned Rust toolchain. The commands below
use Cargo's default `target/` directory.

```sh
git clone https://github.com/nchapman/retroflux-sdk.git && cd retroflux-sdk
mise trust && mise install && mise run demo
```

The [native test host](cores/pulse/examples/headless.rs) runs Pulse for one
second and reports what it captured:

```text
Pulse: 60 frames, 16x8 Rgb565, 48000 stereo samples
```

Now build Lab and check the [compiled libretro export](cores/pulse-libretro)
rather than calling Rust directly. **Only load trusted cores.** Native libraries
execute code on your machine; Lab is not a sandbox.

```sh
case "$(uname -s)" in
  Darwin) ext=dylib ;;
  Linux)  ext=so ;;
esac
mise run build &&
  lab="$PWD/target/debug/retroflux-lab" &&
  pulse="$PWD/target/debug/libretroflux_pulse_libretro.$ext" &&
  "$lab" conformance --core "$pulse" --require-state --require-save
```

Look for `"status":"passed"` in the [conformance report](docs/export-conformance.md).
This checks the export, including save states and save RAM, not the accuracy of an emulator.

## Find the first difference

After conformance passes, run two copies of Pulse in the same shell.
Change just the candidate so its
bar moves two columns per frame instead of one:

```sh
"$lab" diff --reference "$pulse" --candidate "$pulse" \
  --frames 60 --candidate-option pulse_stride=2
```

```text
First difference at frame 2 (reference vs candidate; joypad 0x0000)
  video: pixel (1, 0): #00ff00 vs #000000
```

Both bars start in column zero. On frame two, the candidate skips column one.
Exit status **1** is intentional here. Remove `--candidate-option pulse_stride=2`
to get `Matched 60 frames (video,audio,av)` and status **0**. Status **2**
means the comparison couldn't run. [How Lab compares cores](docs/diff.md)

## Start your own core

From the SDK checkout, use the `lab` path above to create a **sibling project**.
Choose a name that doesn't already exist:

```sh
cd .. && "$lab" new my-port --system "Demo System" && cd my-port
```

Review the generated `README.md` and `mise.toml`, then test the starter and
build its libretro library in `target/release/`:

```sh
mise trust && mise install
mise run check && mise run build:export
```

The [starter](docs/scaffold.md) pins the SDK and Lab to the same published Git
revision. It works independently of this checkout. Replace the example in
`src/machine.rs` with your machine; `src/lib.rs` adapts it to the SDK and
`libretro/` exports it. Keep the generated `Cargo.lock`.

## Where to go next

| Goal | Start here |
| --- | --- |
| Write a machine | [Core authoring guide](CORE_SDK.md) · [CPU, memory and worker patterns](docs/authoring-patterns.md) · [Hardware video](docs/sdk-video.md) |
| Port an existing emulator | [Verify a port](docs/port-verification.md) · [Record and replay suites](docs/suites.md) |
| Investigate a mismatch | [Compare native machines](docs/native-comparison.md) · [Inspect traces](docs/traces.md) · [Follow hardware events](docs/timelines.md) |
| Measure a change | [Profile a workload](docs/profiling.md) · [Benchmark two revisions](docs/bench-compare.md) |
| Ship a core | [Conformance](docs/export-conformance.md) · [Release checks and licensing](docs/releases.md) |

## Contributing

Back in the SDK checkout, use Python 3.12+ and run `mise run check` for the
locked build, tests, lints and documentation checks. Run `mise run scaffold:check`
to verify a fresh project against the published SDK pin. See the [crate map](docs/architecture.md)
and [design principles](docs/design.md) before changing a shared interface.

For [bug reports](https://github.com/nchapman/retroflux-sdk/issues), include the
SDK and core revisions, command, and first unexpected result. Keep ROMs,
firmware, saves, private paths and captures out of reports.

## License

Original SDK code and documentation are [MIT licensed](LICENSE). The vendored
[libretro header](crates/retroflux-libretro-sys/libretro.h) retains its own MIT
notice. Emulator ports follow their upstream terms. For example,
[Retroflux GB](docs/gambatte.md) is a separate GPL-2.0-only port of Gambatte;
the [local trace build](docs/traces.md#reference-provenance) also includes GPL-licensed code.
