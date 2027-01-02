//! Exercise the Vulkan loader path through device creation without loading Vulkan.
#[cfg(target_os = "macos")]
use super::InstanceWrapper;
use super::{
    Context, DeviceContext, DeviceWrapper, Entry, Negotiation, NegotiationV1, application, c_char,
    c_void, vk,
};
use ash::{
    ext::metal_objects,
    khr::{portability_enumeration, portability_subset},
};
use retroflux_core::graphics::VkRequirements;
use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::ffi::{CStr, CString};
use vk::Handle;

#[derive(Debug, PartialEq)]
enum Event {
    Instance(vk::InstanceCreateFlags, Vec<CString>),
    Candidate(vk::PhysicalDevice),
    Device(vk::PhysicalDevice, u32, Vec<CString>, bool),
    Cleanup,
    Destroy,
}

thread_local! {
    static EVENTS: RefCell<Vec<Event>> = const { RefCell::new(Vec::new()) };
    static LOADER: Cell<Option<u32>> = const { Cell::new(None) };
    static INSTANCE_API: Cell<u32> = const { Cell::new(0) };
    static GPUS: Cell<[u32; 2]> = const { Cell::new([vk::API_VERSION_1_0; 2]) };
    static RESULTS: RefCell<VecDeque<vk::Result>> = const { RefCell::new(VecDeque::new()) };
    static ANISOTROPY: Cell<bool> = const { Cell::new(true) };
}

unsafe fn names(list: *const *const c_char, count: u32) -> Vec<CString> {
    (0..count as usize)
        .map(|i| {
            // SAFETY: The caller lends count NUL-terminated names through creation.
            unsafe { CStr::from_ptr(*list.add(i)).to_owned() }
        })
        .collect()
}

unsafe fn enumerate<T: Copy>(count: *mut u32, out: *mut T, values: &[T]) {
    // SAFETY: Ash queries the count, then supplies space for that same fixed list.
    unsafe {
        if !out.is_null() {
            out.copy_from_nonoverlapping(values.as_ptr(), values.len());
        }
        count.write(values.len() as u32);
    }
}

fn extension(name: &CStr) -> vk::ExtensionProperties {
    vk::ExtensionProperties::default()
        .extension_name(name)
        .unwrap()
}

unsafe extern "system" fn instance_extensions(
    _: *const c_char,
    count: *mut u32,
    out: *mut vk::ExtensionProperties,
) -> vk::Result {
    let extensions = [
        portability_enumeration::NAME,
        ash::khr::get_physical_device_properties2::NAME,
    ]
    .map(extension);
    // SAFETY: Both passes return the same list.
    unsafe { enumerate(count, out, &extensions) };
    vk::Result::SUCCESS
}

unsafe extern "system" fn instance(
    info: *const vk::InstanceCreateInfo<'_>,
    _: *const vk::AllocationCallbacks<'_>,
    out: *mut vk::Instance,
) -> vk::Result {
    // SAFETY: Ash lends the create info and names and provides one output handle.
    unsafe {
        let info = &*info;
        let extensions = names(
            info.pp_enabled_extension_names,
            info.enabled_extension_count,
        );
        INSTANCE_API.set((*info.p_application_info).api_version);
        EVENTS.with_borrow_mut(|events| events.push(Event::Instance(info.flags, extensions)));
        out.write(vk::Instance::from_raw(11));
    }
    vk::Result::SUCCESS
}

unsafe extern "system" fn devices(
    _: vk::Instance,
    count: *mut u32,
    out: *mut vk::PhysicalDevice,
) -> vk::Result {
    let handles = [1, 2].map(vk::PhysicalDevice::from_raw);
    let n = GPUS.get().iter().take_while(|&&api| api != 0).count();
    // SAFETY: Both passes return the same list.
    unsafe { enumerate(count, out, &handles[..n]) };
    vk::Result::SUCCESS
}

unsafe extern "system" fn version(out: *mut u32) -> vk::Result {
    // SAFETY: Ash provides storage for one version.
    unsafe { out.write(LOADER.get().unwrap()) };
    vk::Result::SUCCESS
}

