//! Per-frame host intent and snapshot guarantees. Neither is guest input.

/// Whether this invocation can produce one-shot effects. Output is independent:
/// a speculative frame can be the one the player sees.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum ExecutionPhase {
    #[default]
    Retained,
    /// Re-execute with corrected input, replacing the earlier state.
    Replay,
    /// The caller will discard the resulting machine state.
    Speculative,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ThrottleMode {
    Normal,
    FrameStepping,
    FastForward,
    SlowMotion,
    Rewinding,
    Vsync,
    Unblocked,
}

/// The host's pacing target, not a clock for the guest.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Throttle {
    pub mode: ThrottleMode,
    /// Target calls per second, or zero for an unspecified rate.
    pub rate: f32,
}

/// Intent for a single step. Defaults to ordinary playback with both outputs.
/// A disabled output may skip presentation, never the guest work that affects
/// future frames. Never derive machine state from timing hints or client identity.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Execution {
    pub phase: ExecutionPhase,
    pub audio: bool,
    pub video: bool,
    pub throttle: Option<Throttle>,
    /// Preferred host output rate in Hz, not the core's current sample rate.
    pub target_sample_rate: Option<u32>,
    /// Local client index for frontend-managed netplay; zero is the host.
    pub netplay_client: Option<u32>,
}

impl Default for Execution {
    fn default() -> Self {
        Self {
            phase: ExecutionPhase::Retained,
            audio: true,
            video: true,
            throttle: None,
            target_sample_rate: None,
            netplay_client: None,
        }
    }
}

/// Contract promised for loads with a nonzero machine state size.
/// Restores require the checkpoint's AV mode. Don't promise exact rollback
/// across mode changes: restore cannot renegotiate with the host.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum StateSupport {
    /// Ordinary saves only. No promise of frame-exact replay.
    #[default]
    Basic,
    /// Complete local snapshots when [`crate::Emulator::checkpoints_available`].
    /// A host that uses
    /// `Normal` for rewind still leaves persistent storage untouched.
    Serialized,
    /// Corrected inputs replay identically across compatible peers. Requires
    /// [`StatePortability::Portable`] and canonical [`StateContext::Rollback`]
    /// bytes. Verify both the encoding and replay before opting in. Restrict
    /// incompatible loads or options with [`crate::Emulator::rollback_available`].
    Deterministic,
}

/// Additional restrictions on transferring snapshots. Fixed for the core.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum StatePortability {
    /// Compatible builds can exchange states across host architectures.
    /// A fixed little- or big-endian encoding is not an endian restriction.
    #[default]
    Portable,
    /// Loading requires the same host byte order as saving.
    SameEndian,
    SamePlatform,
    /// All raw snapshots are local to the originating load. Persistent
    /// [`retroflux_core::SaveState`] operations and second-instance use are unavailable.
    SameSession,
}

/// How a snapshot will be used. Normal saves deliberately leave persistent
/// storage alone. Temporary snapshots of serialized and deterministic cores
/// include SDK-managed storage so resimulation starts from the same bytes.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum StateContext {
    #[default]
    Normal,
    /// Rewind or runahead within this exact instance.
    SameInstance,
    /// Runahead in another instance of the same binary.
    SameBinary,
    /// Peer rollback. The same checkpoint must encode identically on compatible
    /// hosts, including storage. Use fixed widths and a documented byte order
    /// (little or big), independent of the host. Write every byte, including
    /// padding. Never serialize host pointers or native struct layouts.
    ///
    /// Unlike libretro's big-endian-only wording, Retroflux accepts either
    /// fixed order. Export preserves the core's bytes without conversion.
    Rollback,
}
