//! Exercise one input edge in a verified route. All comparison runs use the
//! candidate export; this measures recovery, never parity with a reference.
use std::path::Path;

use retroflux_core::{SaveState, Session};
use retroflux_recording::{Frame, Replay, content_id};

use super::rollback::{Boundary, bytes, capture};
use super::{
    AppResult, ArgMatches, Checkpoint, CheckpointKind, Counts, LibretroSession, Probe, Storage,
    Value, json, with_session,
};

const WINDOW: usize = 60;
const NEAR: usize = 120;
const DELAY: usize = 3;

struct Route {
    prefix: Vec<Frame>,
    inputs: Vec<Frame>,
    recording: Replay,
}

impl Route {
    fn open(path: &Path, target: usize) -> AppResult<Self> {
        let mut recording = Replay::open(path)?;
        recording.check_controllers(false)?;
        // Bound memory by the requested search range, not the recording length.
        let n = recording.frames().min((target + NEAR + WINDOW) as u64) as usize;
        let mut prefix = Vec::with_capacity(n);
        for _ in 0..n {
            prefix.push(Frame(recording.read_frame()?));
        }
        let cut = (1..=n.saturating_sub(WINDOW))
            .filter(|&i| (i + 1).abs_diff(target) <= NEAR && prefix[i] != prefix[i - 1])
            .min_by_key(|&i| (i + 1).abs_diff(target))
            .ok_or("no input edge within 120 frames with a 60-frame suffix")?;
        let mut inputs = prefix.split_off(cut);
        inputs.truncate(WINDOW);
        Ok(Self {
            prefix,
            inputs,
            recording,
        })
    }

    fn report(&self, session: &LibretroSession, mut fields: Value) -> Value {
        fields["status"] = json!("passed");
        fields["core"] = json!(session.core_name());
        fields["first_frame"] = json!(self.prefix.len() + 1);
        fields["window_frames"] = json!(WINDOW);
        fields["content_id"] = json!(blake3::Hash::from(self.recording.content()).to_string());
        fields["recording_checksum"] =
            json!(blake3::Hash::from(self.recording.checksum()).to_string());
        fields
    }

    fn warm_up(&self, session: &mut LibretroSession, probe: &mut Probe) -> AppResult<()> {
        self.recording
            .check_content(content_id(session.content_reader()?)?)?;
        for &input in &self.prefix {
            probe.recorded = Some(input);
            probe.step(session, "recorded warm-up")?;
        }
        Ok(())
    }
}

struct Baseline {
    binary: Checkpoint,
    peer: Checkpoint,
    storage: Storage,
    expected: Vec<Boundary>,
}

#[derive(Clone, Copy)]
enum Run {
    Retained,
    Preemptive,
    Replay,
    Muted,
    Speculative,
}

impl Baseline {
    fn restore(
        &self,
        session: &mut LibretroSession,
        probe: &mut Probe,
        checkpoint: &Checkpoint,
        label: &str,
    ) -> AppResult<()> {
        session.restore_checkpoint(&mut probe.host(), checkpoint)?;
        probe.video.previous = None;
        self.verify_cut(session, probe, label)
    }

    fn verify_cut(
        &self,
        session: &mut LibretroSession,
        probe: &mut Probe,
        label: &str,
    ) -> AppResult<()> {
        self.storage.verify(session, probe, label)?;
        if bytes(&capture(session, probe)?) != bytes(&self.peer) {
            return Err(format!("{label}: checkpoint differs at input edge").into());
        }
        self.storage.verify(session, probe, label)
    }

    fn compare(
        &self,
        session: &mut LibretroSession,
        probe: &mut Probe,
        route: &Route,
        label: &str,
        run: Run,
    ) -> AppResult<()> {
        for (i, (&input, clean)) in route.inputs.iter().zip(&self.expected).enumerate() {
            probe.recorded = Some(input);
            let step = match run {
                Run::Speculative if i < 2 => LibretroSession::step_speculative,
                Run::Speculative => break,
                Run::Preemptive if i < 2 => LibretroSession::step_replay,
                Run::Replay if i < DELAY => LibretroSession::step_replay,
                Run::Muted if i < DELAY => LibretroSession::step_replay_muted,
                _ => LibretroSession::step,
            };
            probe.step_with(session, label, step)?;
            let actual = Boundary::read(session, probe)?;
            let visible = !(matches!(run, Run::Muted) && i < DELAY);
            let channel = if visible && clean.output.0 != actual.output.0 {
                "video"
            } else if visible && clean.output.1 != actual.output.1 {
                "audio"
            } else if clean.output.2 != actual.output.2 {
                "AV mode"
            } else if clean.storage != actual.storage {
                "storage"
            } else if clean.checkpoint != actual.checkpoint {
                "checkpoint"
            } else {
                continue;
            };
            let frame = route.prefix.len() + i + 1;
            return Err(format!("{label} frame {frame}: {channel} differs").into());
        }
        Ok(())
    }

