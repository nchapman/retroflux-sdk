//! Oracle-safe scenarios report frontend choices instead of asserting Retroflux policy.
use std::ffi::{CStr, c_char, c_void};
use std::ptr;

use super::abi::*;
use super::{BATCH, Core, INPUT, POLL, VIDEO, new_av, resized, trace, with_core};

#[derive(Default)]
pub(super) struct Observation {
    paths: Vec<Vec<u8>>,
    rgb565: bool,
    pub(super) loaded: bool,
    pub(super) previous_frame: bool,
    restored: bool,
    latched_a: bool,
    pub(super) restored_temporary: bool,
    pub(super) captured_temporary: bool,
    masked_replay: bool,
    timing: i16,
    tray_open: bool,
    first_disc: u32,
}

impl AvInfo {
    pub(super) fn fields(&self) -> String {
        let g = &self.geometry;
        format!(
            "width={} height={} max_width={} max_height={} aspect={} fps={} rate={}",
            g.width,
            g.height,
            g.max_width,
            g.max_height,
            g.aspect,
            self.timing.fps,
            self.timing.sample_rate
        )
    }
}

pub(super) fn enabled(scenario: &str) -> bool {
    matches!(
        scenario,
        "observe"
            | "observe-unnegotiated"
            | "observe-memory"
            | "observe-path"
            | "observe-reject"
            | "state-disc"
            | "state-playlist"
            | "state-skip-video"
            | "state-live"
            | "state-live-offset"
            | "state-live-moved"
            | "state-live-stale"
            | "state-memory"
            | "state-memory-transient"
            | "state-memory-late"
            | "state-memory-invalid"
            | "state-video-drift"
            | "state-audio-drift"
            | "state-context"
            | "state-context-checkpoints"
            | "state-context-checkpoints-cheat"
            | "state-context-checkpoints-cheat-leak"
            | "state-context-checkpoints-cheat-lost"
            | "state-context-checkpoints-cheat-sticky"
            | "state-context-checkpoints-cheat-ram"
            | "state-context-checkpoints-leak"
            | "state-context-checkpoints-fresh"
            | "state-context-checkpoints-ignored"
            | "state-context-checkpoints-unavailable"
            | "state-context-checkpoints-rtc"
            | "state-context-checkpoints-frozen"
            | "state-context-checkpoints-audio"
            | "state-context-checkpoints-bytes"
            | "state-context-checkpoints-av-query"
            | "state-context-checkpoints-warm-mode"
            | "state-context-checkpoints-spec-mode"
            | "state-context-checkpoints-restore-mode"
            | "state-context-checkpoints-capture-mode"
            | "state-context-checkpoints-muted"
            | "state-context-checkpoints-muted-tail"
            | "state-context-checkpoints-neutral"
            | "state-context-fast"
            | "state-context-resize"
            | "state-context-static"
            | "state-context-early"
            | "state-context-early-rollback"
            | "state-context-delayed-rtc"
            | "state-context-rollback"
            | "state-context-rtc-rollback"
            | "state-variable"
            | "state-shrink"
            | "state-wide"
            | "state-compact"
            | "state-single"
            | "state-reject"
            | "state-reject-restore"
            | "state-large"
    )
}

impl Core {
    pub(super) fn observing(&self) -> bool {
        enabled(&self.scenario)
    }

    pub(super) fn observe_registration(&mut self) {
        trace(&format!("scenario version=1 name={}", self.scenario));
        let mut options = [
            Variable {
                key: c"diagnostic_mode".as_ptr(),
                value: if self.scenario == "state-context-fast" {
                    c"Mode; first|early|late|fault".as_ptr()
                } else {
                    c"Mode; first|second".as_ptr()
                },
            },
            Variable {
                key: ptr::null(),
                value: ptr::null(),
            },
        ];
        let accepted = self.request(SET_VARIABLES, &mut options);
        trace(&format!(
            "define key=diagnostic_mode choices=first|second accepted={accepted}"
        ));
        if self.scenario.starts_with("state-")
            || matches!(
                self.scenario.as_str(),
                "observe" | "observe-unnegotiated" | "observe-reject"
            )
        {
            let accepted = self.request(SET_SUPPORT_NO_GAME, &mut true);
            trace(&format!("no_game requested=true accepted={accepted}"));
        }
        let mut log: Option<unsafe extern "C" fn(u32, *const c_char, ...)> = None;
        let accepted = self.request(GET_LOG_INTERFACE, &mut log);
        trace(&format!("logging accepted={accepted}"));
        self.observe_storage();
    }

