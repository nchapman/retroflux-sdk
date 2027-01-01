//! Stand in for a frontend and a driver. The first GPU has no usable queue;
//! the others offer family 1, or 2 for presentation. Only GOOD has anisotropy.
use std::cell::{Cell, RefCell};
use std::ffi::CStr;
use std::sync::{Mutex, MutexGuard};

use super::*;

mod renderer;

const BAD: u64 = 1;
const GOOD: u64 = 2;
const FALLBACK: u64 = 3;
const DEVICE: u64 = 7;

/// GPU, family, samplerAnisotropy, robustBufferAccess, extension count
type Made = (u64, u32, bool, bool, u32);

thread_local! {
    static OLD: Cell<u64> = const { Cell::new(0) };
    static MISSING: Cell<&'static [u8]> = const { Cell::new(b"") };
    static DESTROYED: Cell<u64> = const { Cell::new(0) };
    static PORTABLE: Cell<bool> = const { Cell::new(false) };
    static ERROR: Cell<Option<vk::Result>> = const { Cell::new(None) };
    static GRANTED: Cell<vk::PhysicalDeviceFeatures> = Cell::default();
    static REJECT: Cell<Option<u64>> = const { Cell::new(None) };
    static MADE: RefCell<Vec<Made>> = const { RefCell::new(Vec::new()) };
    static SUPPORT: Cell<Option<u32>> = const { Cell::new(None) };
    static TABLE: Cell<*const Negotiation> = const { Cell::new(ptr::null()) };
}

// The record of the device is process-wide, as in a frontend.
fn exclusive() -> MutexGuard<'static, ()> {
    static LOCK: Mutex<()> = Mutex::new(());
    let guard = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    SUPPORT.set(Some(2));
    offer(
        environment,
        VkRequirements::GRAPHICS.with_sampler_anisotropy(),
    );
    // Tests can share a thread.
    OLD.set(0);
    MISSING.set(b"");
    DESTROYED.set(0);
    PORTABLE.set(false);
    ERROR.set(None);
    REJECT.set(None);
    MADE.take();
    guard
}

