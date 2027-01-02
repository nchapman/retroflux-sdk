"""Qualify trusted macOS libretro exports against a trusted RetroArch nightly."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from . import checks, latency
from .pilots import PILOTS
from .session import launch, start


CASES = ('states', 'rewind', 'frontend-cheat', 'core-cheat', 'latency')
# A slot round trip is deliberately weaker than a counter-checked pilot.
SMOKE = {
    'gba': ('retroflux-gba', 'gba'),
    'snes': ('Retroflux SNES', 'sfc'),
    'p8': ('retroflux-p8', 'p8.png'),
    'md': ('retroflux-md', 'md'),
    'dc': ('retroflux-dc', None),
    'ng': ('retroflux-ng', None),
}


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def report(app_hash, core, content, guest, case, result):
    print(json.dumps(dict(guest=guest, case=case, status='passed', result=result,
                          frontend_sha256=app_hash, core_sha256=core,
                          content_sha256=hashlib.sha256(content[1]).hexdigest() if content else None)),
          flush=True)


def smoke(app, core, guest, content):
    name, ext = SMOKE[guest]
    title = {'p8.png': 'probe.p8', None: ''}.get(ext, 'probe')
    status = re.escape(f'GET_STATUS PAUSED {name},{title}')
    with launch(app, core, content) as ra:
        ra.run(10)
        ra.expect('GET_STATUS', status)
        ra.slot('SAVE')
        ra.run(10)
        ra.slot('LOAD')
        ra.run(2)
        ra.expect('GET_STATUS', status)
    return {'slot': 1, 'counter_verified': False}


def missing_bios(app, core, content):
    # A path is required to reach the firmware check. The blank sectors are
    # deliberately not a bootable disc, and no firmware is supplied.
    with start(app, core, content) as ra:
        ra.reply(re.escape('[libretro ERROR] missing required firmware scph5501.bin: file not found'))
        ra.reply(re.escape('[ERROR] [Content] Failed to load content.'))
        checks.require(ra.process.wait(timeout=8), 1, 'missing BIOS exit')
    return {'firmware': 'scph5501.bin', 'booted': False}


def pilot_case(case, app, core, pilot):
    if case == 'latency':
        return latency.check(app, core, pilot)
    if case in ('core-cheat', 'frontend-cheat'):
        return checks.cheats(app, core, pilot, native=case == 'core-cheat')
    return {'states': checks.states, 'rewind': checks.rewind}[case](app, core, pilot)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, required=True, help='trusted RetroArch.app bundle')
    commands = parser.add_subparsers(dest='command', required=True)
    pilots = commands.add_parser('pilots', help='full checks with generated cartridges')
    pilots.add_argument('--nes', type=Path, help='trusted NES release dylib')
    pilots.add_argument('--gb', type=Path, help='trusted GB release dylib (runs both DMG and CGB)')
    pilots.add_argument('--case', action='append', choices=CASES, help='repeatable; default: all')
    slot = commands.add_parser('smoke', help='load and slot smoke only; no parity claim')
    slot.add_argument('guest', choices=SMOKE)
    slot.add_argument('--core', type=Path, required=True, help='trusted release dylib')
    slot.add_argument('--diagnostic', type=Path, help='generated fixture, omitted for DC/NG')
    failure = commands.add_parser('psx-missing-bios', help='negative load test only; no PSX boot')
    failure.add_argument('--core', type=Path, required=True, help='trusted PSX release dylib')
    args = parser.parse_args(argv)
    if sys.platform != 'darwin':
        parser.error('requires macOS portable bundle and sandbox-exec')
    app = args.app.resolve()
    exe = app / 'Contents/MacOS/RetroArch'
    if not exe.is_file():
        parser.error('pass the path to a trusted RetroArch.app')
    if args.command == 'pilots':
        if not (args.gb or args.nes):
            parser.error('specify --gb and/or --nes')
    elif args.command == 'smoke':
        ext = SMOKE[args.guest][1]
        if ext is None and args.diagnostic:
            parser.error('DC/NG only test the no-content fixture')
        if ext and (not args.diagnostic or not args.diagnostic.name.endswith('.' + ext)):
            parser.error(f'pass a generated .{ext} file with --diagnostic')
    try:
        subprocess.run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app],
                       check=True, timeout=60)
        app_hash = digest(exe)
        if args.command == 'psx-missing-bios':
            content = ('bin', bytes(2352 * 16))
            core_hash = digest(args.core)
            result = missing_bios(app, args.core, content)
            report(app_hash, core_hash, content, 'psx', 'missing-bios', result)
        elif args.command == 'smoke':
            content = (ext, args.diagnostic.read_bytes()) if ext else None
            core_hash = digest(args.core)
            result = smoke(app, args.core, args.guest, content)
            report(app_hash, core_hash, content, args.guest, 'smoke', result)
        else:
            for guest, pilot in PILOTS.items():
                core = args.nes if guest == 'nes' else args.gb
                if core:
                    core_hash = digest(core)
                    for case in args.case or CASES:
                        print(f'Checking {guest}/{case}', file=sys.stderr)
                        result = pilot_case(case, app, core, pilot)
                        report(app_hash, core_hash, pilot.content(), guest, case, result)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        parser.exit(1, f'RetroArch qualification failed: {exc}\n')


if __name__ == '__main__':
    main()