    pub(super) fn observe_storage(&mut self) {
        let mut option = Variable {
            key: c"diagnostic_mode".as_ptr(),
            value: ptr::null(),
        };
        let accepted = self.request(GET_VARIABLE, &mut option);
        let value = if accepted && !option.value.is_null() {
            // SAFETY: Consume the returned option before the next frontend request.
            match unsafe { CStr::from_ptr(option.value) }.to_bytes() {
                b"first" => "first",
                b"second" => "second",
                b"early" => "early",
                b"late" => "late",
                b"fault" => "fault",
                _ => "other",
            }
        } else {
            "none"
        };
        self.observation.timing = match value {
            "early" => -1,
            "late" => 1,
            "fault" => 12_000,
            _ => 0,
        };
        trace(&format!(
            "option key=diagnostic_mode accepted={accepted} value={value}"
        ));
        let mut updated = false;
        let accepted = self.request(GET_VARIABLE_UPDATE, &mut updated);
        trace(&format!("update accepted={accepted} changed={updated}"));
        for (role, command) in [
            ("system", GET_SYSTEM_DIRECTORY),
            ("save", GET_SAVE_DIRECTORY),
        ] {
            let mut path: *const c_char = ptr::null();
            let accepted = self.request(command, &mut path);
            // Assign IDs by string content, never by address. Paths stay local.
            let value = if !accepted || path.is_null() {
                "null".to_owned()
            } else {
                // SAFETY: A successful, non-null response is a frontend-owned C string.
                let bytes = unsafe { CStr::from_ptr(path) }.to_bytes();
                let paths = &mut self.observation.paths;
                paths
                    .iter()
                    .position(|p| p == bytes)
                    .unwrap_or_else(|| {
                        paths.push(bytes.to_vec());
                        paths.len() - 1
                    })
                    .to_string()
            };
            trace(&format!(
                "directory role={role} accepted={accepted} value={value}"
            ));
        }
    }

    pub(super) fn register_playlist(&mut self) {
        self.observation.first_disc = 0;
        let mut drive = drive::PLAYLIST;
        assert!(self.request(SET_DISK_CONTROL_EXT_INTERFACE, &mut drive));
    }

    pub(super) fn observe_load(&mut self, game: Option<&GameInfo>) -> bool {
        let accepted = self.request(SET_PERFORMANCE_LEVEL, &mut 2u32);
        trace(&format!("performance level=2 accepted={accepted}"));
        let mode = match game {
            None => "none",
            Some(g) if !g.data.is_null() && g.size > 0 => "memory",
            Some(g) if !g.path.is_null() => "path",
            Some(_) => "empty",
        };
        // State probes are only used with Retroflux, never with the oracle.
        if self.scenario == "state-disc" {
            // The diagnostic runs entirely paused. Use the serialized frame
            // word as a two-image drive index so load and reset change it.
            let mut drive = drive::CALLBACKS;
            assert!(self.request(SET_DISK_CONTROL_INTERFACE, &mut drive));
        }
        if self.scenario == "state-variable" {
            let mut flags = CORE_VARIABLE_SIZE;
            assert!(self.request(SET_SERIALIZATION_QUIRKS, &mut flags));
            assert_ne!(flags & FRONT_VARIABLE_SIZE, 0);
        }
        if self.scenario == "state-single" {
            let mut flags = SINGLE_SESSION;
            self.request(SET_SERIALIZATION_QUIRKS, &mut flags);
        }
        let loaded = (self.scenario.starts_with("state-") && mode == "none")
            || matches!(
                (self.scenario.as_str(), mode),
                ("observe" | "observe-unnegotiated", "none")
                    | ("observe-memory" | "state-disc" | "state-playlist", "memory")
                    | ("observe-path", "path")
            );
        if loaded {
            self.observation.rgb565 = self.request(SET_PIXEL_FORMAT, &mut 2u32);
            trace(&format!(
                "pixel requested=rgb565 accepted={}",
                self.observation.rgb565
            ));
        }
        if self.scenario.starts_with("state-context-checkpoints") {
            self.observation.latched_a = false;
            super::SAVE_RAM.with(|ram| ram[0].set(0));
            super::RTC.with(|rtc| rtc[0].set(42));
        }
        // Only a playlist core has a first disc other than zero.
        self.frame = self.observation.first_disc;
        self.observation.previous_frame = false;
        self.observation.loaded = loaded;
        if loaded && self.scenario.starts_with("state-live") {
            super::live_ram::publish(self);
        }
        self.observation.restored = false;
        trace(&format!("content mode={mode} loaded={loaded}"));
        loaded
    }

