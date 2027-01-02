//! Model two peers with sequential loads of the same trusted export. Keep the
//! reference uninterrupted; never repair the candidate's storage from the host.
use super::{
    AppResult, ArgMatches, AvInfo, Checkpoint, CheckpointKind, LibretroSession, Probe, Storage,
    Value, json, with_session,
};

const WINDOW: u32 = 3;

pub(super) fn check(args: &ArgMatches) -> AppResult<Value> {
    let at = *args.get_one::<u32>("frames").expect("defaulted by clap");
    // Exercise both pressing and releasing A. A core that replaces all replay
    // inputs with neutral would otherwise pass even when prediction is visible.
    for corrected_a in [false, true] {
        let route = with_session(args, |session, probe| {
            let (peer, storage) = warm_up(session, probe, at)?;
            let mut expected = Vec::new();
            // One more retained frame catches effects deferred until replay ends.
            for i in 0..=WINDOW {
                probe.input.a = corrected_a && i < WINDOW;
                probe.step(session, "rollback reference")?;
                expected.push(Boundary::read(session, probe)?);
            }
            Ok(Route {
                at,
                corrected_a,
                peer,
                storage,
                expected,
            })
        })?;
        for muted in [false, true] {
            with_session(args, |session, probe| {
                route.correct(args, session, probe, muted)
            })?;
        }
    }
    Ok(json!({"status":"passed", "corrected_frames": WINDOW}))
}

struct Route {
    at: u32,
    corrected_a: bool,
    peer: Checkpoint,
    storage: Storage,
    expected: Vec<Boundary>,
}

impl Route {
    fn correct(
        &self,
        args: &ArgMatches,
        session: &mut LibretroSession,
        probe: &mut Probe,
        muted: bool,
    ) -> AppResult<()> {
        let at = self.at;
        let (local, _) = warm_up(session, probe, at)?;
        if bytes(&local) != bytes(&self.peer) {
            return Err(format!("rollback frame {at}: independent checkpoints differ").into());
        }
        self.storage.verify(session, probe, "rollback peer")?;
        drop(local);

        // These are real first executions with the wrong inputs, not hidden
        // speculation. An input ignored by the guest cannot prove correction.
        probe.input.a = !self.corrected_a;
        let mut changed = false;
        for clean in self.expected.iter().take(WINDOW as usize) {
            probe.step(session, "rollback prediction")?;
            let predicted = Boundary::read(session, probe)?;
            changed |= predicted.checkpoint != clean.checkpoint;
        }
        if !changed {
            return Err("prediction did not change rollback state; choose an input-sensitive diagnostic or another --frames boundary".into());
        }
        let advanced = Storage::read(session, probe)?;
        if args.get_flag("require-save") && advanced.save == self.storage.save {
            return Err("prediction did not change required save RAM".into());
        }
        if args.get_flag("require-rtc") && advanced.rtc == self.storage.rtc {
            return Err("prediction did not change required RTC storage".into());
        }

        probe.input.a = false;
        session
            .restore_checkpoint(&mut probe.host(), &self.peer)
            .map_err(|e| format!("rollback restore: {e}"))?;
        probe.video.previous = None;
        self.storage.verify(session, probe, "rollback restore")?;
        if bytes(&capture(session, probe)?) != bytes(&self.peer) {
            return Err(format!("rollback frame {at}: restored checkpoint differs").into());
        }
        self.storage.verify(session, probe, "rollback recapture")?;

        for (index, clean) in self.expected.iter().enumerate() {
            let replay = index < WINDOW as usize;
            probe.input.a = replay && self.corrected_a;
            if !replay {
                probe.step(session, "rollback continuation")?;
            } else if muted {
                probe.step_with(session, "muted replay", LibretroSession::step_replay_muted)?;
            } else {
                probe.step_with(session, "corrected replay", LibretroSession::step_replay)?;
            }
            let actual = Boundary::read(session, probe)?;
            let frame = at as usize + index + 1;
            // The mask is advisory. Compare timing and geometry even for
            // cores that skip every output callback on muted frames.
            if actual.output.2 != clean.output.2
                || (!(muted && replay) && actual.output != clean.output)
            {
                return Err(format!("rollback frame {frame}: output differs").into());
            }
            if actual.storage != clean.storage {
                return Err(format!("rollback frame {frame}: storage differs").into());
            }
            if actual.checkpoint != clean.checkpoint {
                return Err(format!("rollback frame {frame}: checkpoint differs").into());
            }
        }
        Ok(())
    }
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

pub(super) fn capture(session: &mut LibretroSession, probe: &mut Probe) -> AppResult<Checkpoint> {
    session
        .capture_checkpoint(&mut probe.host(), CheckpointKind::Rollback)
        .map_err(|e| format!("rollback capture: {e}").into())
}

pub(super) fn bytes(state: &Checkpoint) -> &[u8] {
    state
        .rollback_bytes()
        .expect("captured with rollback context")
}

// Only the transfer boundary needs a full snapshot. Avoid retaining multiple
// potentially large buffers while checking every subsequent frame.
pub(super) struct Boundary {
    pub(super) output: (blake3::Hash, blake3::Hash, Option<AvInfo>),
    pub(super) storage: (blake3::Hash, blake3::Hash),
    pub(super) checkpoint: blake3::Hash,
}

impl Boundary {
    pub(super) fn read(session: &mut LibretroSession, probe: &mut Probe) -> AppResult<Self> {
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
