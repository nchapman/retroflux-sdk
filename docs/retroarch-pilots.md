# Qualify the GB and NES pilots against RetroArch

Keep three results separate: [Lab's compiled RAM check](export-conformance.md#live-ram),
RetroArch's address translation below, and actual frontend execution. They
are not interchangeable. Use only trusted source, compilers and libraries.
Frontend checks use generated diagnostics, no firmware or accounts. The
[recorded replay check](#recorded-recovery-and-compatibility-matrix) is
separate and requires explicit access to matching content.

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

Omit one core or repeat `--case` with distinct cases to narrow a run. For a
full run require exit zero and exactly the five cases below for **each** of
`nes`, `gb` and `gbc`. Each JSON line includes executable, core and content
SHA-256; latency adds the tracer digest. The [runner](../tools/frontend/session.py)
checks the source bundle signature and pins every staged executable to
`cc4421b8fc7243e4da372015599552b81de62253903f6d02e14ca310a61ecb46`.
It snapshots core and tracer bytes once and uses a fresh portable installation,
HOME, XDG roots, options, saves and system files per launch. The profile blocks
IP connections, binds and reads under the account and environment homes.
This is targeted isolation, not a filesystem allowlist. Use only generated
diagnostics and trusted native code. A window can open and the null joypad driver can fall
back to SDL2. This does not test display or audio hardware.

The [checks](../tools/frontend/checks.py) pause with `RUN_FRAMES`, delimit the
multiline memory map with `GET_STATUS`, require a nonempty slot file and
accept successful slot and rewind replies without a final newline. The
nightly ran the following cases on NES `9468b2f` and GB `3b75347` (both DMG
and CGB), without installing any core info files. All 15 passed. Repeated
with GB `2209b00` and exact map/status checks in **every** launch, including
narrowed runs. All 15 passed again.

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
verifies scheduling, callback masks and sampled counter restoration, not
guest consumption of input or end-to-end latency. The tracer rejects conflicting
masks within a frame and the runner reads back the GB frame mixing option.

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
Run only on a trusted single-user machine. Loopback confinement doesn't
authenticate peers or reserve the port continuously. `check` tests only the
evidence parser offline.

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
or additional sync loads on the repeat with GB `2209b00`. Counts can vary
with scheduling. The runner checks player assignments before sending inputs,
correlates the accepted load with the forced restore, and reconciles restores
and replay counts with both wrapper traces through shutdown. A forced rewind
alone does not prove a load. It excludes the load frame, requires continuous
five-frame checks through the exercise (allowing startup and shutdown skew),
and requires at least three checks after the last correction. The settled
inputs do not identify which individual transition caused a correction.
These local results do not qualify Internet play or change the published
`.info` rating of `basic`.

## Recorded recovery and compatibility matrix

Build Lab in this SDK checkout. Inventory reads only the [reviewed recordings](regressions.md),
not games, local configuration or cores. It checks the file pins and logical
checksums, then counts routes with an input change within 120 frames of the
reviewed milestone and at least 60 frames including that change.

```sh
mise exec -- cargo build --locked --release -p retroflux-lab
for id in nes gb gbc; do mise run state:gameplay -- "$id" --inventory; done
```

Of 100 verified recordings per guest, 92 NES, 86 GB and 84 GBC routes met
those input criteria. The other 38 are **blocked for this window**, not
emulation mismatches. Inventory alone does not run any gameplay.

For an authorized offline replay, pass a trusted standalone release export
and the directory containing the exact files in the shared plan (including
`.zst`). The runner uses a snapshot of the export. No local configuration,
model, network service or reference binary is needed. Omit `--case` to
attempt the whole guest set. Keep reports and stderr private.

```sh
mise run state:gameplay -- gb --core "$gb" --library "$GB_LIBRARY" \
  --case super-mario-land > recorded.jsonl
mise run state:matrix -- stock.jsonl loopback.jsonl recorded.jsonl > matrix.md
```

The runner selects the reference mixer on NES. GB uses Manual colorization,
color correction and frame mixing disabled, emulated RTC and rumble level 0.
These are recovery settings, **not** changes to acceptance locks. Lab checks
content identity on each load and [compares a recorded window](export-conformance.md#recorded-recovery).
Missing content, timeouts and absent windows are blocked. Lab rejection,
including an ineffective prediction, fails the check; inspect stderr rather
than assuming a gameplay difference. Exit 2 means blocked or invalid, 1 failed,
0 passed. Always reconcile the selected IDs and exit code.

The [matrix](../tools/frontend/matrix.py) accepts one or more JSONL files from
`state:frontend`, `state:netplay`, `state:gameplay` (not inventory) and
[`state:cheats`](#database-cheats). It
rejects duplicate cases, inconsistent builds per guest and malformed evidence.
It counts only supplied records; an absent result is not a pass. Save and
RTC change counts compare the two endpoints; unchanged or absent storage
does not establish persistence coverage. A successful recovery check is not
a reference comparison, an actual frontend gameplay run or a test of game-specific
cheats. Keep the ports' own frozen acceptance and lifecycle gates.

## Cheat oracle diagnostics

Use trusted, standalone exports and the ports' pinned local playback libraries.
The [runner](../tools/frontend/cheat_oracle.py) checks the reference SHA-256
before loading it. Run once per guest (`nes`, `gb`, `gbc`), with the same
release Lab as the recorded checks. No commercial content or database needed.

```sh
mise run state:cheat-oracle -- nes --core "$nes" --oracle "$FCEUMM" > nes-oracle.jsonl
mise run state:matrix -- nes-oracle.jsonl nes-cheats.jsonl > matrix.md
```

The generated cartridge combines patched operands and RAM reads into one
[guest-written byte](export-conformance.md#cheat-mailbox). The runner checks
both cores against explicit expected bytes. The matrix counts a match only
when both are correct **and** agree. Exit 1 means unexpected bytes (even
if identical); exit 2 means the comparison could not run. Keep the JSONL
local. These cases aren't estimates of database accuracy.

- All three guests exercise a three-slot Game Genie list, comparison miss,
  overlapping codes and grouped RAM writes. When the first code misses,
  FCEUmm still reserves that address; Retroflux allows a later match.
- NES overwrites `$0211` before reading it. Our frame-start write is lost;
  FCEUmm substitutes the read. In a mixed group only Retroflux applies the
  Genie patch following a zero-page write.
- GB and GBC read WRAM via the normal address while GameShark targets its
  echo (bank 3 on Color). Both cores see the writes with VBlank enabled.
  With interrupts masked, only Retroflux writes. This checks whether a
  write reaches the guest, not the exact cycle it occurs.

## Database cheats

`state:cheats` runs the same reviewed routes and options through the **core**
handler. It doesn't launch RetroArch or test the frontend's RAM handler. Use a
trusted local machine: the code travels in a child process argument. Build Lab
as above, put `zstd` on PATH (also required for the asset tests in `mise run
check`), and use an authorized, already populated `retroflux-db` assets root.
The default snapshot in [the runner](../tools/frontend/cheats.py) pins the
`cheats.libretro` collection from `libretro/libretro-database` at
`ebd053693daaf0b355afad39ef9a0d4d0c892f2f`. `--snapshot HEX` selects another
local pin. Nothing is downloaded, refreshed or installed.

```sh
mise run state:cheats -- nes --assets "$ASSETS" --core "$nes" \
  --library "$NES_LIBRARY" > nes-cheats.jsonl
mise run state:matrix -- nes-cheats.jsonl recorded.jsonl > matrix.md
```

Run separately for `gb` and `gbc` with their own libraries. Use `--case ID`
to select one route. With that flag, repeat `--entry N` to choose specific
zero-based candidate indices, or set `--near FRAME` to probe another input
edge. Keep supplemental runs separate. The matrix rejects duplicate routes,
mixed asset snapshots and mixed builds per guest. It counts only supplied
rows. Keep JSONL, stderr, local paths, reports and assets out of Git.

1. The [loader](../tools/frontend/cheat_assets.py) checks snapshot identity,
   manifest, compressed and decoded file sizes and SHA-256. Only an exact
   system and filename stem match counts, including region and revision.
   This is not a guarantee the code targets that cartridge. The indexed
   `.cht` subset takes nonempty in-range emulator codes (handler 0 or
   absent), not descriptions, frontend writes or duplicate fields. It
   doesn't implement escaped strings, multiline values or section formats.
2. **Candidates** match the current port's syntax, not a response from the
   loaded binary. `ram` means internal NES RAM or GB GameShark work/echo/high
   RAM; `genie` and `compare` are single Game Genie codes without and with a
   comparison. Groups use `+` or `;` and count once as `group-ram`,
   `group-genie` (including comparisons) or `mixed`. By default the lowest
   index in each represented family runs verbatim, alone in slot 0. A file
   with no candidate contributes to coverage but not trial counts.
3. [Lab checks replay](export-conformance.md#recorded-cheat-effects) for each
   selected entry. A passing replay can still have **no observed effect**.
   An effect confined to state or storage need not be visible to a player.
   Neither a changed frame nor a filename establishes the advertised behavior.
   The sample is deterministic, not a random estimate of database accuracy.

Exit 2 means invalid input, no selected trials or at least one blocked trial
(missing content, timeout or no eligible edge); exit 1 means a failure without
blocks. Inspect both columns and reconcile route counts before using a matrix.
Exit 0 means all selected replays passed, not that all entries worked.
