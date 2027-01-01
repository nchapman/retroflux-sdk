//! Read the negotiation interface of a core. The declarations are shared with
//! the exporter, see `retroflux_libretro_sys::vulkan`.

use std::ffi::c_void;

pub(in crate::loader) use retroflux_libretro_sys::vulkan::Negotiation;
pub(super) use retroflux_libretro_sys::vulkan::{
    DestroyDevice, DeviceContext, Image, Interface, NegotiationV1, VULKAN,
};
#[cfg(test)]
pub(super) use retroflux_libretro_sys::vulkan::{DeviceWrapper, InstanceWrapper};

pub(in crate::loader) unsafe fn read_negotiation(data: *mut c_void) -> Option<Negotiation> {
    if data.is_null() {
        return None;
    }
    // SAFETY: SET supplies at least the two common u32s (which may have
    // weaker alignment than our pointers). V1 ends after destroy_device;
    // newer versions retain the v2 prefix.
    unsafe {
        match data.cast::<[u32; 2]>().read() {
            [VULKAN, 1] => Some(Negotiation {
                base: data.cast::<NegotiationV1>().read(),
                ..Negotiation::default()
            }),
            [VULKAN, version] if version >= 2 => Some(data.cast::<Negotiation>().read()),
            _ => None,
        }
    }
}
