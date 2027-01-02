//! Deliberately destructive, opt-in test on a separate trusted load.
use super::{
    AppResult, Host, LibretroSession, MemoryRegion, Probe, SaveState, Storage, Value, json,
};
use retroflux_libretro::RamMapping;

const REGIONS: [MemoryRegion; 2] = [MemoryRegion::SystemRam, MemoryRegion::VideoRam];

fn mappings(session: &mut LibretroSession, host: &mut Host<'_>) -> AppResult<[RamMapping; 2]> {
    let [system, video] = REGIONS;
    Ok([
        session.ram_mapping(host, system)?,
        session.ram_mapping(host, video)?,
    ])
}

fn read(session: &mut LibretroSession, host: &mut Host<'_>) -> AppResult<[Vec<u8>; 2]> {
    let [system, video] = REGIONS;
    Ok([
        session.read_memory(host, system)?,
        session.read_memory(host, video)?,
    ])
}

pub(super) fn check(
    session: &mut LibretroSession,
    probe: &mut Probe,
    frames: u32,
) -> AppResult<Value> {
    let initial = mappings(session, &mut probe.host())?;
    let stable = |session: &mut LibretroSession, probe: &mut Probe, stage: &str| -> AppResult<()> {
        if mappings(session, &mut probe.host())? != initial {
            return Err(format!("live RAM mapping changed at {stage}").into());
        }
        Ok(())
    };
    for _ in 0..frames {
        probe.step(session, "live RAM")?;
    }
    stable(session, probe, "execution")?;
    let storage = Storage::read(session, probe)?;
    let before = read(session, &mut probe.host())?;
    let original = session.capture_state(&mut probe.host())?;
    let mut edited = before.clone();
    for ((mapping, bytes), mask) in initial.iter().zip(&mut edited).zip([0x55, 0xaa]) {
        if bytes.is_empty() {
            return Err("live RAM disappeared before edit".into());
        }
        for offset in [0, bytes.len() - 1].into_iter().take(bytes.len()) {
            bytes[offset] ^= mask;
            #[allow(unsafe_code)]
            // SAFETY: --require-live-ram explicitly selects trusted cores whose
            // system and video IDs permit arbitrary writes between calls.
            unsafe {
                session.write_mapped_byte(&mut probe.host(), mapping, offset, bytes[offset])?
            };
        }
    }
    if read(session, &mut probe.host())? != edited {
        return Err("standard RAM queries lost live RAM edits".into());
    }
    let changed = session.capture_state(&mut probe.host())?;
    session.restore_state(&mut probe.host(), &original)?;
    stable(session, probe, "original restore")?;
    if read(session, &mut probe.host())? != before {
        return Err("restore did not undo live RAM edits".into());
    }
    session.restore_state(&mut probe.host(), &changed)?;
    stable(session, probe, "edited restore")?;
    if read(session, &mut probe.host())? != edited {
        return Err("restore lost live RAM edits".into());
    }
    storage.verify(session, probe, "live RAM edits")?;
    session.reset(&mut probe.host())?;
    stable(session, probe, "reset")?;
    Ok(json!({"status":"passed", "system_bytes":before[0].len(), "video_bytes":before[1].len()}))
}
