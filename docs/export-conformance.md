# Check a libretro export with Lab

Use `retroflux-lab conformance` to exercise the **built dynamic library** with
neutral input, no window and no audio device. For example, from the Retroflux
checkout, build and check the public Pulse test machine:

```sh
cargo build --locked --release -p retroflux-pulse-libretro
mise run lab -- conformance --core target/release/libretroflux_pulse_libretro.dylib --require-state --require-save
```

Use `libretroflux_pulse_libretro.so` on Linux or
`retroflux_pulse_libretro.dll` on Windows. Use a library built for the host.
**Only run trusted native code.** Lab loads the explicit `--core PATH` in its
own process. The library and its dependencies must honor the libretro ABI,
stop all callbacks and release session resources at deinit, and support
repeated initialization. This is not a sandbox or a timeout.

- `--content PATH` loads one file. Omit it to request no-content execution;
  Lab doesn't infer a game or a core. All loads get separate, empty temporary
  system and save directories. No user saves or firmware are supplied.
- `--frames N` sets the main run length (1–10000, default 60). Every step
  must continue. The run must deliver software pixels and stereo samples at
  a positive sample rate. This probe isn't for video-only exports.
- `--require-state`, `--require-save` and `--require-rtc` make persistent
  state support, nonempty save RAM and nonempty RTC storage mandatory,
  respectively. Lab probes them even without the flags. A broken capture or
  restore after a positive support probe is always an error.
- `--set-option KEY=VALUE` applies a registered option to every load. Repeat
  for different keys. Unknown keys, stale values and duplicates fail.