    pub(super) fn observe_frame(&mut self) {
        trace(&format!("run frame={}", self.frame));
        let checkpoints = self.scenario.starts_with("state-context-checkpoints");
        let mut phase = u32::MAX;
        let mut mask = u32::MAX;
        if checkpoints {
            self.request(GET_EXECUTION_PHASE, &mut phase);
            self.request(GET_AUDIO_VIDEO_ENABLE, &mut mask);
            trace(&format!("phase={phase} mask={mask}"));
            if (self.scenario.ends_with("-warm-mode") && self.frame == 0)
                || (self.scenario.ends_with("-spec-mode") && phase == 2)
            {
                let mut av = new_av();
                av.geometry.width = 2;
                av.geometry.height = 2;
                assert!(self.request(SET_SYSTEM_AV_INFO, &mut av));
            }
        }
        POLL.get().unwrap()();
        trace("poll");
        let input = |port, device, index, id| {
            let value = INPUT.get().unwrap()(port, device, index, id);
            trace(&format!(
                "input port={port} device={device} index={index} id={id} value={value}"
            ));
            value
        };
        if self.scenario == "state-skip-video" {
            if input(0, 1, 0, 8) == 0 {
                let color = if self.frame == 0 { 0u16 } else { 0xffff };
                VIDEO.get().unwrap()([color; 4].as_ptr().cast(), 2, 2, 4);
            }
            self.frame += 1;
            return;
        }
        let mut samples = [input(1, 5, 1, 0), input(0, 1, 0, 8), -7, self.frame as i16];
        let blocked = self.cheat && samples[1] != 0;
        if self.scenario.starts_with("state-context-checkpoints-cheat") {
            // An enabled flag in RAM persists even between button presses.
            let stale = self.scenario.ends_with("-ram") && self.observation.restored;
            super::CHEAT_RAM.set(u8::from(self.cheat || stale));
            super::RTC.with(|rtc| rtc[1].set(u8::from(blocked)));
            if blocked {
                samples[1] = 0;
            } else if self.cheat {
                samples[2] += 1;
            }
        }
        if checkpoints {
            self.observation.latched_a = samples[1] != 0 && !self.scenario.ends_with("-ignored");
            if phase == 1 && self.scenario.ends_with("-audio") {
                samples[2] += 1;
            }
            if phase == 1 {
                if self.scenario.ends_with("-neutral") {
                    self.observation.latched_a = false;
                }
                if self.scenario.ends_with("-bytes")
                    || (mask == 0 && self.scenario.ends_with("-muted"))
                {
                    self.observation.latched_a = !self.observation.latched_a;
                }
                self.observation.masked_replay = mask == 0;
            } else if self.observation.masked_replay && self.scenario.ends_with("-muted-tail") {
                samples[2] += 1;
            }
        }
        // One write before the default midpoint. Reading the old value also
        // makes an ordinary state-only rewind observable in the audio.
        if self.scenario.starts_with("state-context-early") {
            super::SAVE_RAM.with(|ram| {
                samples[0] = i16::from(ram[0].get());
                if self.frame == 0 {
                    ram[0].set(1);
                }
            });
        } else if self.scenario == "state-context-delayed-rtc" {
            if self.frame == 1 {
                super::RTC.with(|rtc| rtc[0].set(43));
            }
        } else if self.scenario.starts_with("state-context")
            && self.scenario != "state-context-static"
        {
            super::SAVE_RAM.with(|ram| {
                samples[0] = i16::from(ram[0].get());
                ram[0].set(ram[0].get().wrapping_add(1));
            });
            super::RTC.with(|rtc| {
                samples[1] = i16::from(rtc[0].get());
                if !self.observation.latched_a || !self.scenario.ends_with("-frozen") {
                    rtc[0].set(rtc[0].get().wrapping_add(1));
                }
            });
        }
        // These scenarios expose the diagnostic buffer as system RAM only.
        // The transient corruption is overwritten by the first replayed step.
        if self.scenario.starts_with("state-memory") {
            let drift = self.scenario == "state-memory-late" && self.observation.restored;
            super::SAVE_RAM.with(|ram| ram[0].set(u8::from(drift)));
        }
        if self.scenario == "state-context-fast" && self.frame == 1 {
            samples[2] += self.observation.timing;
        }
        if self.scenario == "state-audio-drift" && self.observation.restored {
            samples[2] += 1;
        }
        if mask == 0 {
            self.frame += 1;
            return;
        }
        let consumed = BATCH.get().unwrap()(samples.as_ptr(), 2);
        trace(&format!("audio submitted=2 consumed={consumed}"));

        let (mut width, mut height) = (2, 2);
        let mut duplicate = false;
        if self.frame == 1 && self.scenario == "observe-unnegotiated" {
            // Same callback sequence as observe, but omit the capability query.
            duplicate = self.observation.previous_frame;
        } else if self.frame == 1 {
            let mut supported = false;
            let accepted = self.request(GET_CAN_DUPE, &mut supported);
            trace(&format!(
                "can_dupe accepted={accepted} supported={supported}"
            ));
            // A new worker restoring at frame 1 has no callback history yet.
            duplicate = (self.observation.previous_frame || self.scenario == "state-context-fast")
                && accepted
                && supported;
        } else if self.frame == 2 && !checkpoints {
            let mut g = resized();
            let accepted = self.request(SET_GEOMETRY, &mut g);
            trace(&format!(
                "geometry width={} height={} aspect={} accepted={accepted}",
                g.width, g.height, g.aspect
            ));
            if accepted {
                (width, height) = (g.width, g.height);
            }
            let mut av = new_av();
            let accepted = self.request(SET_SYSTEM_AV_INFO, &mut av);
            trace(&format!("set_av {} accepted={accepted}", av.fields()));
            if accepted {
                (width, height) = (av.geometry.width, av.geometry.height);
            }
        }
        let mut pixels = [1u16, 2, 99, 3, 4, 99];
        if blocked || (self.scenario == "state-video-drift" && self.observation.restored) {
            pixels[0] = 0xffff;
        }
        let data = if duplicate {
            ptr::null()
        } else {
            pixels.as_ptr().cast()
        };
        VIDEO.get().unwrap()(data, width, height, 6);
        let format = if self.observation.rgb565 {
            "rgb565"
        } else {
            "0rgb1555"
        };
        trace(&format!(
            "video format={format} width={width} height={height} pitch=6 duplicate={duplicate}"
        ));
        self.observation.previous_frame = true;
        if checkpoints {
            self.frame += 1;
            return;
        }
        // A frontend may decline shutdown. Stay in the serializable final
        // state and keep polling without repeating the transition.
        let finished = self.frame == 2;
        self.frame = (self.frame + 1).min(3);
        if finished {
            let accepted = self.environment.unwrap()(SHUTDOWN, ptr::null_mut());
            trace(&format!("shutdown accepted={accepted}"));
        }
    }
}

