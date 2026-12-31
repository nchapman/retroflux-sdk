# SDK crate review

See [workspace boundaries](architecture.md#workspace-boundaries) for the current
packages. The [original review and decision log](https://github.com/nchapman/retroflux/blob/c86a574b6047672bc5b430201db75924fea4866c/docs/crate-review.md)
records the ports, revisions, measurements and follow-ups from the combined
workspace. Its package inventory and open work are historical, not a checklist
for this repository.

## How to evaluate a boundary

1. Identify actual consumers in the SDK, Pulse, Lab, generated starters and
   independent emulator ports. Check normal and development dependencies,
   features, generated code and the compiled export. A workspace dependency
   alone isn't evidence of use.
2. Ask why a package must build, ship or be tested independently. Keep guest
   timing, state formats and license-specific behavior with their owners.
   Don't merge implementations just because they look similar.
3. [Trace the capability](design.md#trace-a-capability-across-the-platform)
   from the core and host APIs through native execution, import, export and
   Lab. Identify unsupported paths. Check [source provenance](clean-room.md)
   before relying on external behavior.
4. Test the affected consumers against the same workloads. Distinguish an
   [adapter check](native-comparison.md#test-a-native-core-against-its-export)
   from [emulator parity](diff.md#establish-port-parity) and performance.
   Keep temporary dependency overrides local until the [new pin is public](releases.md#after-the-sdk-commit-is-public).
