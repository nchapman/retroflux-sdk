# Retroflux SDK changes

## Unreleased

- Separate the emulator development workspace, Lab, Pulse, loader and core
  packaging tools from the Retroflux applications.
- Import `AudioRecorder`, `FrameRecorder`, `AvHistory`, `run_steps`, `ScriptedInput`
  and `Snapshot` from `retroflux_test_host` in native and export tests.
- Share frame conversion and transport in `retroflux-frame`. The player owns
  presentation, input devices, audio playback and save policy.
- Exported cores that describe analog controls now advertise their pads without
  `Emulator::JOYPAD_PORTS`.
- Recompiled code can reach a third `Region` directly. `Parts::regions` and
  `Access::extra` now have three entries: leave the last one empty (`&mut []`) or
  0 without one.
- Restrict temporary checkpoints and rollback at runtime with
  [live capability checks](docs/sdk-execution.md#choose-the-guarantee-not-just-a-buffer-size).
  The libretro export keeps a fixed buffer size for the lifetime of the load.
- Capture and restore temporary checkpoints, inspect live RAM mappings and
  forward emulator cheats through `LibretroSession`. Lab can now
  [check compiled exports](docs/export-conformance.md) and distinguish
  [recorded cheat effects from oracle agreement](docs/retroarch-pilots.md#cheat-oracle-diagnostics).
- Vulkan renderers can [request any subset of the 55 base device features](docs/sdk-video.md#optional-vulkan-features)
  with `VkRequirements::with_features` and check `VkContext::enabled_features`.
  Anisotropic samplers have dedicated shortcuts. `VkRequirements` has a new
  `features` field, so build it from `GRAPHICS` or `GRAPHICS_COMPUTE`.

See the [shared history before the split](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/CHANGELOG.md).
