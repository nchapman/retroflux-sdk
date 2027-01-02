#[path = "../../../tests/support/mod.rs"]
mod support;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

fn lab() -> Command {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_retroflux-lab"));
    cmd.arg("conformance").env_remove("RETROFLUX_TRACE");
    cmd
}

fn core(path: &Path) -> Command {
    let mut cmd = lab();
    cmd.arg("--core").arg(path);
    cmd
}

fn pulse() -> Command {
    static PATH: OnceLock<PathBuf> = OnceLock::new();
    core(PATH.get_or_init(|| support::build_core("retroflux-pulse-libretro")))
}

fn fixture(scenario: &str) -> Command {
    static PATH: OnceLock<PathBuf> = OnceLock::new();
    let mut cmd = core(PATH.get_or_init(|| support::build_core("retroflux-test-core")));
    cmd.env("RETROFLUX_SCENARIO", scenario);
    cmd
}

fn diagnostic(scenario: &str, frames: u32) -> Command {
    let mut cmd = fixture(scenario);
    cmd.arg("--frames").arg(frames.to_string());
    cmd
}

fn run_lab(cmd: &mut Command, timeout: Duration) -> std::process::Output {
    use std::process::{Output, Stdio};

    // Build fixtures before starting the deadline. Files keep even noisy native
    // diagnostics from blocking on a full pipe while we wait for Lab to exit.
    let dir = support::TestDir::new("conformance-output");
    let stdout = dir.0.join("stdout");
    let stderr = dir.0.join("stderr");
    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(fs::File::create(&stdout).unwrap())
        .stderr(fs::File::create(&stderr).unwrap())
        .spawn()
        .unwrap();
    let start = Instant::now();
    while start.elapsed() < timeout {
        if let Some(status) = child.try_wait().unwrap() {
            return Output {
                status,
                stdout: fs::read(stdout).unwrap(),
                stderr: fs::read(stderr).unwrap(),
            };
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let _ = child.kill();
    child.wait().unwrap();
    panic!("Lab deadline exceeded: {cmd:?}");
}

#[test]
#[should_panic(expected = "Lab deadline exceeded")]
fn expired_deadline_never_returns_a_conformance_result() {
    run_lab(lab().arg("--help"), Duration::ZERO);
}

fn passed(cmd: &mut Command) -> Value {
    let output = run_lab(cmd, Duration::from_secs(60));
    assert!(output.status.success(), "{cmd:?}: {output:?}");
    let report: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(report["status"], "passed");
    report
}

fn failed(cmd: &mut Command, reason: &str) {
    let output = run_lab(cmd, Duration::from_secs(60));
    assert!(
        matches!(output.status.code(), Some(1 | 2)),
        "{cmd:?}: {output:?}"
    );
    assert!(output.stdout.is_empty(), "{output:?}");
    let error = String::from_utf8(output.stderr).unwrap();
    assert!(error.contains(reason), "{cmd:?}: {error}");
}

fn recorded_route(path: &Path, content: [u8; 32], edge: bool) {
    use retroflux_recording::{Frame, Recording};
    let mut recording = Recording::create(path, content).unwrap();
    for i in 0..80 {
        let mut input = Frame::default();
        input.0[1] = u8::from(edge && (8..15).contains(&i));
        recording.push(input).unwrap();
    }
    recording.publish(80, |_| Ok(())).unwrap();
}

#[test]
fn recorded_window_corrects_a_real_input_edge_and_checks_the_retained_tail() {
    let dir = support::TestDir::new("recorded");
    let input = dir.0.join("route.rfr");
    recorded_route(
        &input,
        retroflux_recording::content_id(None::<&[u8]>).unwrap(),
        true,
    );
    let run = |scenario: &str| {
        let mut cmd = fixture(scenario);
        cmd.args(["--near", "10", "--replay-input"]).arg(&input);
        cmd
    };
    let report = passed(&mut run("state-context-checkpoints"));
    assert_eq!(report["first_frame"], 9);
    assert_eq!(report["window_frames"], 60);
    assert_eq!(report["corrected_frames"], 3);
    assert_eq!(report["save_changed"], true);
    assert_eq!(report["rtc_changed"], true);
    assert!(!report.to_string().contains("route.rfr"));
    for (suffix, error) in [
        ("ignored", "prediction did not change"),
        ("audio", "audio differs"),
        ("bytes", "checkpoint differs"),
        ("muted-tail", "audio differs"),
        ("leak", "RTC storage changed"),
        ("fresh", "save RAM changed"),
    ] {
        failed(
            &mut run(&format!("state-context-checkpoints-{suffix}")),
            error,
        );
    }
}

#[test]
fn cheat_mailbox_observes_clear_and_reapplication_in_list_order() {
    let run = || diagnostic("state-context-checkpoints-cheat", 4);
    let args = ["--cheat-mailbox", "0", "--cheat-entry", "block-A"];
    assert_eq!(passed(run().args(args))["mailbox"], json!([0, 1, 0]));
    // The diagnostic only enables block-A in slot zero. Removing the first
    // entry needs to reindex the remaining entry, not just disable slot zero.
    assert_eq!(
        passed(run().args(["--cheat-entry", "unknown"]).args(args))["mailbox"],
        json!([0, 0, 1, 0])
    );
    failed(run().args(["--cheat-mailbox", "0"]), "--cheat-entry");
    failed(run().args(["--cheat-entry", "unknown"]), "--cheat-mailbox");
    failed(
        run().args(["--cheat-mailbox", "1", "--cheat-entry", "unknown"]),
        "outside system RAM",
    );
    failed(run().args(args).arg("--require-state"), "--require-state");
}

#[test]
fn recorded_cheat_counts_each_channel_and_verifies_replays() {
    let dir = support::TestDir::new("cheat");
    let input = dir.0.join("route.rfr");
    let content = retroflux_recording::content_id(None::<&[u8]>).unwrap();
    recorded_route(&input, content, true);
    let recording = retroflux_recording::Replay::open(&input).unwrap();
    let run = |suffix: &str, code: &str| {
        let mut cmd = fixture(&format!("state-context-checkpoints-cheat{suffix}"));
        cmd.args(["--cheat-code", code, "--near", "10", "--replay-input"])
            .arg(&input);
        cmd
    };
    // A is pressed for seven frames. While enabled, RAM changes throughout,
    // audio changes on release, and only RTC (not save RAM) changes on press.
    for (code, pressed, released) in [("block-A", 7, 53), ("unknown", 0, 0)] {
        assert_eq!(
            passed(&mut run("", code)),
            json!({
                "status":"passed", "core":"Diagnostic", "first_frame":9, "window_frames":60,
                "content_id":blake3::Hash::from(content).to_string(),
                "recording_checksum":blake3::Hash::from(recording.checksum()).to_string(),
                "video_changed_frames":pressed, "audio_changed_frames":released,
                "ram_changed_frames":pressed + released, "storage_changed_frames":pressed,
                "state_changed_frames":pressed,
            })
        );
    }
    for (suffix, reason) in [
        ("-leak", "RTC storage changed"),
        ("-lost", "active replay frame 9"),
        ("-sticky", "cleared frame 9"),
        ("-ram", "disabled frame 9: system RAM differs"),
    ] {
        failed(&mut run(suffix, "block-A"), reason);
    }
    // The cheat probe needs ordinary state, not rollback support or a RAM mapping.
    let mut cmd = fixture("state-context-checkpoints-unavailable");
    cmd.args(["--cheat-code", "unknown", "--replay-input"])
        .arg(&input);
    failed(&mut cmd, "--near");
    assert_eq!(passed(cmd.args(["--near", "10"]))["ram_changed_frames"], 0);
    failed(&mut run("", ""), "--cheat-code");
    failed(pulse().args(["--cheat-code", "unknown"]), "--replay-input");
}

#[test]
fn recorded_window_requires_matching_content_and_an_input_change_with_a_suffix() {
    let dir = support::TestDir::new("recorded-invalid");
    for (name, content, edge, reason) in [
        ("wrong", [1; 32], true, "different content"),
        (
            "static",
            retroflux_recording::content_id(None::<&[u8]>).unwrap(),
            false,
            "input edge",
        ),
    ] {
        let path = dir.0.join(name);
        recorded_route(&path, content, edge);
        let mut cmd = fixture("state-context-checkpoints");
        cmd.args(["--near", "10", "--replay-input"]).arg(path);
        failed(&mut cmd, reason);
        failed(cmd.args(["--cheat-code", "unknown"]), reason);
    }
}

#[test]
fn pulse_reports_only_main_run_counts_and_keeps_changing_save_ram() {
    let report = passed(pulse().args(["--require-state", "--require-save"]));
    assert_eq!(report["core"], "Pulse");
    assert_eq!(report["content"], false);
    assert_eq!(report["frames"], 60);
    assert_eq!(report["video_frames"], 60);
    assert_eq!(report["pixel_format"], "Rgb565");
    assert_eq!(report["unsupported_count"], 1);
    assert_eq!(report["video_repeats"], 0);
    assert_eq!(report["stereo_samples"], 48000);
    assert_eq!(report["width"], 16);
    assert_eq!(report["height"], 8);
    assert_eq!(report["sample_rate_hz"], 48000.0);
    assert_eq!(report["state"], json!({"status":"passed", "bytes":1}));
    assert_eq!(report["save_ram"], report["state"]);
    assert_eq!(
        report["storage_changed"],
        json!({"save_ram":true, "rtc":false})
    );
    assert_eq!(report["rtc"], json!({"status":"unsupported", "bytes":0}));
    assert_eq!(report["reset"], "passed");
    assert_eq!(report["reload"], "passed");
}

#[test]
fn live_ram_requires_both_mappings_and_round_trips_frontend_edits() {
    let report = passed(diagnostic("state-live", 2).arg("--require-live-ram"));
    assert_eq!(
        report["live_ram"],
        json!({"status":"passed", "system_bytes":1, "video_bytes":1})
    );
    assert!(
        passed(&mut diagnostic("state-live-stale", 2))
            .get("live_ram")
            .is_none()
    );
    for (scenario, reason) in [
        ("state-memory", "missing full RAM descriptor"),
        ("state-live-offset", "missing full RAM descriptor"),
        ("state-live-stale", "restore lost live RAM edits"),
        ("state-live-moved", "missing full RAM descriptor"),
    ] {
        failed(diagnostic(scenario, 2).arg("--require-live-ram"), reason);
    }
}

#[test]
fn explicit_content_is_loaded_without_reporting_paths_or_creating_sidecars() {
    let root = support::TestDir::new("export-conformance");
    let file = root.0.join("private-test.pulse");
    fs::write(&file, [3]).unwrap();
    let report = passed(
        pulse()
            .current_dir(&root.0)
            .args(["--frames", "1", "--content"])
            .arg(&file),
    );
    assert_eq!(report["content"], true);
    assert_eq!(report["stereo_samples"], 800);
    assert!(!report.to_string().contains("private-test"));
    assert_eq!(fs::read_dir(&root.0).unwrap().count(), 1);
    fs::write(&file, [255]).unwrap();
    failed(pulse().arg("--content").arg(file), "rejected the content");
}

#[test]
fn replays_with_captured_storage_and_reinitializes_the_library() {
    let dir = support::TestDir::new("export-trace");
    let trace = dir.0.join("trace");
    let report = passed(
        diagnostic("state-context", 2)
            .env("RETROFLUX_TRACE", &trace)
            .args(["--require-state", "--require-save", "--require-rtc"]),
    );
    assert_eq!(report["save_ram"]["bytes"], 4);
    assert_eq!(report["rtc"]["bytes"], 2);
    assert_eq!(
        report["storage_changed"],
        json!({"save_ram":true, "rtc":true})
    );
    assert_eq!(report["video_frames"], 1);
    assert_eq!(report["video_repeats"], 1);
    assert_eq!(report["stereo_samples"], 4);
    let events = fs::read_to_string(trace).unwrap();
    // The diagnostic assigns distinct IDs by path content, not address.
    for (role, id) in [("system", 0), ("save", 1), ("system", 2), ("save", 3)] {
        assert!(events.contains(&format!("directory role={role} accepted=true value={id}")));
    }
    assert_eq!(
        events
            .matches("restore size=4 accepted=true frame=1")
            .count(),
        2
    );
    let calls: Vec<_> = events
        .lines()
        .filter(|line| {
            matches!(*line, "init" | "load" | "unload" | "reset" | "deinit")
                || line.starts_with("run frame=")
        })
        .collect();
    assert_eq!(
        calls,
        [
            "init",
            "load",
            "run frame=0",
            "run frame=1",
            "run frame=1",
            "reset",
            "run frame=0",
            "unload",
            "deinit",
            "init",
            "load",
            "run frame=0",
            "unload",
            "deinit"
        ]
    );
}

#[test]
fn temporary_checkpoints_restore_storage_and_resume_across_loads() {
    let dir = support::TestDir::new("checkpoint-trace");
    let trace = dir.0.join("trace");
    let report = passed(
        diagnostic("state-context-checkpoints", 2)
            .env("RETROFLUX_TRACE", &trace)
            .args([
                "--require-checkpoints",
                "--require-save",
                "--require-rtc",
                "--set-option",
                "diagnostic_mode=second",
            ]),
    );
    assert_eq!(
        report["checkpoints"],
        json!({"same_instance":"passed", "same_binary":"passed"})
    );
    assert_eq!(report["stereo_samples"], 4);
    let events = fs::read_to_string(trace).unwrap();
    assert!(events.contains("checkpoint capture=1"));
    assert!(events.contains("checkpoint capture=2"));
    assert!(events.contains("checkpoint restore=1"));
    let (first, reload) = events.split_once("\ndeinit\n").unwrap();
    assert!(first.contains("checkpoint restore=0"));
    assert!(reload.contains("checkpoint restore=2"));
    assert!(reload.contains("option key=diagnostic_mode accepted=true value=second"));
    assert_eq!(events.matches("phase=2").count(), 1);
    assert!(first.split_once("phase=2").unwrap().1.contains("phase=0"));
}

#[test]
fn rejects_ordinary_only_states_and_incomplete_checkpoint_restores() {
    failed(pulse().arg("--require-checkpoints"), "incomplete");
    failed(
        diagnostic("state-context", 2).arg("--require-checkpoints"),
        "did not query",
    );
    failed(
        diagnostic("state-context-checkpoints-leak", 2).arg("--require-checkpoints"),
        "same-instance restore: RTC storage changed",
    );
    failed(
        diagnostic("state-context-checkpoints-fresh", 2).arg("--require-checkpoints"),
        "same-binary restore: save RAM changed",
    );
    // A fresh load already has frame zero's bytes. A broken transfer would
    // look like success even though the required region changes on step 1.
    failed(
        diagnostic("state-context-checkpoints-fresh", 1)
            .args(["--require-checkpoints", "--require-save"]),
        "required save RAM matches fresh load",
    );
    failed(
        diagnostic("state-context-checkpoints", 2).args(["--set-option", "diagnostic_mode=bad"]),
        "invalid value",
    );
}

#[test]
fn checkpoint_context_query_must_come_from_the_decoder_not_av_refresh() {
    failed(
        diagnostic("state-context-checkpoints-av-query", 2).arg("--require-checkpoints"),
        "did not query the savestate context",
    );
}

#[test]
fn checkpoint_mode_must_match_across_capture_and_restore() {
    for (scenario, expected_local) in [
        ("capture-mode", 0),
        ("warm-mode", 2),
        ("spec-mode", 1),
        ("restore-mode", 1),
    ] {
        let dir = support::TestDir::new("checkpoint-mode");
        let trace = dir.0.join("trace");
        failed(
            diagnostic(&format!("state-context-checkpoints-{scenario}"), 2)
                .env("RETROFLUX_TRACE", &trace)
                .arg("--require-checkpoints"),
            "incompatible checkpoint AV mode",
        );
        let events = fs::read_to_string(trace).unwrap();
        assert_eq!(
            events.matches("checkpoint restore=1").count(),
            expected_local
        );
        assert!(!events.contains("checkpoint restore=2"));
    }
}

#[test]
fn rollback_transfers_a_peer_checkpoint_and_replays_only_corrected_frames() {
    let dir = support::TestDir::new("rollback-trace");
    let trace = dir.0.join("trace");
    let report = passed(
        diagnostic("state-context-checkpoints", 2)
            .env("RETROFLUX_TRACE", &trace)
            .args(["--require-rollback", "--require-save", "--require-rtc"]),
    );
    assert_eq!(report["frames"], 2);
    assert_eq!(report["checkpoints"]["same_binary"], "passed");
    assert_eq!(
        report["rollback"],
        json!({"status":"passed", "corrected_frames":3})
    );
    let events = fs::read_to_string(trace).unwrap();
    let (before, after) = events.split_once("checkpoint restore=3").unwrap();
    assert_eq!(
        before
            .matches("input port=0 device=1 index=0 id=8 value=1")
            .count(),
        3
    );
    assert!(!before.contains("phase=1"));
    for mask in [0, 3] {
        assert_eq!(after.matches(&format!("phase=1 mask={mask}")).count(), 6);
    }
    assert!(
        after
            .rsplit_once("phase=1")
            .unwrap()
            .1
            .contains("phase=0 mask=3")
    );
}

#[test]
fn rollback_detects_input_dropped_on_replay() {
    failed(
        diagnostic("state-context-checkpoints-neutral", 2).arg("--require-rollback"),
        "rollback frame 3: checkpoint differs",
    );
}

#[test]
fn rollback_detects_masked_state_drift_and_checks_the_retained_tail() {
    failed(
        diagnostic("state-context-checkpoints-muted", 2).arg("--require-rollback"),
        "rollback frame 3: checkpoint differs",
    );
    failed(
        diagnostic("state-context-checkpoints-muted-tail", 2).arg("--require-rollback"),
        "rollback frame 6: output differs",
    );
}

#[test]
fn rollback_rejects_ignored_predictions_leaked_storage_and_replay_drift() {
    failed(
        diagnostic("state-context-checkpoints-frozen", 2)
            .args(["--require-rollback", "--require-rtc"]),
        "prediction did not change required RTC",
    );
    for (fault, reason) in [
        ("ignored", "prediction did not change rollback state"),
        ("rtc", "rollback restore: RTC storage changed"),
        ("audio", "rollback frame 3: output differs"),
        ("bytes", "rollback frame 3: checkpoint differs"),
        ("unavailable", "rollback capture"),
    ] {
        let scenario = format!("state-context-checkpoints-{fault}");
        failed(diagnostic(&scenario, 2).arg("--require-rollback"), reason);
    }
}

#[test]
fn missing_capabilities_are_optional_unless_required() {
    let report = passed(&mut diagnostic("diff", 4));
    assert_eq!(report["unsupported_count"], 3);
    for key in ["state", "save_ram", "rtc"] {
        assert_eq!(report[key], json!({"status":"unsupported", "bytes":0}));
    }
    let single = passed(&mut diagnostic("state-single", 1));
    assert_eq!(single["state"]["status"], "unsupported");
    failed(
        diagnostic("diff", 1).arg("--require-state"),
        "state support unavailable",
    );
    failed(
        diagnostic("diff", 1).arg("--require-save"),
        "save RAM unavailable",
    );
    failed(pulse().arg("--require-rtc"), "RTC storage unavailable");
}

#[test]
fn detects_state_drift_and_rollback_before_replacing_storage() {
    failed(
        &mut diagnostic("state-context-early-rollback", 1),
        "state restore: save RAM changed",
    );
    for (scenario, reason) in [
        ("state-reject", "retro_serialize failed"),
        ("state-reject-restore", "retro_unserialize failed"),
        ("state-video-drift", "state continuation"),
        ("state-audio-drift", "state continuation"),
        ("state-context-rollback", "state restore: save RAM changed"),
        (
            "state-context-rtc-rollback",
            "state restore: RTC storage changed",
        ),
    ] {
        failed(&mut diagnostic(scenario, 2), reason);
    }
}

#[test]
fn rejects_missing_output_invalid_callbacks_shutdown_and_teardown_errors() {
    for (scenario, frames, reason) in [
        ("requires-content", 1, "content-free"),
        ("invalid-av", 1, "AV settings"),
        ("initial-null", 1, "no software video"),
        ("silent", 1, "stereo audio"),
        ("short-pitch", 1, "video buffer"),
        ("state-context", 3, "shutdown"),
        ("reset-shutdown", 1, "shutdown"),
        ("bad-unload", 1, "callback failed"),
    ] {
        failed(&mut diagnostic(scenario, frames), reason);
    }
}

#[test]
fn requires_an_explicit_core_and_bounded_run() {
    failed(&mut lab(), "--core");
    for frames in ["0", "10001"] {
        failed(
            lab().args(["--core", "missing", "--frames", frames]),
            "--frames",
        );
    }
    failed(lab().args(["--core", "missing"]), "resolve core path");
}