unsafe extern "system" fn properties(
    gpu: vk::PhysicalDevice,
    out: *mut vk::PhysicalDeviceProperties,
) {
    let api = GPUS.get()[gpu.as_raw() as usize - 1];
    // SAFETY: Ash supplies one writable properties struct.
    unsafe {
        out.write(
            vk::PhysicalDeviceProperties::default()
                .api_version(api)
                .device_type(vk::PhysicalDeviceType::CPU),
        )
    };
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
    // Only the second device has a nonempty combined queue family.
    let available = both.queue_count(u32::from(gpu.as_raw() == 2));
    // SAFETY: Both passes return the same list for this device.
    unsafe { enumerate(count, out, &[graphics, available]) };
}

unsafe extern "system" fn features(gpu: vk::PhysicalDevice, out: *mut vk::PhysicalDeviceFeatures) {
    let features = vk::PhysicalDeviceFeatures::default()
        .sampler_anisotropy(ANISOTROPY.get() && gpu.as_raw() == 2);
    // SAFETY: Ash supplies one output.
    unsafe { out.write(features) };
}

unsafe extern "system" fn device_extensions(
    _: vk::PhysicalDevice,
    _: *const c_char,
    count: *mut u32,
    out: *mut vk::ExtensionProperties,
) -> vk::Result {
    let extensions = [
        metal_objects::NAME,
        portability_subset::NAME,
        ash::khr::external_memory_fd::NAME,
        ash::khr::external_semaphore_fd::NAME,
    ]
    .map(extension);
    // SAFETY: Both passes return the same list.
    unsafe { enumerate(count, out, &extensions) };
    vk::Result::SUCCESS
}

unsafe extern "system" fn device(
    gpu: vk::PhysicalDevice,
    info: *const vk::DeviceCreateInfo<'_>,
    _: *const vk::AllocationCallbacks<'_>,
    out: *mut vk::Device,
) -> vk::Result {
    // SAFETY: The frontend requests one queue family and lends all names for this call.
    unsafe {
        let info = &*info;
        let family = (*info.p_queue_create_infos).queue_family_index;
        let extensions = names(
            info.pp_enabled_extension_names,
            info.enabled_extension_count,
        );
        let anisotropy = info
            .p_enabled_features
            .as_ref()
            .is_some_and(|features| features.sampler_anisotropy == vk::TRUE);
        EVENTS.with_borrow_mut(|events| {
            events.push(Event::Device(gpu, family, extensions, anisotropy));
        });
    }
    let result = RESULTS
        .with_borrow_mut(|r| r.pop_front())
        .unwrap_or(vk::Result::ERROR_INITIALIZATION_FAILED);
    if result == vk::Result::SUCCESS {
        // SAFETY: Ash supplies storage for one device handle.
        unsafe { out.write(vk::Device::from_raw(3)) };
    }
    result
}

unsafe extern "system" fn queue(_: vk::Device, _: u32, _: u32, out: *mut vk::Queue) {
    // SAFETY: Ash supplies one output handle.
    unsafe { out.write(vk::Queue::from_raw(4)) };
}

unsafe extern "system" fn idle(_: vk::Device) -> vk::Result {
    vk::Result::SUCCESS
}

