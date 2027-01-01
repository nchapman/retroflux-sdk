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

fn observed(device: &DeviceContext) -> VkFeatures {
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
    reset(&api, video, Probe::REQUIREMENTS);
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
