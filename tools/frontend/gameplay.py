"""Check recovery near reviewed input changes. Never create or modify a recording."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from .pilots import PILOTS


ROOT = Path(__file__).resolve().parents[2]
GB_OPTIONS = ('retroflux_gb_colorization=Manual', 'retroflux_gb_color_correction=Disabled',
              'retroflux_gb_rtc=Emulated', 'retroflux_gb_mix_frames=Disabled',
              'retroflux_gb_rumble_level=0')


def routes(root, selected):
    plan = json.loads((root / 'gameplay.json').read_bytes())['cases']
    pins = json.loads((root / 'baseline.json').read_bytes())
    ids = {case['id'] for case in plan}
    if (not ids or len(ids) != len(plan) or ids != set(pins['reviewed'])
            or ids != set(pins['recordings_sha256'])):
        raise ValueError('incomplete or duplicate gameplay inventory')
    if selected is not None and selected not in ids:
        raise ValueError('unknown case')
    for case in plan:
        name = case['id']
        if selected is not None and selected != name:
            continue
        recording = (root / case['recording']).resolve()
        content = Path(case['content']).relative_to('roms')
        if not recording.is_relative_to(root.resolve()) or '..' in content.parts:
            raise ValueError('nonportable route')
        if hashlib.sha256(recording.read_bytes()).hexdigest() != pins['recordings_sha256'][name]:
            raise ValueError(f'{name}: recording differs from reviewed input')
        milestone, = case['milestones']
        yield name, recording, content, milestone['frame']


def inventory(lab, route):
    name, recording, _, target = route
    # Lab validates the logical checksum even for a prefix. The initial entry
    # in inspect is the held state at power-on, not a change from a prior step.
    def read(command):
        result = subprocess.run([lab, 'recording', command, '--json', recording],
                                capture_output=True, timeout=30, check=True)
        return json.loads(result.stdout)

    info = read('verify')
    if not info['verified'] or not 1 <= target <= info['frames']:
        raise ValueError(f'{name}: invalid recording or milestone')
    frames = (step['frame'] for step in read('inspect')['changes'])
    eligible = (frame for frame in frames if 1 < frame <= info['frames'] - 59 and abs(frame - target) <= 120)
    first = min(eligible, key=lambda frame: (abs(frame - target), frame), default=None)
    if first is None:
        return None
    return dict(first_frame=first, recording_checksum=info['checksum'], content_id=info['content_id'])


def check(lab, core, guest, route, library):
    name, recording, relative, target = route
    content = library / relative
    if not content.is_file():
        return 'blocked', {'reason': 'missing content'}
    expected = inventory(lab, route)
    if expected is None:
        return 'blocked', {'reason': 'no eligible input edge'}
    options = ('retroflux_nes_audio=reference',) if guest == 'nes' else GB_OPTIONS
    args = [lab, 'conformance', '--core', core, '--content', content, '--replay-input', recording,
            '--near', str(target), *(f'--set-option={option}' for option in options)]
    try:
        run = subprocess.run(args, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired:
        return 'blocked', {'reason': 'timeout'}
    if run.returncode:
        # Child diagnostics may include private paths. Never include them in a report.
        print(f'{name}: {run.stderr.decode(errors="replace")[-600:]}', file=sys.stderr)
        return 'failed', {'reason': 'conformance rejected'}
    result = json.loads(run.stdout)
    if (result['status'] != 'passed' or result['core'] != PILOTS[guest].name
            or any(result[key] != value for key, value in expected.items())):
        raise ValueError(f'{name}: unexpected Lab response')
    return 'passed', {'result': result}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('guest', choices=PILOTS)
    parser.add_argument('--lab', type=Path, default=ROOT / 'target/release/retroflux-lab')
    parser.add_argument('--case', help='one reviewed shared case ID (default: complete set)')
    parser.add_argument('--inventory', action='store_true', help='validate recordings only; no games or core')
    parser.add_argument('--core', type=Path, help='trusted self-contained release dylib or shared library')
    parser.add_argument('--library', type=Path, help='authorized directory of matching content')
    args = parser.parse_args(argv)
    if args.inventory and (args.core or args.library):
        parser.error('inventory must not specify --core or --library')
    if not args.inventory and not (args.core and args.library):
        parser.error('provide --core and --library or use --inventory')
    guest = args.guest
    try:
        cases = list(routes(ROOT / 'regressions' / guest, args.case))
        if args.inventory:
            ready = sum(inventory(args.lab, case) is not None for case in cases)
            print(json.dumps(dict(guest=guest, verified=len(cases), eligible_edges=ready,
                                  no_window=len(cases) - ready)))
            return 0
        counts = Counter()
        with tempfile.TemporaryDirectory() as tmp:
            core = Path(tmp) / args.core.name
            data = args.core.read_bytes()
            core.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            for route in cases:
                status, details = check(args.lab, core, guest, route, args.library)
                counts[status] += 1
                print(json.dumps(dict(guest=guest, suite=f'shared-{guest}', id=route[0],
                                      case='recording', core_sha256=digest, status=status, **details)),
                      flush=True)
        return 2 if counts['blocked'] else int(bool(counts['failed']))
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'Cannot qualify {guest}: {exc}\n')


if __name__ == '__main__':
    sys.exit(main())
