# Hardware video for Rust cores

Render directly with **Vulkan on Android, macOS and Linux**, **GL Core on
macOS and Linux**, or **OpenGL ES 2.0–3.2 on Linux**.
The host selects among the renderers you register. The base [SDK](../CORE_SDK.md)
and [host contract](../crates/retroflux-core/src/graphics.rs) have no driver
dependencies. Software-only cores need no hardware renderer.
See the [GLES design](sdk-gles-plan.md) for the wire format and upstream sources.

**Share the lifecycle, not a drawing language.** The SDK arranges a usable
device, calls the core's renderer and hands the result to the host. No SDK
commands, shader language or per-draw translation. Targeting multiple APIs can
mean writing multiple renderers. Software fallback is optional.

## Start with Pulse

[Pulse](../cores/pulse/src/lib.rs) is our ROM-free reference core. Its default
build is software-only. To exercise the device adapters and the export, run:

```sh
mise run sdk:graphics
```

Enable `gl`, `gles` or `vulkan` on `retroflux-graphics` in your core and on
`retroflux-libretro-export` in your wrapper. Follow the [Pulse manifest](../cores/pulse/Cargo.toml)
for conditional registration and its [separate libretro package](../cores/pulse-libretro/Cargo.toml)
for feature forwarding. With GL Core and Vulkan enabled the declaration is:

```rust
use retroflux_graphics::{gl::GlContext, vulkan::VkContext};
use retroflux_sdk::{Output, PixelFormat, Renderers, Video};

const DISPLAY: Renderers<Bar> = Renderers::new()
    .with::<GlContext, PulseGl>()
    .with::<VkContext, PulseVk>()
    .or_pixels(PixelFormat::Rgb565);

// In impl Emulator for Pulse:
const VIDEO: Video = DISPLAY.video();

// In run_frame, after sampling input:
let bar = Bar { column: self.column, reverse };
match frame.output() {
    Output::Hardware => frame.render(&DISPLAY, &bar)?,
    Output::Pixels => bar.present_rgb565(frame)?,
}
// Generate audio and advance the machine once, regardless of renderer.
```

A hardware-only core omits `or_pixels` and calls `render` directly. `Bar`
is Pulse's picture type, borrowed only for the call. A larger core can use its
video chip as the picture type and pass `&self.video` without copying VRAM
or building a display list. The type must be `'static`, not the reference.
The [wrapper](../cores/pulse-libretro/src/lib.rs) uses
`retroflux_libretro_export::export_core!(retroflux_pulse::Pulse);` for all
builds. The one-argument form inherits the registered backends and pixel
format. An explicit format cannot add or change a hardware core's fallback.

### Same hooks, different targets

Implement `Renderer<GlContext, Bar>` or `Renderer<VkContext, Bar>`. See the
working [GL renderer](../cores/pulse/src/gl.rs) and [Vulkan renderer](../cores/pulse/src/vk.rs).

