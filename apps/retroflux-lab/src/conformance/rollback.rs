//! Model two peers with sequential loads of the same trusted export. Keep the
//! reference uninterrupted; never repair the candidate's storage from the host.
use super::{
    AppResult, ArgMatches, AvInfo, Checkpoint, CheckpointKind, LibretroSession, Probe, Storage,
    Value, json, with_session,
};

const WINDOW: u32 = 3;

pub(super) fn check(args: &ArgMatches) -> AppResult<Value> {
    let at = *args.get_one::<u32>("frames").expect("defaulted by clap");
    let (peer, storage, mode, expected) = with_session(args, |session, probe| {
        let (peer, storage) = warm_up(session, probe, at)?;
        let mode = probe.mode.0;
        let mut expected = Vec::new();
        // One more retained frame catches effects deferred until replay ends.
        for _ in 0..=WINDOW {
            probe.step(session, "rollback reference")?;
            expected.push(Boundary::read(session, probe)?);
        }
        Ok((peer, storage, mode, expected))
    })?;
    with_session(args, |session, probe| {
        let (local, _) = warm_up(session, probe, at)?;
        if bytes(&local) != bytes(&peer) {
            return Err(format!("rollback frame {at}: independent checkpoints differ").into());
        }
        storage.verify(session, probe, "rollback peer")?;
        drop(local);

        // These are real first executions with the wrong inputs, not hidden
        // speculation. An input ignored by the guest cannot prove correction.
        probe.input.a = true;
        let mut changed = false;
        for clean in expected.iter().take(WINDOW as usize) {
            probe.step(session, "rollback prediction")?;
            let predicted = Boundary::read(session, probe)?;
            changed |= predicted.checkpoint != clean.checkpoint;
        }
        probe.input.a = false;
        if !changed {
            return Err("prediction did not change rollback state; choose an input-sensitive diagnostic or another --frames boundary".into());
        }
        let advanced = Storage::read(session, probe)?;
        if args.get_flag("require-save") && advanced.save == storage.save {
            return Err("prediction did not change required save RAM".into());
        }
        if args.get_flag("require-rtc") && advanced.rtc == storage.rtc {
            return Err("prediction did not change required RTC storage".into());
        }
        if probe.mode.0 != mode {
            return Err("rollback prediction changed AV mode".into());
        }
        session
            .restore_checkpoint(&mut probe.host(), &peer)
            .map_err(|e| format!("rollback restore: {e}"))?;
        probe.video.previous = None;
        storage.verify(session, probe, "rollback restore")?;
        if probe.mode.0 != mode || bytes(&capture(session, probe)?) != bytes(&peer) {
            return Err(format!("rollback frame {at}: restored mode or checkpoint differs").into());
        }
        storage.verify(session, probe, "rollback recapture")?;
        for (index, clean) in expected.iter().enumerate() {
            if index < WINDOW as usize {
                probe.step_with(session, "corrected replay", LibretroSession::step_replay)?;
            } else {
                probe.step(session, "rollback continuation")?;
            }
            let actual = Boundary::read(session, probe)?;
            let frame = at as usize + index + 1;
            if actual.output != clean.output {
                return Err(format!("rollback frame {frame}: output differs").into());
            }
            if actual.storage != clean.storage {
                return Err(format!("rollback frame {frame}: storage differs").into());
            }
            if actual.checkpoint != clean.checkpoint {
                return Err(format!("rollback frame {frame}: checkpoint differs").into());
            }
        }
        Ok(json!({"status":"passed", "corrected_frames": WINDOW}))
    })
}

fn warm_up(
    session: &mut LibretroSession,
    probe: &mut Probe,
    at: u32,
) -> AppResult<(Checkpoint, Storage)> {
    for _ in 0..at {
        probe.step(session, "rollback warm-up")?;
    }
    let storage = Storage::read(session, probe)?;
    let state = capture(session, probe)?;
    storage.verify(session, probe, "rollback capture")?;
    Ok((state, storage))
}

fn capture(session: &mut LibretroSession, probe: &mut Probe) -> AppResult<Checkpoint> {
    session
        .capture_checkpoint(&mut probe.host(), CheckpointKind::Rollback)
        .map_err(|e| format!("rollback capture: {e}").into())
}

fn bytes(state: &Checkpoint) -> &[u8] {
    state
        .rollback_bytes()
        .expect("captured with rollback context")
}

// Only the transfer boundary needs a full snapshot. Avoid retaining multiple
// potentially large buffers while checking every subsequent frame.
struct Boundary {
    output: (blake3::Hash, blake3::Hash, Option<AvInfo>),
    storage: (blake3::Hash, blake3::Hash),
    checkpoint: blake3::Hash,
}

impl Boundary {
    fn read(session: &mut LibretroSession, probe: &mut Probe) -> AppResult<Self> {
        let output = probe.output();
        let storage = Storage::read(session, probe)?;
        let checkpoint = capture(session, probe)?;
        storage.verify(session, probe, "rollback capture")?;
        Ok(Self {
            output,
            storage: (blake3::hash(&storage.save), blake3::hash(&storage.rtc)),
            checkpoint: blake3::hash(bytes(&checkpoint)),
        })
    }
}
