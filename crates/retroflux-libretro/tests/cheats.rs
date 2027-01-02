#![cfg(unix)]

#[path = "../../../tests/support/mod.rs"]
mod support;

use std::process::Command;

use retroflux_core::{
    AudioSink, AvInfo, AvSink, Control, Host, InputSource, StereoSample, VideoFrame, VideoSink,
};
use retroflux_libretro::{CoreError, Directories, LibretroCore};
use support::{TestDir, build_core};

struct Sink;
impl AvSink for Sink {
    fn configure(&mut self, _: AvInfo) -> bool {
        true
    }
}
impl VideoSink for Sink {
    fn submit_frame(&mut self, _: VideoFrame<'_>) {
        unreachable!()
    }
}
impl AudioSink for Sink {
    fn write_samples(&mut self, _: &[StereoSample]) -> usize {
        unreachable!()
    }
}
impl InputSource for Sink {
    fn max_users(&self) -> Option<u32> {
        Some(3)
    }
    fn poll(&mut self) {
        unreachable!()
    }
    fn state(&self, _: u32, _: Control) -> i16 {
        unreachable!()
    }
}

#[test]
fn indexed_cheats() {
    // The loader and diagnostic core each own process-global state.
    if std::env::var_os("RETROFLUX_CHEAT_CHILD").is_none() {
        for scenario in ["cheats-shutdown", "cheats-failure"] {
            let dir = TestDir::new(scenario);
            let trace = dir.0.join("trace");
            let status = Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "indexed_cheats"])
                .env("RETROFLUX_CHEAT_CHILD", "1")
                .env("RETROFLUX_SCENARIO", scenario)
                .env("RETROFLUX_TRACE", &trace)
                .status()
                .unwrap();
            assert!(status.success(), "{scenario} exited with {status}");
            let events = std::fs::read_to_string(trace).unwrap();
            let calls: Vec<_> = events
                .lines()
                .filter(|line| line.starts_with("cheat") || *line == "reset")
                .collect();
            let mut expected = vec![
                "cheat 4294967295 true [ A+β ] mode=second",
                "cheat 4294967295 false [B] mode=second",
                "cheat clear mode=second",
            ];
            if scenario == "cheats-failure" {
                expected.push("cheat 7 true [end] mode=second");
            }
            assert_eq!(calls, expected);
        }
        return;
    }
    let path = build_core("retroflux-test-core");
    // Only the isolated child owns this watchdog. Bound loader/callback hangs
    // without including time spent compiling or waiting on Cargo's lock.
    let scenario = std::env::var("RETROFLUX_SCENARIO").unwrap();
    let (_done, finished) = std::sync::mpsc::channel::<()>();
    std::thread::spawn(move || {
        if finished.recv_timeout(std::time::Duration::from_secs(60))
            == Err(std::sync::mpsc::RecvTimeoutError::Timeout)
        {
            eprintln!("timed out running {scenario}");
            std::process::exit(1);
        }
    });
    #[allow(unsafe_code)]
    // SAFETY: This is the workspace's synchronous diagnostic fixture.
    let core = unsafe { LibretroCore::open(path) }.unwrap();
    let dir = TestDir::new("cheat-load");
    let mut host = Host {
        video: &mut Sink,
        audio: &mut Sink,
        av: &mut Sink,
        input: &mut Sink,
    };
    let mut session = core
        .start(
            &mut host,
            None,
            Directories {
                system: dir.0.join("system"),
                save: dir.0.join("save"),
            },
        )
        .unwrap();
    session.set_option("diagnostic_mode", "second").unwrap();
    session
        .set_cheat(&mut host, u32::MAX, true, " A+β ")
        .unwrap();
    for code in ["", "A\0B"] {
        assert!(matches!(
            session.set_cheat(&mut host, 0, false, code),
            Err(CoreError::InvalidCheatCode)
        ));
    }
    session.set_cheat(&mut host, u32::MAX, false, "B").unwrap();
    let result = session.clear_cheats(&mut host);
    if std::env::var("RETROFLUX_SCENARIO").unwrap() == "cheats-shutdown" {
        assert!(matches!(result, Err(CoreError::Shutdown)));
    } else {
        result.unwrap();
        assert!(matches!(
            session.set_cheat(&mut host, 7, true, "end"),
            Err(CoreError::Callback(_))
        ));
    }
    assert!(matches!(
        session.set_cheat(&mut host, 0, true, "A"),
        Err(CoreError::Ended)
    ));
    assert!(matches!(
        session.clear_cheats(&mut host),
        Err(CoreError::Ended)
    ));
    session.close(&mut host).unwrap();
}
