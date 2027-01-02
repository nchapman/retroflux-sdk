# Measure native checkpoint costs

Use two trusted port checkouts and the Rust toolchain selected by `mise`.
The commands build and execute native code, including build scripts. They
use public diagnostic cartridges generated offline, not a ROM collection,
firmware, save directory or Lab configuration. Cache the Cargo dependencies
first. Use Python 3.11 or newer.

```sh
mise run state:bench -- --gb ../retroflux-gb --nes ../retroflux-nes > states.jsonl
mise run state:check -- --gb ../retroflux-gb --nes ../retroflux-nes
```

These answer different questions:

- `state:bench` measures changes to **this SDK checkout**. Both generators
  use the ports' common published SDK pin and locked dependencies. A temporary
  Cargo workspace builds both guests and the test host against local SDK
  sources, checks its lock for stray published Retroflux dependencies and
  removes all temporary builds on exit. Neither port's manifest is changed.
- `state:check` runs the [native and wasm32 exchange](conformance.md#replay-corrected-inputs)
  at **the published pin**, not the local SDK. It also needs Node and the
  `wasm32-unknown-unknown` Rust target. Use ports with both system and video
  RAM views. This is an interchange check, not a timing measurement.

## Read a report

`state:bench` writes eight JSON lines: one per GB/NES, normal/rollback and
capture/restore combination. `--operations 64` is a smoke test; use the
default 4096 or more to measure. The GB clock uses emulated time.

1. Advance 60 neutral steps. Prepare distinct states at steps 60, 63, 66
   and 69, with three further steps following each. Capture into differently
   filled buffers. Restore in reverse order, recapture and compare each
   continuation with uninterrupted execution. Check storage separately:
   normal restore must preserve newer storage, then the harness supplies the
   matching battery and clock for replay; rollback must restore them itself.
2. Check a fresh load against the first state. Warm up for 64 operations per
   case. Capture in blocks of up to 16 calls into a reusable exact-size buffer,
   alternating the source state between blocks. Restore cycles through all
   four inputs. Do not time setup, input, emulation, buffer construction,
   assertions or hashing.
3. Measure individual calls with a monotonic clock in a release build. Run
   the same cases in a separate allocation-instrumented release build. Reject
   disagreement on case order, operation counts, sizes or verification digests.
   The digest covers state bytes, persistence, replayed system RAM, video and
   audio. It is not a hash of the timings.

Compare `state_bytes`, nearest-rank `p50_ns` and `p95_ns`, `mean_ns` and
`ops_per_second`. `mib_per_second` counts encoded bytes, not physical memory
traffic: a larger encoding can look faster. Allocation totals and `_per_op`
values count allocator activity **inside** the calls, not peak memory. A
restore can allocate even if capture does not, e.g. to stage an atomic decode.

For a comparison, freeze port revisions and options, use the same toolchain,
host, power mode and operation count, and alternate checkout order across
multiple runs. If any case sums to less than 10 ms in `elapsed_ns`, increase
`--operations` on both sides. Investigate changed digests or sizes before
comparing speed. Review wire changes explicitly; don't treat a different
workload as a speedup.

This is a single-checkout diagnostic, not an automatic `--base` gate. It
doesn't measure frontend copies, rewind compression, network latency, the
cost of executing extra frames or real-game frame budgets. Pair it with port
frame benchmarks, [compiled checks](export-conformance.md) and separate
[frontend qualification](retroarch-pilots.md).
