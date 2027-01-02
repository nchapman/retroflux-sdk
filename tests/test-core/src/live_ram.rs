//! Independent libretro.h fixture. The descriptor array is callback-local;
//! only the underlying bytes remain live for the entire load.
use super::{Cell, Core, RETRO_MEMORY_SYSTEM_RAM, c_char, c_void, ptr};

#[repr(C)]
struct Descriptor {
    flags: u64,
    ptr: *mut c_void,
    offset: usize,
    start: usize,
    select: usize,
    disconnect: usize,
    len: usize,
    addrspace: *const c_char,
}

#[repr(C)]
struct Map {
    descriptors: *const Descriptor,
    count: u32,
}

thread_local! {
    static RAM: [Cell<u8>; 3] = const { [Cell::new(0), Cell::new(0), Cell::new(0)] };
}

pub(super) fn data(core: &Core, id: u32) -> *mut c_void {
    let index = if id == RETRO_MEMORY_SYSTEM_RAM {
        usize::from(core.scenario == "state-live-moved" && core.frame > 0)
    } else {
        2
    };
    RAM.with(|ram| ram[index].as_ptr().cast())
}

pub(super) fn publish(core: &Core) {
    RAM.with(|ram| {
        for cell in ram {
            cell.set(0);
        }
        let descriptors = [0, 2].map(|index| Descriptor {
            flags: if index == 0 { 4 } else { 16 },
            ptr: ram[index].as_ptr().cast(),
            offset: usize::from(index == 0 && core.scenario == "state-live-offset"),
            start: index,
            select: 0,
            disconnect: 0,
            len: 1,
            addrspace: ptr::null(),
        });
        core.request(
            0x10000 | 36,
            &mut Map {
                descriptors: descriptors.as_ptr(),
                count: 2,
            },
        );
    });
}

pub(super) fn capture(frame: u32) -> u32 {
    RAM.with(|ram| frame | (u32::from(ram[0].get()) << 16) | (u32::from(ram[2].get()) << 24))
}

pub(super) fn restore(state: u32, stale: bool) -> u32 {
    RAM.with(|ram| {
        ram[0].set((state >> 16) as u8);
        ram[2].set(if stale { 0 } else { (state >> 24) as u8 });
    });
    state & 0xffff
}
