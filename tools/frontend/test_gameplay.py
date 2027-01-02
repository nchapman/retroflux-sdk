"""Exercise the reviewed input gate without accessing a game library or loading native code."""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import gameplay, matrix


class GameplayTests(unittest.TestCase):
    def test_shared_plans_are_complete_and_pinned(self):
        for guest in ('nes', 'gb', 'gbc'):
            root = gameplay.ROOT / 'regressions' / guest
            cases = list(gameplay.routes(root, None))
            self.assertEqual(len(cases), 100)
            self.assertTrue(all(1 <= case[3] <= 100_000 for case in cases))
            self.assertEqual(list(gameplay.routes(root, cases[0][0])), cases[:1])
            with self.assertRaisesRegex(ValueError, 'unknown case'):
                list(gameplay.routes(root, 'not-a-route'))

    def test_reject_changed_recording_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = dict(id='one', content='roms/one.gb', recording='one.rfr', milestones=[dict(frame=10)])
            (root / 'gameplay.json').write_text(json.dumps(dict(cases=[case])))
            (root / 'baseline.json').write_text(json.dumps(dict(
                reviewed={'one': 'review'}, recordings_sha256={'one': hashlib.sha256(b'old').hexdigest()})))
            (root / 'one.rfr').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'differs'):
                list(gameplay.routes(root, None))

    def test_missing_content_blocks_without_running_lab_or_reporting_private_paths(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as output:
            core = Path(tmp) / 'not-a-core'
            core.write_bytes(b'not executable')
            with patch('subprocess.run', side_effect=AssertionError('unexpected launch')):
                code = gameplay.main(['gb', '--case', 'super-mario-land', '--core', str(core), '--library', tmp])
        self.assertEqual(code, 2)
        self.assertNotIn(tmp, output.getvalue())
        self.assertIn('1 blocked', matrix.render([json.loads(output.getvalue())]))

    def test_inventory_excludes_the_initial_sample_and_short_suffixes(self):
        route = ('one', Path('probe.rfr'), Path('one.gb'), 100)
        for frame, eligible in [(1, False), (2, True), (141, True), (142, False)]:
            replies = [dict(verified=True, frames=200, checksum='a' * 64, content_id='b' * 64),
                       dict(changes=[dict(frame=frame, player=1)])]
            with patch('subprocess.run', side_effect=[
                    gameplay.subprocess.CompletedProcess([], 0, stdout=json.dumps(reply)) for reply in replies]):
                self.assertEqual(bool(gameplay.inventory('lab', route)), eligible)

    def test_reject_a_different_replay_or_input_edge_after_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            route = ('one', Path('probe.rfr'), Path('one.gb'), 100)
            (Path(tmp) / 'one.gb').touch()
            info = dict(verified=True, frames=200, checksum='a' * 64, content_id='b' * 64)
            changes = dict(changes=[dict(frame=i, player=1) for i in (1, 99, 101)])
            result = dict(status='passed', core='Retroflux GB', first_frame=99,
                          recording_checksum=info['checksum'], content_id=info['content_id'])
            for wrong in (dict(first_frame=101), dict(recording_checksum='c' * 64), dict(content_id='d' * 64)):
                replies = [info, changes, dict(result, **wrong)]
                with patch('subprocess.run', side_effect=[
                        gameplay.subprocess.CompletedProcess([], 0, stdout=json.dumps(r)) for r in replies]):
                    with self.assertRaisesRegex(ValueError, 'unexpected Lab response'):
                        gameplay.check('lab', 'core', 'gb', route, Path(tmp))
