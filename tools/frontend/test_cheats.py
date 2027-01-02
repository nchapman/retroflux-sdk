"""Public synthetic cases only. No assets, recordings or binaries required."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import cheat_oracle, cheats, matrix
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


class OracleTests(unittest.TestCase):
    @patch('subprocess.run')
    def qualify(self, guest, run):
        # Guest bytes observed on the pinned binaries, independent of cases().
        def samples(reference):
            unchanged = [7, 7, 7]
            freeze = [7, 55, 55]
            values = [[7, 112, 67, 7], unchanged,
                      unchanged if reference and guest == 'nes' else [7, 22, 7], freeze]
            if guest == 'nes':
                values += [[7, 71, 7], [7, 39, 39]] if reference else [unchanged, [7, 54, 39]]
            else:
                values.append(unchanged if reference else freeze)
            return iter(values)

        def lab(command, **kwargs):
            image = command[command.index('--content') + 1].read_bytes()
            if guest == 'nes':
                self.assertEqual(image[:5], b'NES\x1a\x01')
                self.assertEqual(image[16:22], bytes.fromhex('a9 01 09 02 09 04'))
            else:
                self.assertEqual(image[0x143], 0xc0 if guest == 'gbc' else 0)
                self.assertEqual((sum(image[0x134:0x14e]) + 25) % 256, 0)
                self.assertEqual(image[0x102], 0x11 if guest == 'gbc' else 1)
                self.assertEqual(0xfb in image[0x100:0x120], run.call_count <= 8)
            self.assertEqual(command[command.index('--cheat-mailbox') + 1], '18')
            core = command[command.index('--core') + 1].read_text()
            report = dict(status='passed', core=core, mailbox=next(outputs[core]))
            return subprocess.CompletedProcess(command, 0, json.dumps(report))

        run.side_effect = lab
        oracle = cheat_oracle.ORACLES[guest][0]
        candidate = cheats.PILOTS[guest].name
        outputs = {oracle: samples(True), candidate: samples(False)}
        with tempfile.TemporaryDirectory() as tmp:
            core, ref = Path(tmp) / 'core', Path(tmp) / 'ref'
            core.write_text(candidate)
            ref.write_text(oracle)
            pin = hashlib.sha256(ref.read_bytes()).hexdigest()
            pins = patch.dict(cheat_oracle.ORACLES, {guest: (oracle, pin)})
            pins.start()
            self.addCleanup(pins.stop)
            return cheat_oracle.qualify(guest, 'lab', core, ref)

    def test_generated_guests_reconcile_observed_samples_with_policy(self):
        report = matrix.render([self.qualify(g) for g in ('nes', 'gb', 'gbc')])
        self.assertIn('| NES | 3/6 | overlap, overwrite, mixed | none |', report)
        self.assertIn('| GB | 4/5 | interrupts-off | none |', report)
        self.assertIn('| GBC | 4/5 | interrupts-off | none |', report)

    def test_matrix_flags_wrong_values_and_rejects_malformed_oracle_evidence(self):
        row = self.qualify('gbc')
        # Identical but wrong bytes on both sides must never count as agreement.
        row['results']['ram-group'] = dict(candidate=[7, 7, 7], oracle=[7, 7, 7])
        self.assertIn('| GBC | 3/5 | interrupts-off | ram-group |', matrix.render([row]))
        for bad in [dict(row, oracle_sha256='0' * 64), dict(row, results={}),
                    dict(row, results=dict(row['results'], overlap=dict(candidate=[True], oracle=[])))]:
            with self.assertRaises(ValueError):
                matrix.render([bad])
        with self.assertRaises(ValueError):
            matrix.render([row, row])

    @patch('subprocess.run')
    def test_sample_rejects_bad_lab_responses(self, run):
        case = cheat_oracle.Case(('0010:10+0011:20',), (7, 55, 55))
        for output in ['not json', '{"status":"failed"}', '{"status":"passed","core":"other"}']:
            run.return_value = subprocess.CompletedProcess([], 0, output)
            with self.assertRaises(ValueError):
                cheat_oracle.sample('lab', 'core', 'FCEUmm', 'rom', case)
        for error in [subprocess.TimeoutExpired([], 30), subprocess.CalledProcessError(1, [])]:
            run.side_effect = error
            with self.assertRaises(type(error)):
                cheat_oracle.sample('lab', 'core', 'FCEUmm', 'rom', case)

    def test_wrong_pin_rejected_before_loading_any_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            reference = Path(tmp) / 'oracle'
            reference.write_bytes(b'untrusted')
            with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
                cheat_oracle.qualify('nes', 'lab', Path(tmp) / 'not-read', reference)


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
