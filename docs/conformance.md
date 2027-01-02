# Test a native port against itself

Use `retroflux_test_host::conformance` to check a promised behavior on a fixed
input route. Pick checks per machine, content and configuration. Passing means
the two executions agreed on the observations tested, **not** that either one
emulates the hardware correctly. Use [native comparison](native-comparison.md)
for two implementations and [Lab diff](diff.md) for reference parity.

Add `retroflux-test-host.workspace = true` under `[dev-dependencies]` in a
workspace core. Start with a small integration test. This helper needs only
`Emulator`; no observer, snapshots or exposed memory are required.

```rust
use retroflux_sdk::{Content, CoreError, Emulator};
use retroflux_test_host::conformance::{Checks, Frame};

fn repeatable<E: Emulator>(rom: &[u8]) -> Result<(), CoreError> {
    let mut route = [Frame::default(); 60];
    route[10].0[0] = 1; // One step with the low bit of player one's mask set.
    Checks::<E>::new(Content::Bytes(rom), &route).cold()
}
```

Use `Content::None` for a no-content machine. `Frame` is the full
`retroflux_recording::Frame`, including all four players and analog axes. For a
[recording](recordings.md), verify content identity before extracting frames;
the slice has no header. Pin startup choices on the load with
`Load::content(content).options(&[(key, value)])`,
control any external time or randomness and use the same content on every run.
No user save files, clocks or devices are supplied by the kit.

## Load files and subsystems

For a full-path core, pass an absolute path to `Checks::<MyCore>::new(Load::path(&path), &route)`.
For a subsystem, pass its numeric ID and one `SubsystemInput` per declared slot,
in order. Use `Missing` for an omitted optional slot. For example, for a mode
with a byte cartridge and a full-path disk:

```rust
use retroflux_sdk::{Load, SubsystemInput};

let inputs = [SubsystemInput::Bytes(cart), SubsystemInput::Path(disk_path)];
let checks = Checks::<MyCore>::new(Load::subsystem(7, &inputs), &route);
checks.cold()?;
checks.restore(30)?;
```

These use the same `Load` as `NativeSession::load` and `TestHost::load`.
Each load reopens every file independently, including during corruption checks.
Keep the files unchanged for the whole test. All constructors accept the same
startup options and firmware. The checks use a software capture host; hardware-only
cores need a different host.

## Supply the same firmware on every load