- `--require-checkpoints` adds the [temporary checks](#temporary-checkpoints)
  below. It requires ordinary states too. Leave it off for Basic cores like
  Pulse.
- `--require-rollback` includes those checks and tests [corrected input replay](#corrected-input-replay).
- `--require-live-ram` explicitly authorizes [live RAM edits](#live-ram) on
  a separate load. Do not use it on read-only or unknown cores.

## What a pass means

Just before step N, Lab copies save RAM and RTC and, when supported, captures
machine state. After step N it restores the machine state alone and checks
that **current** host storage did not roll back. Then it reinstalls the
checkpoint's storage and restores the same state again. Replaying step N must
match the original step's video presentations, stereo samples, final AV mode
and resulting storage. Lab compares pixel and audio digests, ignoring row
padding and audio batch boundaries. A repeat counts like a redraw of the same
pixels. Guest writes during a step are allowed: Pulse increments save RAM on
every step. A checkpoint with no writes cannot demonstrate rollback of those
bytes. The `storage_changed` booleans for `save_ram` and `rtc` report
whether bytes differed across the checkpoint step, not whether a guest
write occurred. Missing regions also report false. Select a different N to
exercise another boundary.

Reset must preserve storage immediately. Lab steps once after reset, unloads
and deinitializes, reopens the same pinned library mapping, loads again,
steps once and closes again. Both extra probes require video and audio.
Reset and reload don't assert equivalence to a cold boot.

On success Lab writes one JSON object to stdout and exits zero. `core` and
`version` come from the export; `content` is a boolean, not a path. `frames`,
`video_frames` (new pixel submissions), `video_repeats` and `stereo_samples`
(stereo pairs) count only the main run. `pixel_format` is the last software
format received during that run. `width`, `height`, `fps` and
`sample_rate_hz` describe the configured mode at its end, not measured speed.
`state`, `save_ram` and `rtc` each report `status` (`passed` or `unsupported`)
and `bytes` captured. `unsupported_count` counts unavailable capabilities
among those three. Unsupported state means the loader couldn't offer a
persistent snapshot, not necessarily that the core lacks serialization.
`status`, `reset` and `reload` are `passed` only on complete success. Errors
exit nonzero with diagnostics on stderr instead of a pass report. Native code
can print directly to either stream; use quiet builds for automation.

This is a short self-check, not evidence of accuracy, reference parity or
RetroArch compatibility. It doesn't control [external clocks](rtc-verification.md)
or test every state or input. For checks on a chosen native route, see
[native conformance](conformance.md).

## Live RAM

Use `--require-live-ram` **only** when both standard system and video RAM
IDs are exclusively writable between calls and support arbitrary byte edits.
The libretro descriptor alone doesn't guarantee that. The flag requires
ordinary states and a full, flagged, explicit zero-offset descriptor for
each chip. This deliberately excludes valid split, partial or inferred maps.

Lab compares the two [mapping identities](sdk-memory.md) at load, after N
neutral steps, after restores and after reset. It edits the first and last
byte of each chip through the standard IDs, re-queries the full regions and
checks both the original and edited snapshots by restoring each one. Live
edits must not change persistent storage. The additional run does not affect
main-run counts. The optional JSON object `live_ram` reports `status`,
`system_bytes` and `video_bytes`. A pass does not prove guest address
translation or that the CPU consumed the edits. Use the
[RetroArch helper probe](retroarch-pilots.md) for those checks.

## Temporary checkpoints

Pick a diagnostic that makes real, observable writes. For a clocked GB
diagnostic generated by the port's `conformance --rtc` example:

```sh
retroflux-lab conformance --core "$GB_EXPORT" --content "$CLOCK_GB" \
  --set-option retroflux_gb_rtc=Emulated --frames 60 \
  --require-checkpoints --require-save --require-rtc
```

For a battery-only NES counter, omit the clock option and `--require-rtc`.
With `--require-checkpoints`, required storage must **change** on step N.
Required storage at capture must also differ from a fresh load, or a broken
transfer could look like success. Choose a different N if necessary. Lab never
invents RTC or battery bytes.

Lab captures both temporary states just before step N. After the ordinary
checks it restores `SameInstance`, runs one disposable frame with the
speculative execution phase, restores again and resumes retained playback.
It also opens a fresh load of the same mapped library and resumes from
`SameBinary`. Each temporary restore must recover the checkpoint's storage
**without host repair**. A different AV mode at restore (including on the
fresh load) fails before decoding; a change during transfer also fails.
The codec itself must query the context. Both continuations must match step N's
video, audio, AV mode and storage. The normal reset and clean reload checks
still run. On success `checkpoints.same_instance` and `checkpoints.same_binary`
are `passed`; without either checkpoint flag the object is absent.

This targets context-aware SDK exports, not arbitrary cores. It doesn't test
another address space, pointer portability, cross-build compatibility, the
frontend's choice of context, corrected inputs or netplay. Pair it with
[native conformance](conformance.md) over longer routes.

## Corrected input replay

For a deterministic configuration, replace `--require-checkpoints` above
with `--require-rollback`. Use a trusted public diagnostic that responds to
player one's A button (e.g. the NES counter or GB's clocked counter with
emulated time). This probe intentionally changes input **outside** the
reported N frames.

Lab tests both directions: predict A held and correct to neutral, then
predict neutral and correct to A held. Each route starts after N neutral
steps. The reference continues uninterrupted. Two independent candidates
must match its checkpoint byte for byte. Each runs three incorrect inputs as
**retained** frames. At least one prediction must change the checkpoint
relative to the reference. Required save RAM and RTC must differ from the
starting checkpoint by the end of prediction.

Each candidate restores the reference checkpoint without copying storage
separately. The restored state, storage and AV mode must match. Both run
the three corrections in `Replay`, one with outputs enabled and one with
both outputs disabled. Lab compares AV mode, storage and rollback bytes at
every boundary and video and audio on visible steps. Both candidates must
then match one more ordinary neutral step **with output enabled**. Lab uses
digests for byte streams after the transfer boundary.
On success the report adds `rollback.status = "passed"` and
`rollback.corrected_frames = 3`. A refusal or an unobservable correction
fails the command. A fixed `retro_serialize_size` alone doesn't establish
rollback availability.

All loads use the same mapped library. Test [native checkpoint exchange](conformance.md#replay-corrected-inputs)
across actual targets too. This command doesn't start RetroArch, transmit
data or qualify a netplay transport.

## Recorded recovery

Use `--replay-input PATH --near FRAME` instead of `--frames` and the
`--require-*` flags. Supply matching `--content` for a content-bound route.
Lab verifies the recording and picks the nearest input change within 120
frames of the one-based target (1–100000), preferring the earlier tie. The
first sample doesn't count as a change. The change starts a 60-frame window.
The [shared route runner](retroarch-pilots.md#recorded-recovery-and-compatibility-matrix)
selects the target and options for GB, GBC and NES.

Lab runs the recorded prefix from boot, snapshots at the cut and compares
these runs with the uninterrupted candidate window:

- Restore ordinary state with current storage, then restore both at the cut.
- Run two speculative steps, restore and continue, for both the local
  checkpoint and a fresh load of the same library using `SameBinary`.
- Predict held input from the previous step, restore and replay the actual
  inputs: two frames locally, then three in each independent peer run (one
  visible, one muted). Each prediction must change rollback state.

Each continuation must match through the end of the window. Lab compares
rollback bytes, storage, AV mode and visible output as in corrected input
replay. The result reports the selected `first_frame`, recording and content
identities, window length, peer correction length and whether save or RTC
bytes differ between the window endpoints. It doesn't assert that the
candidate reached the reference's milestone or that storage survives exit.

## Cheat mailbox

For a trusted diagnostic cartridge, use `conformance --cheat-mailbox OFFSET`
with one `--cheat-entry CODE` per enabled slot and `--frames N` per phase.
Lab reads the zero-based system RAM byte after each phase: clean, full list,
last entry alone (multiple entries only), then cleared. The guest runs
continuously; clearing codes doesn't reverse earlier writes. Lab rebuilds
slots from zero as [RetroArch does](https://github.com/libretro/RetroArch/blob/26292d0e9/cheat_manager.c),
not by disabling individual slots. `passed` means Lab sampled the diagnostic;
the [oracle runner](retroarch-pilots.md#cheat-oracle-diagnostics) checks
`mailbox` against the cartridge's expected results.

## Recorded cheat effects

Add `--cheat-code CODE` to `conformance --replay-input PATH --near FRAME`
with matching content and a trusted core. This replaces recorded recovery,
not an additional rollback requirement. The [database runner](retroarch-pilots.md#database-cheats)
selects pinned entries automatically. The argument is visible to local process
inspection; the JSON result omits it.

Lab compares a clean window with the same 60 inputs after enabling one entry
in slot 0 at the cut. It restores the ordinary state and host save/RTC bytes
before each continuation. With the cheat retained or re-enabled, every step
must reproduce the active run. Disabling it or clearing the active list must
reproduce the clean run. Lab compares video, audio, AV mode, system RAM,
storage and serialized state, and rejects immediate storage mutation by the
cheat callbacks. Restoring storage is deliberate: disabling a code alone
doesn't undo writes already made by the game.

The five `*_changed_frames` counts compare active against clean video, audio,
RAM, storage and state separately. Zero across all five is inconclusive:
libretro's cheat callbacks have no acceptance status, and this short window
may never exercise a valid code. Absent memory can't demonstrate an effect.

## Generate RetroArch metadata

Use the [Pulse declaration](../cores/pulse-libretro/core-info.toml) as a
minimal example. With the release build above:

```sh
mise run lab -- core-info --core target/release/libretroflux_pulse_libretro.dylib --metadata cores/pulse-libretro/core-info.toml --output-dir target
```

This loads trusted native code **in process** to read `retro_get_system_info`.
Lab checks `expected_name` against the exported name and takes the version,
content extensions and full-path requirement from that library. It writes
`target/retroflux_pulse_libretro.info`, replacing the previous file only
after validation. The output directory must already exist. Pair this with
`retroflux_pulse_libretro.dylib`, `.so` or `.dll` (drop Cargo's `lib` prefix).
Do not try to execute an Android library on the desktop or assume two builds
have identical metadata without checking them.

- Required: `id` (lowercase ASCII letter followed by lowercase letters,
  digits or underscores, at most 64 characters total; Lab appends `_libretro`),
  `expected_name`, `display_name`, `systemname`, `supports_no_game` and
  `savestate`. The last two are booleans declared by the port, not inferred.
- With `savestate = true`, the optional `savestate_features` string must
  **not exceed** the port's `Emulator::STATE_SUPPORT`: `"basic"` (`StateSupport::Basic`,
  ordinary saves), `"serialized"` (`Serialized`, complete local temporary
  snapshots) or `"deterministic"` (`Deterministic`, [portable checkpoints](sdk-execution.md#rollback-encoding)
  and corrected-input replay across peers). Declare this manually:
  `retro_get_system_info` has no field for the level. Keep the declaration
  at `basic` until the stronger frontend behavior has been qualified.
  Check [RetroArch's rewind and runahead limits](sdk-execution.md#retroarch-compatibility).
  With `savestate = false`, omit `savestate_features`.
- Optional: `manufacturer`, `systemid`, `license`, string arrays `authors`
  and `database`, and one `[[firmware]]` table per file with `name`,
  `description` and a boolean `required`. Use simple filenames, not paths.
  Don't distribute firmware with a core.
- The manifest is limited to 64 KiB. String values must be nonempty, trimmed,
  at most 512 UTF-8 bytes and free of control characters, double quotes,
  backslashes, `#` and `|`. Lab supplies list separators.

For `savestate = true`, Lab and release builds explicitly write
`savestate_features = "basic"` unless the manifest specifies a level.
The level is optional in the manifest, **not** in the generated `.info` file
when saves are enabled. [The packager](../tools/package_core.py) rejects a
missing level. Regenerate older files with `retroflux-lab core-info`: RetroArch
[defaults missing or unrecognized levels to deterministic](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/core_info.c#L1854-L1882)
and [normally requires that level for netplay](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/core_info.c#L2847-L2861).

Review the declarations against real behavior and distribution rights before
shipping. An `.info` file neither grants a license nor registers the core in
RetroArch's Core Downloader.
