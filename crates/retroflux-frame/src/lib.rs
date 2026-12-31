//! Shared frame conversion, orientation and transport for hosts and comparisons.
//! A host chooses its own presenter; software capture needs no device.

pub mod frame_shader;
mod rotation;
mod software;
pub mod surface;

pub use rotation::Rotation;
#[cfg(feature = "gpu")]
pub use software::FrameIdentity;
pub use software::channel::{FramePublisher, FrameReceiver, FrameTiming, frame_channel};
#[cfg(feature = "gles")]
pub use software::{GlesFrame, GlesReady};
pub use software::{Image as SoftwareImage, Scale, SoftwareVideo, Upload, Viewport};
