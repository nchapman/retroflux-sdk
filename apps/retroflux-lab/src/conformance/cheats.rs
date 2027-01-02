//! Compare effects, not acceptance: the libretro cheat callbacks return no status.
use blake3::Hash;
use retroflux_recording::Frame;

use super::{
    AppResult, AvInfo, Counts, LibretroSession, MemoryRegion, Probe, SaveState, Storage, Value,
    json,
};

/// RetroArch rebuilds its enabled list instead of disabling individual slots.
/// Report guest-written bytes, not state formats or host clocks, across cores.
pub(super) fn mailbox(
    session: &mut LibretroSession,
    probe: &mut Probe,
    offset: usize,
    entries: &[&str],
    frames: u32,
) -> AppResult<Value> {
    let mut samples = Vec::new();
    let mut sample = |list: &[&str]| -> AppResult<()> {
        session.clear_cheats(&mut probe.host())?;
        for (index, code) in list.iter().enumerate() {
            session.set_cheat(&mut probe.host(), index.try_into()?, true, code)?;
        }
        let mut counts = Counts::default();
        for _ in 0..frames {
            counts.add(probe.step(session, "cheat mailbox")?);
        }
        counts.require_output("cheat mailbox")?;
        let ram = session.read_memory(&mut probe.host(), MemoryRegion::SystemRam)?;
        samples.push(*ram.get(offset).ok_or("cheat mailbox outside system RAM")?);
        Ok(())
    };
    sample(&[])?;
    sample(entries)?;
    if entries.len() > 1 {
        sample(&entries[entries.len() - 1..])?;
    }
    sample(&[])?;
    Ok(json!({"status": "passed", "core": session.core_name(), "mailbox": samples}))
}

pub(super) fn check(
    session: &mut LibretroSession,
    probe: &mut Probe,
    inputs: &[Frame],
    first_frame: usize,
    code: &str,
) -> AppResult<Value> {
    let storage = Storage::read(session, probe)?;
    let state = session.capture_state(&mut probe.host())?;
    storage.verify(session, probe, "clean capture")?;
    let previous = probe.video.previous;
    let restore = |session: &mut LibretroSession, probe: &mut Probe| -> AppResult<()> {
        storage.restore(session, probe)?;
        session.restore_state(&mut probe.host(), &state)?;
        probe.video.previous = previous;
        storage.verify(session, probe, "full-context restore")
    };

    let clean = run(session, probe, inputs, "uninterrupted")?;
    restore(session, probe)?;
    // Establish the effect *after* restoring. Otherwise a core that loses its
    // cheats on restore would look exactly like one with no observable effect.
    session.set_cheat(&mut probe.host(), 0, true, code)?;
    storage.verify(session, probe, "enable")?;
    let active = run(session, probe, inputs, "active")?;

    // Clear directly from an enabled slot so an ignored reset cannot pass just
    // because the preceding disable already removed the effect.
    enum Action {
        Retain,
        Set(bool),
        Clear,
    }
    for (label, action, expected) in [
        ("active replay", Action::Retain, &active),
        ("disabled", Action::Set(false), &clean),
        ("re-enabled", Action::Set(true), &active),
        ("cleared", Action::Clear, &clean),
    ] {
        let advanced = Storage::read(session, probe)?;
        match action {
            Action::Retain => (),
            Action::Set(enabled) => session.set_cheat(&mut probe.host(), 0, enabled, code)?,
            Action::Clear => session.clear_cheats(&mut probe.host())?,
        }
        advanced.verify(session, probe, label)?;
        restore(session, probe)?;
        let replay = run(session, probe, inputs, label)?;
        for (i, (a, b)) in expected.iter().zip(&replay).enumerate() {
            if let Some(channel) = a.difference(b) {
                return Err(format!("{label} frame {}: {channel} differs", first_frame + i).into());
            }
        }
    }

    let changed = |different: fn(&Observation, &Observation) -> bool| {
        clean
            .iter()
            .zip(&active)
            .filter(|(a, b)| different(a, b))
            .count()
    };
    Ok(json!({
        "video_changed_frames": changed(|a, b| a.output.0 != b.output.0),
        "audio_changed_frames": changed(|a, b| a.output.1 != b.output.1),
        "ram_changed_frames": changed(|a, b| a.ram != b.ram),
        "storage_changed_frames": changed(|a, b| a.storage != b.storage),
        "state_changed_frames": changed(|a, b| a.state != b.state),
    }))
}

struct Observation {
    output: (Hash, Hash, Option<AvInfo>),
    ram: Hash,
    storage: (Hash, Hash),
    state: Hash,
}

impl Observation {
    fn difference(&self, other: &Self) -> Option<&'static str> {
        if self.output.0 != other.output.0 {
            Some("video")
        } else if self.output.1 != other.output.1 {
            Some("audio")
        } else if self.output.2 != other.output.2 {
            Some("AV mode")
        } else if self.ram != other.ram {
            Some("system RAM")
        } else if self.storage != other.storage {
            Some("storage")
        } else if self.state != other.state {
            Some("state")
        } else {
            None
        }
    }
}

fn run(
    session: &mut LibretroSession,
    probe: &mut Probe,
    inputs: &[Frame],
    label: &str,
) -> AppResult<Vec<Observation>> {
    let mut counts = Counts::default();
    let mut frames = Vec::with_capacity(inputs.len());
    for &input in inputs {
        probe.recorded = Some(input);
        counts.add(probe.step(session, label)?);
        let output = probe.output();
        let ram = blake3::hash(&session.read_memory(&mut probe.host(), MemoryRegion::SystemRam)?);
        let storage = Storage::read(session, probe)?;
        let state = blake3::hash(&session.capture_state(&mut probe.host())?);
        storage.verify(session, probe, "state capture")?;
        frames.push(Observation {
            output,
            ram,
            storage: (blake3::hash(&storage.save), blake3::hash(&storage.rtc)),
            state,
        });
    }
    counts.require_output(label)?;
    Ok(frames)
}
