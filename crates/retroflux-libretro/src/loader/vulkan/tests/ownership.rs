use super::{Image, Interface, Vulkan, vk};
use std::cell::Cell;

thread_local! {
    // Never fetch a queue from a fallback device that didn't request it.
    pub(super) static PRODUCER: Cell<Option<(vk::Device, Option<u32>)>> = const { Cell::new(None) };
}

pub(super) fn producer_family(
    families: &[vk::QueueFamilyProperties],
    frontend: u32,
) -> Option<u32> {
    let transfer = vk::QueueFlags::TRANSFER | vk::QueueFlags::GRAPHICS | vk::QueueFlags::COMPUTE;
    families.iter().enumerate().find_map(|(i, family)| {
        (i as u32 != frontend && family.queue_count > 0 && family.queue_flags.intersects(transfer))
            .then_some(i as u32)
    })
}

pub(super) fn round_trip(backend: &Vulkan, api: &Interface) {
    let device = &backend.active.as_ref().unwrap().context.device;
    let (negotiated, producer) = PRODUCER.take().expect("core device creation failed");
    assert_eq!(negotiated, device.handle());
    let Some(producer) = producer else {
        eprintln!("Skipping Vulkan ownership round trip: no second transfer-capable queue family");
        return;
    };
    eprintln!(
        "Vulkan ownership round trip: producer {producer}, frontend {}",
        api.family
    );
    let format = vk::Format::R8G8B8A8_UNORM;
    let layout = vk::ImageLayout::GENERAL;
    let whole = vk::ImageSubresourceRange::default()
        .aspect_mask(vk::ImageAspectFlags::COLOR)
        .level_count(vk::REMAINING_MIP_LEVELS)
        .layer_count(vk::REMAINING_ARRAY_LAYERS);
    // The view selects just one texel; ownership must still cover every subresource.
    let selected = whole
        .base_mip_level(1)
        .base_array_layer(1)
        .level_count(1)
        .layer_count(1);
    let image_info = vk::ImageCreateInfo::default()
        .image_type(vk::ImageType::TYPE_2D)
        .format(format)
        .extent(vk::Extent3D {
            width: 2,
            height: 2,
            depth: 1,
        })
        .mip_levels(2)
        .array_layers(2)
        .samples(vk::SampleCountFlags::TYPE_1)
        .flags(vk::ImageCreateFlags::MUTABLE_FORMAT)
        .sharing_mode(vk::SharingMode::EXCLUSIVE)
        .usage(
            vk::ImageUsageFlags::TRANSFER_DST
                | vk::ImageUsageFlags::TRANSFER_SRC
                | vk::ImageUsageFlags::SAMPLED,
        );
    // SAFETY: The fixture owns queue zero of the requested producer family.
    // Each submission completes before reuse or destruction of its resources.
    unsafe {
        let queue = device.get_device_queue(producer, 0);
        let allocate = |req: vk::MemoryRequirements| {
            let alloc = vk::MemoryAllocateInfo::default()
                .allocation_size(req.size)
                .memory_type_index(req.memory_type_bits.trailing_zeros());
            device.allocate_memory(&alloc, None).unwrap()
        };
        let image = device.create_image(&image_info, None).unwrap();
        let memory = allocate(device.get_image_memory_requirements(image));
        device.bind_image_memory(image, memory, 0).unwrap();
        let info = vk::ImageViewCreateInfo::default()
            .image(image)
            .format(format)
            .view_type(vk::ImageViewType::TYPE_2D)
            .subresource_range(selected);
        let view = device.create_image_view(&info, None).unwrap();
        let descriptor = Image { view, layout, info };
        let mapped = info.components(vk::ComponentMapping::default().r(vk::ComponentSwizzle::G));
        let unsupported = Image {
            view: device.create_image_view(&mapped, None).unwrap(),
            layout,
            info: mapped,
        };
        // Transfer-only families can copy but cannot clear color images.
        let upload = device
            .create_buffer(
                &vk::BufferCreateInfo::default()
                    .size(4)
                    .usage(vk::BufferUsageFlags::TRANSFER_SRC | vk::BufferUsageFlags::TRANSFER_DST),
                None,
            )
            .unwrap();
        let upload_memory = allocate(device.get_buffer_memory_requirements(upload));
        device.bind_buffer_memory(upload, upload_memory, 0).unwrap();
        let pool = device
            .create_command_pool(
                &vk::CommandPoolCreateInfo::default().queue_family_index(producer),
                None,
            )
            .unwrap();
        let commands = device
            .allocate_command_buffers(
                &vk::CommandBufferAllocateInfo::default()
                    .command_pool(pool)
                    .command_buffer_count(6),
            )
            .unwrap();
        let ready = device.create_semaphore(&Default::default(), None).unwrap();
        let reuse = device.create_semaphore(&Default::default(), None).unwrap();
        let fence = device.create_fence(&Default::default(), None).unwrap();
        let barrier = vk::ImageMemoryBarrier::default()
            .image(image)
            .subresource_range(whole)
            .old_layout(layout)
            .new_layout(layout);
        let all = vk::PipelineStageFlags::ALL_COMMANDS;
        // Upload and release, acquire and re-release without rewriting, then
        // acquire for teardown. Discard and rejection must both return ownership.
        for (step, &command) in commands.iter().enumerate() {
            device
                .begin_command_buffer(command, &Default::default())
                .unwrap();
            let sync = |image_barrier| {
                device.cmd_pipeline_barrier(
                    command,
                    all,
                    all,
                    vk::DependencyFlags::empty(),
                    &[],
                    &[],
                    &[image_barrier],
                )
            };
            if step == 0 {
                device.cmd_update_buffer(command, upload, 0, &[255, 128, 0, 255]);
                device.cmd_pipeline_barrier(
                    command,
                    all,
                    all,
                    vk::DependencyFlags::empty(),
                    &[vk::MemoryBarrier::default()
                        .src_access_mask(vk::AccessFlags::TRANSFER_WRITE)
                        .dst_access_mask(vk::AccessFlags::TRANSFER_READ)],
                    &[],
                    &[],
                );
                sync(
                    barrier
                        .old_layout(vk::ImageLayout::UNDEFINED)
                        .src_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                        .dst_queue_family_index(vk::QUEUE_FAMILY_IGNORED)
                        .dst_access_mask(vk::AccessFlags::TRANSFER_WRITE),
                );
                let region = vk::BufferImageCopy::default()
                    .image_subresource(
                        vk::ImageSubresourceLayers::default()
                            .aspect_mask(selected.aspect_mask)
                            .mip_level(selected.base_mip_level)
                            .base_array_layer(selected.base_array_layer)
                            .layer_count(1),
                    )
                    .image_extent(vk::Extent3D {
                        width: 1,
                        height: 1,
                        depth: 1,
                    });
                device.cmd_copy_buffer_to_image(command, upload, image, layout, &[region]);
            } else {
                sync(
                    barrier
                        .src_queue_family_index(api.family)
                        .dst_queue_family_index(producer)
                        .dst_access_mask(
                            vk::AccessFlags::TRANSFER_READ | vk::AccessFlags::TRANSFER_WRITE,
                        ),
                );
            }
            if step + 1 < commands.len() {
                sync(
                    barrier
                        .src_queue_family_index(producer)
                        .dst_queue_family_index(api.family)
                        .src_access_mask(vk::AccessFlags::TRANSFER_WRITE),
                );
            }
            device.end_command_buffer(command).unwrap();
            let mut submit =
                vk::SubmitInfo::default().command_buffers(std::slice::from_ref(&command));
            if step > 0 {
                submit = submit
                    .wait_semaphores(std::slice::from_ref(&reuse))
                    .wait_dst_stage_mask(std::slice::from_ref(&all));
            }
            if step + 1 < commands.len() {
                submit = submit.signal_semaphores(std::slice::from_ref(&ready));
            }
            device.queue_submit(queue, &[submit], fence).unwrap();
            if let Err(error) = device.wait_for_fences(&[fence], true, 5_000_000_000) {
                // A missing reuse signal can strand device_wait_idle in Drop.
                eprintln!("Vulkan producer submission {step} failed to retire: {error}");
                std::process::abort();
            }
            if step + 1 == commands.len() {
                break;
            }
            device.reset_fences(&[fence]).unwrap();
            let source = if step == 1 { &unsupported } else { &descriptor };
            (api.set_image)(api.handle, source, 1, &ready, producer);
            (api.set_signal_semaphore)(api.handle, reuse);
            match step {
                0 => backend.finish(1, 1, None).unwrap(),
                1 => assert_eq!(
                    backend.read(1, 1, &mut Vec::new()),
                    Err("unsupported Vulkan image component swizzle")
                ),
                2 => reject_refresh(backend, 0), // Invalid dimensions.
                #[cfg(feature = "gpu")]
                3 => reject_refresh(backend, 1), // GPU required but not connected.
                #[cfg(not(feature = "gpu"))]
                3 => reject_refresh(backend, 2), // Exceeds declared maximum.
                _ => {
                    let mut pixels = Vec::new();
                    backend.read(1, 1, &mut pixels).unwrap();
                    assert_eq!(pixels, 0xffff8000_u32.to_ne_bytes());
                }
            }
        }
        device.destroy_fence(fence, None);
        device.destroy_semaphore(reuse, None);
        device.destroy_semaphore(ready, None);
        device.destroy_command_pool(pool, None);
        device.destroy_buffer(upload, None);
        device.free_memory(upload_memory, None);
        device.destroy_image_view(unsupported.view, None);
        device.destroy_image_view(view, None);
        device.destroy_image(image, None);
        device.free_memory(memory, None);
    }
}

