"""Render offline frontend JSONL evidence as a Markdown compatibility matrix."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

from . import cheat_oracle
from .__main__ import CASES, SMOKE
from .cheats import CHANNELS, FAMILIES, GRAMMARS
from .netplay import DIAGNOSTIC, controller_rom
from .pilots import PILOTS
from .session import NIGHTLY_SHA256


GUESTS = (*PILOTS, *SMOKE, 'psx')


def require(condition):
    if not condition:
        raise ValueError('invalid or conflicting evidence')


def digest(value):
    require(re.fullmatch('[0-9a-fA-F]{64}', value))
    return value.lower()


def invalid_constant(_):
    raise ValueError('non-JSON number')


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def stock(row):
    guest, case, result = row['guest'], row['case'], row['result']
    require(row['status'] == 'passed' and isinstance(result, dict))
    content = row['content_sha256']
    if case == 'smoke':
        require(guest in SMOKE and result == dict(slot=1, counter_verified=False))
        require(type(result['slot']) is int and result['counter_verified'] is False)
        if SMOKE[guest][1] is None:
            require(content is None)
        else:
            digest(content)
        return 'slot smoke only'
    if case == 'missing-bios':
        require(guest == 'psx' and digest(content) == hashlib.sha256(bytes(2352 * 16)).hexdigest())
        require(result == dict(firmware='scph5501.bin', booted=False) and result['booted'] is False)
        return 'missing BIOS rejected; no boot'

    pilot = PILOTS[guest]
    require(case in CASES and digest(content) == hashlib.sha256(pilot.content()[1]).hexdigest())
    if case.endswith('-cheat'):
        require(result == dict(handler=case.split('-')[0], toggle='on/off/on'))
        return 'on/off/on'
    if case == 'latency':
        digest(row['tracer_sha256'])
        # Two edges require secondary resync; any steady frame may also resync.
        syncs = result['secondary']['restore']
        require(2 <= syncs <= 6 and result == dict(
            baseline=dict(retained=6), single=dict(retained=6, save=6, speculative=12, restore=6),
            secondary=dict(retained=6, save=syncs, speculative=6 + syncs, restore=syncs),
            preemptive=dict(retained=6, save=8, restore=2, replay=4)))
        require(all(type(n) is int for counts in result.values() for n in counts.values()))
        return (f'6 retained/mode; single 12, secondary {6 + syncs} speculative '
                f'({syncs} resyncs); preemptive 4 replayed')
    require(all(type(n) is int for n in result.values()))
    if case == 'states':
        require(result == dict(map_rows=len(pilot.regions), replay_frames=30))
        return f'30 replayed; {len(pilot.regions)} map rows'
    require(case == 'rewind' and result.keys() == {'rewound', 'replay_counter'})
    require(result['rewound'] == 60 and 0 <= result['replay_counter'] <= 255)
    return '60 frames'


def loopback(row):
    rom = controller_rom(PILOTS[row['guest']])
    require(digest(row['frontend_sha256']) == DIAGNOSTIC)
    require(digest(row['content_sha256']) == hashlib.sha256(rom).hexdigest())
    corrections, frames, matches = row['corrections'], row['corrected_frames'], row['matched_checksums']
    require(all(type(n) is int for n in (corrections, frames, matches)))
    require(frames >= corrections > 0 and matches >= 3)
    return f'{corrections} corrections; {frames} frames; {matches} CRC matches'


def recording(row, counts, seen):
    guest, status, name = row['guest'], row['status'], row['id']
    require(guest in PILOTS and row['suite'] == f'shared-{guest}')
    require('frontend_sha256' not in row and 'corrections' not in row)
    require(isinstance(name, str) and name.strip() and (guest, 'id', name) not in seen)
    seen.add((guest, 'id', name))
    require(status in ('passed', 'blocked', 'failed'))
    counts[status] += 1
    result = row.get('result')
    if status != 'passed':
        require('result' not in row or result == dict(status=status))
        return
    require(result['status'] == status and result['core'] == PILOTS[guest].name)
    require(type(result['first_frame']) is int and 2 <= result['first_frame'] <= 100_120)
    digest(result['content_id'])
    checksum = digest(result['recording_checksum'])
    require((guest, 'checksum', checksum) not in seen)
    seen.add((guest, 'checksum', checksum))
    for field, expected in [('window_frames', 60), ('corrected_frames', 3)]:
        require(type(result[field]) is int and result[field] == expected)
    for field in ('save_changed', 'rtc_changed'):
        require(type(result[field]) is bool)
        counts[field] += result[field]


def database(row, counts, seen):
    guest, name = row['guest'], row['id']
    require(guest in GRAMMARS and row['suite'] == f'shared-{guest}')
    require(row.keys() - {'window'} == {'guest', 'suite', 'id', 'case', 'core_sha256', 'snapshot',
                                        'file_sha256', 'entries', 'candidates', 'trials'})
    require(isinstance(name, str) and name.strip() and (guest, 'database', name) not in seen)
    seen.add((guest, 'database', name))
    entries, candidates, trials = row['entries'], row['candidates'], row['trials']
    require(type(entries) is int and entries >= 0 and isinstance(candidates, dict))
    require(candidates.keys() <= FAMILIES and all(type(n) is int and n > 0 for n in candidates.values()))
    require(sum(candidates.values()) <= entries and isinstance(trials, list) and bool(trials) == bool(candidates))
    if row['file_sha256'] is None:
        require(not entries)
    else:
        digest(row['file_sha256'])
        counts['exact'] += 1
    counts['routes'] += 1
    counts['with_candidates'] += bool(candidates)
    counts['entries'] += entries
    counts['candidates'] += sum(candidates.values())
    for family, n in candidates.items():
        counts[family, 'candidates'] += n
    if 'window' in row:
        window = row['window']
        require(trials and isinstance(window, dict) and window.keys() == {'first_frame', 'content_id', 'recording_checksum'})
        require(type(window['first_frame']) is int and 2 <= window['first_frame'] <= 100_120)
        digest(window['content_id'])
        key = (guest, 'database-checksum', digest(window['recording_checksum']))
        require(key not in seen)
        seen.add(key)
    indices, remaining = set(), Counter(candidates)
    for trial in trials:
        index, family, status = trial['index'], trial['family'], trial['status']
        require(type(index) is int and 0 <= index < 10**9 and index not in indices and remaining[family] > 0)
        indices.add(index)
        remaining[family] -= 1
        require(status in ('passed', 'blocked', 'failed'))
        counts[status] += 1
        counts[family, status] += 1
        if status != 'passed':
            require(trial.keys() == {'index', 'family', 'status', 'reason'})
            if 'window' not in row:
                require(status == 'blocked' and trial['reason'] in ('missing content', 'no eligible input edge'))
            else:
                require(trial['reason'] == ('timeout' if status == 'blocked' else 'conformance rejected'))
            continue
        require('window' in row and trial.keys() == {'index', 'family', 'status', 'changes'})
        changes = trial['changes']
        require(isinstance(changes, dict) and changes.keys() == set(CHANNELS))
        require(all(type(n) is int and 0 <= n <= 60 for n in changes.values()))
        counts['effect'] += any(changes.values())
        counts[family, 'effect'] += any(changes.values())
        counts['video'] += bool(changes['video'])
        counts['audio'] += bool(changes['audio'])


def cheat_table(snapshot, guests):
    lines = ['', f'Database cheats (snapshot `{snapshot}`). Candidate counts are syntax only. '
             'Observed means at least one changed video, audio, RAM, storage or state frame in a '
             '60-frame replay. Video and audio overlap. No change is inconclusive.', '',
             '| Guest | Exact files/routes | Files with candidates | Candidates/entries | '
             'Replay passed | Observed | Inconclusive | Video | Audio | Failed | Blocked |',
             '|' + '---|' * 11]
    for guest, c in guests.items():
        if c:
            lines.append(f"| {guest.upper()} | {c['exact']}/{c['routes']} | {c['with_candidates']} | "
                         f"{c['candidates']}/{c['entries']} | {c['passed']} | {c['effect']} | "
                         f"{c['passed'] - c['effect']} | {c['video']} | {c['audio']} | "
                         f"{c['failed']} | {c['blocked']} |")
    lines += ['', '| Guest | Format | Candidates | Replay passed | Observed | Failed | Blocked |',
              '|' + '---|' * 7]
    for guest, c in guests.items():
        for family in sorted(FAMILIES):
            if c[family, 'candidates']:
                fields = ('candidates', 'passed', 'effect', 'failed', 'blocked')
                values = ' | '.join(str(c[family, field]) for field in fields)
                lines.append(f'| {guest.upper()} | {family} | {values} |')
    return lines


def render(rows):
    cells = {guest: {} for guest in GUESTS}
    recordings = {guest: Counter() for guest in GUESTS}
    cheats = {guest: Counter() for guest in GUESTS}
    snapshot = None
    oracle_rows = {}
    seen, cores = set(), {}
    for row in rows:
        guest = row['guest']
        core = digest(row['core_sha256'])
        require(cores.setdefault(guest, core) == core)
        case = row.get('case', 'loopback')
        if case == 'cheat-oracle':
            require(row.keys() == {'guest', 'case', 'core_sha256', 'oracle_sha256', 'results'})
            require(guest not in oracle_rows and digest(row['oracle_sha256']) == cheat_oracle.ORACLES[guest][1])
            matches, differences, failures = cheat_oracle.compare(guest, row['results'])
            oracle_rows[guest] = (f"| {guest.upper()} | {len(matches)}/{len(row['results'])} | "
                                  f"{', '.join(differences) or 'none'} | {', '.join(failures) or 'none'} |")
            continue
        if case == 'database-cheats':
            pin = digest(row['snapshot'])
            require(snapshot is None or snapshot == pin)
            snapshot = pin
            database(row, cheats[guest], seen)
            continue
        if case == 'recording':
            recording(row, recordings[guest], seen)
            continue
        require(case not in cells[guest])
        if case == 'loopback':
            require(row.keys() == {'guest', 'core_sha256', 'frontend_sha256', 'content_sha256',
                                   'corrections', 'corrected_frames', 'matched_checksums'})
            cells[guest][case] = loopback(row)
        else:
            require('corrections' not in row and 'suite' not in row)
            require(digest(row['frontend_sha256']) == NIGHTLY_SHA256)
            cells[guest][case] = stock(row)

    lines = ['Stock diagnostics, diagnostic loopback and recorded candidate replays are separate '
             'evidence, not gameplay parity or full qualification.',
             'Recorded passes: 60-frame window, 3 corrected frames. Storage counts cover passes only.', '',
             '| Guest | Stock states/maps | Rewind | Frontend cheat | Core cheat | Latency | '
             'Stock smoke/negative | Loopback | Recorded candidate replays | Storage |',
             '|' + '---|' * 10]
    for guest, evidence in cells.items():
        counts = recordings[guest]
        if counts:
            evidence['recording'] = ', '.join(f'{counts[s]} {s}' for s in ('passed', 'failed', 'blocked'))
        if counts['passed']:
            storage = []
            for label, field in [('save', 'save_changed'), ('RTC', 'rtc_changed')]:
                changed = counts[field]
                detail = f"{changed}/{counts['passed']} changed" if changed else 'no change demonstrated'
                storage.append(f'{label} {detail}')
            evidence['storage'] = '; '.join(storage)
        columns = (*CASES, 'missing-bios' if guest == 'psx' else 'smoke', 'loopback', 'recording', 'storage')
        values = [evidence.get(c, 'untested') for c in columns]
        lines.append('| ' + ' | '.join([guest.upper(), *values]) + ' |')
    if oracle_rows:
        lines += ['', 'Generated cheat diagnostics against pinned oracles (not database success rates).', '',
                  '| Guest | Matched/total | Expected differences | Unexpected results |',
                  '|---|---|---|---|']
        lines.extend(oracle_rows[g] for g in GUESTS if g in oracle_rows)
    if snapshot:
        lines.extend(cheat_table(snapshot, cheats))
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', metavar='FILE', nargs='+', type=Path)
    args = parser.parse_args(argv)

    def rows():
        for index, path in enumerate(args.files, 1):
            number = 0
            try:
                with path.open(encoding='utf-8') as stream:
                    for number, line in enumerate(stream, 1):
                        yield json.loads(line, object_pairs_hook=unique, parse_constant=invalid_constant)
                require(number)
            except (OSError, ValueError, RecursionError):
                parser.error(f'invalid input in file {index}, line {number}')

    try:
        print(render(rows()))
    except (KeyError, TypeError, ValueError, RecursionError):
        parser.error('invalid, duplicate or conflicting evidence')


if __name__ == '__main__':
    main()
