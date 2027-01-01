//! Stand in for a frontend and a driver. The first GPU has no usable queue;
//! the others offer family 1, or 2 for presentation. Only GOOD has anisotropy.
use std::cell::{Cell, RefCell};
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
unsafe extern "system" fn device_proc(
    _: vk::Device,
    name: *const c_char,
) -> vk::PFN_vkVoidFunction {
    // SAFETY: A terminated name; only erases the matching type.
    unsafe {
        let address = match std::ffi::CStr::from_ptr(name).to_bytes() {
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
        let address = match std::ffi::CStr::from_ptr(name).to_bytes() {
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
fn only_a_missing_queue_or_device_is_declined_and_a_null_gpu_is_chosen() {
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

#[test]
fn version_1_keeps_the_frontends_extensions_and_features() {
    let _guard = exclusive();
    let names = [c"VK_KHR_swapchain".as_ptr()];
    let required = vk::PhysicalDeviceFeatures::default().robust_buffer_access(true);
    for (required, robust) in [(ptr::from_ref(&required), true), (ptr::null(), false)] {
        let mut out = DeviceContext::default();
        // SAFETY: As in v2, with lists that live through the call.
        assert!(unsafe {
            V1.base.create_device.unwrap()(
                &mut out,
                vk::Instance::from_raw(5),
                vk::PhysicalDevice::from_raw(GOOD),
                vk::SurfaceKHR::null(),
                lookup,
                names.as_ptr(),
                1,
                ptr::null(),
                0,
                required,
            )
        });
        assert_eq!(MADE.take(), [(GOOD, 1, true, robust, 1)]);
        assert_eq!(enabled(out.device), VkFeatures::SAMPLER_ANISOTROPY);
    }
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