unsafe extern "system" fn gpus(
    _: vk::Instance,
    count: *mut u32,
    out: *mut vk::PhysicalDevice,
) -> vk::Result {
    // SAFETY: Ash asks for the count, then for that many handles.
    unsafe {
        if !out.is_null() {
            out.write(vk::PhysicalDevice::from_raw(BAD));
            out.add(1).write(vk::PhysicalDevice::from_raw(GOOD));
            out.add(2).write(vk::PhysicalDevice::from_raw(FALLBACK));
        }
        count.write(3);
    }
    vk::Result::SUCCESS
}
unsafe extern "system" fn families(
    gpu: vk::PhysicalDevice,
    count: *mut u32,
    out: *mut vk::QueueFamilyProperties,
) {
    let graphics = vk::QueueFamilyProperties::default()
        .queue_count(1)
        .queue_flags(vk::QueueFlags::GRAPHICS);
    let both = graphics.queue_flags(vk::QueueFlags::GRAPHICS | vk::QueueFlags::COMPUTE);
    let list = if gpu.as_raw() != BAD {
        [graphics, both, both]
    } else {
        [graphics; 3]
    };
    // SAFETY: As above.
    unsafe {
        if !out.is_null() {
            out.copy_from_nonoverlapping(list.as_ptr(), list.len());
        }
        count.write(3);
    }
}
unsafe extern "system" fn properties(
    gpu: vk::PhysicalDevice,
    out: *mut vk::PhysicalDeviceProperties,
) {
    let version = if OLD.get() == gpu.as_raw() {
        vk::API_VERSION_1_0
    } else {
        vk::API_VERSION_1_1
    };
    // SAFETY: Ash supplies one output.
    unsafe { out.write(vk::PhysicalDeviceProperties::default().api_version(version)) };
}
unsafe extern "system" fn extensions(
    _: vk::PhysicalDevice,
    _: *const c_char,
    count: *mut u32,
    out: *mut vk::ExtensionProperties,
) -> vk::Result {
    // SAFETY: Ash asks for the count and then the reported list.
    unsafe {
        count.write(PORTABLE.get().into());
        if PORTABLE.get() && !out.is_null() {
            out.write(
                vk::ExtensionProperties::default()
                    .extension_name(c"VK_KHR_portability_subset")
                    .unwrap(),
            );
        }
    }
    vk::Result::SUCCESS
}
extern "system" fn destroy(device: vk::Device, _: *const vk::AllocationCallbacks<'_>) {
    DESTROYED.set(device.as_raw());
}
unsafe extern "system" fn features(gpu: vk::PhysicalDevice, out: *mut vk::PhysicalDeviceFeatures) {
    // SAFETY: Ash supplies one output. Report a feature that nobody asked for too.
    unsafe {
        out.write(
            vk::PhysicalDeviceFeatures::default()
                .robust_buffer_access(true)
                .sampler_anisotropy(gpu.as_raw() == GOOD)
                .fragment_stores_and_atomics(true)
                .shader_int64(gpu.as_raw() == GOOD)
                .geometry_shader(true),
        );
    }
}
unsafe extern "system" fn presents(
    _: vk::PhysicalDevice,
    family: u32,
    _: vk::SurfaceKHR,
    out: *mut vk::Bool32,
) -> vk::Result {
    // SAFETY: The caller supplies one output.
    unsafe { out.write((family == 2).into()) };
    vk::Result::SUCCESS
}
unsafe extern "system" fn make(
    gpu: vk::PhysicalDevice,
    info: *const vk::DeviceCreateInfo<'_>,
    _: *const vk::AllocationCallbacks<'_>,
    out: *mut vk::Device,
) -> vk::Result {
    // SAFETY: The exporter lends complete creation inputs.
    unsafe {
        let info = &*info;
        let features = &*info.p_enabled_features;
        GRANTED.set(*features);
        assert_eq!(features.geometry_shader, vk::FALSE);
        MADE.with_borrow_mut(|made| {
            made.push((
                gpu.as_raw(),
                (*info.p_queue_create_infos).queue_family_index,
                features.sampler_anisotropy == vk::TRUE,
                features.robust_buffer_access == vk::TRUE,
                info.enabled_extension_count,
            ));
        });
        if info.enabled_extension_count > 0 {
            assert_eq!(
                CStr::from_ptr(*info.pp_enabled_extension_names),
                c"VK_KHR_swapchain"
            );
            if info.enabled_extension_count == 2 {
                assert_eq!(
                    CStr::from_ptr(*info.pp_enabled_extension_names.add(1)),
                    c"VK_KHR_portability_subset"
                );
            }
        }
        if let Some(error) = ERROR.get()
            && (error != vk::Result::ERROR_FEATURE_NOT_PRESENT
                || features.sampler_anisotropy == vk::TRUE)
        {
            return error;
        }
        if REJECT.get() == Some(gpu.as_raw()) {
            return vk::Result::ERROR_INITIALIZATION_FAILED;
        }
        out.write(vk::Device::from_raw(DEVICE));
    }
    vk::Result::SUCCESS
}
unsafe extern "system" fn queue(_: vk::Device, family: u32, index: u32, out: *mut vk::Queue) {
    // SAFETY: Ash supplies one output.
    unsafe { out.write(vk::Queue::from_raw(u64::from(100 + family * 10 + index))) };
}
// Reset checks these addresses, but the probe never records a frame.
const INSTANCE_FRAME_COMMANDS: &[&CStr] = &[
    c"vkGetPhysicalDeviceImageFormatProperties",
    c"vkGetPhysicalDeviceMemoryProperties",
];
const DEVICE_FRAME_COMMANDS: &[&CStr] = &[
    c"vkCreateImage",
    c"vkGetImageMemoryRequirements",
    c"vkAllocateMemory",
    c"vkBindImageMemory",
    c"vkCreateImageView",
    c"vkCreateCommandPool",
    c"vkAllocateCommandBuffers",
    c"vkResetCommandPool",
    c"vkBeginCommandBuffer",
    c"vkCmdPipelineBarrier",
    c"vkEndCommandBuffer",
    c"vkDestroyCommandPool",
    c"vkDestroyImageView",
    c"vkDestroyImage",
    c"vkFreeMemory",
];
extern "system" fn frame_only() {
    unreachable!()
}