| Hook | GL Core | Vulkan |
| --- | --- | --- |
| `REQUIREMENTS` | `GlRequirements::core(3, 3)`, depth/stencil and origin | `VkRequirements::GRAPHICS` or `GRAPHICS_COMPUTE` on one Vulkan 1.1 queue; [optional features](#optional-vulkan-features) only on request |
| `create` | Current context and resolved `glow` entry points | Borrowed `ash` instance, physical device, device and graphics family |
| `render` | Bind the current `GlFrame` framebuffer and draw its active extent | Record directly in the primary command buffer supplied by `VkFrame` |
| `destroy` | Release owned resources with the original context current | Release renderer-owned resources after retirement |

The [Vulkan adapter](../crates/retroflux-graphics/src/vulkan.rs) supplies a
top-down RGBA8 UNORM image per sync slot. Enter and return outside a render
pass with the image in `COLOR_ATTACHMENT_OPTIMAL`. Synchronize your own draws.
Don't submit the buffer yourself. Key framebuffer caches by `slot()` and
`target_id()`; a resize can replace the image in a slot. Arbitrary output
images and custom extension negotiation aren't supported.

The SDK offscreen host checks the loader and each physical device for
Vulkan 1.1. A graphics-only family is sufficient for `GRAPHICS`. When
embedding, provide a 1.1 or newer instance: `VkContext::new` can check
the physical device and queue family, but not the instance's creation
version. Libretro's v5 interface doesn't expose that version either.
The exporter checks the commands the SDK uses at reset; renderers are
responsible for any additional commands they call.

Libretro import is separate. Before accepting a Vulkan request, the loader
checks for a device with a combined graphics/compute queue, even when
software devices are allowed. This probe doesn't call the core's hooks
or impose the SDK minimum on legacy imports. Device creation can still
fail after acceptance, for example if the negotiated instance exposes
different devices.

#### Optional Vulkan features

Request a set once. Check the subset enabled on each new device in `create`.
Support on the physical GPU alone isn't enough. For example:

```rust
use retroflux_sdk::{VkFeatures, VkRequirements};

const REQUIREMENTS: VkRequirements = VkRequirements::GRAPHICS_COMPUTE
    .with_sampler_anisotropy()
    .with_features(VkFeatures::FRAGMENT_STORES_AND_ATOMICS.union(VkFeatures::SHADER_INT64));
```

Use `context.enabled_features().contains(VkFeatures::SHADER_INT64)` before
choosing a shader that needs 64-bit integers. Test a union for a path that
needs multiple features together. `context.sampler_anisotropy()` is shorthand
for checking `SAMPLER_ANISOTROPY`. Stay within `max_sampler_anisotropy`.
Provide a fallback even if every GPU you test supports your requests.

The SDK's offscreen host enables only requested, supported features.
An export that asks [offers to create the device](../crates/retroflux-libretro-export/src/ffi/hardware/vulkan/negotiation.rs)
through libretro's negotiation interface, because frontends don't say what
they enabled. The frontend still owns the device. Like
[RetroArch](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/common/vulkan_common.c#L586),
the SDK loader leaves anisotropy off on its default device for imported cores.
Exports that don't ask keep using the frontend's device. If device negotiation
is declined, the context reports an empty set. Embedders creating their own
devices can use `retroflux_graphics::vulkan::select_features` and pass the
selected subset to `VkContext::with_enabled_features` after creation succeeds.

If the driver rejects a feature with `VK_ERROR_FEATURE_NOT_PRESENT`,
SDK offscreen creation and the v1 export can retry once on that GPU
without optional flags. Frontend requirements remain mandatory. V1
also enables `VK_KHR_portability_subset` when advertised. V2 must go
through the frontend wrapper, which returns no error code. It doesn't
retry the same GPU within one attempt and relies on the wrapper for
portability support (present in [RetroArch 4e43908](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/common/vulkan_common.c#L1195-L1207),
absent in [69a4f0e](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/common/vulkan_common.c#L527-L558)).

These are all 55 members of [`VkPhysicalDeviceFeatures`](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceFeatures.html),
not a RetroArch whitelist. See [`VkFeatures`](../crates/retroflux-core/src/graphics/vk_features.rs)
for the Rust constants. Enabling a bit doesn't supply extra queues, relax
format limits or authorize direct queue access. In particular, sparse binding
also needs a suitable queue and submission support not provided by this adapter.

| Group | Vulkan device flags |
| --- | --- |
| Draws and buffers | `robustBufferAccess`, `fullDrawIndexUint32`, `multiDrawIndirect`, `drawIndirectFirstInstance` |
| Shader stages and arithmetic | `geometryShader`, `tessellationShader`, `shaderTessellationAndGeometryPointSize`, `shaderClipDistance`, `shaderCullDistance`, `shaderFloat64`, `shaderInt64`, `shaderInt16` |
| Rasterization | `depthClamp`, `depthBiasClamp`, `fillModeNonSolid`, `depthBounds`, `wideLines`, `largePoints`, `multiViewport` |
| Blending and multisampling | `independentBlend`, `sampleRateShading`, `dualSrcBlend`, `logicOp`, `alphaToOne`, `variableMultisampleRate` |
| Textures | `imageCubeArray`, `samplerAnisotropy`, `textureCompressionETC2`, `textureCompressionASTC_LDR`, `textureCompressionBC`, `shaderImageGatherExtended`, `shaderResourceMinLod` |
| Storage and atomics | `vertexPipelineStoresAndAtomics`, `fragmentStoresAndAtomics`, `shaderStorageImageExtendedFormats`, `shaderStorageImageMultisample`, `shaderStorageImageReadWithoutFormat`, `shaderStorageImageWriteWithoutFormat` |
| Dynamic indexing | `shaderUniformBufferArrayDynamicIndexing`, `shaderSampledImageArrayDynamicIndexing`, `shaderStorageBufferArrayDynamicIndexing`, `shaderStorageImageArrayDynamicIndexing` |
| Queries | `occlusionQueryPrecise`, `pipelineStatisticsQuery`, `inheritedQueries` |
| Sparse resources | `shaderResourceResidency`, `sparseBinding`, `sparseResidencyBuffer`, `sparseResidencyImage2D`, `sparseResidencyImage3D`, `sparseResidency2Samples`, `sparseResidency4Samples`, `sparseResidency8Samples`, `sparseResidency16Samples`, `sparseResidencyAliased` |

#### What other backends negotiate

[RetroArch 4e43908](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/runloop.c#L5193-L5221)
reports these negotiation interfaces when built with the matching drivers.
[69a4f0e](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L3502-L3515)
only reports Vulkan:

- [Vulkan v1/v2](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/libretro-common/include/libretro_vulkan.h#L116-L233):
  application information and device creation. V2 adds instance creation
  and wrappers for combining core and frontend requirements. The protocol
  can carry extensions and feature chains; SDK authors can't request
  arbitrary `pNext` structures or extensions such as `VK_EXT_provoking_vertex`.
- [D3D11 v1](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/libretro-common/include/libretro_d3d11.h#L173-L200)
  and [D3D12 v1](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/libretro-common/include/libretro_d3d12.h#L128-L155):
  negotiation v1 specifies the maximum **render interface** version a core
  accepts, not GPU feature flags. Both drivers can return v2 with sync slots:
  [D3D11 adds context locking](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/drivers/d3d11.c#L6571-L6603),
  [D3D12 adds fenced texture handoff](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/drivers/d3d12.c#L8741-L8759).
  The SDK has no D3D backend.

GL Core and GLES instead use [`SET_HW_RENDER`](../crates/retroflux-libretro-sys/libretro.h)
for the context type, version, depth/stencil and origin. SDK exports leave
cache and debug hints off. Query extensions on the current context after
reset; they aren't Vulkan-style device creation requests.

A [driver preference](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/runloop.c#L3671-L3692)
can also name D3D9, deko3d or Metal without a dedicated negotiation table.
The [shared context and upscaler interfaces](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/runloop.c#L4491-L4520)
are separate services; SDK exports don't request them.

The [GL adapter](../crates/retroflux-graphics/src/gl.rs) supplies a borrowed
draw FBO per fresh frame. Never cache it or swap the host window. Both
adapters scope the target to the owner thread and draw call. Raw driver
calls are still unsafe: don't retain borrowed handles beyond their lifetime,
delete host objects or bypass queue rules. The SDK can't validate arbitrary
driver commands after the fact.

### OpenGL ES

Use [`GlesContext`](../crates/retroflux-graphics/src/gles.rs) instead of
`GlContext`. A renderer's minimum is part of its declaration:

```rust
use retroflux_graphics::gles::{GlesContext, GlesFrame};
use retroflux_sdk::{GlesRequirements, GlesVersion, GraphicsError, Renderer};

impl Renderer<GlesContext, Picture> for Basic {
    const REQUIREMENTS: GlesRequirements = GlesRequirements::new(GlesVersion::Es20);

    fn create(context: &GlesContext) -> Result<Self, GraphicsError> {
        Self::allocate(context.gl())
    }

    fn render(&mut self, frame: GlesFrame<'_>, picture: &Picture) -> Result<(), GraphicsError> {
        self.draw(frame.gl(), frame.framebuffer(), frame.extent(), picture)
    }
}
```

`Basic`, `Picture`, `allocate` and `draw` belong to your core. Release owned
objects in `destroy`. See [Pulse](../cores/pulse/src/gles.rs) for complete
working code. Register with `.with::<GlesContext, Basic>()`. Add a higher
tier first if you want it tried first. The six slots allow one GL Core,
one Vulkan and one each of `Es20`, `Es30`, `Es31` and `Es32`. Repeating a
minimum with different attachments isn't a separate tier. Stencil implies
depth. The default origin is bottom left.

A 3.2 device can run a 3.1 declaration. The declaration selects the renderer
for both work and draw; inspect `context.gl().version()`, extensions and limits
for optional acceleration. Don't assume ES 3 calls are available on ES 2.
The borrowed draw target can change, including to framebuffer zero.

### Work before presentation

If the guest needs GPU results **during** a step, use `with_renderer` before
`render` or `repeat_frame`. Skip this entirely for simple display renderers.
For example, a Vulkan-only implementation can resolve a texture into emulated
memory, resume the CPU, then draw:

```rust
let pixels = frame.with_renderer(&DISPLAY, |mut access| {
    let rebuild = access.invalidated();
    let (gpu, context) = access.get::<VkContext, PvrVk>()
        .ok_or("expected the registered PVR renderer")?;
    if rebuild {
        gpu.reload(context, &self.vram)?;
    }
    gpu.resolve_texture(context, &self.scene)
})?;
self.vram.write_texture(&pixels);
self.resume_cpu();
frame.render(&DISPLAY, &self.scene)?;
```

`PvrVk`, its methods and the guest data are core-defined, not SDK commands.
For multiple backends, branch on the matching `get` once per batch, as in
[Pulse](../cores/pulse/src/lib.rs). The borrow can't escape the callback.
Make as many visits as needed, even in steps with no new display image.
The same renderer handles the final draw. A work visit neither consumes a
display slot nor makes a previous picture repeatable.

- `access.invalidated()` marks the **first work visit** on a device or after
  reset, restore, a live option or accepted AV change. This is independent of
  the draw target's `invalidated()`, which stays true until a fresh picture.
  Don't overwrite the results of intermediate work when redrawing.
- GL runs with the owning context current. Use private buffers or attachments
  and restore changed state. Don't draw to the frontend framebuffer here.
- On Vulkan, allocate your own command pool for `context.family()`. Use
  `unsafe { context.submit(&submits, fence)? }` to enqueue work immediately.
  The host locks the shared queue for submission only. The renderer supplies
  barriers, keeps resources alive and waits on its own fence if the guest
  needs the result now. Never submit the final `VkFrame` buffer yourself.
- Keep guest-visible state recoverable outside the renderer. Save operations
  don't acquire a graphics context. Return results to the machine before a
  step ends if they cannot be reconstructed. Discarding a display image does
  **not** undo submitted commands, VRAM writes or guest execution.

This distinction follows Flycast's [render-to-texture and optional VRAM
writeback](https://github.com/flyinghead/flycast/blob/6c97987589022eb883dcdc02c02ed69f1c44d247/core/rend/vulkan/drawer.cpp#L529-L578)
and Beetle PSX's [conditional guest readback](https://github.com/libretro/beetle-psx-libretro/blob/0e58788ab10521f18a96c5b0a956589044a7c6c1/mednafen/psx/gpu_raster.h#L597-L646).
Neither policy belongs in the frontend.

### Initialization and management

The SDK owns one renderer instance per live device generation. It handles
selection and callback ordering so the emulator never needs an
`Option<Renderer>` initialization check in its frame loop.

| Event | SDK behavior | Author responsibility |
| --- | --- | --- |
| Load | Read requirements without creating graphics objects in `Emulator::load`. Keep native metadata and zero-step loads device-free. | Declare what each implementation needs, not what the player should pick. |
| Attach | Choose a compatible backend automatically. Call `create` once on the owner thread after the context is usable, before guest input or execution. | Create persistent resources. On error, clean up partial allocations while the device is valid. |
| Fresh frame | Acquire a valid target for the current extent, call `render` once and publish on success. | Issue direct API commands. Don't swap, present the window or advance the guest again. |
| Repeat or UI redraw | Reuse a valid retained game image. A redraw doesn't step the guest. If `repeat_frame()` returns false, draw normally. | Don't rely on previous target contents. |
| Resize | Reacquire targets as needed. A window resize does not reset the machine or recreate every pipeline. | Use the supplied extent. Request emulated AV changes through `frame.configure`. |
| Guest reset, restore or option change | Invalidate stale output and signal that cached machine data must be refreshed. Keep a healthy device. | Rebuild derived data from guest state; don't serialize graphics handles. |
| Controlled teardown | Stop new frames, retire in-flight work and call `destroy` once while the original context is valid. | Release only renderer-owned resources. |
| Unexpected context loss | Invalidate the old generation and repeat history. Abandon invalid handles, then call `create` on a valid replacement or fail the session. | Never issue driver calls from unconditional Rust `Drop`. CPU bookkeeping must be droppable even without a live device. |

For GL, reset without destroy means **no driver cleanup of old names**.
For Vulkan, distinguish a lost device from a revoked frontend interface;
follow the owner's permitted cleanup operations. Resource wrappers must
support this distinction, not rely on leaking the entire renderer.
Device recreation must not advance or reset the machine. If GPU results
affect guest-visible memory, the emulator must preserve those semantics
through save, restore and recovery; a presentation cache is not guest state.

A core that draws on the GPU only when a player asks can return `false` from
[`Emulator::wants_hardware`](../crates/retroflux-sdk/src/lib.rs) after loading.
That load then uses the pixel fallback without opening a device; without a
declared fallback it fails. The default is `true`. The choice holds until the
next load.

Fallback is allowed only before committing to hardware, only for declared
alternatives, and never by rerunning a guest step. A readback is a transport
choice, not software emulation. Report the failed phase, backend, required
and available capabilities, and driver error. For example:

```text
offscreen: Vulkan unavailable: not enabled for this host; selected pixels
Console requires hardware video ([Vulkan]); no compatible graphics provider
```

### When the device runs on the CPU

In your renderer's `create`, check
`context.acceleration() == retroflux_graphics::Acceleration::Software`.
This works on `VkContext`, `GlContext` and `GlesContext`. Vulkan uses the
selected physical device's type and name. GL uses the current renderer
string. Known software names such as llvmpipe override hardware hints.
Treat `Unknown` as inconclusive, not a reason to reject a device.
Recheck on each context generation.

If your emulator's CPU rasterizer is faster, choose it **inside** the
renderer. For a fresh frame, upload the software picture to a
texture and draw it into the supplied framebuffer or Vulkan target. Keep
the same frame, synchronization and repeat contract. Do not return a
creation error to request `or_pixels`: after acceptance the frontend
expects hardware frames or duplicates. The SDK reports the device; it
doesn't switch the frontend or generate an upload pass for you.

For example, choose between two core-provided implementations at creation
time, not on each draw (illustrative GL renderer):

```rust,ignore
fn create(context: &GlContext) -> Result<Self, GraphicsError> {
    use retroflux_graphics::Acceleration;
    if context.acceleration() == Acceleration::Software {
        Ok(Self::Upload(CpuUpload::new(context)?))
    } else {
        Ok(Self::Native(GpuRasterizer::new(context)?))
    }
}
```

Both paths must honor the target lifetime and orientation. Never rerun
guest-visible work on redraw or upload again for a duplicate.

Exports must honor the external frontend's
choice. RetroArch 1.22.2 can [retry with a null GPU](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/common/vulkan_common.c#L631-L690);
declining device creation isn't a way to renegotiate the video API.
Don't depend on default creation after a second refusal: that revision
clears the selected GPU for the retry and only restores it on success.

To reproduce the pre-acceptance check on Linux with Mesa and lavapipe,
set `VK_DRIVER_FILES` to the installed lavapipe ICD manifest (the filename
can include an architecture suffix). The test checks both refusal before
commitment and Vulkan-first selection when software drivers are allowed:

```sh
LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=surfaceless \
VK_DRIVER_FILES=/usr/share/vulkan/icd.d/lvp_icd.json \
cargo test --release --locked -p retroflux-libretro --features gpu,gles,vulkan \
  --lib software_devices_are_opt_in -- --ignored --nocapture
```

## One host contract

```text
Rust core → SDK renderer ────┐
                             ├─ game image ─┬─ capture / Lab
C core → libretro adapter ───┘              └─ effects → UI → display

Same Rust core → SDK renderer → export adapter → external frontend's device
```

When Retroflux runs its own export, both adapters participate but only the
host composes. Existing imported C cores keep issuing their own commands.

[`VideoSink::graphics`](../crates/retroflux-core/src/video.rs) defaults to
`None`. Hosts that return a provider keep it alive across frames.
[`NativeSession::step_with`](../crates/retroflux-sdk/src/session.rs) checks the
binding and generation before polling input in normal, observed and exported
execution. Forward `Graphics::work` synchronously to `Driver::work` with
the device current. Pass the active queue requirements and a serialized
submission callback to `VkContext::new`. The provider publishes a fresh
hardware image or repeat only after the emulator, observer and AV checks
succeed. Errors suppress publication, not GPU writes: GL may already have
modified the frontend's framebuffer. Software submissions keep their existing
synchronous behavior. A wrong output, declared format or raster is terminal,
even if the core ignores it.

Native hosts can pass an owned GPU lease to
[`FramePublisher`](../crates/retroflux-frame/src/software/channel.rs) via
[`submit_external`](../crates/retroflux-core/src/video.rs). The publisher
retains the unfiltered image for pause, previews and capture. Effects and UI
apply only at display time. The exporter uses the same renderer lifecycle,
but hands the result to the frontend over the C ABI. Neither the exporter
nor the core depends on the loader.

### Connect a host

The [offscreen adapter](../crates/retroflux-libretro/src/loader/offscreen.rs)
lives alongside the existing device owners in `retroflux-libretro`. Enable the
matching `gl`, `gles` or `vulkan` feature. It needs no window, C callbacks or dynamic
core. Wrap a pixel consumer for the existing [streaming test host](../crates/retroflux-test-host/src/lib.rs):

```rust
let video = OffscreenVideo::new(FrameRecorder::default());
let mut host = TestHost::<Pulse>::load_streaming(Content::None, video, audio)?;
host.run_frames(1)?;
let api = host.video.backend();
let image = host.video.inner().last_frame().expect("Pulse submitted a frame");
```

Device creation is lazy. Without a GPU connection, hardware frames are read
back as XRGB8888. Inspect
`backend()` and `readbacks()` so a software fallback cannot masquerade as
GPU evidence. On Linux and macOS the loader's `gpu` feature enables optional frame transport.
A declined lease can be read back in automatic mode; this is not a switch to
software rendering. See the [original display integration](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/sdk-video.md#connect-a-host)
for windowed examples. Lab can compare an export against a software build
without running either display path.

### Android Vulkan

Android uses the shared offscreen Vulkan host. For native Rust cores use
`OffscreenVideo` with the `vulkan` feature. For a libretro export, enable
`vulkan` on both the renderer and `retroflux-libretro-export`. For imports use
`LibretroCore::start` as usual: neither `gpu` nor `vulkan` is required.
Both `HardwareApi::Auto` and `HardwareApi::Vulkan` report Vulkan as the
only hardware choice. A false `GET_PREFERRED_HW_RENDER` reply means the
preference is fixed, not that Vulkan is disabled. GL and GLES requests
are declined. Software cores don't load a Vulkan driver.

The loader opens Android's `libvulkan.so` on demand and checks for a
graphics + compute queue before accepting `SET_HW_RENDER`. Unsupported
devices can still run cores with a software fallback. The host accepts
v1/v2 negotiation with a null surface and exposes the v5 interface at
`context_reset`. As in [RetroArch 4e43908](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/common/vulkan_common.c#L2158-L2259),
a declined device callback permits frontend device creation. That doesn't
guarantee a particular core's required features.

The SDK waits for the core's work, copies the image, restores its layout
and returns ownership before delivering XRGB8888 to `VideoSink::submit_frame`.
Copy the borrowed pixels before returning. Retain the last frame for
repeats, pause and surface recreation. The player owns the Android surface
and presentation; no swapchain, external-memory import or desktop display
bridge is required. Pause by stopping steps. Resume on the owner thread
with the same session, or call `LibretroSession::close` for context destruction
before discarding host resources. Only reopen libraries that satisfy
`LibretroCore::open_reusable`'s reinitialization contract.

### Importing hardware frames

These are **loader** capabilities, not new SDK renderer declarations.
Embedders and Lab use the same loader. Native SDK renderers and exports
still use GL Core, GLES or the negotiated Vulkan queue.

- **Desktop OpenGL:** On Linux, `HardwareApi::Auto` also accepts
  `RETRO_HW_CONTEXT_OPENGL`. [libretro.h](../crates/retroflux-libretro-sys/libretro.h#L7110-L7122)
  permits GL 2.x or newer compatibility GL. Our framebuffer path needs
  3.3 or newer. We request and verify a non-forward-compatible EGL
  compatibility profile, not just a `glBegin` address. As in
  [RetroArch](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/runloop.c#L3767-L3783),
  the desktop version fields apply to Core only. This doesn't change the
  preferred API or relax an explicit Core, GLES, Vulkan or handheld policy.
  macOS doesn't provide this compatibility profile.
- **Vulkan views:** CPU readback, Linux external-FD transfer, Metal transfer
  and Linux native presentation accept RGBA8 and BGRA8 UNORM/sRGB, plus
  `A8B8G8R8_UNORM_PACK32` and `A8B8G8R8_SRGB_PACK32` on little-endian hosts.
  They preserve encoded RGB and output opaque alpha. Raw copies support
  identity RGB or a red/blue exchange. Native presentation samples a 2D
  view, including its swizzles. A 32-bit texel size alone doesn't imply
  support. Follow the [usage, layout and lifetime rules](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/libretro-common/include/libretro_vulkan.h#L315-L399),
  including mutable format for 8-bit images.

When another queue family owns an exclusive Vulkan image on the same
device, supply a **fresh** `set_image` with binary wait semaphores. Before
signaling, release to the frontend family. Match RetroArch's
[acquire](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/drivers/vulkan.c#L19416-L19437)
and [return release](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/drivers/vulkan.c#L21183-L21196):
transfer [all color mips and layers](https://github.com/libretro/RetroArch/blob/4e4390822b7833800dceb8ac7ee0899ad6e77669/gfx/common/vulkan_common.h#L75-L93)
with the declared layout unchanged on both barriers. This range is a
frontend convention, not encoded in the ABI. The loader waits at
`ALL_COMMANDS`, acquires, consumes or discards the image, restores any
temporary copy layout and releases back before signaling reuse. `GENERAL`
never transitions. Wait for retirement of the original sync index and
perform the matching return acquire before reuse.

Equal and ignored families need no transfer. Duplicates reuse retained
output without replaying image waits. Don't release a new image for a
duplicate. A distinct owner without effective core waits (including
`set_command_buffers`), external/foreign family sentinels and stale
transferred images aren't supported. Frontend display waits cannot
substitute for a core release.

## Mapping the export onto real frontends

Native hosts can select a device when configuring the first step. The exporter
must negotiate during `retro_load_game`, attach on `context_reset` and reuse
that selection at the first step. A frontend may run Vulkan device negotiation
on another thread, but must serialize offers, creation and destruction for
one active device per exported library. Renderer callbacks stay on the owner
thread. Registration is not initialization: a
successful `SET_HW_RENDER` alone does not make a device usable.

The [libretro contract](../crates/retroflux-libretro-sys/libretro.h#L961-L977)
requires hardware frames or null duplicates after hardware negotiation.
`GET_PREFERRED_HW_RENDER` [can write a preference even when it returns
false](../crates/retroflux-libretro-sys/libretro.h#L2024-L2048). Initialize
the output to `NONE` to distinguish an unanswered query. Respect a fixed
preference except for the GL driver ambiguity below. This exception applies
to all frontends because the hint does not identify a GLES build. Don't retry a successful `SET_HW_RENDER` or replay stateful device
hooks. Keep callback storage alive independently of a stack load request.

- **GL Core:** acquire functions after reset and ask for the current framebuffer
  for each fresh frame. Respect its lifetime, depth, origin and active size.
  Never swap the frontend's window. On [reset without destroy](../crates/retroflux-libretro-sys/libretro.h#L7155-L7168), abandon stale names.
- **GLES:** use the dedicated 2.0 and 3.0 tags or an explicit 3.1 or 3.2
  version. The exporter checks the actual context at reset, then the current
  framebuffer on each draw. RetroArch's `gl` driver reports desktop GL even
  on GLES builds. For `OPENGL` or `OPENGL_CORE` try exact matches first,
  then GLES even when switching is disabled. With switching enabled, keep
  other GL-family requests ahead of unrelated APIs. Preserve declaration
  order within each group. See [negotiation rules](sdk-gles-plan.md#preferences-in-both-directions).
  A clean refusal permits another candidate; an accepted request followed
  by an insufficient context fails the session.
- **Vulkan:** obtain the v5 interface at reset. Allocate export-owned output
  images and commands on the supplied device. Use the advertised sync-index
  mask and wait for safe reuse; don't assume three images. Keep image
  descriptors and backing objects alive through their required lifetime.
  Supply the image and commands before the hardware refresh. Respect layout,
  queue ownership and the frontend's lock. Do not present its swapchain.
  [Vulkan v5](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/libretro-common/include/libretro_vulkan.h#L442-L480)
  allows both modes: submit intermediate work under the queue lock; defer
  the final buffer to the frontend via `set_command_buffers`.
  [Cached redraws](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/video_driver.c#L2836-L2857)
  can sample the previous Vulkan image on another sync index without a
  core repeat. Before replacing a slot on a change of **core** extent, the
  exporter waits for the shared queue and keeps the old image until the
  new recording succeeds. Window resizing alone does not require this wait.
- **All APIs:** integrate callbacks into the [exporter's owner and reentry
  checks](../crates/retroflux-libretro-export/src/ffi.rs). A reset callback
  cannot return a Rust error: latch it, issue a diagnostic and request shutdown
  at a legal boundary. Separate the graphics lifetime from the loaded machine
  so cleanup is safe even if the frontend unloads content first.
  During an AV update the frontend may synchronously destroy and reset the
  context. Only the owner's device callbacks can borrow the binding, not
  the running machine. As in [Beetle PSX](https://github.com/libretro/beetle-psx-libretro/blob/0e58788ab10521f18a96c5b0a956589044a7c6c1/rhi/rhi_lib_vulkan.c#L25214-L25232),
  skip the interrupted presentation and start fresh at the next step,
  even if the frontend rejected the mode change.

Source decisions: RetroArch 1.22.2, revision
`69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576`, [acceptance and callback
installation](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2274-L2336),
[interface lookup and negotiation storage](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/runloop.c#L2992-L3026),
[GL target sampling](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/gl3.c#L3799-L3822),
[Vulkan image and command registration](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/vulkan.c#L3358-L3434)
and [combined submission](https://github.com/libretro/RetroArch/blob/69a4f0ea1e8aaf442ae4858f2e7f2b31a1776576/gfx/drivers/vulkan.c#L5153-L5235).
Combining work under one fence is a frontend choice, not an SDK guarantee.
Use the [pinned Vulkan ABI and independent probes](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/clean-room.md#linux-hardware-playback).

## Implementation and release gates

- `mise run check` includes [device-free lifecycle tests](../crates/retroflux-sdk/tests/graphics.rs).
  Its `mise run sdk:graphics:check` subset runs GL, GLES and Vulkan adapter
  and exporter tests, including callback order, failed initialization,
  reentry, wrong-thread access, device negotiation, Vulkan sync masks and
  image descriptor lifetimes. CI also runs these in the coverage build.
- On Linux, `mise run sdk:graphics:mesa` runs the [headless CI checks](../tools/sdk-mesa.sh)
  with Mesa software drivers and the lavapipe ICD. It checks software-device
  policy, offscreen rendering and mixed-backend Pulse parity. It does not
  exercise Wayland presentation or external-memory transfer.
- `mise run sdk:graphics` builds this checkout's release Pulse library and
  [compares 20 frames](../cores/pulse-libretro/tests/graphics.rs) per API:
  software, native device and compiled export in Retroflux. It compares
  active pixels, audio, save RAM and state across input changes, reset and
  restore. On the first work visit after invalidation Pulse also verifies
  a four-byte GPU readback before drawing (GL buffer copy or Vulkan fill,
  barrier and fence). This probe is separate from display transport.
  On Linux this also tests native composition, Wayland resize and duplicate
  retirement, and GL/Vulkan sharing. Use a trusted build and matching devices
  with external-FD support. A missing device is not a pass.
- On Linux Mesa/Wayland, `mise run sdk:graphics:gles` runs the
  [GLES subset](../tools/sdk-gles.sh) of `sdk:graphics`. It builds separate
  Pulse exports (`gles`, `gles30`, `gles31`, `gles32`), checks actual versions
  and compares each to software in Lab. The work probes use RGBA4, a buffer
  copy, a compute dispatch and an image copy respectively. A mixed build
  checks selection on a newer context.
- For Android ARM64, configure the NDK compiler and linker for
  `aarch64-linux-android`. Build the Pulse cdylib and the parity test with
  `cargo build --locked --target aarch64-linux-android -p retroflux-pulse-libretro --features vulkan`
  and `cargo test --locked --target aarch64-linux-android -p retroflux-pulse-libretro --features vulkan --test graphics --no-run`.
  On an authorized device, preserve the Cargo layout: test executable in
  `deps/`, `libretroflux_pulse_libretro.so` in its parent. Set `TMPDIR` to a
  writable directory and run the test executable with `--ignored --nocapture`.
  It checks hardware pixels against software, closes the session and checks
  a fresh first frame on reopen. This is a headless test, not a display test.
- On a Retroid Pocket Flip2 (Android 13, Snapdragon 865, Adreno 650), the
  ARM64 Pulse test matched all 20 frames and the reopened frame. A separate
  temporary display harness used the loader's default API and `gpu` feature,
  checked the exported core's XRGB8888 pixels and drew them to an Android
  surface. Screen captures on the device showed the green column moving from
  0 to 7, holding at 7 for a two-second pause without stepping, then advancing
  to 8. After closing and reopening it started at 0 and advanced to 9. This
  checks SDK frame delivery, not app backgrounding or xemu playback.
- Test presentation independently in the target frontend. Pulse's full-height
  column alone cannot detect a vertical flip. See the [original presentation gate](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/hardware-bench.md#presentation-gate)
  for asymmetric fixtures, capture and window tests.
- In an earlier Linux Wayland probe (Intel Lunar Lake), the Pulse export ran
  for 30 frames each on GL Core and Vulkan in both frontends. Retroflux reported 30 GPU frames and no
  readbacks per run. RetroArch at the pin above logged 30 hardware refreshes
  per run with the export's `oracle` feature. Its isolated test profile logged
  menu and audio driver initialization errors. This checks negotiation and
  frame delivery, not pixel or audio equivalence in RetroArch.

### Live RetroArch smoke test

On Linux Wayland, point the opt-in test at trusted desktop and GLES builds.
Cache Cargo dependencies first. Each invocation builds release Pulse exports
offline in a temporary target and launches RetroArch with separate temporary
profiles, no content, no audio and driver switching enabled.

```sh
mise run sdk:graphics:retroarch -- --desktop /absolute/path/to/retroarch
mise run sdk:graphics:retroarch -- --gles /absolute/path/to/retroarch-gles
```

The [probe](../tools/sdk-retroarch.py) checks driver and renderer logs,
negotiation and the exact sequence of Pulse oracle hardware refreshes
(default 30 per API; override with `--frames N`). A short trace, software
fallback, frontend error, crash or timeout fails the run. This checks
delivery, not pixel or audio parity. Use `sdk:graphics` for those comparisons.

At [4e43908](https://github.com/libretro/RetroArch/tree/4e4390822b7833800dceb8ac7ee0899ad6e77669)
on Intel Lunar Lake, Mesa 26.3.3, we observed 30 hardware refreshes each
on GL Core 4.6 (`glcore`), Vulkan (negotiation v2) and all four GLES exports
(`gl`, actual ES 3.2). Both builds used Wayland without X11. For GLES we
disabled Vulkan and OpenGL 1 and enabled GLES through 3.2. An earlier run
before disabling input and fast-forward frameskip delivered only 11 of 30
GLES 3.2 refreshes. A frontend frame budget alone isn't evidence of delivery.

### External GLES observations

These measurements predate the fixed GL hint exception. For the current
behavior with switching on and off, see the [Zero comparison](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/retroarch-differences.md).

On Linux Wayland (Intel Lunar Lake, Mesa 26.3.3), we built the
[two RetroArch pins](sdk-gles-plan.md) with `--enable-wayland`,
`--enable-opengles`, `--enable-opengles3`, `--enable-opengles3_1` and
`--enable-opengles3_2`, without desktop GL, X11 or Vulkan. We ran separate
Pulse exports with `oracle,gles` and `oracle,gles32`, no content and a
30-frame frontend budget. The trace records the preferred tag and whether
the frontend allows switching, then each request and refresh.

| Revision | Driver and preferred tag | Switching on | Switching off |
| --- | --- | --- | --- |
| `69a4f0e` | `glcore` / GL Core | 30 hardware refreshes per export | 30 RGB565 frames each |
| `69a4f0e` | `gl` / desktop GL | Accepted, crashed before reset | Crashed before first frame |
| `68f4326` | `glcore` / GL Core | 30 hardware refreshes per export | 30 RGB565 frames each on rerun |
| `68f4326` | `gl` / desktop GL | 30 hardware refreshes per export | 30 RGB565 frames each |

Every successful hardware run reported an actual ES 3.2 context. With
switching off neither export requested hardware. One initial `68f4326`
`glcore` run delivered 26 software frames from the 3.2 export; the frontend
frame budget isn't a guarantee of the number of core steps. The older `gl` driver
also crashed during EGL startup with just the menu, no core loaded.
These are negotiation and delivery observations, not pixel or audio
comparisons. The ES 2 baseline comes from the Mesa-capped Retroflux gate.

Before expanding the contract, measure a representative renderer on the
same device with and without the SDK. Vary draw count, compare like output
and separate encoding, uploads, copies, waits, capture and display pacing.
There is per-frame dispatch and synchronization, not a claim of zero cost.
Pulse is not evidence of complex emulator performance or compatibility.
