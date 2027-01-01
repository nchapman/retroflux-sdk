//! Create the frontend's device, because libretro has no other way to enable
//! an optional feature or to learn that it is enabled. RetroArch 69a4f0e
//! enables none on a device of its own (vulkan_common.c:577, 800-825).
//!
//! The frontend keeps our table and may call it on its video thread, so the
//! hooks only touch process-wide state and never the machine.
use std::ffi::{CStr, c_char, c_void};
use std::ptr;
use std::sync::{Mutex, MutexGuard};

use retroflux_core::graphics::{VkFeatures, VkRequirements};
use retroflux_graphics::vulkan::ash::{
    self, Instance,
    vk::{self, Handle},
};
use retroflux_graphics::vulkan::select_features;

use super::sys::{
    self,
    vulkan::{DeviceContext, DeviceWrapper, Negotiation, NegotiationV1, VULKAN},
};

// Libretro supplies no core userdata. Keep the handle and its grants together
// across callback threads, never holding the lock over a frontend/driver call.
struct State {
    requested: VkFeatures,
    live: Option<(u64, VkFeatures)>,
}

fn state() -> MutexGuard<'static, State> {
    static STATE: Mutex<State> = Mutex::new(State {
        requested: VkFeatures::NONE,
        live: None,
    });
    STATE.lock().unwrap_or_else(|e| e.into_inner())
}

pub(super) fn enabled(device: vk::Device) -> VkFeatures {
    match state().live {
        Some((handle, features)) if device.as_raw() == handle => features,
        _ => VkFeatures::NONE,
    }
}

struct Application(vk::ApplicationInfo<'static>);
// SAFETY: Immutable, and all its pointers are null.
unsafe impl Sync for Application {}

static APPLICATION: Application = Application(vk::ApplicationInfo {
    s_type: vk::StructureType::APPLICATION_INFO,
    p_next: ptr::null(),
    p_application_name: ptr::null(),
    application_version: 0,
    p_engine_name: ptr::null(),
    engine_version: 0,
    api_version: vk::API_VERSION_1_1,
    _marker: std::marker::PhantomData,
});

const fn table(version: u32) -> Negotiation {
    Negotiation {
        base: NegotiationV1 {
            kind: VULKAN,
            version,
            application: Some(application),
            // RetroArch ignores create_device2 unless this is set as well
            // (vulkan_common.c:631-658).
            create_device: Some(create_device),
            destroy_device: Some(destroy_device),
        },
        create_instance: None,
        create_device2: Some(create_device2),
    }
}

// Frontends can keep the pointer. Ones that predate the version query may
// only know version 1.
static V1: Negotiation = table(1);
static V2: Negotiation = table(2);

/// Offer to create the device if the renderer wants an optional feature.
/// A frontend that refuses creates its own, without the feature.
pub(in crate::ffi::hardware) fn offer(
    env: unsafe extern "C" fn(u32, *mut c_void) -> bool,
    requirements: VkRequirements,
) {
    *state() = State {
        requested: VkFeatures::NONE,
        live: None,
    };
    if requirements.features.is_empty() {
        return;
    }
    let mut support = [VULKAN, 0];
    // SAFETY: Synchronous output of the two-u32 interface header.
    let known = unsafe {
        env(
            sys::RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT,
            (&raw mut support).cast(),
        )
    };
    let table = match (known, support[1]) {
        (true, 0) => return,
        (true, 2..) => &V2,
        _ => &V1,
    };
    state().requested = requirements.features;
    // SAFETY: The frontend only reads the table, which lives as long as we do.
    let accepted = unsafe {
        env(
            sys::RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE,
            ptr::from_ref(table).cast_mut().cast(),
        )
    };
    if !accepted {
        state().requested = VkFeatures::NONE;
    }
    trace!(
        "hardware negotiation version={} accepted={accepted}",
        table.base.version
    );
}

unsafe extern "C" fn application() -> *const vk::ApplicationInfo<'static> {
    &APPLICATION.0
}

unsafe extern "C" fn destroy_device() {
    // The frontend may recreate the device without a new retro_load_game.
    state().live = None;
}