unsafe extern "system" fn device_proc(
    _: vk::Device,
    name: *const c_char,
) -> vk::PFN_vkVoidFunction {
    // SAFETY: A terminated name; only erases the matching type.
    unsafe {
        let name = CStr::from_ptr(name).to_bytes();
        if MISSING.get() == name {
            return None;
        }
        if DEVICE_FRAME_COMMANDS
            .iter()
            .any(|cmd| cmd.to_bytes() == name)
        {
            return Some(frame_only);
        }
        let address = match name {
            b"vkGetDeviceQueue" => queue as vk::PFN_vkGetDeviceQueue as *const c_void,
            b"vkQueueSubmit" => renderer::submit as vk::PFN_vkQueueSubmit as *const c_void,
            b"vkQueueWaitIdle" => renderer::idle as vk::PFN_vkQueueWaitIdle as *const c_void,
            _ => return None,
        };
        std::mem::transmute::<*const c_void, vk::PFN_vkVoidFunction>(address)
    }
}
unsafe extern "system" fn lookup(_: vk::Instance, name: *const c_char) -> vk::PFN_vkVoidFunction {
    // SAFETY: A terminated name; only erases the matching types.
    unsafe {
        let name = CStr::from_ptr(name).to_bytes();
        if MISSING.get() == name {
            return None;
        }
        if INSTANCE_FRAME_COMMANDS
            .iter()
            .any(|cmd| cmd.to_bytes() == name)
        {
            return Some(frame_only);
        }
        let address = match name {
            b"vkGetPhysicalDeviceProperties" => {
                properties as vk::PFN_vkGetPhysicalDeviceProperties as *const c_void
            }
            b"vkEnumerateDeviceExtensionProperties" => {
                extensions as vk::PFN_vkEnumerateDeviceExtensionProperties as *const c_void
            }
            b"vkDestroyDevice" => destroy as vk::PFN_vkDestroyDevice as *const c_void,
            b"vkEnumeratePhysicalDevices" => {
                gpus as vk::PFN_vkEnumeratePhysicalDevices as *const c_void
            }
            b"vkGetPhysicalDeviceQueueFamilyProperties" => {
                families as vk::PFN_vkGetPhysicalDeviceQueueFamilyProperties as *const c_void
            }
            b"vkGetPhysicalDeviceFormatProperties" => {
                renderer::format as vk::PFN_vkGetPhysicalDeviceFormatProperties as *const c_void
            }
            b"vkGetPhysicalDeviceFeatures" => {
                features as vk::PFN_vkGetPhysicalDeviceFeatures as *const c_void
            }
            b"vkGetPhysicalDeviceSurfaceSupportKHR" => {
                presents as vk::PFN_vkGetPhysicalDeviceSurfaceSupportKHR as *const c_void
            }
            b"vkCreateDevice" => make as vk::PFN_vkCreateDevice as *const c_void,
            b"vkGetDeviceProcAddr" => device_proc as vk::PFN_vkGetDeviceProcAddr as *const c_void,
            _ => return None,
        };
        std::mem::transmute::<*const c_void, vk::PFN_vkVoidFunction>(address)
    }
}
unsafe extern "C" fn wrapper(
    gpu: vk::PhysicalDevice,
    opaque: *mut c_void,
    info: *const vk::DeviceCreateInfo<'_>,
) -> vk::Device {
    assert_eq!(opaque.addr(), 99);
    let mut device = vk::Device::null();
    // SAFETY: Forwards the lent inputs to the driver above.
    let _ = unsafe { make(gpu, info, ptr::null(), &mut device) };
    device
}

