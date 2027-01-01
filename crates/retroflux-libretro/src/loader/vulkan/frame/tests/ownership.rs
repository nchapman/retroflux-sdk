use super::*;
use ash::vk::Handle;
use std::ptr;

fn register(shared: &Shared, family: u32, wait: bool) {
    let handle = ptr::from_ref(shared).cast_mut().cast();
    let image = Image {
        view: vk::ImageView::from_raw(3),
        layout: vk::ImageLayout::GENERAL,
        info: vk::ImageViewCreateInfo::default()
            .image(vk::Image::from_raw(4))
            .format(vk::Format::R8G8B8A8_UNORM)
            .subresource_range(
                vk::ImageSubresourceRange::default()
                    .aspect_mask(vk::ImageAspectFlags::COLOR)
                    .level_count(1)
                    .layer_count(1),
            ),
    };
    // SAFETY: Synchronous callback copies these handles. No driver is called.
    unsafe {
        set_image(
            handle,
            &image,
            u32::from(wait),
            &vk::Semaphore::from_raw(5),
            family,
        );
        set_signal_semaphore(handle, vk::Semaphore::from_raw(6));
    }
}

#[test]
fn foreign_images_require_fresh_core_waits_not_frontend_work() {
    for (family, wait, commands) in [
        (1, false, false),
        (1, true, true),
        (2, true, false),
        (vk::QUEUE_FAMILY_EXTERNAL, true, false),
        (vk::QUEUE_FAMILY_FOREIGN_EXT, true, false),
    ] {
        let shared = Shared::new(0, 2);
        register(&shared, family, wait);
        if commands {
            shared.setup().commands.push(vk::CommandBuffer::from_raw(7));
        }
        assert!(shared.refresh(false, |_| Ok(())).is_err());
        assert_eq!(shared.index(), 0);
        register(&shared, 0, false);
        shared
            .refresh(false, |frame| {
                assert!(frame.handoff.is_none());
                assert!(frame.commands.is_empty() && frame.waits.is_empty());
                Ok(())
            })
            .unwrap();
    }
}

#[test]
fn transferred_images_survive_setup_retry_but_not_release_or_duplicate() {
    for repeat in [false, true] {
        let shared = Shared::new(0, 2);
        register(&shared, 1, true);
        assert_eq!(
            shared.refresh_checked::<()>(false, |_| Err("retry on CPU"), |_| unreachable!()),
            Err("retry on CPU")
        );
        shared
            .refresh(repeat, |frame| {
                assert_eq!(frame.signal.as_raw(), 6);
                assert_eq!(frame.waits.is_empty(), repeat);
                if repeat {
                    assert!(frame.handoff.is_none());
                    assert!(frame.source.is_none());
                } else {
                    frame.source.unwrap().validate_image(0)?;
                    let [acquire, release] = frame.handoff.unwrap().barriers();
                    assert_eq!(
                        (
                            acquire.src_queue_family_index,
                            acquire.dst_queue_family_index
                        ),
                        (1, 0)
                    );
                    assert_eq!(
                        (
                            release.src_queue_family_index,
                            release.dst_queue_family_index
                        ),
                        (0, 1)
                    );
                    for barrier in [acquire, release] {
                        assert_eq!(barrier.image.as_raw(), 4);
                        assert_eq!(barrier.old_layout, vk::ImageLayout::GENERAL);
                        assert_eq!(barrier.new_layout, vk::ImageLayout::GENERAL);
                        assert_eq!(
                            barrier.subresource_range.level_count,
                            vk::REMAINING_MIP_LEVELS
                        );
                        assert_eq!(
                            barrier.subresource_range.layer_count,
                            vk::REMAINING_ARRAY_LAYERS
                        );
                    }
                    assert_eq!(frame.waits, [vk::Semaphore::from_raw(5)]);
                }
                Ok(())
            })
            .unwrap();
        shared
            .refresh(false, |frame| {
                assert!(frame.source.is_none());
                assert!(!frame.has_work());
                Ok(())
            })
            .unwrap();
    }
}
