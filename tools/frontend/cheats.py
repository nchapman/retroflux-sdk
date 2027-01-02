"""Replay exact local database entries against reviewed gameplay, without loading user saves."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from .cheat_assets import CheatAssets, SYSTEMS, require
from .gameplay import GB_OPTIONS, PILOTS, ROOT, inventory, routes


SNAPSHOT = '49fea458a9ec5597a0c173d281d739989be4f869ee9453860b6e111777f83d3f'
CHANNELS = ('video', 'audio', 'ram', 'storage', 'state')
FAMILIES = {'ram', 'genie', 'compare', 'group-ram', 'group-genie', 'mixed'}


def nes_part(part):
    if re.fullmatch('[01][0-9A-F]{3}:[0-9A-F]{2}', part):
        return 'ram'
    if len(part) in (6, 8) and all(c in 'APZLGITYEOXUKSVN' for c in part):
        return 'compare' if len(part) == 8 else 'genie'


def gb_part(part):
    if re.fullmatch('[0-9A-F]{3}-[0-9A-F]{3}(-[0-9A-F]{3})?', part):
        return 'compare' if len(part) == 11 else 'genie'
    if re.fullmatch('01[0-9A-F]{6}', part):
        addr = int(part[6:] + part[4:6], 16)
        if 0xc000 <= addr <= 0xfdff or 0xff80 <= addr <= 0xfffe:
            return 'ram'


# This is a syntax survey of the current port grammars. The probe always
# sends the original, unmodified file entry, never the parsed components.
GRAMMARS = {'nes': nes_part, 'gb': gb_part, 'gbc': gb_part}


def family(guest, code):
    if not code.isascii() or len(code) >= 1024 * 12:
        return None
    parts = re.split('[+;]', code.upper())
    if len(parts) > 1024:
        return None
    kinds = {GRAMMARS[guest](part) for part in parts}
    if None in kinds:
        return None
    if len(parts) == 1:
        return kinds.pop()
    if kinds == {'ram'}:
        return 'group-ram'
    return 'mixed' if 'ram' in kinds else 'group-genie'


def selection(guest, entries, requested):
    candidates = {i: kind for i, code in sorted(entries.items()) if (kind := family(guest, code))}
    if requested:
        require(len(set(requested)) == len(requested) and set(requested) <= candidates.keys(),
                'expected distinct candidate indices from an exact file')
        selected = requested
    else:
        first = {}
        for i, kind in candidates.items():
            first.setdefault(kind, i)
        selected = first.values()
    return Counter(candidates.values()), [dict(index=i, family=candidates[i]) for i in selected]


def observe(command, code, guest, expected):
    try:
        # Lab emits one JSON object. Discard potentially noisy core logs.
        child = subprocess.run([*command, f'--cheat-code={code}'], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=180)
    except subprocess.TimeoutExpired:
        return dict(status='blocked', reason='timeout')
    # The child's diagnostics may contain private paths or the code itself.
    if child.returncode:
        return dict(status='failed', reason='conformance rejected')
    result = json.loads(child.stdout)
    require(result['status'] == 'passed' and result['core'] == PILOTS[guest].name
            and result['window_frames'] == 60 and all(result[k] == v for k, v in expected.items()),
            'unexpected Lab identity or replay window')
    changes = {c: result[f'{c}_changed_frames'] for c in CHANNELS}
    require(all(type(n) is int and 0 <= n <= 60 for n in changes.values()), 'invalid frame count')
    return dict(status='passed', changes=changes)


def qualify(args, route, assets, core, digest):
    guest = args.guest
    name, recording, relative, target = route
    target = args.near or target
    file = assets.lookup(guest, relative.name)
    entries = file.entries if file else {}
    candidates, trials = selection(guest, entries, args.entry)
    row = dict(guest=guest, suite=f'shared-{guest}', id=name, case='database-cheats',
               core_sha256=digest, snapshot=assets.snapshot, file_sha256=file.sha256 if file else None,
               entries=len(entries), candidates=candidates, trials=trials)
    if not trials:
        return row
    content = args.library / relative
    expected = inventory(args.lab, (name, recording, relative, target))
    if not expected or not content.is_file():
        for trial in trials:
            trial.update(status='blocked', reason='missing content' if expected else 'no eligible input edge')
        return row
    row['window'] = expected
    options = ('retroflux_nes_audio=reference',) if guest == 'nes' else GB_OPTIONS
    command = [args.lab, 'conformance', '--core', core, '--content', content, '--replay-input', recording,
               '--near', str(target), *(f'--set-option={o}' for o in options)]
    for trial in trials:
        trial.update(observe(command, entries[trial['index']], guest, expected))
    return row


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('guest', choices=SYSTEMS)
    parser.add_argument('--assets', required=True, type=Path, help='authorized rfdb data/assets root')
    parser.add_argument('--snapshot', default=SNAPSHOT, help='local snapshot ID (never follows latest)')
    parser.add_argument('--lab', type=Path, default=ROOT / 'target/release/retroflux-lab')
    parser.add_argument('--core', required=True, type=Path, help='trusted standalone release export')
    parser.add_argument('--library', required=True, type=Path, help='authorized shared ROM directory')
    parser.add_argument('--case', help='one reviewed shared route ID')
    parser.add_argument('--entry', type=int, action='append', help='select a zero-based candidate index (repeatable)')
    parser.add_argument('--near', type=int, help='override the milestone for one case')
    args = parser.parse_args(argv)
    if (args.entry or args.near is not None) and not args.case:
        parser.error('--entry and --near require --case')
    if args.near is not None and not 1 <= args.near <= 100_000:
        parser.error('--near must be 1..100000')
    try:
        assets = CheatAssets(args.assets, args.snapshot)
        cases = list(routes(ROOT / 'regressions' / args.guest, args.case))
        statuses = Counter()
        with tempfile.TemporaryDirectory() as tmp:
            core = Path(tmp) / args.core.name
            data = args.core.read_bytes()
            core.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            for route in cases:
                row = qualify(args, route, assets, core, digest)
                statuses.update(t['status'] for t in row['trials'])
                print(json.dumps(row), flush=True)
        return 2 if statuses['blocked'] or not statuses else int(bool(statuses['failed']))
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        parser.exit(2, 'Cannot qualify cheats: check local inputs, pins, selection and Lab version.\n')


if __name__ == '__main__':
    raise SystemExit(main())