`Checks` supplies no firmware by default. For a core that [declares firmware](authoring-patterns.md#load-firmware-separately-from-game-content),
pass borrowed bytes under their exact filenames, not paths:

```rust
let files: &[(&str, &[u8])] = &[("boot.bin", boot)];
let load = retroflux_sdk::Load::content(Content::Bytes(rom)).firmware(files);
let checks = Checks::<MyCore>::new(load, &route);
checks.cold()?;
checks.restore(30)?;
```

Both executions use those files and startup options, including fresh loads for
reset and restore. Omit optional files to test absence; supplied files must
match the declared sizes. Missing required files and invalid mappings fail at
load (for example, `cold frame 0 reference: missing required firmware: boot.bin`).
SDK validation doesn't print file contents. Keep private bytes out of source
and logs; core errors and observed memory can still reveal sensitive data.
Use [native comparison](native-comparison.md#supply-firmware-per-side) for
different firmware on each side.

## Select contracts

For example, in a test with `rom`, a route of more than 30 inputs, a concrete
`MyCore` and a diagnostic `observer`:

```rust
use retroflux_test_host::conformance::{Channel, Checks, Reset};

let checks = Checks::<MyCore>::new(Content::Bytes(rom), &route)
    .memory(&[Channel::System, Channel::Save, Channel::Rtc])
    .with_state();
checks.cold()?;
checks.reset(30, Reset::KeepPersistence)?;
checks.restore(30)?;
checks.observed(&mut observer)?;
```

Each call loads independent `NativeSession`s. Frame 0 is load. Frame N is after
N inputs. Checks compare shutdown, current AV mode, video presentations and
stereo samples at every boundary using the same [normalization and difference
reports](native-comparison.md#boundaries-and-results) as `retroflux-compare`.
A skipped presentation and zero audio samples are legitimate step outputs.
Checks compare all persistent storage whenever present: battery, RTC and
active subsystem regions. Subsystem IDs, lengths and bytes must agree, even
without `.memory(...)`. `Save` and `Rtc` still refer to the ordinary host regions.

- `cold()` compares two power-on runs, not a proof of determinism. For
  example, both runs could see the same wall-clock second. Add `.memory(...)` to require specific
  views, including on other checks. `System` and `Vram` must be nonempty, at
  most 16 MiB and keep their loaded lengths across steps, reset and restore.
  The checks prefer validated `MemoryLayout.system` and `.video` live buffers
  over `system_ram()` and `video_ram()` slices, independently per channel.
  Each load retains its own `LiveMemory` handles. Replacing a selected live
  allocation fails even if its bytes match, including during prediction,
  reset, restore and corruption checks. Legacy slices may move.
  The candidate gets an extra read at each boundary to catch unstable values
  and read side effects. Expose a non-latching view; keep read-sensitive
  bus operations inside execution. `Save` and `Rtc` require nonempty host storage. Byte
  equality cannot establish that the documented layout is correct.
- `.with_state()` requires byte-identical serialized machine state at every
  boundary. Choose this for deterministic formats to catch changes that have
  not yet reached output. Without it, ordinary comparisons need no serializer.
- `reset(at, expected)` runs the prefix, resets the candidate, then compares
  immediately and throughout the remaining inputs. `KeepPersistence` expects a fresh
  machine with the prefix's persistent storage. `Unchanged` expects uninterrupted
  execution. Both preserve host storage. If neither describes your reset, write a specific
  test rather than declaring the nearest expectation.
- `restore(at)` captures machine state and separately copies all persistent regions
  to a fresh load, restores the state and compares against uninterrupted play
  immediately and on every subsequent input. This requires working snapshots,
  not necessarily canonical bytes. Pick a prefix that changes storage and a
  suffix that consumes it. `StatePortability::SameSession` fails before load;
  use the in-place check instead.
- `restore_with_newer_persistence(at, newer)` snapshots the candidate at `at`,
  advances it to `newer`, then restores **only machine state** in place. The
  reference stays at `at` and receives all newer persistent bytes. Both
  sides must agree immediately and when replaying the suffix starting at `at`.
  Use `at < newer <= route.len()` with no shutdown during the advance. At
  least one persistent region must change. This works with `SameSession`.
  Add `.with_state()` for byte comparisons at the rewind and throughout replay.
  For example, `checks.restore_with_newer_persistence(10, 30)?;`
  tests that restoring frame 10 keeps frame 30's persistence.
- `runahead(at, predicted)` checks temporary snapshots for `Serialized` and
  `Deterministic` cores. For example, `checks.runahead(10, &route[10..12])?;`
  saves a `SameInstance` checkpoint after ten inputs, runs two `Speculative`
  steps and discards their output and state. A speculative shutdown ends only
  that branch. Predictions must be nonempty but need not differ from or fit
  the remaining route. Unless portability is `SameSession`, a separate run
  restores a `SameBinary` checkpoint into a fresh load. Both checks compare
  selected views and all storage immediately, without a separate storage copy,
  then compare the remaining route as ordinary **retained** steps, not corrected
  replay. Neither requires canonical checkpoint bytes.
- `rollback(at, predicted)` checks a [corrected input window](#replay-corrected-inputs)
  against a clean run, including deterministic rollback state.
- `observed(&mut observer)` uses `step_observed` on the candidate and normal
  `step` on the reference. It requires `ObservedEmulator` for that observer.
  Assert expected events separately: a transparent observer may see no events.

All restore checks require the destination AV mode to match the checkpoint
before decoding. Restoring machine bytes cannot reconfigure the capture host.

An empty route, no input left after a checkpoint, early shutdown, unavailable
required capability, invalid capture or SDK error fails the check. Errors stop
at the first failure and identify the check and boundary for execution failures.
For example, `restore frame 31: Audio: sample 0 left: 5 vs 0` identifies the
first sample after restoring frame 30. Keep these tests local to trusted cores.
Capture and snapshot storage is bounded independently of route length; the
borrowed script, emulator and any observer buffers are caller-controlled.

## Replay corrected inputs

For a core that declares `Emulator::STATE_SUPPORT = StateSupport::Deterministic`,
choose a configuration where `checkpoints_available()` and `rollback_available()` stay true.
Use the route as the **correct** inputs. Pass only the predictions to replace.
For example, change player one's first button for one of three predicted frames:

```rust
let mut predicted = [route[10], route[11], route[12]];
predicted[0].0[0] ^= 1;
Checks::<MyCore>::new(Content::Bytes(rom), &route).rollback(10, &predicted)?;
```

Both `rollback` and `rollback_from` run the route twice with a fresh pair of
sessions each time. After ten ordinary steps the reference supplies a
`StateContext::Rollback` checkpoint. The candidate runs the three predictions
as retained frames, then restores the checkpoint, **including battery, RTC and
subsystem storage**. No separate persistence copy repairs an incomplete
snapshot. Predicted outputs are discarded. The reference always runs the
correct route with output enabled and never rewinds.

The candidate runs frames 11–13 again with `ExecutionPhase::Replay` and the
correct inputs. The first pass compares video and audio throughout. The second
(`rollback masked`) disables both outputs on the candidate for **all three
corrections**, as [RetroArch at 826f279 does during netplay replay](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/runloop.c#L4732-L4735).
The masked steps must deliver no presentations or samples. Both sessions
resume ordinary retained steps at frame 14, comparing video and audio again.
A hidden frame invalidates repeat history: redraw if `repeat_frame()` fails.

Both passes compare shutdown, AV mode, selected memory, persistence and
rollback bytes even without `.with_state()` at load, after restore and at
every matching frame. The check starts the two serialization buffers with
different bytes to expose unwritten fields or padding.
Predictions must fit the route, differ from it at least once and not shut
down the machine. Prediction must end in the checkpoint’s AV mode: restore
cannot switch modes, so a mismatch fails before calling the decoder.
Use **nonneutral corrected inputs** that affect the guest. Leave a **retained
tail** long enough to expose delayed effects on pictures and sound. A window
ending at the last input is valid but can't test resumed output.
A passing test on one build doesn't verify
cross-platform encoding, network transport or suppression of one-shot host
effects. Use [Lab's `--require-rollback`](export-conformance.md#corrected-input-replay)
to check corrected replay through a compiled export as well.

For a [portable format](sdk-execution.md#rollback-encoding), also test a
trusted checkpoint from a different target or a hand-checked golden vector:

```rust
Checks::<MyCore>::new(Content::Bytes(rom), &route)
    .rollback_from(10, &predicted, &peer_checkpoint)?;
```

Capture `peer_checkpoint` with native `serialize_for(StateContext::Rollback, …)`
after the same ten inputs, with matching content, firmware, options, initial
storage and clock. Include all storage bytes, **not** the export header.
The check compares the complete local checkpoint to the supplied bytes before
prediction and reports a length mismatch or the first differing offset. On a
match it restores the supplied bytes and checks corrected replay as above.
Run in both directions at meaningful boundaries. Include non-symmetric values
such as `0x1234` to expose byte swaps. Keep private checkpoints out of Git.

For the GB and NES pilots, [the exchange probe](../tools/rollback/check.py)
generates both public counters and tests native Rust against
`wasm32-unknown-unknown`. Run only with **trusted** checkouts; it builds
and executes both projects. Install the target, Node and Python 3.11+ first.
Both ports must pin the same published SDK and their Cargo dependencies
must be cached for offline builds.

```sh
mise exec -- python3 -B tools/rollback/check.py --gb ../retroflux-gb --nes ../retroflux-nes
```

The probe exchanges step-60 checkpoints in both directions, corrects three
predictions and compares state, system and video RAM, battery, RTC (GB), pixels and
audio through step 72. It tests the ports' **pinned SDK**, not an unpinned
workspace build. Compare compiled exports separately with Lab.
[SDK CI](../.github/workflows/ci.yml) runs the codec, conformance and export
fixtures on emulated big-endian s390x as well as the usual little-endian hosts.
That checks the SDK fixtures, not your port's format.

[RetroArch at 69a4f0e](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/network/netplay/netplay_frontend.c#L3902-L3966)
also restores and re-simulates corrected inputs. This native test uses SDK
states, not RetroArch's [netplay container](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/network/netplay/netplay_frontend.c#L7733-L7770).

For timing, allocation counts and checkpoint sizes, see the
[native state benchmark](state-bench.md).

## Reject invalid state without partial mutation

Only test corruptions the format promises to reject. For a format with a
mandatory magic byte, for example:

```rust
let checks = Checks::<MyCore>::new(Content::Bytes(rom), &route)
    .memory(&[Channel::Save, Channel::Rtc]); // Require both if the machine has both.
checks.rejects_corruption(10, |bytes| bytes[0] ^= 1)?;
```

After 10 inputs, the candidate must accept its own snapshot unchanged, then
reject the edited copy. The closure receives a fixed-length slice and must
change it. The check compares AV mode, serialized bytes, requested memory and
all persistent regions before the next input. It also compares the full route
against uninterrupted execution, including state bytes even without
`.with_state()`. Leave at least one input after the edit. Choose a suffix that
would reveal changes to hidden state, such as a delayed write to battery RAM.
This requires deterministic serialization; it cannot detect hidden changes
that don't affect the tested observations. Use separate cases for other
invalid fields. An arbitrary bit flip in RAM can be a perfectly valid state.

`NativeSession` rejects wrong lengths before invoking the core. A hook error
ends the session unless the core opts into `Emulator::ATOMIC_RESTORE` and
keeps its AV mode unchanged. Opt in only after checking every rejection path
for partial writes, including to hidden state. The export then returns `false`
without requesting shutdown, so a frontend can continue playing. For example,
[RetroArch at 69a4f0e](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_save.c#L877-L880)
propagates rejection as a failed load. A frontend cannot infer atomicity from
`false` for arbitrary third-party cores.

Both rejection helpers use `Emulator::serialize_for` and `unserialize_for`
with `StateContext::Normal`, just like ordinary saves. The route check invokes
these hooks directly inside a diagnostic step, before running the next frame.
For another encoding, select the context explicitly:

```rust
use retroflux_sdk::StateContext;

checks.rejects_corruption_for(10, StateContext::Rollback, |bytes| bytes[0] ^= 1)?;
```

The route check requires session support for the selected context and compares
that encoding throughout the route. The edit receives only the machine payload,
never the SDK-managed persistence suffix. Pick an invalid edit for that format.

To test just a disposable
machine's valid round trip, rejection, serialized bytes and AV mode without
host storage or a route, use the standalone helper. Its context-selectable
variant, `rejects_corruption_for(machine, context, corrupt)`, exercises the
hooks directly without checking session support:

```rust
use retroflux_test_host::conformance::rejects_corruption;

let machine = retroflux_sdk::Load::content(Content::Bytes(rom)).build::<MyCore>()?;
rejects_corruption(machine, |bytes| bytes[0] ^= 1)?;
```