#[unsafe(no_mangle)]
extern "C" fn retro_set_controller_port_device(port: u32, device: u32) {
    let scenario = super::scenario();
    if enabled(&scenario)
        || matches!(
            scenario.as_str(),
            "capabilities" | "four-pads" | "flycast-pad" | "descriptor-pads" | "gles2"
        )
    {
        trace(&format!("controller port={port} device={device}"));
    }
}

// Checkpoint scenarios also latch A in the high bit. Negotiated frontend
// capabilities are not portable state, and restoring invalidates frame reuse.
type State = [u8; 4];

/// Battery scenarios that also have states.
fn saves_states(scenario: &str) -> bool {
    matches!(scenario, "save-subsystem" | "save-resize")
}

#[unsafe(no_mangle)]
extern "C" fn retro_serialize_size() -> usize {
    with_core(|core| {
        if matches!(
            core.scenario.as_str(),
            "reject-shutdown" | "capture-reject-shutdown"
        ) {
            return 4;
        }
        if !core.observing() && !saves_states(&core.scenario) {
            return 0;
        }
        let size = if core.scenario == "state-large" {
            256 * 1024 * 1024 + 1
        } else if core.scenario == "state-wide"
            || (core.scenario == "state-variable" && core.frame != 0)
            || (core.scenario == "state-shrink" && core.frame == 0 && core.observation.loaded)
        {
            8
        } else if core.observation.loaded || core.scenario == "save-resize" {
            size_of::<State>()
        } else {
            0
        };
        trace(&format!("state_size bytes={size}"));
        size
    })
}

