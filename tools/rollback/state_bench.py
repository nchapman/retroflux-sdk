# SPDX-License-Identifier: MIT
"""Benchmark this SDK checkout with two trusted public diagnostic generators.

python3 -B tools/rollback/state_bench.py --gb ../retroflux-gb --nes ../retroflux-nes

Both paths authorize native execution. Requires cached Cargo dependencies.
Writes eight JSON lines to stdout. No wasm, game files or Lab configuration.
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

if __package__:
    from .check import HERE, SDK, prepare
else:
    from check import HERE, SDK, prepare

CASES = [f'{core}/{context}/{operation}'
         for core in ('gb', 'nes') for context in ('normal', 'rollback')
         for operation in ('capture', 'restore')]
COUNTERS = ('allocations', 'reallocations', 'deallocations', 'bytes_allocated')


def build(work, ports):
    crates = HERE.parents[1] / 'crates'

    def local(name):
        path = json.dumps(str(crates / f'retroflux-{name}'), ensure_ascii=False)
        return f'retroflux-{name} = {{ path = {path} }}'

    # Only the locked generators use the published SDK. Patch the guests too.
    patches = '\n'.join(local(name) for name in ('sdk', 'state', 'cpu', 'dsp'))
    cargo = prepare(work, ports, name='state-bench', main='state_bench.rs', extra=f'''
blake3 = "1.8"
serde_json = "1"
stats_alloc = {{ version = "0.1.10", optional = true }}
{local('test-host')}
[patch."{SDK}"]
{patches}
''')
    cargo('generate-lockfile')
    lock = tomllib.loads((work / 'Cargo.lock').read_text())
    if any(p['name'].startswith('retroflux-') and 'source' in p for p in lock['package']):
        raise ValueError('expected only local Retroflux dependencies')
    binary = work / 'target/release/state-bench'
    cargo('build', '--locked', '--release', '--features', 'stats_alloc')
    instrumented = work / 'instrumented'
    shutil.copy(binary, instrumented)
    cargo('build', '--locked', '--release')
    return binary, instrumented


def report(timing, allocation, operations):
    rows = []
    for case, timed, counted in zip(CASES, timing, allocation, strict=True):
        size, digest = timed['state_bytes'], timed['digest']
        if (type(size) is not int or size <= 0 or not re.fullmatch('[0-9a-f]{64}', digest)
                or any(row['case'] != case or row['operations'] != operations
                       or row['state_bytes'] != size or row['digest'] != digest
                       for row in (timed, counted))):
            raise ValueError(f'{case}: inconsistent benchmark passes')
        samples = timed['samples_ns']
        if (len(samples) != operations or any(type(t) is not int or t < 0 for t in samples)
                or not sum(samples)):
            raise ValueError(f'{case}: invalid samples')
        samples = sorted(samples)
        elapsed = sum(samples)
        rate = operations * 1e9 / elapsed
        row = dict(case=case, operations=operations, state_bytes=size, digest=digest,
                   elapsed_ns=elapsed, mean_ns=elapsed / operations, ops_per_second=rate,
                   mib_per_second=rate * size / 2**20)
        for p in (50, 95):
            row[f'p{p}_ns'] = samples[(operations * p - 1) // 100]
        for key in COUNTERS:
            total = counted[key]
            if type(total) is not int or total < 0:
                raise ValueError(f'{case}: invalid {key}')
            row[key] = total
            row[f'{key}_per_op'] = total / operations
        rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for core in ('gb', 'nes'):
        parser.add_argument(f'--{core}', required=True, type=Path, help=f'trusted retroflux-{core} checkout')
    parser.add_argument('--operations', type=int, default=4096, help='samples per case (default: 4096)')
    args = parser.parse_args()
    if not 4 <= args.operations <= 1_000_000:
        parser.error('--operations must be between 4 and 1000000')
    ports = {core: getattr(args, core).resolve() for core in ('gb', 'nes')}
    try:
        with tempfile.TemporaryDirectory(prefix='state-bench-') as directory:
            work = Path(directory).resolve()

            def run(binary):
                output = subprocess.check_output([binary, str(args.operations)], cwd=work, timeout=600)
                return [json.loads(line) for line in output.splitlines()]

            binary, instrumented = build(work, ports)
            for row in report(run(binary), run(instrumented), args.operations):
                print(json.dumps(row))
    except (KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'State benchmark failed: {error}')


if __name__ == '__main__':
    main()
