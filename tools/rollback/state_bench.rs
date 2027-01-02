// SPDX-License-Identifier: MIT
//! Native diagnostic probe. Built twice by state_bench.py in one offline workspace.

use retroflux_sdk::*;
use retroflux_test_host::{Snapshot, TestHost};
use serde_json::json;
use std::hint::black_box;

#[cfg(feature = "stats_alloc")]
#[global_allocator]
static ALLOC: &stats_alloc::StatsAlloc<std::alloc::System> = &stats_alloc::INSTRUMENTED_SYSTEM;

struct Checkpoint {
    state: Vec<u8>,
    storage: [Vec<u8>; 2],
    trajectory: blake3::Hash,
    frame: usize,
}

fn storage<E: Emulator>(session: &NativeSession<E>) -> [Vec<u8>; 2] {
    [session.battery(), session.rtc()].map(|cells| cells.iter().map(|cell| cell.get()).collect())
}

fn capture<E: Emulator>(session: &NativeSession<E>, context: StateContext, size: usize) -> Vec<u8> {
    assert_eq!(session.state_bytes_for(context), size);
    let mut state = vec![0xaa; size];
    let mut other = vec![0x55; size];
    session.serialize_for(context, &mut state).unwrap();
    session.serialize_for(context, &mut other).unwrap();
    assert!(state == other, "incomplete or unstable snapshot");
    state
}

fn trajectory<E: Emulator>(
    host: &mut TestHost<E>,
    context: StateContext,
    size: usize,
    frame: usize,
) -> blake3::Hash {
    let mut digest = blake3::Hasher::new();
    for n in frame + 1..=frame + 3 {
        let button = match n {
            61..=63 | 68 | 72 => Some(Button::A),
            64..=66 | 70 => Some(Button::Right),
            _ => None,
        };
        if let Some(button) = button {
            host.input
                .push(Snapshot::from([((0, button.control()), 1)]));
        }
        let start = host.audio.samples().len();
        let presentations = host.video.presentations();
        assert_eq!(host.run_frames(1).unwrap(), Step::Continue);
        assert_eq!(host.video.presentations(), presentations + 1);
        let video = host.video.last_frame().unwrap();
        digest.update(
            format!(
                "{}x{}:{}:{:?}",
                video.width, video.height, video.pitch, video.format
            )
            .as_bytes(),
        );
        digest.update(video.data);
        let samples = &host.audio.samples()[start..];
        assert!(!samples.is_empty());
        for sample in samples {
            digest.update(&sample.left.to_le_bytes());
            digest.update(&sample.right.to_le_bytes());
        }
        digest.update(&capture(host.session(), context, size));
        let map = host.session().memory_map().unwrap();
        let view = map.view(host.session()).unwrap();
        // VRAM travels in the state itself. Pre-map NES has no separate
        // video view, so don't change the digest when one becomes available.
        let system = view.system_ram();
        assert!(!system.is_empty(), "missing diagnostic system RAM");
        digest.update(&system.bytes());
        for bytes in storage(host.session()) {
            digest.update(&bytes);
        }
    }
    digest.finalize()
}

fn prepare<E: Emulator>(load: Load<'_>, context: StateContext) -> (Vec<Checkpoint>, blake3::Hash) {
    let mut host = TestHost::<E>::load(load).unwrap();
    assert_eq!(host.run_frames(60).unwrap(), Step::Continue);
    let mode = host.session().av_info();
    let size = host.session().state_bytes_for(context);
    assert!(
        (1..=1024 * 1024).contains(&size),
        "unsupported or oversized snapshot"
    );
    let mut digest = blake3::Hasher::new();
    let mut checkpoints: Vec<Checkpoint> = Vec::new();
    for frame in [60, 63, 66, 69] {
        let state = capture(host.session(), context, size);
        assert!(
            checkpoints.iter().all(|c| c.state != state),
            "duplicate checkpoint"
        );
        let storage = storage(host.session());
        let trajectory = trajectory(&mut host, context, size, frame);
        assert_eq!(host.session().av_info(), mode);
        digest.update(&state);
        for bytes in &storage {
            digest.update(bytes);
        }
        digest.update(trajectory.as_bytes());
        checkpoints.push(Checkpoint {
            state,
            storage,
            trajectory,
            frame,
        });
    }

    // Reverse order ensures each restore rewinds, even after replaying three frames.
    for checkpoint in checkpoints.iter().rev() {
        let before = storage(host.session());
        host.session_mut()
            .unserialize_for(context, &checkpoint.state)
            .unwrap();
        let session = host.session();
        assert_eq!(session.av_info(), mode);
        if context == StateContext::Normal {
            assert!(storage(session) == before, "normal restore changed storage");
            // Normal saves omit storage. Supply the matching external data for replay.
            write_cells(session.battery(), &checkpoint.storage[0]).unwrap();
            write_cells(session.rtc(), &checkpoint.storage[1]).unwrap();
        }
        assert!(storage(session) == checkpoint.storage, "storage mismatch");
        assert!(
            capture(session, context, size) == checkpoint.state,
            "recapture mismatch"
        );
        assert_eq!(
            trajectory(&mut host, context, size, checkpoint.frame),
            checkpoint.trajectory,
            "replay after frame {}",
            checkpoint.frame
        );
    }
    (checkpoints, digest.finalize())
}

