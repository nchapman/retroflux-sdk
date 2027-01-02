//! A fixed ABI size doesn't identify the encoding. In particular, ordinary
//! disk saves must never supply the persistence suffix for a rollback restore.
use crate::{Emulator, NativeSession, StateContext};
use retroflux_core::MAX_STATE_BYTES;

const MAGIC: &[u8] = b"RFXSTATE";
const VERSION: u8 = 1;

/// Fixed-size export envelope shared by the ABI bridge and native parity tests.
/// Construct from the matching native load, not from untrusted state headers.
#[derive(Default)]
pub struct ExportStateFormat {
    capacity: usize,
    machine: usize,
    // Empty for ordinary-only cores, which retain their original wire format.
    layout: Vec<u8>,
}

impl ExportStateFormat {
    pub fn new<E: Emulator>(session: &NativeSession<E>) -> Self {
        let machine = session.state_bytes();
        let mut format = Self {
            capacity: machine,
            machine,
            layout: Vec::new(),
        };
        let complete = session.checkpoint_capacity();
        if complete == 0 {
            return format;
        }

        // Compare the entire layout on restore, including equal-size regions
        // with different IDs or boundaries. The SDK bounds all sizes to 256 MiB.
        let mut layout = MAGIC.to_vec();
        layout.push(VERSION);
        for size in [machine, session.battery().len(), session.rtc().len()] {
            layout.extend_from_slice(&(size as u32).to_be_bytes());
        }
        for (id, bytes) in session.subsystem_memory() {
            layout.extend_from_slice(&id.to_be_bytes());
            layout.extend_from_slice(&(bytes.len() as u32).to_be_bytes());
        }
        let capacity = layout.len() + 1 + complete;
        if capacity <= MAX_STATE_BYTES {
            format.layout = layout;
            format.capacity = capacity;
        }
        format
    }

    /// Byte count returned by the export, including any header and storage reservation.
    pub fn capacity(&self) -> usize {
        self.capacity
    }

    /// Whether the format can distinguish temporary snapshots from disk states.
    pub fn temporary(&self) -> bool {
        !self.layout.is_empty()
    }

    /// Check the complete layout, Normal tag and zero padding of a current
    /// export capture. Legacy raw states are accepted only by the restore path.
    pub fn normal_machine<'a>(&self, bytes: &'a [u8]) -> Option<&'a [u8]> {
        if bytes.len() != self.capacity {
            return None;
        }
        let payload = self.input(StateContext::Normal, bytes)?;
        let (machine, padding) = payload.split_at(self.machine);
        padding.iter().all(|&byte| byte == 0).then_some(machine)
    }

    /// Write the matching header and return the payload area in a zeroed
    /// buffer. Use only the first `session.state_bytes_for(context)` bytes.
    pub fn output<'a>(&self, context: StateContext, bytes: &'a mut [u8]) -> Option<&'a mut [u8]> {
        let (payload, commit) = self.prepare_output(context, bytes)?;
        commit();
        Some(payload)
    }

    /// Prepare a zeroed buffer for a fallible capture. Call the returned
    /// function only on success; dropping it leaves a framed state invalid.
    /// Ordinary-only cores have no header to commit.
    pub fn prepare_output<'a>(
        &self,
        context: StateContext,
        bytes: &'a mut [u8],
    ) -> Option<(&'a mut [u8], impl FnOnce() + use<'a>)> {
        if bytes.len() != self.capacity || self.capacity == 0 {
            return None;
        }
        let (marker, payload) = if self.temporary() {
            // Keep the layout prefix so even a truncated capture can't pass
            // as a legacy raw state. No context accepts the pending tag.
            let (header, rest) = bytes.split_at_mut(self.layout.len());
            header.copy_from_slice(&self.layout);
            let (marker, payload) = rest.split_first_mut()?;
            *marker = u8::MAX;
            (Some(marker), payload)
        } else if context == StateContext::Normal {
            (None, bytes)
        } else {
            return None;
        };
        Some((payload, move || {
            if let Some(marker) = marker {
                *marker = tag(context);
            }
        }))
    }

    pub fn accepts_size(&self, len: usize) -> bool {
        len != 0 && (len == self.capacity || len == self.machine)
    }

    /// Validate a restore envelope, accepting legacy raw machine states only
    /// for ordinary saves. The returned payload can include unused padding.
    pub fn input<'a>(&self, context: StateContext, bytes: &'a [u8]) -> Option<&'a [u8]> {
        if !self.accepts_size(bytes.len()) {
            return None;
        }
        if bytes.len() == self.machine {
            // Legacy raw machine states predate temporary contexts. Don't
            // interpret a truncated framed snapshot as a legacy machine.
            let prefix = &self.layout[..self.layout.len().min(self.machine)];
            return (context == StateContext::Normal
                && (!self.temporary() || !bytes.starts_with(prefix)))
            .then_some(bytes);
        }
        let (&actual, payload) = bytes.strip_prefix(self.layout.as_slice())?.split_first()?;
        (actual == tag(context)).then_some(payload)
    }
}

fn tag(context: StateContext) -> u8 {
    match context {
        StateContext::Normal => 0,
        StateContext::SameInstance => 1,
        StateContext::SameBinary => 2,
        StateContext::Rollback => 3,
    }
}
