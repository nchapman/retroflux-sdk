# Frame intent and rollback states

Use `frame.execution()` for host hints, not guest input. Ordinary `Session::step`
keeps the frame and both outputs. A native embedder can provide explicit intent
for just one step:

```rust
use retroflux_sdk::{Execution, ExecutionPhase, StateContext};

let mode = session.av_info();
let mut checkpoint = vec![0; session.state_bytes_for(StateContext::Rollback)];
session.serialize_for(StateContext::Rollback, &mut checkpoint)?;
// After predicting input, restore the checkpoint, install corrected input on
// the host, then replay the corrected window one step at a time.
if session.av_info() != mode {
    return Err("cannot restore across AV modes; restart from a compatible boundary".into());
}
session.unserialize_for(StateContext::Rollback, &checkpoint)?;
session.step_in(&mut host, Execution {
    phase: ExecutionPhase::Replay,
    video: false,
    audio: false,
    ..Default::default()
})?;
```

The caller owns checkpoint selection, input history and resimulation. This is
not a transport or a multiplayer service.

**Keep AV mode fixed across the prediction window.** Speculation can still
reconfigure the host, even with video disabled. Restores cannot renegotiate
AV. If prediction ends in a different mode, stop before calling the decoder:
restoring the old mode would fail the session. `Checks::rollback` checks this
boundary. Don't promise rollback for routes that can cross it.

## What changes during a step

- `Retained` is the first execution. `Replay` replaces earlier execution with
  corrected inputs. `Speculative` means the host will discard the result by
  restoring a checkpoint. Neither replay nor speculation emits SDK messages
  or rumble. A speculative shutdown doesn't prevent restoring that checkpoint.
  Gate other one-shot effects in the core. Avoid irreversible external I/O.
- Audio and video are independent of the phase. Disabled submissions don't
  reach the sinks. A hidden frame invalidates repeat history. Keep advancing
  all guest state, including sound chips and graphics readback. Speculative
  execution can still produce the picture that the host wants to show.
- `throttle`, `target_sample_rate` and `netplay_client` are optional. A zero
  throttle rate has no fixed target; client zero is the host. `PERFORMANCE_LEVEL`
  is an optional static hint, not a requirement to use a specific backend.

The exporter asks for the execution phase, A/V mask, throttle and target rate,
plus the client index for deterministic cores. Missing phase information means
retained execution, **not** an inference from the A/V mask. RetroArch 1.22.2
[clears VIDEO for the null driver](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3110-L3148)
but still [counts frames to exit](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L5925-L5932).
When the phase command is unavailable and VIDEO is clear we keep forwarding
submissions for the host to discard, except hard-disabled audio. Hosts without
phase reporting cannot provide reliable replay effect suppression.

## Choose the guarantee, not just a buffer size