unsafe extern "C" fn create_device2(
    out: *mut DeviceContext,
    instance: vk::Instance,
    gpu: vk::PhysicalDevice,
    surface: vk::SurfaceKHR,
    get: vk::PFN_vkGetInstanceProcAddr,
    wrapper: DeviceWrapper,
    opaque: *mut c_void,
) -> bool {
    // The wrapper hides VkResult (including OOM and device loss), so don't
    // retry on the same GPU. Leave extensions to it: RetroArch 4e43 adds
    // portability_subset itself, unlike 69a4 (vulkan_common.c).
    let make = |gpu, info: &vk::DeviceCreateInfo<'_>, selected| {
        // SAFETY: The wrapper and its context are live for this call.
        Some((unsafe { wrapper(gpu, opaque, info) }, selected))
    };
    // SAFETY: The frontend supplies live objects and one output.
    unsafe {
        let Some(instance) = load(instance, get, gpu, false) else {
            return false;
        };
        create(
            out,
            &instance,
            get,
            (gpu, surface),
            Default::default(),
            make,
        )
    }
}

unsafe extern "C" fn create_device(
    out: *mut DeviceContext,
    instance: vk::Instance,
    gpu: vk::PhysicalDevice,
    surface: vk::SurfaceKHR,
    get: vk::PFN_vkGetInstanceProcAddr,
    extensions: *const *const c_char,
    extension_count: u32,
    // Vulkan ignores device layers.
    _: *const *const c_char,
    _: u32,
    required: *const vk::PhysicalDeviceFeatures,
) -> bool {
    // SAFETY: The frontend supplies live objects, one output and lists that
    // it lends through device creation. The features may be null.
    unsafe {
        let Some(instance) = load(instance, get, gpu, true) else {
            return false;
        };
        let extensions = if extension_count == 0 {
            &[][..]
        } else {
            // Match the import wrapper's bound before constructing a slice.
            if extension_count > 4096 || extensions.is_null() {
                return false;
            }
            std::slice::from_raw_parts(extensions, extension_count as usize)
        };
        if extensions.iter().any(|name| name.is_null()) {
            return false;
        }
        let subset = ash::khr::portability_subset::NAME;
        let has_subset = extensions
            .iter()
            .any(|&name| CStr::from_ptr(name) == subset);
        let required = required.as_ref().copied().unwrap_or_default();
        let make = |gpu, info: &vk::DeviceCreateInfo<'_>, selected| {
            let mut names = extensions.to_vec();
            if !has_subset
                && instance
                    .enumerate_device_extension_properties(gpu)
                    .ok()?
                    .iter()
                    .any(|ext| ext.extension_name_as_c_str() == Ok(subset))
            {
                names.push(subset.as_ptr());
            }
            let info = (*info).enabled_extension_names(&names);
            // Keep VkResult and don't load an entire device table just to
            // return the raw handle to the frontend.
            let attempt = |info: &vk::DeviceCreateInfo<'_>| {
                let mut device = vk::Device::null();
                (instance.fp_v1_0().create_device)(gpu, info, ptr::null(), &mut device)
                    .result()
                    .map(|()| device)
            };
            match attempt(&info) {
                Ok(device) => Some((device, selected)),
                Err(vk::Result::ERROR_FEATURE_NOT_PRESENT) => {
                    // Only remove flags we added, once. Requested features
                    // already required by the frontend remain granted.
                    let (retained, _) = select_features(selected, &required, &required);
                    if retained == selected {
                        return None;
                    }
                    Some((attempt(&info.enabled_features(&required)).ok()?, retained))
                }
                Err(_) => None,
            }
        };
        create(out, &instance, get, (gpu, surface), required, make)
    }
}

unsafe fn load(
    instance: vk::Instance,
    get: vk::PFN_vkGetInstanceProcAddr,
    gpu: vk::PhysicalDevice,
    direct: bool,
) -> Option<Instance> {
    state().live = None;
    let mut complete = true;
    // SAFETY: The caller supplies a live instance and its dispatch. Check
    // the actual pointers ash loads, before calling any aborting stubs.
    let instance = unsafe {
        Instance::load_with(
            |name| {
                let address = get(instance, name.as_ptr());
                if address.is_none() {
                    complete &= match name.to_bytes() {
                        b"vkGetPhysicalDeviceProperties"
                        | b"vkGetPhysicalDeviceFeatures"
                        | b"vkGetPhysicalDeviceQueueFamilyProperties"
                        | b"vkGetDeviceProcAddr" => false,
                        b"vkEnumeratePhysicalDevices" => gpu != vk::PhysicalDevice::null(),
                        b"vkCreateDevice" | b"vkEnumerateDeviceExtensionProperties" => !direct,
                        _ => true,
                    };
                }
                address.map_or(ptr::null(), |p| p as *const _)
            },
            instance,
        )
    };
    complete.then_some(instance)
}

