# Retroflux SDK

Build a Rust emulator, run it headlessly, and export the same machine
as a libretro core. Retroflux Lab compares two builds and reports the first
frame where they disagree. The [Retroflux player](https://github.com/nchapman/retroflux)
is a separate application.

- [Write a core](CORE_SDK.md) or [generate a new project](docs/scaffold.md).
- [Port an existing emulator](docs/port-verification.md) using its pinned
  source, targeted probes and replay against the reference.
- [Compare cores](docs/diff.md), [inspect traces](docs/traces.md) and
  [benchmark two revisions](docs/bench-compare.md).

## Quick start

[Pulse](cores/pulse) draws a moving bar and generates a stereo tone.
No game, firmware or external emulator is required. Install
[mise](https://mise.jdx.dev/), a C11 compiler and a linker. Review
[mise.toml](mise.toml), then run:

```sh
mise trust
mise install
mise run demo
```

```text
Pulse: 60 frames, 16x8 Rgb565, 48000 stereo samples
```

Now run the same machine through its compiled libretro export.
Use `.so` instead of `.dylib` on Linux.

```sh
mise run build
lab=target/debug/retroflux-lab
pulse=target/debug/libretroflux_pulse_libretro.dylib
"$lab" conformance --core "$pulse"
```

## Find the first difference

Compare two copies of Pulse, telling the second to move two columns per
frame instead of one:

```sh
"$lab" diff --reference "$pulse" --candidate "$pulse" \
  --frames 60 --candidate-option pulse_stride=2
```

```text
First difference at frame 2 (reference vs candidate; joypad 0x0000)
  video: pixel (1, 0): #00ff00 vs #000000
```

Both draw the first bar in column zero. On frame two, only the reference draws
in column one. Exit status **1** means a difference, **0** a match and **2** an
error. Remove `--candidate-option pulse_stride=2` to see a match.

## Development

See [workspace boundaries](docs/architecture.md), [design principles](docs/design.md)
and [core release gates](docs/releases.md). Run `mise run check` for the
locked build, tests, lints and documentation checks. Run `mise run scaffold:check`
to also build a generated project against its published pin. The starter
still pins the original Git repository until a standalone SDK revision is public.

**Only load trusted cores.** Even inspecting a library executes native code.
Keep private media, firmware, saves and captures out of the repository.

## License

Retroflux's original code and documentation are licensed under the
[MIT License](LICENSE). The vendored [libretro header](crates/retroflux-libretro-sys/libretro.h)
retains its own MIT notice.

Emulator ports follow their upstream licenses and attribution requirements.
For example, [Retroflux GB](docs/gambatte.md) is a separate GPL-2.0-only port
of Gambatte. The [local trace build](docs/traces.md#reference-provenance)
also includes GPL-licensed Gambatte code.