Set `Emulator::STATE_SUPPORT` to the strongest contract the core meets.
The [`savestate_features` declaration](export-conformance.md#generate-retroarch-metadata)
can be more conservative pending real frontend verification, never stronger.
A zero `state_bytes()` always means unsupported.

| `StateSupport` | Native contexts | Contract |
|---|---|---|
| `Basic` (default) | `Normal` | Ordinary snapshots only. Export signals incomplete frame-sensitive state. |
| `Serialized` | Also `SameInstance` and `SameBinary` | Complete snapshots when the host requests a temporary context. |
| `Deterministic` | Also `Rollback` | Corrected input replay and [identical checkpoint bytes](#rollback-encoding) across compatible peers. |

`STATE_PORTABILITY` defaults to `Portable`. Declare `SameEndian`, `SamePlatform`
or `SameSession` for restricted formats. The last excludes second-instance
snapshots and disables exported states if the host doesn't acknowledge the
restriction. Deterministic cores must be portable. The SDK uses fixed sizes,
not variable-size, delayed initialization or managed lifetime protocols.

For `SameSession`, generic `SaveState` capture **and** restore are unavailable:
those bytes cannot be persisted. Fresh-load `Checks::restore` and checkpoint
seek are unavailable too. Native `session.serialize` and `session.unserialize`
still support ordinary snapshots **within the same load**. The caller must
keep these raw bytes with their originating session. For a complete temporary
checkpoint use `SameInstance` with `Serialized` support instead.

Use the ordinary `serialize` and `unserialize` hooks if the same encoding
works everywhere. Override `serialize_for` and `unserialize_for` together for
context-specific encodings. The machine payload has exactly `state_bytes()`
bytes in every context. Include all machine-owned live memory and drive state;
control clocks and randomness. The SDK cannot infer missing data.

Normal saves leave SDK-managed persistent storage alone. For temporary states
the SDK appends battery RAM, RTC and active component saves in declaration
order, applying those bytes only after a successful machine restore. The
complete snapshot must fit 256 MiB. Use the same context, content, layouts,
firmware, options and compatible build when restoring. `state_bytes_for` is
zero for unavailable contexts. Do not feed temporary states to normal restore.

Restrict incompatible configurations before either codec runs:

- Return false from `Emulator::checkpoints_available` to disable **all**
  temporary states, for example while a display filter or motor needs
  history that isn't checkpointed.
- Return false from `Emulator::rollback_available` to disable only rollback,
  for example while a cartridge uses wall time.

Both queries default to true and can only restrict the declared support.
`state_bytes_for` returns zero for blocked contexts. Capture and restore
recheck the live settings, including for previously captured snapshots.
Ordinary saves and the fixed export capacity are unaffected. Start a new
history after configuration changes; enabling emulated time cannot undo
earlier wall time. Static frontend metadata cannot express these restrictions.

### Rollback encoding

For the same checkpoint, compatible peers **must produce identical bytes**
and **must be able to restore each other's bytes**. This includes the storage
suffix. After restore, replaying the same inputs must reproduce the same
guest behavior and checkpoints. A successful local round trip isn't enough.

- Specify field widths, order and byte order for each format version. Encode
  multi-byte integers in a fixed little- or big-endian order, never host order.
  For example, `0x1234` is always `34 12` in a little-endian field, even on a
  big-endian host. This is a format decision, not a per-peer option.
- Write every byte, including reserved space and unused slots. Don't persist
  host pointers, native struct layouts or platform-sized fields. Encode guest
  addresses at their defined widths. Preserve byte-addressed guest RAM as
  bytes; convert host-native words explicitly.
- The SDK copies storage verbatim. Its contents must also be portable.
  [`retroflux-state`](state-codecs.md#use-one-encoding-for-rollback-and-disk-saves)
  already writes fixed little-endian scalars. No second codec or `SameEndian`
  restriction is needed for that choice.

### Export layout

The [libretro ABI](../crates/retroflux-libretro-sys/libretro.h#L10013-L10043)
forbids growing `retro_serialize_size` after load. The exporter reserves the
largest layout throughout the load. For loads with temporary states it adds
a versioned header identifying the context, machine size and storage layout.
The header's multi-byte fields are big-endian. The [shared export format](../crates/retroflux-sdk/src/export_state.rs)
does not convert the machine payload or storage. See the [little-endian example](../crates/retroflux-libretro-export/tests/execution.rs).
Ordinary captures zero-fill unused space. The exporter rejects a mismatched
header before calling the core. Native snapshots don't have this wrapper.
The 256 MiB export limit includes the header; if it won't fit, only ordinary
states are available. Ordinary-only exports retain the raw machine format.
Unpadded machine states are accepted only as ordinary saves, unless
indistinguishable from a truncated header for this layout. Padded snapshots
require a valid header. The exporter marks a framed capture invalid until
the codec and call guard succeed. Always discard the buffer on failure:
a raw, ordinary-only format has no header to invalidate.

### Test local checkpoints before enabling frontend features

For a diagnostic that writes battery RAM or RTC, pair
[`Checks::restore_with_newer_persistence` and `Checks::runahead`](conformance.md)
on the same route. The former catches accidental loss of newer saves; the
latter catches leakage of predicted writes. Then check the compiled export
with [`--require-checkpoints`](export-conformance.md#temporary-checkpoints).
No custom serialization hooks are needed if the machine encoding already
covers all nonpersistent state.

On import, generic `SaveState` always requests `Normal`. For trusted exports,
`LibretroSession::capture_checkpoint` takes a `CheckpointKind` and returns
an opaque token. `restore_checkpoint` checks the originating load
(`SameInstance`) or mapped library (`SameBinary` and `Rollback`). Keep content,
options, firmware and storage layout matched. The importer checks the AV
mode, pixel format and rotation before and after transfer. Both operations
require persistent state support, reject incomplete states and require a
context query in the codec itself, not a size or AV query. This is stricter than the ABI; the importer
doesn't provide single-session-only states. Rollback also rejects endian-
and platform-dependent states. Only `CheckpointKind::Rollback` exposes
`rollback_bytes()` for comparison; they can contain private saves. The
importer doesn't accept external peer data. `step_speculative` and
`step_replay` set the phase for one call, not an output mask.
`step_replay_muted` also requests no audio or video, like
[RetroArch's netplay replay](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/runloop.c#L4732-L4735).
Use disposable sinks since cores can ignore the mask. Never flush predictions
to persistent storage.

### RetroArch compatibility

RetroArch at `826f279` [queries phase and context separately](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/runloop.c#L4754-L4782).
Its [choice of special context](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/runloop.c#L13103-L13130)
depends on the active feature and availability of a second instance, not on
whether the current frame submits audio or video.

Retroflux deliberately accepts more encodings than the
[libretro header](../crates/retroflux-libretro-sys/libretro.h#L7815-L7827),
which requires big-endian integers for rollback. Choose big-endian if literal
compliance is required. The rule appeared in a [documentation update](https://github.com/libretro/RetroArch/pull/15641),
not the [original context API](https://github.com/libretro/RetroArch/pull/14101).
RetroArch at `4e43908` [stores the core payload](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/network/netplay/netplay_frontend.c#L8816-L8834),
[checksums its bytes](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/network/netplay/netplay_frontend.c#L2660-L2679)
and [passes it back to the core](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/network/netplay/netplay_frontend.c#L8736-L8744)
without interpreting individual fields. Its [endian restriction](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/network/netplay/netplay_frontend.c#L1340-L1351)
concerns incompatible **hosts**, not the choice of a fixed encoding.

RetroArch 1.22.2 [normally requires Serialized for rewind and Deterministic
for runahead](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/core_info.c#L2831-L2876).
Eligibility does not tell you which context it actually requests:

- [Rewind capture](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_save.c#L425-L469)
  and [restore](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_save.c#L877)
  use [ordinary states](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3149-L3179).
  They rewind the machine but leave SDK-managed storage at its newer values.
  Don't promise frame-exact rewind if gameplay depends on those bytes.
- RetroArch [requests special contexts](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L7958-L8017)
  for netplay checkpoints, but can also [forward an ordinary loaded state](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/network/netplay/netplay_frontend.c#L7799-L7840).
  Loading disk saves during netplay is unsupported: the exporter rejects
  those bytes as rollback states instead of restoring padding into saves.

A `basic` metadata rating isn't a netplay off-switch. RetroArch at `826f279`
can [choose lockstep](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/network/netplay/netplay_frontend.c#L8309-L8315)
and still [request a special state for synchronization](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/network/netplay/netplay_frontend.c#L4435-L4448).
Its [replay loop](https://github.com/libretro/RetroArch/blob/826f279e7aed41dce7687637e26ad0faf7920251/network/netplay/netplay_frontend.c#L4735-L4739)
doesn't check the capture result. Test startup, join, resync and refusal
with the chosen frontend. Never substitute ordinary saves for checkpoints.

Before advertising deterministic support, run the native
[corrected-input check](conformance.md#replay-corrected-inputs) on meaningful
routes, [test the compiled export](export-conformance.md#corrected-input-replay)
and verify the packaged export with real peers. A local rollback check is
not a test of network interoperability.
