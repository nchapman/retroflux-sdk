# SDK compatibility

This inventory describes the boundaries to test, not a release qualification.
For platform results, individual core probes and the RetroArch oracle procedure,
see the [original compatibility report](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/compatibility.md).

## Host, SDK and export coverage

A feature in the **host** lets Retroflux use it with a third-party core. For
our own cores, the **SDK** must expose it to Rust emulators, and the **exporter**
must translate it for libretro frontends such as RetroArch. A host check
alone proves neither. This is a code inventory, not a conformance audit or
an assertion that every frontend offers the same controls.

| Capability | [Libretro host](../crates/retroflux-libretro/src/loader/session.rs) | [Native SDK](../crates/retroflux-sdk/src/lib.rs) | [Libretro export](../crates/retroflux-libretro-export/src/lib.rs) |
|---|---|---|---|
| Content and firmware | Memory and full-path loading, system directory | Content, path and firmware hooks | Loads content and resolves declared firmware |
| Options and input | Legacy, v1/v2 options and controller choices | Option metadata, input descriptors and joypad subclasses | Negotiates option version and publishes controller metadata |
| Runtime AV changes, frame repeats and rumble | Routes to capable sinks | [Frame hooks](../crates/retroflux-sdk/src/frame.rs) | [Frontend callbacks](../crates/retroflux-libretro-export/src/ffi/callbacks.rs) |
| [Hardware video](sdk-video.md) | GL Core and Vulkan on Linux and macOS; GLES on Linux | Typed renderers and host-owned devices | Negotiates declared renderers and optional pixel fallback |
| Save RAM, RTC and states | Persistence and restore | Memory and serialization hooks | Memory and state entry points |
| Messages and logging | Console messages and logging | Frame messages | Basic messages; firmware diagnostics use frontend logging or stderr |
| [Disc control](sdk-discs.md) | Switch existing images, read metadata | Optional drive and playlist edits | Extended table, legacy fallback |
| Performance | Provides callbacks and records hints | Optional level, not perf counters | Publishes level |
| [Live memory and achievements](sdk-memory.md) | RAM snapshots, full-span descriptor checks and achievement declarations; no address decoder or service | Live views, descriptors and explicit policy | Publishes maps and declarations |
| [Execution](sdk-execution.md) | Retained, speculative and replay steps; ordinary, local and rollback snapshots | Phase, A/V, timing, temporary states | Queries host intent and serialization context |
| [Subsystems](sdk-subsystems.md) | [Headless launch](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/frontend-subsystems.md) | Multi-slot loads and independent storage | Publishes declarations and loads special content |
| Core-native cheats | Forwards indexed codes and clear; no support probe | Optional `Cheats` with rejection errors | Forwards both ABI calls |

Between frames, `LibretroSession::set_cheat` forwards the caller's index,
enabled flag and nonempty, NUL-free code. `clear_cheats` requests a cheat
reset, not a machine reset. [Both ABI calls return void](../crates/retroflux-libretro-sys/libretro.h#L10050-L10066):
success means the call completed, not that the core accepted a code.
[RetroArch's cheat manager](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/cheat_manager.c#L97-L121)
clears and renumbers enabled emulator codes when applying its list. That's
frontend policy, not part of the [imported session API](../crates/retroflux-libretro/tests/cheats.rs).

RAM edits are separate: `ram_mapping` checks a matching full system or video
RAM span. The unsafe `write_mapped_byte` also requires the caller to know
that the core permits exclusive frontend writes.

For the next SDK/export audit, check the [pinned ABI](clean-room.md#libretro-api-1),
compare native and exported behavior on the same fixture, then record which
cases also ran against RetroArch. [Pulse parity](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/compatibility.md#phase-7d-sdk-and-export-parity)
only covers the paths it exercises. Prioritize gaps with a core that needs them.

### Standard disk control for PSX

**At the original review.** The PSX port already handles M3U playlists, disc
changes and drive state across saves. Its `retroflux_psx_disc` option sends
commands; the last command is not the current drive state. RetroArch's disk
menu cannot use that option as a callback table. Our host's [disc support](../crates/retroflux-libretro/src/loader/disc.rs)
works in the opposite direction.

- [x] Add an optional SDK drive API for image count, selected index and tray
  state. Keep eject, select and close separate so a game can run with the
  tray open. Distinguish an open tray from a closed, empty one. Use the
  [ABI's zero-based indices and no-image convention](../crates/retroflux-libretro-sys/libretro.h#L7281-L7342),
  not the PSX option's one-based numbering.
- [x] In `retro_init`, [query the interface version](../crates/retroflux-libretro-sys/libretro.h#L2050-L2082).
  Register `SET_DISK_CONTROL_EXT_INTERFACE` for v1 or later, otherwise
  `SET_DISK_CONTROL_INTERFACE`. Supply the [five switching callbacks](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/disk_control_interface.c#L124-L144)
  and optional labels and paths. [Drive tests](sdk-discs.md) also cover playlist edits and initial-image selection.
- [ ] Exercise a synthetic two-disc core natively, through our loader and in
  RetroArch. Check an open-tray frame, selection while ejected, rejection
  while closed, empty close, disc 2 and state restore. Test legacy fallback
  separately: [RetroArch 1.22.2 reports v1](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2194-L2224).
- [ ] Update the PSX dependency pin and wire the port to the shared API.
  Verify a swap through the standard menu without using the command option.
  Check the existing [frontend disc commands](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/crates/retroflux-frontend/src/playback/worker/transport.rs)
  against the packaged export, not just a native SDK fixture.
