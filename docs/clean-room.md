# SDK source research and provenance

See the [original frontend research log](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/clean-room.md) for player-specific decisions and measurements.

**Read [RetroArch source](https://github.com/libretro/RetroArch) as a normal
part of libretro engineering.** The goal is architectural independence,
not isolation from upstream code. Use it to understand design tradeoffs,
trace failures and learn how real cores interact with a frontend. There's
no need to exhaust black-box experiments before reading the implementation.

## How to use upstream code

- **Identify the contract.** The [libretro documentation](https://docs.libretro.com/development/cores/developing-cores/)
  and pinned [libretro header](#libretro-api-1) define the public interface.
  RetroArch shows one implementation, including version-specific choices.
- **Study the design.** Follow related code across subsystems. For example,
  when investigating a callback during teardown, trace registration, thread
  ownership and resource release together. Decide which lifetime guarantees
  Retroflux needs and where our Rust types can enforce them.
- **Implement for Retroflux.** Adopt useful ideas where they fit our
  [architecture](architecture.md). Do not copy, mechanically translate or
  vendor upstream code. Keep external checkouts outside this repository.
  Respect licenses, notices and the existing ABI generation rules.
- **Verify the decision.** For behavior we rely on, cite the relevant commit
  and source lines, explain the conclusion and add a focused test. Where
  practical, compare the same scenario on a pinned release and Retroflux.
  Distinguish source findings from observed results and note platform or
  configuration dependencies.

For emulator cores, follow the [porting guide](port-verification.md#recommended-path)
and read the pinned emulator's source directly.

## Evidence required for changes

- **ABI:** before generating bindings, record the header commit permalink,
  SHA-256, license, notices, generator version, inputs and regeneration command.
  Verify layouts independently against that header.
- **Behavior:** record the public contract, the scenario, the pinned frontend and
  core builds, the configuration and observable results. Separate required API
  behavior from optional capabilities and quirks.
- **Differences:** record [known differences from RetroArch](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/retroarch-differences.md),
  why the behavior differs, a regression test and what would justify revisiting
  it. A reference trace alone is not a specification.

## Provenance log

The native SDK and Pulse use original Rust code. The public Rust core-authoring
patterns in [libretro-rs at c7f414d](https://github.com/libretro-rs/libretro-rs/tree/c7f414d19d837921b8762656e53e7f1b8f892179)
were reviewed for design ideas (traits, scoped contexts and typed pixels), not
as an ABI specification or a source of frontend behavior.

### Libretro API 1

- Source: [libretro-common, commit ae22debd425c33fe355ac2e51d9a140d7e8b3fa6](https://github.com/libretro/libretro-common/blob/ae22debd425c33fe355ac2e51d9a140d7e8b3fa6/include/libretro.h).
  The [vendored header](../crates/retroflux-libretro-sys/libretro.h) is unchanged,
  SHA-256 `469b0fbe2919ca9f5372b48a94ff8af51f70ee00c364798ec70670ecf6b7f9da`.
  Its MIT license and copyright (C) 2010–2024 The RetroArch team are preserved
  in the header. Retain that notice when redistributing the declarations.
- Run `mise run bindings:generate` with libclang installed. The
  [script](../tools/bindings.sh) verifies the hash, runs bindgen-cli 0.72.1 on
  `retro_.*` functions, their referenced types, legacy and modern core option types
  (including `retro_core_options_update_display_callback` and its callback typedef),
  pixel formats, save/system/video RAM and RTC, serialization quirks, savestate context, region, language, messages, log,
  timing, throttle state and modes, execution phase, performance callbacks and
  SIMD flags, input, the rumble interface and its effect enum, content-info types,
  `retro_hw_render_callback` and its callback typedefs and `retro_hw_context_type` constants,
  `retro_disk_control_callback`, `retro_disk_control_ext_callback` and their callback typedefs,
  selected device IDs, all environment constants and `RETRO_API_VERSION`.
  It generates a numeric command-name lookup and keeps the declarations
  and typed export table without bindgen's loader.
  Ordinary builds use the [checked-in result](../crates/retroflux-libretro-sys/src/bindings.rs).
- Run `mise run bindings:check` on the target host. It regenerates in a temporary
  directory, checks for drift and uses a [C11 probe](../crates/retroflux-libretro-sys/layout.c)
  to compare sizes, alignments and field offsets with Rust. Review any ABI update
  alongside the header, hash, probe, loader and independent C fixture.

### Optional host queries

[Decision tiers](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/compatibility.md#optional-libretro-features-by-decision-difficulty)
use RetroArch 1.22.2 (`69a4f0e`) as a **source** reference. The
[environment tests](../crates/retroflux-libretro/src/loader/environment.rs)
and [headless diagnostic](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/apps/retroflux/tests/report.rs) test Retroflux,
not binary parity for these commands.

- [Directory queries](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2604-L2636) return null for unset
  paths. Store [performance hints](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L1926-L1933) and
  [achievement declarations](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3007-L3016) as session metadata.
  The latter declares **core** support, not service availability.
- [Throttle state](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3223-L3320) reflects pause, current AV
  and applied speed. Our display-independent clock does not add a vsync cap.
  Below 1×, we report zero Hz to match [unlimited pacing](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L4452-L4471)
  rather than multiplying FPS by a fractional override.
  [Target rates](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3333-L3358) describe output, not input.
  RetroArch starts with a configured audio rate and [updates it after device negotiation](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/audio/audio_driver.c#L737-L746).
  Retroflux has no configured fallback. The [session](../crates/retroflux-libretro/src/loader/session.rs)
  accepts a host-supplied output rate; the [environment tests](../crates/retroflux-libretro/src/loader/environment.rs)
  distinguish that target from the presence of a live audio buffer. Headless
  recording and replay don't advertise a device rate. We have no configured display target.
  Do not infer [JIT permission](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3518-L3528) from the OS:
  the [header](../crates/retroflux-libretro-sys/libretro.h#L2537-L2544)
  calls for verification.
- [Performance interface](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2588-L2602):
  compare [timers](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/libretro-common/features/features_cpu.c#L159-L263),
  [CPU flags](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/libretro-common/features/features_cpu.c#L598-L777),
  [registration and logging](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L365-L401) and
  [conditional counting](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L1327-L1349).
  [Retroflux](../crates/retroflux-libretro/src/loader/perf.rs) uses monotonic
  nanosecond ticks and a conservative feature subset. It updates counters
  even with logging off and retains no core pointers for printing.
- [Disc labels](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/disk_control_interface.c#L242-L268) and
  [paths](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/disk_control_interface.c#L465-L480) are optional.
  [Tests](../crates/retroflux-libretro/src/loader/disc/tests.rs) cover
  unavailable metadata and interface changes during a query.
- [Execution phase](../crates/retroflux-libretro-sys/libretro.h#L2494-L2504)
  is newer than this RetroArch pin. Follow the header: a recorded input
  stream does not turn ordinary runs into corrected-input replays.

### Libretro host and SDK export cross-check

Source comparison with RetroArch 1.22.2 (`69a4f0e`), not a claim of binary
parity. The linked tests use local fixtures without external games.
The historical macOS ARM64 `oracle:capture` and `oracle:compare` run passed
all six [existing scenarios](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/tests/compatibility/README.md). Those
assertions do not cover every callback below.

- **Controller lifetime.** The [header](../crates/retroflux-libretro-sys/libretro.h#L1512-L1515)
  requires a deep copy. RetroArch [copies only ports](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2801-L2842)
  and [looks up choices later](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/command.c#L1252-L1268).
  The [export test](../crates/retroflux-libretro-export/tests/controllers.rs)
  reproduced a use-after-free under AddressSanitizer. Keep choices and strings
  until replacement or deinit. For input polling, retain the [base-ID rule](../crates/retroflux-libretro-sys/libretro.h#L126-L130)
  rather than [masking subclass bits](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/input/input_driver.c#L1864-L1866).
- **AV updates.** The [environment probe and restore](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L533-L554)
  can occur inside a driver restart (see the [original observations](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/clean-room.md#retroarch-1222-macos-arm64)). The
  [export](../crates/retroflux-libretro-export/tests/geometry.rs) answers
  no-content probes without replacing the live environment or borrowing
  emulator state. Compare the [session frame-time reset](../crates/retroflux-libretro/src/loader/session.rs)
  with RetroArch's [reference interval reset](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L7217-L7243).
- **Content.** [Override registration and queries](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3391-L3431)
  are paired by the [ABI](../crates/retroflux-libretro-sys/libretro.h#L2227-L2246).
  Follow the [selected member's extension](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_content.c#L832-L904)
  and [archive identity](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_content.c#L530-L630).
  [Our tests](../crates/retroflux-libretro/src/content.rs) also pick the
  alphabetically first matching member.
- **Core options.** RetroArch [replaces the option manager](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L1483-L1684)
  and [preserves pending edits during visibility reads](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/retroarch.c#L8274-L8290).
  [Retroflux](../crates/retroflux-libretro/src/loader/options/tests.rs)
  defers [core-triggered display refreshes](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/core_option_manager.c#L1710-L1737)
  until the frame returns. It honors the [invalid-default rule](../crates/retroflux-libretro-sys/libretro.h#L8917-L8922)
  rather than substituting the first choice.
- **States.** Report [normal context](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3149-L3182),
  not runahead or rollback. RetroArch [passes the exact size](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/tasks/task_save.c#L424-L434),
  but the [ABI permits reusing a larger buffer](../crates/retroflux-libretro-sys/libretro.h#L10015-L10039).
  The [export](../crates/retroflux-libretro-export/tests/persistence.rs)
  writes just the state prefix and requires an exact SDK payload on restore.