fn v2(gpu: u64, surface: u64) -> Option<DeviceContext> {
    let mut out = DeviceContext::default();
    // SAFETY: Only the typed functions above see the fake handles.
    unsafe {
        V2.create_device2.unwrap()(
            &mut out,
            vk::Instance::from_raw(5),
            vk::PhysicalDevice::from_raw(gpu),
            vk::SurfaceKHR::from_raw(surface),
            lookup,
            wrapper,
            ptr::without_provenance_mut(99),
        )
    }
    .then_some(out)
}

#[test]
fn the_frontends_gpu_gets_anisotropy_on_one_queue_for_everything() {
    let _guard = exclusive();
    let out = v2(GOOD, 0).unwrap();
    assert_eq!(MADE.take(), [(GOOD, 1, true, false, 0)]);
    assert_eq!((out.family, out.presentation_family), (1, 1));
    assert_eq!(out.queue.as_raw(), 110);
    assert_eq!(out.presentation_queue, out.queue);
    assert_eq!(enabled(out.device), VkFeatures::SAMPLER_ANISOTROPY);
    assert!(enabled(vk::Device::from_raw(8)).is_empty());
    assert!(enabled(vk::Device::null()).is_empty());

    // SAFETY: No arguments, only drops the record.
    unsafe { V2.base.destroy_device.unwrap()() };
    // A later device can reuse the handle.
    assert!(enabled(out.device).is_empty());

    assert_eq!(v2(GOOD, 3).unwrap().family, 2);
}

#[test]
fn a_batch_survives_recreation_but_each_device_gets_only_its_supported_subset() {
    let _guard = exclusive();
    let request = VkRequirements::GRAPHICS
        .with_features(VkFeatures::FRAGMENT_STORES_AND_ATOMICS)
        .with_features(VkFeatures::SHADER_INT64);
    offer(environment, request);
    let first = v2(GOOD, 0).unwrap();
    assert_eq!(enabled(first.device), request.features);
    assert_eq!(GRANTED.get().shader_int64, vk::TRUE);
    assert_eq!(GRANTED.get().fragment_stores_and_atomics, vk::TRUE);
    assert_eq!(GRANTED.get().sampler_anisotropy, vk::FALSE);

    // SAFETY: Drops the record, not the request for the current load.
    unsafe { V2.base.destroy_device.unwrap()() };
    let next = v2(FALLBACK, 0).unwrap();
    assert_eq!(
        enabled(next.device),
        VkFeatures::FRAGMENT_STORES_AND_ATOMICS
    );
    assert_eq!(GRANTED.get().shader_int64, vk::FALSE);
    assert_eq!(GRANTED.get().fragment_stores_and_atomics, vk::TRUE);

    // A fresh offer must not inherit the last device's grants.
    offer(environment, VkRequirements::GRAPHICS);
    assert!(enabled(next.device).is_empty());
}

#[test]
fn a_gpu_without_the_feature_is_still_used() {
    let _guard = exclusive();
    let out = v2(FALLBACK, 0).unwrap();
    assert_eq!(MADE.take(), [(FALLBACK, 1, false, false, 0)]);
    assert!(enabled(out.device).is_empty());
}

#[test]
fn null_gpu_skips_a_missing_queue_and_failed_creation_clears_grants() {
    let _guard = exclusive();
    assert!(v2(BAD, 0).is_none());
    assert!(MADE.take().is_empty());
    assert_eq!(v2(0, 0).unwrap().gpu.as_raw(), GOOD);
    REJECT.set(Some(GOOD));
    assert!(v2(GOOD, 0).is_none());
    assert!(enabled(vk::Device::from_raw(DEVICE)).is_empty());
}

#[test]
fn only_a_null_gpu_allows_retrying_creation_on_another_device() {
    let _guard = exclusive();
    REJECT.set(Some(GOOD));
    assert!(v2(GOOD, 3).is_none());
    assert_eq!(MADE.take(), [(GOOD, 2, true, false, 0)]);

    let out = v2(0, 3).unwrap();
    assert_eq!(out.gpu.as_raw(), FALLBACK);
    assert_eq!(
        MADE.take(),
        [(GOOD, 2, true, false, 0), (FALLBACK, 2, false, false, 0)]
    );
    assert!(enabled(out.device).is_empty());
}

