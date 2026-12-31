# OpenGL ES for Rust cores

**Design and verification plan.** The [SDK guide](sdk-video.md#opengl-es)
describes the implemented API and [release gates](sdk-video.md#implementation-and-release-gates).
The [Linux EGL worker](../crates/retroflux-libretro/src/loader/hardware/gles.rs)
hosts both direct SDK renderers and imported libretro cores. Desktop and Lab
use readback; SDL2 handhelds switch to shared GLES textures even from a Vulkan library.
The items below are design goals, not a claim
that every device or frontend has been tested.

## Version contract

Support **one GLES family with four minimum versions**, not four backends.
Keep desktop GL Core distinct. A newer GLES context may satisfy a lower
minimum; a desktop GL version never satisfies a GLES requirement. Use the
[pinned libretro context types](../crates/retroflux-libretro-sys/libretro.h#L7111-L7124)
on the wire, also defined in [RetroArch's header][types].

| SDK minimum | Exported `context_type` | `version_major`, `version_minor` |
| --- | --- | --- |
| ES 2.0 | `RETRO_HW_CONTEXT_OPENGLES2` | Unused; send zeros |
| ES 3.0 | `RETRO_HW_CONTEXT_OPENGLES3` | Unused; send zeros |
| ES 3.1 | `RETRO_HW_CONTEXT_OPENGLES_VERSION` | `3`, `1` |
| ES 3.2 | `RETRO_HW_CONTEXT_OPENGLES_VERSION` | `3`, `2` |

On import, normalize the two dedicated tags regardless of version fields.
Also accept explicit `(2, 0)` for [existing handheld compatibility](../crates/retroflux-libretro/src/loader/hardware.rs)
and `(3, 0)` as aliases. Reject unknown version pairs instead of rounding
down. No GLES 1.x core context is defined. A version isn't a guarantee of
optional extensions, adequate limits or a particular display transport.

## What RetroArch does

These are **source findings**, not device results or additional ABI rules.
Compare the project's [1.22.2 reference](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/clean-room.md#linux-hardware-playback)
(`69a4f0e`) with development snapshot `68f4326`. Links pin both revisions.

- **Preference is not discovery.** Both [1.22.2][stable-pref] and the
  [development snapshot][pref] map `gl` and `glcore` driver names to the
  desktop GL enums, not a GLES version. They can write a preference and
  return false when driver switching is disabled. A GLES build can then
  [reject desktop GL requests][requests]. Don't infer API availability
  from a driver name or treat a preference as a list of supported versions.
  In fact, with switching disabled, the [release][stable-driver] and
  [development][driver] driver checks allow GLES requests on `gl` or
  `glcore`. A core respecting the fixed desktop hint may never ask.
- **Request acceptance is provisional.** [1.22.2][stable-check] checks
  specific build flags for ES 3.1 and 3.2. The [newer ceiling][ceiling]
  defaults to 3.0 (even for an ES 2 build), 3.1 or 3.2 according to build
  flags. On [Android][android-prop] a valid `ro.opengles.version` replaces
  that estimate. The [request check][requests] compares against this
  ceiling; [driver checks and callback installation][install] are separate.
  A refused request lets the core try another candidate.
- **Driver and platform both matter.** With GLES enabled, the 1.22.2
  [`gl` path][stable-gl] asks for 3.0 for the ES 3 tag but **2.0 for an
  explicit 3.1/3.2 request**. Its [`glcore` path][stable-core] passes the
  explicit version through. The newer [`gl`][gl] and [`glcore`][core]
  paths both forward explicit versions. Even then, [Android EGL][android]
  requests client version 2 or 3, while [Wayland EGL][wayland] can include
  the minor version. Check what was actually created at reset.
- **The frontend owns presentation.** The core obtains a [current draw
  framebuffer][fbo]. RetroArch can [sample the hardware texture][sample]
  using the active rectangle within a larger allocation. Neither its
  texture rotation nor its [shared-context policy][sharing] is required by
  libretro. Retroflux can instead copy to a leased texture on the GPU.

## SDK design

Keep the [existing lifecycle](sdk-video.md#initialization-and-management).
The following sketch uses core-defined renderer types. A core with only
one renderer needs only one registration.

```rust
const DISPLAY: Renderers<Picture> = Renderers::new()
    .with::<VkContext, VulkanRenderer>()
    .with::<GlesContext, ComputeRenderer>() // requires ES 3.1
    .with::<GlesContext, BasicRenderer>()   // requires ES 2.0
    .or_pixels(PixelFormat::Xrgb8888);
```

- In [`retroflux-core`](../crates/retroflux-core/src/graphics.rs), add
  `Api::Gles(GlesRequirements)` with a closed version enum, depth, stencil
  and origin. Normalize stencil to require depth. Keep declarations constant
  and device-free. Replace the two-slot, boolean-indexed registration logic
  with an ordered list sized for GL Core, Vulkan and all four GLES tiers.
  Since `Backend::api` isn't const, validate the list without a device at
  native and export entry, before sorting or probing, including direct
  provider use. Reject duplicate GL Core or Vulkan registrations and
  duplicate GLES minima even when their attachments or origins differ.
- In `retroflux-graphics`, expose `GlesContext` and a borrowed `GlesFrame`
  behind `gles`. Share dispatch and target bookkeeping with [GL Core](../crates/retroflux-graphics/src/gl.rs),
  not its profile checks. Don't require `glGetStringi` or query desktop
  profile masks on ES 2. Validate the embedded API, actual version, required
  entry points and target attachments. Expose actual capabilities so a
  renderer can check its own extensions and limits during `create`. Keep
  optional acceleration inside the renderer when it has a working baseline.
- Pass the **selected declaration**, not the device version, to
  `Driver::create`. On an ES 3.2 device, a selected 3.1 renderer must not
  turn into a lookup for an unregistered 3.2 renderer. Preserve typed
  `with_renderer` work before presentation and separate work/draw
  invalidation. Never translate draws, shaders or guest VRAM operations.
  Adding the backend does not port a Vulkan-only emulator to GLES.

## Selection and failure boundaries

| Path | Before commitment | After commitment |
| --- | --- | --- |
| Native SDK | Honor `wants_hardware`. Try enabled registrations in order before guest input. Validate context, target and renderer; unwind a failed attempt before trying the next. | Keep the selected renderer for the session. Recreate it on a new generation or fail. Never rerun a guest step. |
| SDK export | Honor `wants_hardware` in `retro_load_game`, then apply the preference rules below. Try the next eligible declaration only on a clean `SET_HW_RENDER` refusal. | First acceptance fixes the request. Attach and validate at `context_reset`. On failure, latch the error, diagnose and request shutdown at a legal boundary. No second negotiation or pixel frames. |
| Imported core | Advertise only hostable APIs. Validate the requested context before accepting where possible; leave no callbacks or resources installed on refusal. | The foreign core owns its renderer. Supply the promised context and framebuffer, or report failure. Never silently downgrade the request. |

If no candidate is accepted, native and exported SDK cores use declared
pixels or report a hardware-required error. Report the request, actual capabilities, selected
registration, failing phase and transport separately. Readback is not
software rendering.

### Preferences in both directions

For exports, follow the [preference contract](../crates/retroflux-libretro-sys/libretro.h#L2026-L2048).
Initialize the output to `NONE`. An unanswered query leaves the registration
order intact. Exact tags come first. With a flexible desktop GL hint, try
other GL-family declarations next, then the rest. Preserve registration
order within each group, including the two explicit GLES minor versions.
A fixed preference normally permits only its own tag. The narrow exception
is a desktop GL hint: also try declared GLES tiers after exact matches,
never Vulkan. RetroArch's [driver hint][requests] does not distinguish
a GLES build. Only an accepted and validated GLES context satisfies a GLES
requirement; a desktop context never does.

On import, extend the [environment reply](../crates/retroflux-libretro/src/loader/environment.rs)
alongside the request handler. Use the same host capabilities for both:

| Retroflux host | `GET_PREFERRED_HW_RENDER` policy |
| --- | --- |
| ES 2-only handheld | Keep fixed `OPENGLES2` (false). |
| Multi-tier handheld | Prefer the highest verified tag (explicit version, then ES 3, then ES 2); return true when other tags are welcome. Validate each requested minor separately. |
| Linux desktop automatic | Prefer Vulkan when available, then GL Core, then the highest verified GLES tag. Accept other enabled APIs independently of transport. |
| Headless tier tests | Use a test-only provider restricted to the requested tag and exact minimum, including discrimination between 3.1 and 3.2. No display required. |

This ordering affects foreign requests, not native SDK registration order.
Don't advertise an unverified sharing path just because the window context
has a high version number.

For example, on ES 3.0 with only the two GLES registrations above enabled,
a native host can skip 3.1 and use 2.0. An export can do the same **if the
frontend refuses 3.1**. If it accepts 3.1 but delivers 3.0 at reset, the
export must stop. [Hardware refreshes or null duplicates](../crates/retroflux-libretro-sys/libretro.h#L954-L977)
are the only valid submissions after hardware negotiation.

## Context and frame ownership

### Linux provider and targets

Separate the client API (desktop GL or GLES), surface (pbuffer, surfaceless
or window) and transport (readback or shared texture). Don't infer GLES
from a pbuffer. Factor EGL ownership and dispatch out of the imported-core path so
native sessions need no C callbacks and Lab needs no SDL window. Support
both GL families in one build. Keep EGL out of the SDK and exporter.

1. Choose an EGL config for the requested API and surface. Request the
   minor version where EGL 1.5 or `EGL_KHR_create_context` permits it.
   Otherwise request the major and verify the result. If the ES 3 config
   bit is unknown or matches nothing, try an ES 2-compatible config without
   reducing the requested client major. On the owner thread,
   make the candidate current and check actual GLES version, dispatch and
   requested capabilities. Restore the previous API and current bindings.
   On refusal release the candidate; never terminate another owner's display.
2. On import, install callbacks only after those checks pass. The AV maximum
   may arrive [after acceptance](../crates/retroflux-libretro/src/loader/session.rs).
   Allocate and check the full target before calling `context_reset`; failure
   here is terminal. Transfer only the active extent. Prefer RGBA8; retain
   the handheld ES 2 RGBA4 fallback, report actual precision and let renderers
   reject insufficient precision. Require packed depth/stencil support for
   combined requests (extension on ES 2, core on ES 3).
3. On export, load dispatch per generation via the [frontend callbacks](../crates/retroflux-libretro-sys/libretro.h#L7102-L7106)
   and [reset contract](../crates/retroflux-libretro-sys/libretro.h#L7155-L7200).
   Reacquire and check the framebuffer at each fresh draw. Zero is a valid
   default target: check its depth/stencil bits rather than assuming named
   attachments. Use ES 2 `FRAMEBUFFER` checks for named targets, not desktop
   draw-only queries. Never swap the window.
4. Implement a portable readback for normalized color targets, not the
   desktop BGRA packed-word path. Read tightly packed RGBA unsigned bytes,
   orient once and convert to native-word XRGB8888 for Lab. Restore the ES 2
   framebuffer and pack alignment. On ES 3 also isolate read/draw bindings,
   read buffer, pixel pack buffer, row length and skips. Apply equivalent
   state isolation to texture copies.

### Handheld playback and capture

See the [original handheld integration notes](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/sdk-gles-plan.md#handheld-playback-and-capture).
These are host-specific transport decisions, not requirements for a core renderer.

## Delivery and evidence

Each stage should land with its tests. Use the [graphics gates](sdk-video.md#implementation-and-release-gates)
and record platform-specific evidence separately.

1. **Contract and selection.** Extend device-free SDK and export tests
   under `mise run check`. Cover all four mappings, alias import, invalid
   versions, multiple registrations, duplicates, fixed/flexible/unanswered
   preferences, refusal vs accepted-but-insufficient reset, missing symbols,
   context loss and no extra guest input or execution. Interrupt a drawn
   frame with an AV restart and verify no stale publication. With 3.1 and
   3.2 registered, prove typed work and draw use the selected 3.1 renderer
   even on a 3.2 device. Keep software-only builds free of graphics
   dependencies.
2. **Linux offscreen and export.** Extend `mise run sdk:graphics` with
   GLES-only Pulse builds so another backend can't mask failure. Record
   the native declaration and generation; check the compiled export's wire
   request, reset, hardware refresh and readback. Round-trip a nonpreferred
   registration with flexible preferences. Run the export through an actual
   [Lab diff worker](../apps/retroflux-lab/src/diff/peer.rs#L438-L484), comparing
   observations to a software build, not just the software conformance CLI.
   Compare native and exported active pixels, audio, save RAM and serialized
   state against software through input changes, reset and restore. Test
   legal nondefault pack state, both origins, rotating targets including
   zero, odd extents and asymmetric midtones. Check quantization separately
   on RGBA4; don't claim full precision parity there. Use ES 2-compatible
   work and drawing, plus tier-specific probes (including compute on 3.1).
   Record requested and actual versions;
   require a real ES 2 baseline and positive evidence for each claimed tier.
   A skipped device, higher-version-only run or pixel fallback isn't proof.
3. **External compatibility.** Run the export against trusted GLES builds
   of both RetroArch pins and record build flags, driver, preference result,
   actual context and observed frames or refusal. Don't infer pixel parity
   from refresh counts. See the [original device matrix](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/sdk-gles-plan.md#delivery-and-evidence)
   for separate presentation and handheld checks.


[stable-driver]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L727-L753
[driver]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L1590-L1610
[types]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/libretro-common/include/libretro.h#L8823-L8841
[stable-pref]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2226-L2272
[pref]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L3641-L3715
[stable-check]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L792-L848
[ceiling]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L1633-L1660
[android-prop]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L115-L123
[requests]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L1698-L1751
[install]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/runloop.c#L3717-L3796
[stable-gl]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/gl2.c#L4024-L4047
[stable-core]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/gl3.c#L1798-L1810
[gl]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers/gl2.c#L10639-L10669
[core]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers/gl3.c#L3262-L3299
[android]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers_context/android_ctx.c#L323-L379
[wayland]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers_context/wayland_ctx.c#L427-L442
[fbo]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers/gl2.c#L4352-L4359
[sample]: https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/gl3.c#L3802-L3830
[sharing]: https://github.com/libretro/RetroArch/blob/68f43263f4b38ce9a4bd18d17a43fd6507cfbed4/gfx/drivers/gl2.c#L10665-L10695