#[unsafe(no_mangle)]
extern "C" fn retro_serialize(data: *mut c_void, size: usize) -> bool {
    with_core(|core| {
        if core.scenario == "capture-reject-shutdown" {
            core.shutdown();
            return false;
        }
        if !core.observing() && !saves_states(&core.scenario) {
            return false;
        }
        let accepted = core.scenario != "state-reject"
            && (core.observation.loaded || core.scenario == "save-resize")
            && !data.is_null()
            && size >= size_of::<State>();
        if accepted {
            let mut state = core.frame;
            if core.scenario.starts_with("state-live") {
                state = super::live_ram::capture(state);
            }
            if core.scenario.starts_with("state-context-checkpoints") {
                let mut context = 0u32;
                core.request(GET_SAVESTATE_CONTEXT, &mut context);
                core.observation.captured_temporary = context != 0;
                trace(&format!("checkpoint capture={context}"));
                if context == 3 && core.scenario.ends_with("-unavailable") {
                    return false;
                }
                state |= u32::from(core.observation.latched_a) << 31;
            }
            // SAFETY: The frontend lends size writable bytes. State has alignment 1.
            unsafe { data.cast::<State>().write(state.to_le_bytes()) };
        }
        trace(&format!(
            "serialize size={size} accepted={accepted} frame={}",
            core.frame
        ));
        accepted
    })
}

#[unsafe(no_mangle)]
extern "C" fn retro_unserialize(data: *const c_void, size: usize) -> bool {
    with_core(|core| {
        if core.scenario == "reject-shutdown" {
            core.shutdown();
            return false;
        }
        if !core.observing() && !saves_states(&core.scenario) {
            return false;
        }
        let mut accepted = false;
        let valid_size = match core.scenario.as_str() {
            "state-variable" | "state-wide" => size == 8,
            "state-compact" => size == 8 || size == size_of::<State>(),
            _ => size == size_of::<State>(),
        };
        if !matches!(
            core.scenario.as_str(),
            "state-reject" | "state-reject-restore"
        ) && core.observation.loaded
            && !data.is_null()
            && valid_size
        {
            // SAFETY: The frontend lends size initialized bytes. State has alignment 1.
            let mut frame = u32::from_le_bytes(unsafe { data.cast::<State>().read() });
            if core.scenario.starts_with("state-live") {
                frame = super::live_ram::restore(frame, core.scenario == "state-live-stale");
            }
            let checkpoints = core.scenario.starts_with("state-context-checkpoints");
            if checkpoints {
                core.observation.latched_a = frame >> 31 != 0;
                frame &= 0x7fff_ffff;
            }
            // Only the scripted observations end after three frames.
            if checkpoints || core.scenario == "save-subsystem" || frame <= 3 {
                core.frame = frame;
                if core.scenario == "state-context-checkpoints-cheat-lost" {
                    core.cheat = false;
                }
                match core.scenario.as_str() {
                    "state-context-early-rollback" => {
                        super::SAVE_RAM.with(|ram| ram[0].set(u8::from(frame != 0)))
                    }
                    "state-context-rollback" => super::SAVE_RAM.with(|ram| ram[0].set(frame as u8)),
                    "state-context-rtc-rollback" => {
                        super::RTC.with(|rtc| rtc[0].set(42 + frame as u8))
                    }
                    _ => {}
                }
                if checkpoints {
                    let mut context = 0u32;
                    if !core.scenario.ends_with("-av-query") {
                        core.request(GET_SAVESTATE_CONTEXT, &mut context);
                    }
                    core.observation.restored_temporary = context != 0;
                    trace(&format!("checkpoint restore={context}"));
                    // On this route both counters advance exactly once per frame.
                    if context != 0 {
                        if context != 2 || core.scenario != "state-context-checkpoints-fresh" {
                            super::SAVE_RAM.with(|ram| ram[0].set(frame as u8));
                        }
                        if core.scenario != "state-context-checkpoints-leak"
                            && !(context == 3 && core.scenario.ends_with("-rtc"))
                        {
                            super::RTC.with(|rtc| rtc[0].set(42u8.wrapping_add(frame as u8)));
                        }
                    }
                }
                if core.scenario == "state-memory-transient" {
                    super::SAVE_RAM.with(|ram| ram[0].set(1));
                }
                core.observation.restored = true;
                core.observation.previous_frame = false;
                accepted = true;
            }
        }
        trace(&format!(
            "restore size={size} accepted={accepted} frame={}",
            core.frame
        ));
        accepted
    })
}

