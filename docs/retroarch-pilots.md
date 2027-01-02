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
- **Scope:** These initial runs did not test cheats or latency reduction.
  See the follow-up below. Counter matches are not proof of full-state or
  audiovisual parity.

The generated cartridges used the mailbox loops above plus a one-byte
interrupt counter (NES NMI at `$13`, GB VBlank at `$C103`). Their SHA-256s:

```text
6744afe9e64cde15c2996178dab568706fd20da238bc13c515d32ec696a35651  probe.nes
c275201da0475ff2cc40601cd96c73dc184a03984ce67a1a6a51667e2d333938  probe.gb
70412f6f2286821b613f9adc1ec5ce66ede202b2a67b1abdfd11ad0322937988  probe.gbc
```

## Full frontend protocol

Use macOS, Python 3.11+, a C compiler, the trusted nightly above and trusted
release exports. Set `app` to the path of the mounted or extracted
`RetroArch.app`. The stable build with the same version number lacks required
[stdin commands](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/command.h#L1343-L1384).

```sh
nes=../retroflux-nes/target/release/libretroflux_nes_libretro.dylib
gb=../retroflux-gb/target/release/libretroflux_gb_libretro.dylib
mise run state:frontend -- --app "$app" pilots --nes "$nes" --gb "$gb"
```

Omit one core or repeat `--case` to narrow a run. Expect 15 JSON lines for
the full matrix, each with executable, core and content SHA-256. Require a
zero exit, not just a partial report. The [runner](../tools/frontend/session.py)
checks the app signature at the command entry point, copies the bundle and
library into a fresh portable installation for each launch, and isolates
HOME, XDG roots, options, saves and system files. It blocks IP connections,
binds and reads under the user's home. Use only generated diagnostics and
trusted native code. A window can open and the null joypad driver can fall
back to SDL2. This does not test display or audio hardware.

The [checks](../tools/frontend/checks.py) pause with `RUN_FRAMES`, delimit the
multiline memory map with `GET_STATUS`, require a nonempty slot file and
accept successful slot and rewind replies without a final newline. The
nightly ran the following cases on NES `9468b2f` and GB `3b75347` (both DMG
and CGB), without installing any core info files. All 15 passed.

| Case | Evidence per guest |
| --- | --- |
| `states` | Exact map, mailbox, mirror, video edits, slot restore and 30-frame counter replay as above |
| `rewind` | 60 frames back and forward with matching counters |
| `frontend-cheat` | One-byte RetroArch RAM write at physical offset 17 (NES) or 257 (GB) |
| `core-cheat` | Emulator code `0011:5A` (NES) or `015A01C1` (GB) |
| `latency` | Baseline, single and secondary runahead, then preemptive frames |

For each cheat, a separate generated `.cht` starts enabled. Write `A5`,
toggle off and write `42`, then toggle back on and write `24`. Both the
mailbox and its guest CPU copy must read `5A`, `42`, `5A`, including via
the mirror. [RetroArch's RAM handler](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/cheat_manager.c#L2434-L2479)
is independent of [code forwarding](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/cheat_manager.c#L97-L121).
These runs don't test Game Genie, code databases or search UI.

For latency only, the stock app loads a [forwarding tracer](../tools/frontend/trace.c)
that records phase, input mask, checkpoint context, code and RAM identity
and the guest counter. [Compare six retained steps](../tools/frontend/latency.py)
with A pressed then released and GB frame mixing off. Each advanced the
retained counter by one. Both two-frame [runahead modes](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/runahead.c#L2365-L2470)
produced 12 speculative steps and six save/restore pairs in the measured
runs. The secondary restored into **different** code and RAM. Two-frame
[preemption](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/runahead.c#L2922-L3012)
restored twice and replayed four frames. A silent fallback fails. This
verifies scheduling and state transfers, not end-to-end latency.

## Additional exports

Built locked release exports against published SDK `d8d51d9`. These are
**not** pilot-level checks. A smoke run checks the expected core and title,
runs ten frames, saves slot 1, runs ten more, reloads, advances two frames
and checks status again. It does not verify guest state equality.

| Port | Source | Diagnostic and nightly result |
| --- | --- | --- |
| GBA | `9d2dc2d` | `tools/mkrom.py tests/probes/conformance.s` output, smoke passed |
| SNES | `87b7a90` | `conformance` example, smoke passed |
| PICO-8 | `d683849` | `conformance` example PNG, smoke passed |
| Mega Drive | `5c5c452` | Generated Genesis program from `examples/bench.rs`, smoke passed |
| Dreamcast | `d211869` | Built-in no-content fixture, smoke passed |
| Neo Geo | `eea52bc` | Built-in no-content MVS self-test, smoke passed; no game BIOS |
| PlayStation | `5fa21a0` | Negative test only: blank sectors, required `scph5501.bin` missing, content load rejected and exit 1. No boot or state test |

```sh
mise run state:frontend -- --app "$app" smoke gba --core "$gba" --diagnostic "$probe"
mise run state:frontend -- --app "$app" smoke ng --core "$ng"
mise run state:frontend -- --app "$app" psx-missing-bios --core "$psx"
```

Supply a generated `.gba`, `.sfc`, `.p8.png` or `.md` for `gba`, `snes`,
`p8` or `md` respectively. Omit it for `dc` and `ng`. The PSX command
expects the exact missing-firmware diagnostic, not an arbitrary failure.

## Loopback rollback

**Separate, opt-in diagnostic build, not the signed nightly.** Never use
the stock server here: [its host socket](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/network/netplay/netplay_frontend.c#L7839-L7906)
can bind wildcard addresses even with a localhost client. A macOS sandbox
port rule alone did not prevent this. The [task](../tools/frontend/netplay.py)
requires the exact audited arm64 binary and a separate sandbox per peer.
It is not run by `check`, which tests the evidence parser offline.

```sh
mise run state:netplay -- --diagnostic "$diagnostic" --nes "$nes" --gb "$gb"
```

The local external build kit is a prerequisite, not part of this repository.
It uses RetroArch `26292d0e942e860a358bbf426378f5517cfe723d` without the
Cocoa UI, discovery, relay, announcement, NAT traversal or UDP commands.
The diagnostic restricts address resolution and TCP bind, listen and connect
to IPv4 `127.0.0.1`. It records [actual CRC comparisons](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/network/netplay/netplay_frontend.c#L3915-L3966)
and [restore and replay events](https://github.com/libretro/RetroArch/blob/26292d0e942e860a358bbf426378f5517cfe723d/network/netplay/netplay_frontend.c#L4696-L4775)
at teardown. Treat a different build as unqualified pending a new source,
object-import and isolation audit. Do not substitute a stock executable.

```text
de685e873a84e8efa9731a28c1812d53a1f08e7dda5c83a53ab15bed4457cfba  source.patch
a93c7af213027f803c5fd5e0056c0018c1c4f11d35296fb09365087070866676  retroarch
```

Use identical cores and generated controller diagnostics, no cheats, GB
emulated RTC and no frame mixing. Both peers read all eight expected input
transitions: separate A buttons on two NES ports, or A and B on a shared GB
port (not link cable emulation). With checks every five frames, each guest
had one initial client state transfer, four corrections covering eight
replayed frames, 49 matching nonzero checksums and no reported mismatches
or additional sync loads. Counts can vary with scheduling. Require actual
correction and at least three distinct checked frames after the last one.
These local results do not qualify Internet play or change the published
`.info` rating of `basic`.