fn v1(
    names: &[*const c_char],
    required: *const vk::PhysicalDeviceFeatures,
) -> Option<DeviceContext> {
    let mut out = DeviceContext::default();
    // SAFETY: As in v2, with lists that live through the call.
    unsafe {
        V1.base.create_device.unwrap()(
            &mut out,
            vk::Instance::from_raw(5),
            vk::PhysicalDevice::from_raw(GOOD),
            vk::SurfaceKHR::null(),
            lookup,
            names.as_ptr(),
            names.len() as u32,
            ptr::null(),
            0,
            required,
        )
    }
    .then_some(out)
}

#[test]
fn version_1_declines_invalid_extension_lists_before_creation() {
    let _guard = exclusive();
    assert!(v1(&[ptr::null()], ptr::null()).is_none());
    let oversized = vec![c"VK_KHR_swapchain".as_ptr(); 4097];
    assert!(v1(&oversized, ptr::null()).is_none());
    assert!(MADE.take().is_empty());
}

#[test]
fn version_1_keeps_the_frontends_extensions_and_features() {
    let _guard = exclusive();
    let names = [c"VK_KHR_swapchain".as_ptr()];
    let required = vk::PhysicalDeviceFeatures::default().robust_buffer_access(true);
    for (required, robust) in [(ptr::from_ref(&required), true), (ptr::null(), false)] {
        let out = v1(&names, required).unwrap();
        assert_eq!(MADE.take(), [(GOOD, 1, true, robust, 1)]);
        assert_eq!(enabled(out.device), VkFeatures::SAMPLER_ANISOTROPY);
    }
}

#[test]
fn skip_legacy_devices_without_replacing_an_explicit_gpu() {
    let _guard = exclusive();
    OLD.set(GOOD);
    assert!(v2(GOOD, 0).is_none());
    assert!(v1(&[], ptr::null()).is_none());
    assert_eq!(v2(0, 0).unwrap().gpu.as_raw(), FALLBACK);
    assert_eq!(MADE.take(), [(FALLBACK, 1, false, false, 0)]);
}

#[test]
fn all_candidates_rejected_clears_grants() {
    let _guard = exclusive();
    let first = v2(GOOD, 0).unwrap();
    MADE.take();
    ERROR.set(Some(vk::Result::ERROR_DEVICE_LOST));
    assert!(v2(0, 0).is_none());
    assert_eq!(
        MADE.take(),
        [(GOOD, 1, true, false, 0), (FALLBACK, 1, false, false, 0)]
    );
    assert!(enabled(first.device).is_empty());
}

#[test]
fn retry_only_if_v1_can_drop_optional_flags_and_preserve_mandatory_inputs() {
    let _guard = exclusive();
    let names = [
        c"VK_KHR_swapchain".as_ptr(),
        c"VK_KHR_portability_subset".as_ptr(),
    ];
    PORTABLE.set(true);
    offer(
        environment,
        VkRequirements::GRAPHICS
            .with_sampler_anisotropy()
            .with_features(VkFeatures::ROBUST_BUFFER_ACCESS),
    );
    let required = vk::PhysicalDeviceFeatures::default().robust_buffer_access(true);
    ERROR.set(Some(vk::Result::ERROR_FEATURE_NOT_PRESENT));
    for extensions in [&names[..1], &names[..]] {
        let out = v1(extensions, &required).unwrap();
        assert_eq!(
            MADE.take(),
            [(GOOD, 1, true, true, 2), (GOOD, 1, false, true, 2)]
        );
        assert_eq!(enabled(out.device), VkFeatures::ROBUST_BUFFER_ACCESS);
    }
    REJECT.set(Some(GOOD));
    assert!(v1(&names, &required).is_none());
    assert_eq!(
        MADE.take(),
        [(GOOD, 1, true, true, 2), (GOOD, 1, false, true, 2)]
    );
    assert!(enabled(vk::Device::from_raw(DEVICE)).is_empty());
    REJECT.set(None);
    for error in [
        vk::Result::ERROR_FEATURE_NOT_PRESENT,
        vk::Result::ERROR_OUT_OF_HOST_MEMORY,
        vk::Result::ERROR_OUT_OF_DEVICE_MEMORY,
        vk::Result::ERROR_DEVICE_LOST,
    ] {
        ERROR.set(Some(error));
        let required = required.sampler_anisotropy(error == vk::Result::ERROR_FEATURE_NOT_PRESENT);
        assert!(v1(&names, &required).is_none());
        assert_eq!(MADE.take(), [(GOOD, 1, true, true, 2)]);
    }
    // The wrapper owns extensions and hides the error code.
    assert!(v2(GOOD, 0).is_none());
    assert_eq!(MADE.take(), [(GOOD, 1, true, true, 0)]);
}

