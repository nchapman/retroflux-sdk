# Retroflux SDK

Rust emulator authoring, verification and libretro interoperability. The
[workspace boundaries](docs/architecture.md) exclude the player and OS
device backends for playback. Keep one implementation for Lab and embedders.

## Commands

- `mise run check` gates code changes. For docs alone, stage new Markdown
  files before `mise run docs:check`; it uses Git's file list.
- `mise run lab -- new --help` [scaffolds a port](docs/scaffold.md).
  `mise run scaffold:check` also checks the published pin.
- `mise run lab -- playtest --help` and `mise run lab -- suite generate --help`
  cover [one route](docs/playtest.md) and [recording suites](docs/suites.md).
- Run `mise run bindings:check` after libretro ABI changes. For renderer work,
  compare software, direct and exported Pulse with `mise run sdk:graphics`.
  Report missing targets and device checks; don't disable features to pass.

## Conventions

- [Trace the whole capability](docs/design.md#trace-a-capability-across-the-platform)
  across author and embedder APIs, native, import, export and Lab. Identify
  unsupported paths explicitly. Loader support alone isn't SDK support.
- Read [RetroArch source](https://github.com/libretro/RetroArch) early for
  compatibility and architecture decisions. Distinguish its choices from
  the libretro contract. Cite the revision and test the result. See
  [research and provenance](docs/clean-room.md).
- Read the pinned emulator source and port behavior into idiomatic Rust.
  Record revision, license and attribution; respect file-specific terms and
  notices. Do not copy reference code or impose a black-box-only rule.
- Start with [port verification](docs/port-verification.md#first-session),
  the port's instructions, `mise tasks`, `retroflux.toml` and gameplay presets.
  Build a working power-on path early. Verify with targeted probes and frozen
  replay; don't wait for the full recording campaign.

### CPU changes

- For CPU toolkit, decoder, arithmetic, dispatch or execution-loop changes, run
  `mise run cpu:check` and follow the [performance gate](docs/cpu-performance.md).
  Compare with `mise run cpu:bench -- --base <known-good>` before repinning.
  For guest edits, also compare the guest itself with `bench:compare`.
- Check compiler and release-profile changes on the same workloads. Investigate
  confirmed slowdowns per CPU and document any accepted tradeoff. Never waive
  a digest or replay mismatch. After repinning, run `cpu:verify` on a trusted
  machine with explicit authorization for the local projects.

### Recompiler changes

- Run `mise run recompiler:check` and `mise run recompiler:bench -- --base <known-good>`,
  then [compare a guest](docs/recompiler.md#checking-a-change). Explain any case
  that got slower. Never waive another state.

### Recording gameplay

- Use the port’s existing tooling and approved AI playtester for new gameplay.
  [Project trials](docs/projects.md#prepare-a-new-trial) require `--player model`
  and an explicit `--endpoint`. [Standalone playtest](docs/playtest.md#ask-a-local-decision-model)
  can use `--player model --env-file .env`. The default `novelty` player is offline.
- If the approved model is unavailable or authorization is unclear, stop and
  report the blocker. Never substitute scripted inputs, a mock endpoint or
  an offline player for AI gameplay. The model flag alone doesn’t prove who played.
- Generate one pilot on the pinned reference. Inspect it and watch the replay
  before scaling up. Record the observed gameplay event and frame. Retry menu-only
  routes in a fresh trial; don’t count them toward a gameplay request.
- Freeze reviewed inputs and replay offline. Reference self-replay establishes
  reproducibility, not candidate parity.

## Boundaries

- Cores execute native code. Only use trusted builds and explicitly authorized
  local configuration. Model play sends screenshots to the decision service.
- Only commit reviewed, shareable controller inputs and portable pins under
  [regressions/](docs/regressions.md). Keep private trials, locks, reports, ROMs,
  firmware, saves, private paths, endpoints and credentials out of Git.
  Never print `.env` contents.
- Publish a verified SDK revision before repinning consumers. Never commit
  path overrides or unpublished revisions. See [release gates](docs/releases.md).