// A rejected callback has no subsequent CPU fallback. The core can queue
// its return acquire as soon as the void callback returns.
fn reject_refresh(backend: &Vulkan, width: u32) {
    use crate::loader::{Directories, callbacks, environment::Environment, hardware::Hardware};
    use retroflux_core::{
        AudioSink, AvInfo, AvSink, Control, Host, InputSource, StereoSample, VideoFrame, VideoSink,
    };
    use retroflux_libretro_sys::{
        RETRO_HW_CONTEXT_VULKAN, retro_hw_render_callback, retro_system_av_info,
    };

    struct Sink;
    impl VideoSink for Sink {
        fn submit_frame(&mut self, _: VideoFrame<'_>) {
            unreachable!()
        }
    }
    impl AudioSink for Sink {
        fn write_samples(&mut self, _: &[StereoSample]) -> usize {
            unreachable!()
        }
    }
    impl AvSink for Sink {
        fn configure(&mut self, _: AvInfo) -> bool {
            unreachable!()
        }
    }
    impl InputSource for Sink {
        fn poll(&mut self) {
            unreachable!()
        }
        fn state(&self, _: u32, _: Control) -> i16 {
            unreachable!()
        }
    }
    let mut host = Host {
        video: &mut Sink,
        input: &mut Sink,
        av: &mut Sink,
        audio: &mut Sink,
    };
    let mut env = Environment::new(
        Directories {
            system: ".".into(),
            save: ".".into(),
        },
        Default::default(),
    )
    .unwrap();
    let mut routed = Vulkan::new().unwrap();
    routed.active = backend.active.clone();
    // SAFETY: Plain geometry, timing, flags and nullable callbacks.
    let (mut av, mut request): (retro_system_av_info, retro_hw_render_callback) =
        unsafe { std::mem::zeroed() };
    av.geometry.max_width = 1;
    av.geometry.max_height = 1;
    env.av = Some(av);
    request.context_type = RETRO_HW_CONTEXT_VULKAN;
    env.hardware = Some(Hardware::Vulkan {
        backend: Box::new(routed),
        request,
        ready: true,
    });
    #[cfg(feature = "gpu")]
    {
        env.require_gpu = true;
    }
    let shared = &backend.active.as_ref().unwrap().shared;
    let index = shared.index();
    // SAFETY: The prepared session and the producer's source are live.
    let result = callbacks::run(&mut env, Some(&mut host), || unsafe {
        callbacks::video(std::ptr::without_provenance(usize::MAX), width, 1, 0);
    });
    assert!(matches!(result, Err(crate::CoreError::Callback(_))));
    assert_eq!(shared.index(), index);
    assert!(
        !shared.setup().has_work(),
        "rejected refresh stranded a handoff"
    );
}
