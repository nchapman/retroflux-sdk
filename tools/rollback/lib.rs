// SPDX-License-Identifier: MIT
//! Shared native and wasm32 peer for the two public conformance cartridges.

use retroflux_sdk::{host::*, *};

const CONTEXT: StateContext = StateContext::Rollback;
const CUT: usize = 60;
const PREDICTIONS: usize = 3;
// Public pilot limits, not general SDK limits. Keep in sync with check.py.
const MAX_CHANNEL: usize = 1024 * 1024;

struct Pad(Option<Button>);

impl InputSource for Pad {
    fn supported_devices(&self) -> &[Device] {
        &[Device::Joypad]
    }

    fn poll(&mut self) {}

    fn state(&self, port: u32, control: Control) -> i16 {
        i16::from(port == 0 && self.0.is_some_and(|button| button.control() == control))
    }
}

struct Av;

impl AvSink for Av {
    fn configure(&mut self, _: AvInfo) -> bool {
        true
    }
}

// Length-prefixed byte channels, not hashes or host-sized fields.
#[derive(Default)]
struct Bytes(Vec<u8>);

impl Bytes {
    fn block(&mut self, bytes: &[u8]) {
        assert!(bytes.len() <= MAX_CHANNEL, "oversized channel");
        let length = bytes.len() as u32;
        self.0.extend(length.to_le_bytes());
        self.0.extend_from_slice(bytes);
    }

    fn capture<E: Emulator>(&mut self, session: &NativeSession<E>) {
        // Different fills expose serializers that leave bytes untouched.
        let fill = if cfg!(target_arch = "wasm32") {
            0x55
        } else {
            0xaa
        };
        let size = session.state_bytes_for(CONTEXT);
        assert!(
            (1..=MAX_CHANNEL).contains(&size),
            "rollback missing or oversized"
        );
        let mut state = vec![fill; size];
        session.serialize_for(CONTEXT, &mut state).unwrap();
        self.block(&state);
        let map = session.memory_map().unwrap();
        let view = map.view(session).unwrap();
        self.block(&view.system_ram().bytes());
        self.block(&view.video_ram().bytes());
        for storage in [session.battery(), session.rtc()] {
            assert!(storage.len() <= MAX_CHANNEL, "oversized storage");
            self.block(&storage.iter().map(|cell| cell.get()).collect::<Vec<_>>());
        }
    }
}

impl VideoSink for Bytes {
    fn submit_frame(&mut self, frame: VideoFrame<'_>) {
        let layout = format!(
            "{}x{}:{}:{:?}",
            frame.width, frame.height, frame.pitch, frame.format
        );
        assert!(
            self.0.len() + layout.len() + 8 + frame.data.len() <= MAX_CHANNEL,
            "oversized video"
        );
        self.block(layout.as_bytes());
        self.block(frame.data);
    }
}

impl AudioSink for Bytes {
    fn write_samples(&mut self, samples: &[StereoSample]) -> usize {
        assert!(
            samples.len() <= (MAX_CHANNEL - self.0.len()) / 4,
            "oversized audio"
        );
        for sample in samples {
            self.0.extend(sample.left.to_le_bytes());
            self.0.extend(sample.right.to_le_bytes());
        }
        samples.len()
    }
}

fn step<E: Emulator>(
    session: &mut NativeSession<E>,
    button: Option<Button>,
    phase: ExecutionPhase,
    output: Option<&mut Bytes>,
) {
    let mut pixels = Bytes::default();
    let mut audio = Bytes::default();
    let mut host = Host {
        video: &mut pixels,
        audio: &mut audio,
        input: &mut Pad(button),
        av: &mut Av,
    };
    let execution = Execution {
        phase,
        ..Execution::default()
    };
    assert_eq!(
        session.step_in(&mut host, execution).unwrap(),
        Step::Continue
    );
    if let Some(out) = output {
        out.capture(session);
        out.block(&pixels.0);
        out.block(&audio.0);
    }
}

fn pilot<E: Emulator>(load: Load<'_>, peer: &[u8]) -> Vec<u8> {
    use ExecutionPhase::{Replay, Retained};

    let mut session = NativeSession::<E>::load(load).unwrap();
    let mut out = Bytes::default();
    for _ in 0..CUT {
        step(&mut session, None, Retained, None);
    }
    if !peer.is_empty() {
        let mode = session.av_info();
        out.capture(&session);
        for _ in 0..PREDICTIONS {
            step(&mut session, Some(Button::Right), Retained, Some(&mut out));
        }
        assert_eq!(session.av_info(), mode, "cannot restore across AV modes");
        session.unserialize_for(CONTEXT, peer).unwrap();
    }
    out.capture(&session);
    for n in CUT + 1..=72 {
        let correcting = !peer.is_empty() && n <= CUT + PREDICTIONS;
        let phase = if correcting { Replay } else { Retained };
        // A affects both guests; Right also gives the NES pulse an audible period.
        let button = match n {
            61..=63 | 68 | 72 => Some(Button::A),
            64..=66 | 70 => Some(Button::Right),
            _ => None,
        };
        step(&mut session, button, phase, Some(&mut out));
    }
    out.0
}

pub fn run(gb: bool, peer: &[u8]) -> Vec<u8> {
    if gb {
        pilot::<retroflux_gb::GameBoy>(
            Load::content(Content::Bytes(include_bytes!("../probe.gb")))
                .options(&[(retroflux_gb::RTC_OPTION, "Emulated")]),
            peer,
        )
    } else {
        pilot::<native_retroflux_nes::Core>(
            Load::content(Content::Bytes(include_bytes!("../probe.nes"))),
            peer,
        )
    }
}

#[cfg(target_arch = "wasm32")]
mod wasm {
    use std::cell::RefCell;

    // One fresh instance per load. JS fills the allocated input before running
    // and reads the replacement buffer only after the run (memory may grow).
    thread_local! {
        static DATA: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
    }

    // SAFETY: these uniquely named exports belong to this standalone module.
    #[unsafe(no_mangle)]
    pub extern "C" fn rollback_input(len: usize) -> *mut u8 {
        DATA.with_borrow_mut(|data| {
            data.resize(len, 0);
            data.as_mut_ptr()
        })
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn rollback_run(gb: u32) -> usize {
        DATA.with_borrow_mut(|data| {
            *data = super::run(gb != 0, data);
            data.len()
        })
    }

    #[unsafe(no_mangle)]
    pub extern "C" fn rollback_output() -> *const u8 {
        DATA.with_borrow(|data| data.as_ptr())
    }
}
