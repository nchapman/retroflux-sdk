# SPDX-License-Identifier: MIT
"""Exchange public GB and NES checkpoints between native Rust and wasm32.

mise exec -- python3 -B tools/rollback/check.py --gb ../retroflux-gb --nes ../retroflux-nes

Both paths authorize native execution. Requires Node, wasm32-unknown-unknown
and cached Cargo dependencies. No games, saves or local Lab configuration.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
SDK = 'https://github.com/nchapman/retroflux-sdk.git'
WASM = 'wasm32-unknown-unknown'
# Pilot channels peak at a single NES image (~230 KiB), not the SDK state limit.
MAX_CHANNEL = 1024 * 1024


def sdk_revision(core, path):
    manifest = tomllib.loads((path / 'Cargo.toml').read_text())
    sdk = manifest['workspace']['dependencies']['retroflux-sdk']
    if (manifest['package']['name'] != f'retroflux-{core}'
            or manifest['dependencies']['retroflux-sdk'] != {'workspace': True}
            or not isinstance(sdk, dict) or sdk.get('git') != SDK
            or not re.fullmatch('[0-9a-f]{40}', sdk.get('rev', ''))):
        raise ValueError(f'{core}: expected the port with a published SDK Git pin')
    return sdk['rev']


def prepare(work, ports, *, name, main, wasm=False, extra=''):
    revisions = {sdk_revision(core, path) for core, path in ports.items()}
    if len(revisions) != 1:
        raise ValueError('GB and NES must pin the same SDK revision')
    revision = revisions.pop()
    print(f'Building diagnostics at SDK {revision}', file=sys.stderr, flush=True)
    # Cargo runs outside the supplied workspaces, including for the two locked generators.
    env = dict(os.environ, CARGO_TARGET_DIR=str(work / 'target'), CARGO_NET_OFFLINE='true')

    def cargo(*args):
        subprocess.run(['cargo', '--quiet', *args], cwd=work, env=env, stdout=sys.stderr,
                       check=True, timeout=600)

    dependencies = [f'retroflux-sdk = {{ git = "{SDK}", rev = "{revision}" }}']
    for core, path in ports.items():
        cargo('run', '--locked', '--release', '--example', 'conformance',
              '--manifest-path', path / 'Cargo.toml', '--',
              *(['--rtc'] if core == 'gb' else []), work / f'probe.{core}')
        quoted = json.dumps(str(path), ensure_ascii=False)
        dependencies.append(f'retroflux-{core} = {{ path = {quoted} }}')

    (work / 'src').mkdir()
    shutil.copyfile(HERE / main, work / 'src/main.rs')
    if wasm:
        shutil.copyfile(HERE / 'lib.rs', work / 'src/lib.rs')
    library = '[lib]\ncrate-type = ["cdylib", "rlib"]' if wasm else ''
    (work / 'Cargo.toml').write_text(f'''[workspace]
[package]
name = "{name}"
version = "0.0.0"
edition = "2024"
publish = false
{library}
[dependencies]
''' + '\n'.join(dependencies) + '\n' + extra)
    return cargo


def build(work, ports):
    cargo = prepare(work, ports, name='peer', main='main.rs', wasm=True)
    cargo('build', '--release', '--bin', 'peer')
    cargo('rustc', '--locked', '--release', '--lib', '--target', WASM,
          '--', '-C', 'link-arg=-zstack-size=8388608')


def trace(core, stream, end):
    result = {}
    for step in range(60, end + 1):
        channels = ['state', 'system', 'video_ram', 'battery', 'rtc']
        if step > 60:
            channels.extend(['pixels', 'audio'])
        for channel in channels:
            header = stream.read(4)
            size = int.from_bytes(header, 'little')
            if size > MAX_CHANNEL:
                raise ValueError(f'{core} step {step} {channel}: oversized channel ({size} bytes)')
            data = stream.read(size)
            optional = channel == 'rtc' and core == 'nes'
            if len(header) != 4 or len(data) != size or (not data and not optional):
                raise ValueError(f'{core} step {step} {channel}: missing or truncated channel')
            result[step, channel] = data
    return result


def compare(label, expected, actual):
    for (step, channel), left in expected.items():
        right = actual[step, channel]
        if left != right:
            where = f'{label} step {step} {channel}'
            if len(left) != len(right):
                raise ValueError(f'{where} length: {len(left)} vs {len(right)}')
            index = next(i for i, byte in enumerate(left) if byte != right[i])
            raise ValueError(f'{where} byte {index}: {left[index]} vs {right[index]}')
    print(f'PASS {label}')


def check_prediction(core, clean, predicted):
    for channel in ('state', 'system', 'video_ram', 'battery', 'rtc'):
        if predicted[60, channel] != clean[60, channel]:
            raise ValueError(f'{core}: independent load differed at step 60 {channel}')
    for channel in ('state', 'battery', 'rtc'):
        if not clean[60, channel]:  # NES has no RTC.
            continue
        if predicted[60, channel] == predicted[63, channel]:
            raise ValueError(f'{core}: prediction did not advance {channel}')
        if predicted[63, channel] == clean[63, channel]:
            raise ValueError(f'{core}: input did not change {channel} at step 63')


def exchange(work, core):
    native = [work / 'target/release/peer', core]
    wasm = ['node', HERE / 'wasm.cjs', work / 'target' / WASM / 'release/peer.wasm', core]

    def run(command, checkpoint=b''):
        with tempfile.TemporaryFile(dir=work) as stream:
            subprocess.run(command, cwd=work, input=checkpoint, stdout=stream, check=True, timeout=120)
            stream.seek(0)
            predicted = trace(core, stream, 63) if checkpoint else None
            corrected = trace(core, stream, 72)
            if stream.read(1):
                raise ValueError(f'{core}: trailing trace bytes')
            return predicted, corrected

    _, native_clean = run(native)
    _, wasm_clean = run(wasm)
    compare(f'{core} uninterrupted native vs wasm32', native_clean, wasm_clean)
    wasm_wrong, wasm_replay = run(wasm, native_clean[60, 'state'])
    native_wrong, native_replay = run(native, wasm_clean[60, 'state'])
    compare(f'{core} predictions native vs wasm32', native_wrong, wasm_wrong)
    check_prediction(core, native_clean, native_wrong)
    compare(f'{core} native -> wasm32', native_clean, wasm_replay)
    compare(f'{core} wasm32 -> native', wasm_clean, native_replay)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for core in ('gb', 'nes'):
        parser.add_argument(f'--{core}', required=True, type=Path, help=f'trusted retroflux-{core} checkout')
    ports = {core: path.resolve() for core, path in vars(parser.parse_args()).items()}
    try:
        with tempfile.TemporaryDirectory(prefix='rollback-') as directory:
            work = Path(directory).resolve()
            build(work, ports)
            for core in ports:
                exchange(work, core)
    except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'Rollback exchange failed: {error}')


if __name__ == '__main__':
    main()