unsafe extern "system" fn release(_: vk::Device, _: *const vk::AllocationCallbacks<'_>) {}

unsafe extern "system" fn device_proc(
    _: vk::Device,
    name: *const c_char,
) -> vk::PFN_vkVoidFunction {
    // SAFETY: Forward Ash's live name to the same static dispatch table.
    unsafe { lookup(vk::Instance::null(), name) }
}

unsafe extern "system" fn destroy(_: vk::Instance, _: *const vk::AllocationCallbacks<'_>) {
    EVENTS.with_borrow_mut(|events| events.push(Event::Destroy));
}

unsafe extern "system" fn lookup(_: vk::Instance, name: *const c_char) -> vk::PFN_vkVoidFunction {
    // SAFETY: Ash supplies a NUL-terminated name. Erase only the matching Vulkan ABI.
    unsafe {
        let address = match CStr::from_ptr(name).to_bytes() {
            b"vkEnumerateInstanceExtensionProperties" => {
                instance_extensions as vk::PFN_vkEnumerateInstanceExtensionProperties
                    as *const c_void
            }
            b"vkEnumerateInstanceVersion" if LOADER.get().is_some() => {
                version as vk::PFN_vkEnumerateInstanceVersion as *const c_void
            }
            b"vkGetPhysicalDeviceProperties" => {
                properties as vk::PFN_vkGetPhysicalDeviceProperties as *const c_void
            }
            b"vkGetDeviceProcAddr" => device_proc as vk::PFN_vkGetDeviceProcAddr as *const c_void,
            b"vkGetDeviceQueue" => queue as vk::PFN_vkGetDeviceQueue as *const c_void,
            b"vkDeviceWaitIdle" => idle as vk::PFN_vkDeviceWaitIdle as *const c_void,
            b"vkDestroyDevice" => release as vk::PFN_vkDestroyDevice as *const c_void,
            b"vkCreateInstance" => instance as vk::PFN_vkCreateInstance as *const c_void,
            b"vkEnumeratePhysicalDevices" => {
                devices as vk::PFN_vkEnumeratePhysicalDevices as *const c_void
            }
            b"vkGetPhysicalDeviceQueueFamilyProperties" => {
                families as vk::PFN_vkGetPhysicalDeviceQueueFamilyProperties as *const c_void
            }
            b"vkGetPhysicalDeviceFeatures" => {
                features as vk::PFN_vkGetPhysicalDeviceFeatures as *const c_void
            }
            b"vkEnumerateDeviceExtensionProperties" => {
                device_extensions as vk::PFN_vkEnumerateDeviceExtensionProperties as *const c_void
            }
            b"vkCreateDevice" => device as vk::PFN_vkCreateDevice as *const c_void,
            b"vkDestroyInstance" => destroy as vk::PFN_vkDestroyInstance as *const c_void,
            _ => return None,
        };
        std::mem::transmute::<*const c_void, vk::PFN_vkVoidFunction>(address)
    }
}

unsafe extern "C" fn decline(
    _: *mut DeviceContext,
    _: vk::Instance,
    gpu: vk::PhysicalDevice,
    _: vk::SurfaceKHR,
    _: vk::PFN_vkGetInstanceProcAddr,
    _: DeviceWrapper,
    _: *mut c_void,
) -> bool {
    EVENTS.with_borrow_mut(|events| events.push(Event::Candidate(gpu)));
    false
}

unsafe extern "C" fn cleanup() {
    EVENTS.with_borrow_mut(|events| events.push(Event::Cleanup));
}

fn entry() -> Entry {
    // SAFETY: Only the static fake entry points above see these handles.
    unsafe {
        Entry::from_static_fn(ash::StaticFn {
            get_instance_proc_addr: lookup,
        })
    }
}

fn hooks() -> Negotiation {
    Negotiation {
        base: NegotiationV1 {
            version: 2,
            application: Some(application),
            destroy_device: Some(cleanup),
            ..Default::default()
        },
        create_device2: Some(decline),
        ..Default::default()
    }
}

#[test]
fn declined_device_negotiation_keeps_portability_on_frontend_retry() {
    let error = Context::new(&entry(), hooks(), false)
        .err()
        .expect("device creation must fail");
    assert!(error.starts_with("creating Vulkan device:"), "{error}");
    let gpu = vk::PhysicalDevice::from_raw(2);
    #[cfg(any(target_os = "linux", target_os = "android"))]
    {
        let events = EVENTS.take();
        assert_eq!(
            events[1..],
            [
                Event::Candidate(gpu),
                Event::Candidate(vk::PhysicalDevice::null()),
                Event::Device(gpu, 1, vec![], false),
                Event::Destroy
            ]
        );
    }
    #[cfg(target_os = "macos")]
    let subset = portability_subset::NAME.to_owned();
    #[cfg(target_os = "macos")]
    assert_eq!(
        EVENTS.take(),
        [
            Event::Instance(
                vk::InstanceCreateFlags::ENUMERATE_PORTABILITY_KHR,
                vec![
                    ash::khr::get_physical_device_properties2::NAME.to_owned(),
                    portability_enumeration::NAME.to_owned()
                ]
            ),
            Event::Candidate(gpu),
            Event::Candidate(vk::PhysicalDevice::null()),
            #[cfg(feature = "gpu")]
            Event::Device(
                gpu,
                1,
                vec![subset.clone(), metal_objects::NAME.to_owned()],
                false
            ),
            Event::Device(gpu, 1, vec![subset], false),
            Event::Destroy,
        ]
    );
}

#[test]
fn our_own_device_enables_anisotropy_only_when_requested_and_available() {
    LOADER.set(Some(vk::API_VERSION_1_1));
    GPUS.set([vk::API_VERSION_1_1; 2]);
    let plain = VkRequirements::GRAPHICS_COMPUTE;
    let asked = plain.with_sampler_anisotropy();
    for (requirements, available, expected) in [
        (plain, true, false),
        (asked, false, false),
        (asked, true, true),
    ] {
        ANISOTROPY.set(available);
        let result = Context::offscreen(&entry(), requirements);
        // Tests can share a thread.
        ANISOTROPY.set(true);
        assert!(result.is_err());
        let attempts: Vec<_> = EVENTS
            .take()
            .into_iter()
            .filter_map(|event| match event {
                Event::Device(.., anisotropy) => Some(anisotropy),
                _ => None,
            })
            .collect();
        assert!(!attempts.is_empty());
        assert!(attempts.iter().all(|&enabled| enabled == expected));
    }
}

#[cfg(target_os = "macos")]
#[test]
fn null_device_after_wrapped_instance_creation_releases_core_before_instance() {
    unsafe extern "C" fn wrapped(
        _: vk::PFN_vkGetInstanceProcAddr,
        app: *const vk::ApplicationInfo<'_>,
        wrapper: InstanceWrapper,
        opaque: *mut c_void,
    ) -> vk::Instance {
        let names = [
            ash::ext::debug_utils::NAME.as_ptr(),
            portability_enumeration::NAME.as_ptr(),
        ];
        // SAFETY: Forward the synchronous callback's application and opaque pointer.
        unsafe {
            let info = vk::InstanceCreateInfo::default()
                .application_info(&*app)
                .enabled_extension_names(&names);
            wrapper(opaque, &info)
        }
    }

    unsafe extern "C" fn accept_without_device(
        _: *mut DeviceContext,
        _: vk::Instance,
        _: vk::PhysicalDevice,
        _: vk::SurfaceKHR,
        _: vk::PFN_vkGetInstanceProcAddr,
        _: DeviceWrapper,
        _: *mut c_void,
    ) -> bool {
        true
    }

    let hooks = Negotiation {
        create_instance: Some(wrapped),
        create_device2: Some(accept_without_device),
        ..hooks()
    };
    assert_eq!(
        Context::new(&entry(), hooks, false).err().as_deref(),
        Some("core supplied a null Vulkan device")
    );
    assert_eq!(
        EVENTS.take(),
        [
            Event::Instance(
                vk::InstanceCreateFlags::ENUMERATE_PORTABILITY_KHR,
                vec![
                    ash::ext::debug_utils::NAME.to_owned(),
                    portability_enumeration::NAME.to_owned(),
                    ash::khr::get_physical_device_properties2::NAME.to_owned(),
                ]
            ),
            Event::Cleanup,
            Event::Destroy,
        ]
    );
}

fn sdk(requirements: VkRequirements) -> Result<Context, String> {
    Context::offscreen(&entry(), requirements)
}

#[test]
fn sdk_requires_a_1_1_loader_before_creating_an_instance() {
    for loader in [None, Some(vk::API_VERSION_1_0)] {
        LOADER.set(loader);
        assert!(sdk(VkRequirements::GRAPHICS).err().unwrap().contains("1.1"));
        assert!(EVENTS.take().is_empty());
    }
}

#[test]
fn sdk_skips_old_devices_and_only_requires_compute_when_requested() {
    use vk::{API_VERSION_1_0 as OLD, API_VERSION_1_1 as NEW};
    LOADER.set(Some(NEW));
    for (versions, requirements, expected) in [
        ([NEW, NEW], VkRequirements::GRAPHICS, (1, 0)),
        ([OLD, NEW], VkRequirements::GRAPHICS, (2, 0)),
        ([NEW, NEW], VkRequirements::GRAPHICS_COMPUTE, (2, 1)),
    ] {
        GPUS.set(versions);
        RESULTS.set([vk::Result::SUCCESS].into());
        let context = sdk(requirements).unwrap();
        assert_eq!(INSTANCE_API.get(), NEW);
        assert_eq!((context.gpu.as_raw(), context.family), expected);
    }
    GPUS.set([OLD, OLD]);
    EVENTS.take();
    assert!(sdk(VkRequirements::GRAPHICS).is_err());
    assert!(
        !EVENTS
            .take()
            .iter()
            .any(|event| matches!(event, Event::Device(..)))
    );
}

#[cfg(feature = "vulkan")]
#[test]
fn sdk_retries_only_rejected_optional_grants_on_the_same_queue() {
    LOADER.set(Some(vk::API_VERSION_1_1));
    GPUS.set([vk::API_VERSION_1_1; 2]);
    let asked = VkRequirements::GRAPHICS_COMPUTE.with_sampler_anisotropy();
    RESULTS.set([vk::Result::ERROR_FEATURE_NOT_PRESENT, vk::Result::SUCCESS].into());
    let context = sdk(asked).unwrap();
    assert!(context.features.is_empty());
    drop(context);
    let events = EVENTS.take();
    let [
        Event::Instance(..),
        Event::Device(gpu, 1, names, true),
        Event::Device(retry, 1, retry_names, false),
        Event::Destroy,
    ] = &events[..]
    else {
        panic!("{events:?}")
    };
    assert_eq!(gpu, retry);
    assert_eq!(names, retry_names);
    RESULTS.set([vk::Result::ERROR_FEATURE_NOT_PRESENT; 3].into());
    assert!(sdk(asked).is_err());
    assert_eq!(RESULTS.take().len(), 1);
    ANISOTROPY.set(false);
    RESULTS.set([vk::Result::ERROR_FEATURE_NOT_PRESENT, vk::Result::SUCCESS].into());
    assert!(sdk(asked).is_err());
    assert_eq!(RESULTS.take().len(), 1);
    ANISOTROPY.set(true);
    for error in [
        vk::Result::ERROR_DEVICE_LOST,
        vk::Result::ERROR_OUT_OF_HOST_MEMORY,
        vk::Result::ERROR_OUT_OF_DEVICE_MEMORY,
    ] {
        RESULTS.set([error, vk::Result::SUCCESS].into());
        assert!(sdk(asked).is_err());
        assert_eq!(RESULTS.take().len(), 1);
    }
}

#[test]
fn import_probe_requires_a_combined_queue_but_accepts_legacy_software_when_allowed() {
    use super::{LazyLock, Vulkan};
    static STUB: LazyLock<Entry> = LazyLock::new(entry);
    let backend = || Vulkan {
        reject_software: false,
        entry: &STUB,
        #[cfg(gpu_output)]
        output: RefCell::default(),
        #[cfg(all(target_os = "linux", feature = "gpu"))]
        window: None,
        active: None,
    };
    for devices in [[0, 0], [vk::API_VERSION_1_0, 0]] {
        GPUS.set(devices);
        assert!(backend().check_driver(false).is_err());
    }
    GPUS.set([vk::API_VERSION_1_0; 2]);
    assert!(backend().check_driver(true).is_err());
    backend().check_driver(false).unwrap();
    assert_eq!(INSTANCE_API.get(), vk::API_VERSION_1_0);
    assert!(
        EVENTS
            .take()
            .iter()
            .all(|event| matches!(event, Event::Instance(..) | Event::Destroy))
    );
}

#[cfg(all(gpu_output, feature = "vulkan"))]
#[test]
fn sdk_feature_retry_does_not_reintroduce_failed_sharing_extensions() {
    LOADER.set(Some(vk::API_VERSION_1_1));
    GPUS.set([vk::API_VERSION_1_1; 2]);
    RESULTS.set(
        [
            vk::Result::ERROR_EXTENSION_NOT_PRESENT,
            vk::Result::ERROR_FEATURE_NOT_PRESENT,
            vk::Result::SUCCESS,
        ]
        .into(),
    );
    let context = sdk(VkRequirements::GRAPHICS_COMPUTE.with_sampler_anisotropy()).unwrap();
    assert!(context.features.is_empty());
    drop(context);
    let events = EVENTS.take();
    let [
        Event::Instance(..),
        Event::Device(_, 1, sharing, true),
        Event::Device(_, 1, fallback, true),
        Event::Device(_, 1, baseline, false),
        Event::Destroy,
    ] = &events[..]
    else {
        panic!("{events:?}")
    };
    assert_ne!(sharing, fallback);
    assert_eq!(fallback, baseline);
    #[cfg(target_os = "macos")]
    assert_eq!(baseline, &[portability_subset::NAME.to_owned()]);
    #[cfg(target_os = "linux")]
    assert!(baseline.is_empty());
}