#[test]
fn incomplete_negotiation_dispatch_never_publishes_a_device() {
    let _guard = exclusive();
    let first = v2(GOOD, 0).unwrap();
    MADE.take();
    for name in [
        c"vkDestroyDevice",
        c"vkGetDeviceProcAddr",
        c"vkGetPhysicalDeviceProperties",
        c"vkGetPhysicalDeviceFeatures",
        c"vkGetPhysicalDeviceQueueFamilyProperties",
        c"vkGetPhysicalDeviceSurfaceSupportKHR",
        c"vkEnumeratePhysicalDevices",
    ] {
        MISSING.set(name.to_bytes());
        assert!(v2(0, 1).is_none(), "{name:?}");
        assert!(enabled(first.device).is_empty());
    }
    for name in [c"vkCreateDevice", c"vkEnumerateDeviceExtensionProperties"] {
        MISSING.set(name.to_bytes());
        assert!(v1(&[], ptr::null()).is_none());
    }
    assert!(MADE.take().is_empty());
    MISSING.set(b"vkGetDeviceQueue");
    assert!(v2(GOOD, 0).is_none());
    assert_eq!(DESTROYED.get(), DEVICE);
    assert!(enabled(first.device).is_empty());
    MISSING.set(b"vkCreateDevice");
    assert!(v2(GOOD, 0).is_some());
}

unsafe extern "C" fn environment(command: u32, data: *mut c_void) -> bool {
    match command {
        sys::RETRO_ENVIRONMENT_GET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE_SUPPORT => {
            let Some(version) = SUPPORT.get() else {
                return false;
            };
            // SAFETY: The query lends the two-u32 header.
            unsafe {
                assert_eq!(data.cast::<u32>().read(), VULKAN);
                data.cast::<u32>().add(1).write(version);
            }
        }
        sys::RETRO_ENVIRONMENT_SET_HW_RENDER_CONTEXT_NEGOTIATION_INTERFACE => {
            TABLE.set(data.cast_const().cast());
        }
        _ => panic!("unexpected command {command}"),
    }
    true
}

#[test]
fn offer_the_highest_version_that_the_frontend_takes_and_only_on_request() {
    let _guard = exclusive();
    let asked = VkRequirements::GRAPHICS.with_sampler_anisotropy();
    for (requirements, support, version) in [
        (VkRequirements::GRAPHICS, Some(2), None),
        (asked, Some(0), None),
        (asked, None, Some(1)),
        (asked, Some(1), Some(1)),
        (asked, Some(2), Some(2)),
        (asked, Some(3), Some(2)),
    ] {
        SUPPORT.set(support);
        TABLE.set(ptr::null());
        offer(environment, requirements);
        // SAFETY: Either null or one of our static tables.
        let table = unsafe { TABLE.get().as_ref() };
        assert_eq!(table.map(|table| table.base.version), version);
        if let Some(table) = table {
            // SAFETY: Returns our static description.
            let application = unsafe { &*table.base.application.unwrap()() };
            assert_eq!(application.api_version, vk::API_VERSION_1_1);
        }
    }
}
