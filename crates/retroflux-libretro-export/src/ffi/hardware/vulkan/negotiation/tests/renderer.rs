//! Exercise the exported reset through Renderer::create, without drawing.
use super::*;
use crate::ffi::hardware::vulkan::tests::{frontend, reset};
use retroflux_core::graphics::{GraphicsError, Renderer, Renderers};
use retroflux_graphics::vulkan::{VkContext, VkFrame};

pub(super) unsafe extern "system" fn format(
    _: vk::PhysicalDevice,
    _: vk::Format,
    out: *mut vk::FormatProperties,
) {
    let flags = vk::FormatFeatureFlags::COLOR_ATTACHMENT
        | vk::FormatFeatureFlags::SAMPLED_IMAGE
        | vk::FormatFeatureFlags::SAMPLED_IMAGE_FILTER_LINEAR;
    // SAFETY: ash supplies one writable format description.
    unsafe { out.write(vk::FormatProperties::default().optimal_tiling_features(flags)) };
}

pub(super) extern "system" fn idle(_: vk::Queue) -> vk::Result {
    vk::Result::SUCCESS
}

pub(super) extern "system" fn submit(
    _: vk::Queue,
    _: u32,
    _: *const vk::SubmitInfo<'_>,
    _: vk::Fence,
) -> vk::Result {
    vk::Result::ERROR_INITIALIZATION_FAILED
}

thread_local! {
    static OBSERVED: Cell<Option<VkFeatures>> = const { Cell::new(None) };
}

struct Probe;

impl Renderer<VkContext, ()> for Probe {
    const REQUIREMENTS: VkRequirements = VkRequirements::GRAPHICS
        .with_sampler_anisotropy()
        .with_features(VkFeatures::FRAGMENT_STORES_AND_ATOMICS);

    fn create(context: &VkContext) -> Result<Self, GraphicsError> {
        OBSERVED.set(Some(context.enabled_features()));
        Ok(Self)
    }

    fn render(&mut self, _: VkFrame<'_>, _: &()) -> Result<(), GraphicsError> {
        unreachable!()
    }
}

fn try_reset(device: &DeviceContext) -> Result<(), GraphicsError> {
    let api = sys::vulkan::Interface {
        instance: vk::Instance::from_raw(5),
        gpu: device.gpu,
        device: device.device,
        queue: device.queue,
        family: device.family,
        device_proc,
        instance_proc: lookup,
        ..frontend()
    };
    let video = Renderers::<()>::new().with::<VkContext, Probe>().video();
    reset(&api, video, Probe::REQUIREMENTS)
}

fn observed(device: &DeviceContext) -> VkFeatures {
    try_reset(device).unwrap();
    OBSERVED.take().expect("the renderer was created")
}

unsafe extern "C" fn decline(command: u32, data: *mut c_void) -> bool {
    if command == sys::RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE {
        return false;
    }
    // SAFETY: Forward the unchanged support query to the test frontend.
    unsafe { environment(command, data) }
}

#[test]
fn renderer_sees_only_the_current_devices_grants_after_reset() {
    let _guard = exclusive();
    offer(environment, Probe::REQUIREMENTS);
    let first = std::thread::spawn(|| v2(GOOD, 0).unwrap()).join().unwrap();
    assert_eq!(observed(&first), Probe::REQUIREMENTS.features);

    let next = std::thread::spawn(|| {
        // SAFETY: The frontend retires its first device before reusing the handle.
        unsafe { V2.base.destroy_device.unwrap()() };
        v2(FALLBACK, 0).unwrap()
    })
    .join()
    .unwrap();
    assert_eq!(observed(&next), VkFeatures::FRAGMENT_STORES_AND_ATOMICS);

    // In a fresh load the frontend keeps its own device instead of negotiating.
    offer(decline, Probe::REQUIREMENTS);
    assert!(observed(&next).is_empty());
}

#[test]
fn reset_requires_the_frame_and_cleanup_commands_before_renderer_creation() {
    let _guard = exclusive();
    let device = v2(GOOD, 0).unwrap();
    for name in INSTANCE_FRAME_COMMANDS
        .iter()
        .chain(DEVICE_FRAME_COMMANDS)
        .copied()
        .chain([
            c"vkQueueSubmit",
            c"vkQueueWaitIdle",
            c"vkGetPhysicalDeviceFormatProperties",
            c"vkGetPhysicalDeviceQueueFamilyProperties",
            c"vkGetPhysicalDeviceProperties",
        ])
    {
        MISSING.set(name.to_bytes());
        let error = try_reset(&device).unwrap_err();
        assert!(
            error.to_string().contains(name.to_str().unwrap()),
            "{error}"
        );
        assert!(OBSERVED.take().is_none());
    }
}

#[test]
fn reset_rejects_a_legacy_frontend_device_without_negotiation() {
    let _guard = exclusive();
    OLD.set(GOOD);
    let device = DeviceContext {
        gpu: vk::PhysicalDevice::from_raw(GOOD),
        device: vk::Device::from_raw(DEVICE),
        queue: vk::Queue::from_raw(110),
        family: 1,
        ..Default::default()
    };
    assert!(try_reset(&device).unwrap_err().to_string().contains("1.1"));
    assert!(OBSERVED.take().is_none());
}