#[cfg(not(feature = "stats_alloc"))]
fn sample(operation: impl FnOnce()) -> u64 {
    let start = std::time::Instant::now();
    operation();
    start.elapsed().as_nanos() as u64
}

#[cfg(feature = "stats_alloc")]
fn sample(operation: impl FnOnce()) -> stats_alloc::Stats {
    let region = stats_alloc::Region::new(ALLOC);
    operation();
    region.change()
}

#[cfg(not(feature = "stats_alloc"))]
fn summarize(samples: &[u64]) -> serde_json::Value {
    json!({"samples_ns": samples})
}

#[cfg(feature = "stats_alloc")]
fn summarize(samples: &[stats_alloc::Stats]) -> serde_json::Value {
    json!({
        "allocations": samples.iter().map(|s| s.allocations).sum::<usize>(),
        "reallocations": samples.iter().map(|s| s.reallocations).sum::<usize>(),
        "deallocations": samples.iter().map(|s| s.deallocations).sum::<usize>(),
        "bytes_allocated": samples.iter().map(|s| s.bytes_allocated).sum::<usize>(),
    })
}

fn bench<E: Emulator>(name: &str, load: Load<'_>, operations: usize) {
    for (label, context) in [
        ("normal", StateContext::Normal),
        ("rollback", StateContext::Rollback),
    ] {
        let (checkpoints, digest) = prepare::<E>(load, context);
        let size = checkpoints[0].state.len();
        let mut host = TestHost::<E>::load(load).unwrap();
        assert_eq!(host.run_frames(60).unwrap(), Step::Continue);
        let session = host.session_mut();
        assert!(
            capture(session, context, size) == checkpoints[0].state,
            "independent load mismatch"
        );
        let mut output = vec![0; size];
        for operation in ["capture", "restore"] {
            let mut samples = Vec::with_capacity(operations.max(64));
            // Use small capture blocks to avoid charging state selection to serialization.
            // A smoke run must still visit all four checkpoints.
            let block = (operations / checkpoints.len()).clamp(1, 16);
            for count in [64, operations] {
                samples.clear();
                for i in 0..count {
                    if operation == "capture" {
                        let state = &checkpoints[(i / block) % checkpoints.len()].state;
                        if i % block == 0 {
                            session.unserialize_for(context, state).unwrap();
                        }
                        samples.push(sample(|| {
                            session.serialize_for(context, &mut output).unwrap()
                        }));
                        black_box(&output);
                        if (i + 1) % block == 0 || i + 1 == count {
                            assert!(output == *state, "capture mismatch");
                        }
                    } else {
                        let state = &checkpoints[i % checkpoints.len()].state;
                        samples.push(sample(|| session.unserialize_for(context, state).unwrap()));
                        black_box(&*session);
                    }
                }
            }
            let mut row = summarize(&samples);
            row["case"] = json!(format!("{name}/{label}/{operation}"));
            row["state_bytes"] = json!(size);
            row["operations"] = json!(operations);
            row["digest"] = json!(digest.to_hex().as_str());
            println!("{row}");
        }
    }
}

fn main() {
    let operations = std::env::args().nth(1).unwrap().parse().unwrap();
    bench::<retroflux_gb::GameBoy>(
        "gb",
        Load::content(Content::Bytes(include_bytes!("../probe.gb")))
            .options(&[(retroflux_gb::RTC_OPTION, "Emulated")]),
        operations,
    );
    bench::<native_retroflux_nes::Core>(
        "nes",
        Load::content(Content::Bytes(include_bytes!("../probe.nes"))),
        operations,
    );
}
