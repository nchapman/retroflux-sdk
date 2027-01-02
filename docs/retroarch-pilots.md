# Qualify the GB and NES pilots against RetroArch

Keep three results separate: [Lab's compiled RAM check](export-conformance.md#live-ram),
RetroArch's address translation below, and actual frontend execution. They
are not interchangeable. Use only trusted source, compilers and libraries.
All tests here use generated diagnostic cartridges, no firmware or accounts.

## Check RetroArch's address translation

This probe uses the unmodified `memdesc_preprocess` and `memdesc_find` from
[RetroArch 826f279](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/libretro-common/memory/memdesc.c#L72-L182).
Like [runloop.c](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/runloop.c#L4306-L4357),
it copies the actual descriptors from each export before preprocessing.
The frontend's [numeric lookup](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/command.c#L6513-L6527)
ignores space names. Two valid named spaces at the same numeric address
can hide one another. Test every byte of the physical mappings and CPU
mirrors, not just the first standard memory ID.

From this checkout with sibling repositories, first build each port's
release export with `mise run build:export` in its checkout. On macOS:

```sh
set -eu
test "$(git -C ../RetroArch rev-parse HEAD)" = 826f279e7aed41dce7687637e26ad0faf7920251
common=../RetroArch/libretro-common
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for id in gb nes; do
  cc -std=c11 -Wall -Wextra -Werror -I"$common/include" tools/retroarch-memory.c \
    "$common/memory/memdesc.c" "../retroflux-$id/target/release/libretroflux_${id}_libretro.dylib" \
    -o "$tmp/map-$id"
done
"$tmp/map-nes" nes
"$tmp/map-gb" dmg
"$tmp/map-gb" cgb
```

On Linux use `.so` and ensure the loader can find that exact build. The
[probe](../tools/retroarch-memory.c) links one core per process. It keeps the
standard pointers, sets a mailbox twice and checks that the guest CPU copied
each value through a mirror. It checks recovery from a truncated state,
reset and restore through the same pointers, plus the descriptor bases, flags,
lengths, named spaces and translation of the following addresses:

| Guest | CPU address space | Physical-only addresses |
| --- | --- | --- |
| NES | `$0000–$1FFF` mirrors 2 KiB | `CIRAM:$10000–$107FF` |
| DMG | `$8000–$9FFF`, `$C000–$DFFF`, echo `$E000–$FDFF` | None |
| CGB | `$C000–$CFFF`, echo `$E000–$EFFF` | `WRAM:$40000–$47FFF`, `VRAM:$48000–$4BFFF` |

Synthetic addresses are not guest bus addresses. In particular, CGB bank
selection and NES cartridge-specific nametable selection are not static CPU
mappings. This partial map is **not** an achievement declaration.

## macOS frontend results

Six launches passed on Apple Silicon with the signed [January 2, 2027 Metal
nightly](https://buildbot.libretro.com/nightly/apple/osx/universal/2027-01-02_RetroArch_Metal.dmg),
RetroArch `26292d0e9`, NES `3bbc45a` and GB `927fdb0`. Check the Git revision
in the startup log: `VERSION` reports `1.22.2` for both this nightly and stable.
This is a different build from the decoder probe above.

| Guest | Map rows | Slot 1 file (bytes) | Counter: before rewind → after → replay (hex) |
| --- | ---: | ---: | --- |
| NES | 2 | 303 | `B9 → 7D → B9` |
| DMG | 6 | 3561 | `BA → 7E → BA` |
| CGB | 4 | 5948 | `BA → 7E → BA` |

- **RAM and slots:** All three maps exposed writable system and video RAM,
  not fallback space `core`. Each guest copied `5A` and `A5` through its CPU
  mirror. After changing the mailbox and video RAM, loading slot 1 restored
  the `5A` pair, the first video byte (`37` instead of `49`) and the saved
  counter. Running 30 frames reproduced the earlier counter. The CPU then
  copied a fresh `42` write.
- **Rewind:** Separate launches ran 120 then 60 frames after warmup, reading
  the counter at both points. `REWIND_SECONDS 1` reported 60 frames and
  restored the first reading. Replaying 60 frames matched the second. Compare
  deltas, not absolute startup counts. All six processes exited zero on `QUIT`.
- **Not tested:** Cheat handling, runahead, preemptive frames, netplay,
  graphics presentation and audio playback. Counter matches are not proof of
  full-state or audiovisual parity.

The generated cartridges used the mailbox loops above plus a one-byte
interrupt counter (NES NMI at `$13`, GB VBlank at `$C103`). Their SHA-256s:

```text
6744afe9e64cde15c2996178dab568706fd20da238bc13c515d32ec696a35651  probe.nes
c275201da0475ff2cc40601cd96c73dc184a03984ce67a1a6a51667e2d333938  probe.gb
70412f6f2286821b613f9adc1ec5ce66ede202b2a67b1abdfd11ad0322937988  probe.gbc
```

## Full frontend protocol

On macOS, copy the signed app to a disposable directory, put `portable.txt`
next to `RetroArch.app` and invoke `RetroArch.app/Contents/MacOS/RetroArch`.
Cocoa can open a window even with null drivers. The runs above blocked IP
networking and access to the user's home. The null joypad driver fell back
to SDL2; these diagnostics don't consume controller input.

Use a new temporary working directory, HOME and XDG roots per launch, a clean
environment, and explicitly isolated save, state, system and cheat directories.
Use a generated diagnostic, the platform's matching library and a dedicated
`-c` configuration. Disable configuration writes, networking, achievements
and user overrides. Choose null video, audio, input and joypad drivers, enable
`stdin_cmd_enable`, disable pause on focus loss and don't combine plain stdin
with `--mcp-stdio`. Start with `retroarch -v -c ... -L ... ...`, keep stderr
separate, bound replies and runtime, and require clean exit after `QUIT`.
Set `quit_press_twice = "false"`. On this nightly, verbose logs also appear
on stdout. Parse complete expected replies, not just lines: successful slot
and rewind replies arrived without a trailing newline.
See [the command table](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/command.h#L1343-L1384).

- **RAM:** use the mailbox programs in the C probe. `RUN_FRAMES 5`, then
  `GET_MEMORY_MAP` followed by `GET_STATUS` to delimit the multiline reply.
  Reject fallback space `core`. For GB, `WRITE_CORE_MEMORY C101 5A`,
  `RUN_FRAMES 2`, `READ_CORE_MEMORY C101 2` must yield `5A 5A`. Use address
  `11` for NES. Repeat with a different byte after restore. A frontend cheat
  is a separate test: force the mailbox through the system RAM search handler,
  confirm the CPU copy and confirm that disabling the cheat releases it.
- **States and rewind:** use a per-frame counter, not a static mailbox.
  Await `SAVE_STATE_SLOT 1` and the real state file, advance 30 steps,
  `LOAD_STATE_SLOT 1`, then check the original and replayed counters. In a
  separate process enable rewind at granularity one, `RUN_FRAMES 180` and
  `REWIND_SECONDS 1`. Require positive rewound frames, the corresponding
  earlier counter and matching forward replay.
- **Latency:** compare identical retained inputs with runahead off and on,
  separately for one and two instances and for preemptive frames. Require a
  trace of actual extra execution and restoration. Matching RAM and an enabled
  setting alone also occur on fallback.
- **Netplay:** only in a separately authorized, loopback-isolated test. Use
  two isolated processes, identical builds, options and content, emulated
  clocks and no public announcement, relay, NAT traversal or cheats. Require
  join, inputs from both sides, observed correction, matching nonzero checksums
  and no unexplained resyncs. [A mismatch can disable checking](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/network/netplay/netplay_frontend.c#L3915-L3966);
  absence of warning messages isn't proof.

Record the exact builds, content digest, options and evidence for each check.
Don't raise `.info` support on the strength of a helper or Lab result alone.