    fn correct(
        &self,
        session: &mut LibretroSession,
        probe: &mut Probe,
        route: &Route,
        checkpoint: &Checkpoint,
        run: Run,
    ) -> AppResult<()> {
        let (label, delay) = match run {
            Run::Preemptive => ("local correction", 2),
            Run::Muted => ("muted correction", DELAY),
            Run::Replay => ("visible correction", DELAY),
            _ => unreachable!("only replay modes predict input"),
        };
        // Hold the last recorded input during the delay. Never rewrite the route.
        probe.recorded = route.prefix.last().copied();
        let mut changed = false;
        for clean in self.expected.iter().take(delay) {
            probe.step(session, "prediction")?;
            changed |= Boundary::read(session, probe)?.checkpoint != clean.checkpoint;
        }
        if !changed {
            return Err(
                "prediction did not change rollback state; choose another input edge".into(),
            );
        }
        self.restore(session, probe, checkpoint, label)?;
        self.compare(session, probe, route, label, run)
    }
}

pub(super) fn check(args: &ArgMatches, path: &Path) -> AppResult<Value> {
    let target = *args.get_one::<u32>("near").expect("required by clap") as usize;
    let route = Route::open(path, target)?;
    if let Some(code) = args.get_one::<String>("cheat-code") {
        return with_session(args, |session, probe| {
            route.warm_up(session, probe)?;
            let changes =
                super::cheats::check(session, probe, &route.inputs, route.prefix.len() + 1, code)?;
            Ok(route.report(session, changes))
        });
    }
    let (baseline, report) = with_session(args, |session, probe| {
        route.warm_up(session, probe)?;
        let storage = Storage::read(session, probe)?;
        let state = session.capture_state(&mut probe.host())?;
        storage.verify(session, probe, "state capture")?;
        let local = session.capture_checkpoint(&mut probe.host(), CheckpointKind::SameInstance)?;
        storage.verify(session, probe, "local capture")?;
        let binary = session.capture_checkpoint(&mut probe.host(), CheckpointKind::SameBinary)?;
        storage.verify(session, probe, "binary capture")?;
        let peer = capture(session, probe)?;
        storage.verify(session, probe, "peer capture")?;
        let mut expected = Vec::with_capacity(WINDOW);
        let mut counts = Counts::default();
        for &input in &route.inputs {
            probe.recorded = Some(input);
            counts.add(probe.step(session, "uninterrupted")?);
            expected.push(Boundary::read(session, probe)?);
        }
        counts.require_output("uninterrupted")?;
        let advanced = Storage::read(session, probe)?;
        let report = route.report(session, json!({
            "corrected_frames":DELAY,
            "save_changed":storage.save != advanced.save, "rtc_changed":storage.rtc != advanced.rtc,
        }));
        // Only ordinary state restore requires separate host storage management.
        session.restore_state(&mut probe.host(), &state)?;
        advanced.verify(session, probe, "state-only rewind")?;
        storage.restore(session, probe)?;
        session.restore_state(&mut probe.host(), &state)?;
        probe.video.previous = None;
        let baseline = Baseline {
            binary,
            peer,
            storage,
            expected,
        };
        baseline.verify_cut(session, probe, "full-context rewind")?;
        baseline.compare(session, probe, &route, "rewind", Run::Retained)?;
        baseline.restore(session, probe, &local, "local restore")?;
        baseline.compare(
            session,
            probe,
            &route,
            "local speculation",
            Run::Speculative,
        )?;
        baseline.restore(session, probe, &local, "post-speculation")?;
        baseline.compare(session, probe, &route, "post-speculation", Run::Retained)?;
        baseline.restore(session, probe, &local, "preemption start")?;
        baseline.correct(session, probe, &route, &local, Run::Preemptive)?;
        Ok((baseline, report))
    })?;
    with_session(args, |session, probe| {
        route
            .recording
            .check_content(content_id(session.content_reader()?)?)?;
        baseline.restore(session, probe, &baseline.binary, "same-binary restore")?;
        baseline.compare(
            session,
            probe,
            &route,
            "binary speculation",
            Run::Speculative,
        )?;
        baseline.restore(session, probe, &baseline.binary, "binary rewind")?;
        baseline.compare(session, probe, &route, "binary continuation", Run::Retained)
    })?;
    for run in [Run::Replay, Run::Muted] {
        with_session(args, |session, probe| {
            route.warm_up(session, probe)?;
            baseline.verify_cut(session, probe, "independent peer")?;
            baseline.correct(session, probe, &route, &baseline.peer, run)
        })?;
    }
    Ok(report)
}
