"""Public synthetic cases only. No assets, recordings or binaries required."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import cheats, matrix
from .cheat_assets import CheatFile


def evidence():
    return dict(guest='nes', id='private', case='database-cheats', suite='shared-nes',
                core_sha256='a' * 64, snapshot='b' * 64, file_sha256='c' * 64,
                entries=5, candidates={'ram': 2, 'compare': 1, 'group-genie': 1},
                window=dict(first_frame=100, recording_checksum='d' * 64, content_id='e' * 64),
                trials=[dict(index=2, family='ram', status='passed',
                             changes=dict(video=0, audio=1, ram=5, storage=0, state=60)),
                        dict(index=3, family='compare', status='passed',
                             changes=dict(video=0, audio=0, ram=0, storage=0, state=0)),
                        dict(index=5, family='group-genie', status='failed', reason='conformance rejected')])


class CheatTests(unittest.TestCase):
    def test_classify_entire_entries_with_port_specific_address_limits(self):
        for guest, code, expected in [
                ('nes', '1fff:ff+0012:03', 'group-ram'), ('nes', 'AAAAAA;0012:03', 'mixed'),
                ('nes', 'aaaaaa', 'genie'), ('nes', 'XLXALOSK', 'compare'),
                ('nes', 'AAAAAA+XLXALOSK', 'group-genie'), ('nes', '0011:55+2000:00', None),
                ('nes', 'AAAAAB', None), ('nes', 'AAAAAA+', None), ('nes', 'AAAAAſ', None),
                ('gb', '010080FF', 'ram'), ('gbc', '0100FFFD', 'ram'), ('gb', '0100FFFF', None),
                ('gb', '010000FE', None), ('gbc', 'fff-abc-123', 'compare'),
                ('gb', 'AAA-000;000-FFF', 'group-genie'), ('gb', 'AAAAAA', None),
                ('nes', '+'.join(['AAAAAA'] * 1025), None)]:
            with self.subTest(guest=guest, code=code[:20]):
                self.assertEqual(cheats.family(guest, code), expected)

    def test_lowest_candidate_index_per_family_or_strict_explicit_selection(self):
        entries = {9: '0000:11', 5: 'bad', 6: 'AAAAAA', 4: '0000:22'}
        counts, trials = cheats.selection('nes', entries, None)
        self.assertEqual(counts, dict(ram=2, genie=1))
        self.assertEqual([t['index'] for t in trials], [4, 6])
        self.assertEqual(cheats.selection('nes', entries, [9])[1], [dict(index=9, family='ram')])
        for invalid in ([0], [5], [9, 9]):
            with self.assertRaises(ValueError):
                cheats.selection('nes', entries, invalid)

    @patch('subprocess.run')
    def test_lab_gets_one_verbatim_code_and_must_match_route(self, run):
        window = evidence()['window']
        result = dict(window, core=cheats.PILOTS['nes'].name, window_frames=60, status='passed',
                      **{f'{c}_changed_frames': 0 for c in cheats.CHANNELS})
        def child(**fields):
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(dict(result, **fields)))
            return cheats.observe(['lab'], '0011:22+aaaaaa', 'nes', window)
        self.assertEqual(child()['changes']['video'], 0)
        self.assertEqual(run.call_args.args[0], ['lab', '--cheat-code=0011:22+aaaaaa'])
        for bad in [dict(first_frame=2), dict(content_id='f' * 64), dict(window_frames=59),
                    dict(ram_changed_frames=True), dict(video_changed_frames=61)]:
            with self.assertRaises(ValueError):
                child(**bad)
        run.side_effect = subprocess.TimeoutExpired(['private'], 180)
        self.assertEqual(child(), dict(status='blocked', reason='timeout'))

    @patch('subprocess.run')
    def test_route_reconciles_missing_content_no_edge_and_rejected_entry(self, run):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(guest='nes', lab='lab', library=Path(tmp), near=None, entry=None)
            route = ('private', Path('input'), Path('sample.nes'), 100)
            assets = SimpleNamespace(snapshot='b' * 64, lookup=lambda g, f: CheatFile('c' * 64, {7: 'AAAAAA'}))
            def qualify(edge):
                def response(**fields):
                    return subprocess.CompletedProcess([], 0, json.dumps(fields))
                run.side_effect = [response(verified=True, frames=200, checksum='d' * 64, content_id='e' * 64),
                                   response(changes=[dict(frame=edge)]),
                                   subprocess.CompletedProcess([], 1, b'', b'private')]
                row = cheats.qualify(args, route, assets, 'core', 'a' * 64)
                self.assertNotIn('private', matrix.render([row]))
                self.assertNotIn('AAAAAA', json.dumps(row))
                return row['trials'][0]
            self.assertEqual(qualify(100)['reason'], 'missing content')
            (args.library / route[2]).touch()
            self.assertEqual(qualify(1)['reason'], 'no eligible input edge')
            self.assertEqual(qualify(100)['status'], 'failed')

    def test_matrix_separates_format_coverage_observation_and_inconclusive(self):
        blocked = dict(evidence(), id='other', trials=[dict(index=4, family='ram', status='blocked',
                                                            reason='no eligible input edge')])
        del blocked['window']
        missing = dict(blocked, id='missing', file_sha256=None, entries=0, candidates={}, trials=[])
        output = matrix.render([evidence(), blocked, missing])
        self.assertIn('| NES | 2/3 | 2 | 8/10 | 2 | 1 | 1 | 0 | 1 | 1 | 1 |', output)
        self.assertIn('| NES | compare | 2 | 1 | 0 | 0 | 0 |', output)
        self.assertIn('| NES | ram | 4 | 1 | 1 | 0 | 1 |', output)
        self.assertNotIn('private', output)

    def test_matrix_rejects_conflicts_duplicates_and_inconsistent_trials(self):
        row = evidence()
        for bad in [dict(row, entries=1), dict(row, file_sha256=None), dict(row, trials=[]),
                    dict(row, trials=row['trials'] * 2), dict(row, candidates={'unknown': 5}),
                    dict(row, window=dict(row['window'], first_frame=False)),
                    dict(row, trials=[dict(row['trials'][0], status='blocked')])]:
            with self.assertRaises(ValueError):
                matrix.render([bad])
        bad = deepcopy(row)
        bad['trials'][0]['changes']['audio'] = 61
        with self.assertRaises(ValueError):
            matrix.render([bad])
        for other in [row, dict(row, id='other', core_sha256='f' * 64),
                      dict(row, id='other', snapshot='f' * 64), dict(row, id='alias')]:
            with self.assertRaises(ValueError):
                matrix.render([row, other])