// Legacy retro_disk_control_callback from libretro.h.
mod drive {
    use std::ffi::{CStr, c_char};

    use super::with_core;

    #[repr(C)]
    pub(super) struct Callbacks {
        eject: extern "C" fn(bool) -> bool,
        ejected: extern "C" fn() -> bool,
        index: extern "C" fn() -> u32,
        insert: extern "C" fn(u32) -> bool,
        count: extern "C" fn() -> u32,
        replace: Option<extern "C" fn(u32, *const super::GameInfo) -> bool>,
        add: Option<extern "C" fn() -> bool>,
    }

    extern "C" fn eject(open: bool) -> bool {
        with_core(|core| core.observation.tray_open = open);
        true
    }
    extern "C" fn ejected() -> bool {
        with_core(|core| core.observation.tray_open)
    }
    extern "C" fn index() -> u32 {
        with_core(|core| core.frame)
    }
    extern "C" fn insert(index: u32) -> bool {
        if !ejected() || index >= count() {
            return false;
        }
        with_core(|core| core.frame = index);
        true
    }
    extern "C" fn count() -> u32 {
        2
    }
    pub(super) const CALLBACKS: Callbacks = Callbacks {
        eject,
        ejected,
        index,
        insert,
        count,
        replace: None,
        add: None,
    };

    // The same drive through retro_disk_control_ext_callback.
    #[repr(C)]
    pub(super) struct Playlist {
        legacy: Callbacks,
        set_initial: extern "C" fn(u32, *const c_char) -> bool,
        path: extern "C" fn(u32, *mut c_char, usize) -> bool,
        label: extern "C" fn(u32, *mut c_char, usize) -> bool,
    }

    const PATHS: [&CStr; 2] = [c"/games/one.bin", c"/games/two.bin"];

    extern "C" fn set_initial(index: u32, path: *const c_char) -> bool {
        // SAFETY: The frontend passes a terminated string for this call.
        let path = unsafe { CStr::from_ptr(path) };
        let known = PATHS.get(index as usize) == Some(&path);
        if known {
            with_core(|core| core.observation.first_disc = index);
        }
        known
    }
    extern "C" fn text(index: u32, out: *mut c_char, len: usize) -> bool {
        let Some(path) = PATHS.get(index as usize) else {
            return false;
        };
        let bytes = path.to_bytes_with_nul();
        if bytes.len() > len {
            return false;
        }
        // SAFETY: The frontend's buffer holds len bytes, which are enough.
        unsafe { std::ptr::copy_nonoverlapping(bytes.as_ptr(), out.cast(), bytes.len()) };
        true
    }
    pub(super) const PLAYLIST: Playlist = Playlist {
        legacy: CALLBACKS,
        set_initial,
        path: text,
        label: text,
    };
}
