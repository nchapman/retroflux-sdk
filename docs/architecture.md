# SDK architecture

Build a machine once and test it both as a Rust library and through its
compiled C ABI. [Pulse](../cores/pulse) exercises both paths without a game.
The [original architecture](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/architecture.md)
covers the separate player, including application policy and presentation.

## Workspace boundaries

The [Cargo workspace](../Cargo.toml) uses Rust 2024, shared dependencies and
lint policy, and a checked-in lockfile. The [crate review](crate-review.md)
explains how to evaluate these boundaries.

| Library | Responsibility |
| --- | --- |
| [retroflux-core](../crates/retroflux-core/src/lib.rs) | Session, host, AV, control and optional persistence contracts |
| [retroflux-archive](../crates/retroflux-archive/src/lib.rs) | Checked ZIP, 7z and Zstandard member selection and decoding |
| [retroflux-libretro-sys](../crates/retroflux-libretro-sys/src/lib.rs) | Pinned public header and checked-in ABI declarations |
| [retroflux-libretro](../crates/retroflux-libretro/src/lib.rs) | Dynamic loading, content preparation, environment, callback routing and `LibretroSession` |
| [retroflux-state](state-codecs.md) | Optional fixed-width state codecs |
| [retroflux-cpu](../crates/retroflux-cpu/src/lib.rs) | Shared CPU implementation toolkit and [performance gate](cpu-performance.md) |
| [retroflux-cpu-macros](../crates/retroflux-cpu-macros/src/lib.rs) | Compile-time expansion for CPU decoders |
| [retroflux-recompiler](recompiler.md) | Shared machinery for dynamic recompilers: blocks, code generation, block discovery and lockstep tests |
| [retroflux-worker](authoring-patterns.md#lend-work-to-a-thread) | Ordered, owned batches for core-internal work, with inline fallback and joined shutdown |
| [retroflux-disc](../crates/retroflux-disc/README.md) | CHD storage and read-ahead, CUE, playlists and disc positions, independent of guest drive timing |
| [retroflux-dsp](dsp.md) | Fixed-point audio arithmetic, Q16 low-pass filtering and bounded stereo staging |
| [retroflux-sdk](../crates/retroflux-sdk/src/lib.rs) | Safe `Emulator` API, `NativeSession` and [session clocks](time.md) |
| [retroflux-graphics](../crates/retroflux-graphics/src/lib.rs) | Optional GL Core, GLES and Vulkan context and frame bindings for [direct renderers](sdk-video.md) |
| [retroflux-libretro-export](../crates/retroflux-libretro-export/src/lib.rs) | SDK-to-C bridge and `export_core!` macro, independent of the loader |
| [retroflux-test-host](../crates/retroflux-test-host/src/lib.rs) | Bounded native SDK harness with scripted input, capture and [verified diagnostic seeks](seeking.md) |
| [retroflux-gpu](../crates/retroflux-gpu/src/lib.rs) | GPU frame transport for the loader |
| [retroflux-frame](../crates/retroflux-frame) | Frame conversion, orientation and transport |
| [retroflux-recording](../crates/retroflux-recording/src/lib.rs) | Shared [`.rfr` format](recordings.md), controller `Frame`, recording and replay |
| [retroflux-trace](../crates/retroflux-trace/src/lib.rs) | [Ordered hardware, mapping and coverage events](timelines.md) and [SM83 instruction and CPU bus traces](traces.md) |
| [retroflux-compare](../crates/retroflux-compare/src/lib.rs) | [Native differential tests](native-comparison.md) and shared Lab output normalization |

`retroflux_core::Session` describes an **already initialized** machine. Its
only operation is `step(&mut Host)`. Loading, reset and teardown are adapter
operations. `SaveRam`, `Rtc` and `SaveState` are separate capabilities. A
`Host` borrows four services for a synchronous call: video, audio, input and
AV configuration.

## Native Rust cores

See [authoring patterns](authoring-patterns.md) for independent building blocks,
conformance checks, component discovery and a runnable native example.

[InspectMemory](../crates/retroflux-sdk/src/memory.rs) is an optional native
capability, not a requirement of `Emulator` or a libretro extension.
`NativeSession` forwards it for machines that implement it. From a logical
address (space, byte address), `resolve` identifies a `Location` (region,
physical byte offset); `peek` inspects that storage without a bus transaction.
Re-resolve after a bank change. Existing `system_ram` and `video_ram` exports
remain independent. Use the [GB probe](../tools/gb-inspect/main.rs) as a small
example of resolving aliases and refusing unknown addresses.

[Pulse](../cores/pulse/src/lib.rs) uses the SDK and, for hardware builds,
the optional `retroflux-graphics` bindings.
The same `Emulator` implementation takes two paths:

- **Native:** `NativeSession<E>` adapts the machine to `Session`. The
  [test host](../crates/retroflux-test-host/src/lib.rs), a dev-dependency of
  Pulse, supplies headless video, audio and input services.
  `mise run demo` takes this path without loading a library.
- **Export:** the [Pulse wrapper](../cores/pulse-libretro/src/lib.rs) is a
  dedicated `cdylib`. One `export_core!(retroflux_pulse::Pulse)`
  invocation supplies all 25 C symbols. The exporter uses the SDK, core
  contracts and raw ABI, not the loader. Any compatible frontend
  can load the result, including Retroflux through `retroflux-libretro`.

The [SDK](../CORE_SDK.md) accepts a borrowed `Load` for bytes, no content,
an absolute path or a [subsystem](sdk-subsystems.md). Each native or exported
boot resolves options and validates firmware before construction. The machine
receives borrowed bytes or owned file handles. The SDK polls once per frame and lends the machine a `FrameContext` for
input, video, stereo audio and AV changes. Native and exported cores
can opt into options, battery RAM, RTC, snapshots and system/video RAM views.
For [hardware video](sdk-video.md) the host owns the graphics device and
a renderer instance per generation. A core records direct GL Core, GLES or Vulkan
commands; the SDK manages selection and frame publication, not drawing.
The offscreen provider reuses the loader's device code without loading a C core.
Storage sizes are fixed for a load. The exporter exposes stable battery and
RTC buffers until unload, but refreshes copies of the observation views on
data queries. Those views are not saves. The host chooses persistence policy.

## Verification

Use [native conformance](conformance.md) to exercise a machine without C
callbacks. Then check the [compiled export](export-conformance.md) and
[compare both paths](native-comparison.md#test-a-native-core-against-its-export).
An adapter can preserve every frame of an inaccurate emulator. For port
accuracy, use [Lab](../apps/retroflux-lab) to [diff](diff.md) a trusted
reference and candidate in separate processes, then repeat the comparison
on [frozen workloads](suites.md). Workers isolate process state, not access
to the host. Only load trusted code.

## Core inspection

The [loader](../crates/retroflux-libretro/src/loader.rs)
requests eager, local binding on Unix (`RTLD_NOW | RTLD_LOCAL`) so missing
imports can fail at load rather than during playback. It resolves all 25 exports,
checks the API version and copies static system info without installing callbacks
or invoking `retro_init`. Validation cannot prove that native signatures or
pointers are sound.

The header asks for statically allocated system info. The loader resets one
static output slot per query and immediately copies the result. Only the owner
thread can query it. The core must fill it synchronously without retaining the
pointer, reentering inspection or unwinding across the C boundary.

The handle stays on its opening thread. Only one handle can be live in the
process. An OS load failure releases the slot. A successful OS load retains
the mapping until exit, even if validation fails: native hooks may outlive the
handle. Owned metadata doesn't borrow core memory.

`LibretroCore::open` reserves the process for a single load. For independent
loads, start fresh processes as Lab does. The loader cannot reclaim leaked
allocations or isolate a native crash.

## Playback

[`LibretroCore::start`](../crates/retroflux-libretro/src/loader/session.rs)
installs routing before `retro_set_environment`, which can itself issue
requests. Playback queries metadata first, registers the environment, calls
`retro_init`, then installs video, audio and input callbacks before loading
content. This accommodates cores that allocate callback storage during init.
An absent library version displays as `unknown`; invalid UTF-8 is still an
error. After loading, the host receives initial AV settings. Only a successful load is paired with unload; every completed init is paired with
deinit, including on failure. Explicit `close` routes callbacks to the host
and reports teardown errors. Drop still services environment requests and
cleans up, but has no borrowed AV or input services.

Each synchronous call installs a [thread-local route](../crates/retroflux-libretro/src/loader/callbacks.rs)
to the current host and environment. A callback removes that route while
borrowing it. Nested or off-thread calls through this route get fallback values and signal a
terminal error without touching the host. Unwinding host panics are caught
inside the callback boundary, not after returning through C. The loader does
not support asynchronous playback callbacks. A small
[C11 shim](../crates/retroflux-libretro/src/loader/log.c) implements variadic
logging with a 4,095-byte text limit, without borrowing session state.
Unless `RETROFLUX_CORE_DEBUG=1` is set when the core requests its log
callback, debug logs are discarded before formatting.
Legacy and extended messages also use stderr, not a timed graphical overlay.
Output from trusted cores can contain paths, game names or other private text.

A null video update during a step before the first image is skipped, not
counted as a presentation. Reset and state restore start a new image history.
Repeating a submitted image still requires negotiation and a capable sink.

The [environment](../crates/retroflux-libretro/src/loader/environment.rs)
keeps directory and option strings valid through deinit.
Software frames default to 0RGB1555; RGB565 and XRGB8888 are negotiated.
Software duplicate frames require explicit negotiation and host repeat support.

## Core options

The [adapter](../crates/retroflux-libretro/src/loader/options.rs) copies legacy,
v1 and v2 definitions and returns API version 2. International sets use the
US definitions. The session exposes choices, labels, descriptions, categories
and visibility to other frontends. `set_option` and core `SET_VARIABLE`
requests validate choices. After a change, `GET_VARIABLE_UPDATE` remains true
until `GET_VARIABLE`, not merely until the next poll. Replacing or clearing
definitions (including a null registration) resets pending notifications,
not stored preferences or previously returned strings. Changes queue a
visibility refresh after the next successful `retro_run` returns. Menu edits
can request it immediately without stepping. If the visibility callback
changes another option, the next frame handles it instead of recursing.
Reads inside that callback do not consume the game's update.

## Content

[Content preparation](../crates/retroflux-libretro/src/content.rs) supplies
owned bytes or a path according to `need_fullpath`. During `retro_set_environment`,
`SET_CONTENT_INFO_OVERRIDE` can override this choice and request persistent
bytes per advertised extension. The first match wins, ignoring ASCII case.
During `retro_load_game`, `GET_GAME_INFO_EXT` exposes the selected file's
directory, stem, lowercase extension and buffer lifetime. A full-path core that
advertises `game` may use an empty `.game` file to locate adjacent assets.
This exception does not apply to in-memory loads or archive members.
ZIP, 7z and `.zst` files are passed unchanged only if the core sets
`block_extract`, as in RetroArch. Listing an archive extension is not enough.
Otherwise the core gets the first file, by path and
ignoring case, that matches a listed extension, or the first of any kind if
the core lists none. Memory cores get the decoded
bytes and an `archive#member` path. The extended descriptor also identifies
the archive and member separately and uses the archive stem as the name.

A [`.zst` file](../crates/retroflux-archive/src/zstandard.rs) holds one
unnamed file, so its member is the filename without `.zst`: `Game.nes.zst`
contains `Game.nes`. Keep the original extension. The archive stem, and so the
descriptor's name for a memory core, is `Game.nes`.
SDK sessions don't unpack archives. Native tools can use the same
[archive reader](native-workloads.md) as the libretro loader, or supply the
intact archive when that is the core's content format.
Path-only cores get a temporary file removed
after teardown. It keeps the member's filename in a private directory of its own,
so cores that identify games by filename see the original name.
This is single-file loading: no companion files, disc sets or persistent files
beside the extracted content. Entries with unsafe paths, links and
the metadata that macOS adds to ZIP files are skipped.
If the game's own name is repeated, the archive is rejected. Omitting content requires `SET_SUPPORT_NO_GAME`.

Content has no fixed size limit. A game loaded into [memory](../crates/retroflux-archive/src/memory.rs)
must fit in what is available, along with its decoder's dictionary or window.
Linux and Android check this first.
Extraction to a file streams, stops at the size that the archive states and
needs that much space in the system's temporary directory. On some handhelds
that directory is itself in memory. Use trusted local files that remain
unchanged during loading.
The [7z reader](../crates/retroflux-archive/src/seven_zip.rs) supports
unencrypted archives using LZMA, LZMA2, PPMd, bzip2, Deflate or stored data. It limits
metadata to 64 MiB, the index to 65,536 entries and each decoder dictionary to
1 GiB or the memory left by the game. Loading a game decodes its entire solid block,
to check the block checksum, so a small game in a large block can be slow.
A `.zst` must be a single Zstandard frame that states its decoded size, with a
window that fits in memory, up to 2 GiB (1 GiB on 32-bit systems). The `zstd` tool writes the size when compressing a
file, but not from a pipe.

Before the ZIP library builds its index, Retroflux checks the directory layout,
counts physical entries (up to 65,536), and limits the encoded central directory
to 16 MiB. These are input limits, not a process memory quota. Extraction requires
a single-disk ZIP32 or ZIP64 directory ending at its footer. Ordinary archive comments
and ZIP64 member sizes work. Members can use Deflate, Deflate64, bzip2, LZMA or
Zstandard, or be stored; trailing
garbage and ambiguous end signatures in comments are unsupported.

## Save states

Keep snapshots separate from battery RAM and RTC. A snapshot can include
battery data, so restoring an older state may also rewind that data. Test
[restore and lifecycle transitions](suites.md#check-lifecycle-transitions)
with the same content, firmware and effective options. Only load trusted files.

The [adapter](../crates/retroflux-libretro/src/loader/session.rs) queries size
for each operation and accepts 1 byte through 256 MiB. It supports ordinary
incomplete states and negotiated variable lengths, but rejects single-session
or unknown restrictions for disk persistence. A fresh core's capture size is
not an exact restore length. The [public header](../crates/retroflux-libretro-sys/libretro.h#L10017)
permits the size to decrease after load. Pass the bounded state at its actual
length without padding or truncation, even if a new session reports a smaller
capture size. The core must honor the length and validate the format. Cores needing initialization
can decline an early restore. States are not a promise of deterministic replay.
For the native contract see [fixed-width codecs](state-codecs.md) and
[temporary states](sdk-execution.md).