/// Preserve the frontend's requirements on every candidate.
unsafe fn create(
    out: *mut DeviceContext,
    instance: &Instance,
    get: vk::PFN_vkGetInstanceProcAddr,
    (gpu, surface): (vk::PhysicalDevice, vk::SurfaceKHR),
    required: vk::PhysicalDeviceFeatures,
    make: impl Fn(
        vk::PhysicalDevice,
        &vk::DeviceCreateInfo<'_>,
        VkFeatures,
    ) -> Option<(vk::Device, VkFeatures)>,
) -> bool {
    let requested = state().requested;
    // SAFETY: The caller supplies matching live objects and one output.
    unsafe {
        // A failure before handoff leaves the device ours. Resolve the
        // instance trampoline before creating anything, even if device
        // dispatch turns out to be incomplete.
        let Some(destroy) = get(instance.handle(), c"vkDestroyDevice".as_ptr()) else {
            return false;
        };
        let destroy =
            std::mem::transmute::<unsafe extern "system" fn(), vk::PFN_vkDestroyDevice>(destroy);
        // A null GPU asks us to choose one.
        let gpus = if gpu == vk::PhysicalDevice::null() {
            instance.enumerate_physical_devices().unwrap_or_default()
        } else {
            vec![gpu]
        };
        // RetroArch retries with a null GPU after its preferred device failed.
        // That same GPU may be first in the list (69a4f0e, vulkan_common.c:646).
        for gpu in gpus {
            if instance.get_physical_device_properties(gpu).api_version < vk::API_VERSION_1_1 {
                continue;
            }
            let Some(family) = family(instance, get, gpu, surface) else {
                continue;
            };
            let available = instance.get_physical_device_features(gpu);
            let (selected, features) = select_features(requested, &available, &required);
            let queues = [vk::DeviceQueueCreateInfo::default()
                .queue_family_index(family)
                .queue_priorities(&[1.])];
            let info = vk::DeviceCreateInfo::default()
                .queue_create_infos(&queues)
                .enabled_features(&features);
            let Some((device, selected)) = make(gpu, &info, selected) else {
                continue;
            };
            if device == vk::Device::null() {
                continue;
            }
            let mut queue = vk::Queue::null();
            if let Some(get_queue) =
                instance.get_device_proc_addr(device, c"vkGetDeviceQueue".as_ptr())
            {
                let get_queue = std::mem::transmute::<
                    unsafe extern "system" fn(),
                    vk::PFN_vkGetDeviceQueue,
                >(get_queue);
                get_queue(device, family, 0, &mut queue);
            }
            if queue == vk::Queue::null() {
                destroy(device, ptr::null());
                continue;
            }
            out.write(DeviceContext {
                gpu,
                device,
                queue,
                family,
                presentation_queue: queue,
                presentation_family: family,
            });
            state().live = Some((device.as_raw(), selected));
            return true;
        }
    }
    false
}

/// One family for graphics, compute and, given a surface, presentation.
/// Libretro wants both of the first two, whatever the renderer needs
/// (libretro_vulkan.h, create_device). RetroArch doesn't support a separate
/// presentation queue.
unsafe fn family(
    instance: &Instance,
    get: vk::PFN_vkGetInstanceProcAddr,
    gpu: vk::PhysicalDevice,
    surface: vk::SurfaceKHR,
) -> Option<u32> {
    let required = vk::QueueFlags::GRAPHICS | vk::QueueFlags::COMPUTE;
    // SAFETY: The caller supplies matching live objects. A surface implies
    // that the instance enabled VK_KHR_surface.
    unsafe {
        let presents = get(
            instance.handle(),
            c"vkGetPhysicalDeviceSurfaceSupportKHR".as_ptr(),
        )
        .map(|f| {
            std::mem::transmute::<
                unsafe extern "system" fn(),
                vk::PFN_vkGetPhysicalDeviceSurfaceSupportKHR,
            >(f)
        });
        instance
            .get_physical_device_queue_family_properties(gpu)
            .iter()
            .zip(0..)
            .find(|&(properties, family)| {
                properties.queue_count > 0
                    && properties.queue_flags.contains(required)
                    && (surface == vk::SurfaceKHR::null()
                        || presents.is_some_and(|presents| {
                            let mut supported = vk::FALSE;
                            presents(gpu, family, surface, &mut supported) == vk::Result::SUCCESS
                                && supported == vk::TRUE
                        }))
            })
            .map(|(_, family)| family)
    }
}

#[cfg(test)]
mod tests;
