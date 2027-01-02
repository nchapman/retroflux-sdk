"""Render synthetic reports offline, without launching a frontend or a core."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from . import matrix
from .netplay import DIAGNOSTIC, controller_rom
from .pilots import PILOTS


CORE = 'a' * 64
ROM = hashlib.sha256(PILOTS['gb'].content()[1]).hexdigest()
LOOP = dict(guest='gb', core_sha256=CORE, frontend_sha256=DIAGNOSTIC,
            content_sha256=hashlib.sha256(controller_rom(PILOTS['gb'])).hexdigest(),
            corrections=2, corrected_frames=7, matched_checksums=31)
LATENCY = dict(baseline=dict(retained=6), single=dict(retained=6, save=6, speculative=12, restore=6),
               secondary=dict(retained=6, save=3, speculative=9, restore=3),
               preemptive=dict(retained=6, save=8, restore=2, replay=4))


def stock(case, result, guest='gb', content=ROM):
    return dict(guest=guest, case=case, status='passed', result=result,
                core_sha256=CORE, frontend_sha256=matrix.NIGHTLY_SHA256, content_sha256=content,
                **({'tracer_sha256': 'b' * 64} if case == 'latency' else {}))


def recording(name='private', status='passed', guest='gb', **fields):
    row = dict(guest=guest, suite=f'shared-{guest}', id=name, core_sha256=CORE,
               case='recording', status=status)
    if status == 'passed':
        result = dict(status=status, core=PILOTS[guest].name, first_frame=61,
                      window_frames=60, corrected_frames=3, save_changed=True,
                      rtc_changed=False, recording_checksum='c' * 64, content_id='d' * 64)
        row['result'] = dict(result, **fields)
    return row


class MatrixTests(unittest.TestCase):
    def cli(self, *files, invalid=False):
        out, err = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(out), redirect_stderr(err):
            paths = []
            for index, rows in enumerate(files):
                path = Path(tmp) / f'private-{index}'
                paths.append(str(path))
                if rows is not None:
                    path.write_text(''.join((r if isinstance(r, str) else json.dumps(r)) + '\n' for r in rows))
            if invalid:
                with self.assertRaises(SystemExit) as exit:
                    matrix.main(paths)
                self.assertNotEqual(exit.exception.code, 0)
                self.assertEqual(out.getvalue(), '')
            else:
                matrix.main(paths)
                self.assertEqual(err.getvalue(), '')
        self.assertNotIn('private', out.getvalue() + err.getvalue())
        return out.getvalue()

    def test_separate_sources_and_guests(self):
        rows = [stock('states', dict(map_rows=6, replay_frames=30)),
                stock('rewind', dict(rewound=60, replay_counter=5)),
                stock('frontend-cheat', dict(handler='frontend', toggle='on/off/on')),
                stock('core-cheat', dict(handler='core', toggle='on/off/on')),
                stock('latency', LATENCY)]
        text = self.cli(rows, [LOOP], [recording(), recording('second', save_changed=False,
                                                               recording_checksum='e' * 64),
                                       recording('third', 'failed'), recording('fourth', 'blocked'),
                                       recording('private', 'blocked', 'gbc')])
        gb = next(line for line in text.splitlines() if line.startswith('| GB |'))
        self.assertIn('30 replayed; 6 map rows | 60 frames | on/off/on | on/off/on', gb)
        self.assertIn('single 12, secondary 9 speculative (3 resyncs); preemptive 4 replayed', gb)
        self.assertIn('2 corrections; 7 frames; 31 CRC matches', gb)
        self.assertIn('2 passed, 1 failed, 1 blocked | save 1/2 changed; RTC no change demonstrated', gb)
        self.assertIn('| GBC |' + ' untested |' * 7 + ' 0 passed, 0 failed, 1 blocked | untested |', text)
        self.assertIn('| NES |' + ' untested |' * 9, text)

    def test_smoke_and_negative_never_fill_diagnostic_or_replay_columns(self):
        smoke = dict(slot=1, counter_verified=False)
        text = self.cli([stock('smoke', smoke, 'gba'), stock('smoke', smoke, 'ng', None),
                         stock('missing-bios', dict(booted=False, firmware='scph5501.bin'),
                               'psx', hashlib.sha256(bytes(2352 * 16)).hexdigest())])
        for guest in ('GBA', 'NG', 'PSX'):
            detail = 'missing BIOS rejected; no boot' if guest == 'PSX' else 'slot smoke only'
            self.assertIn(f'| {guest} |' + ' untested |' * 5 + f' {detail} |' + ' untested |' * 3, text)
        for guest in ('SNES', 'P8', 'MD', 'DC'):
            self.assertIn(f'| {guest} |' + ' untested |' * 9, text)

    def test_reject_conflicts_across_files(self):
        state = stock('states', dict(map_rows=6, replay_frames=30))
        for first, second in [(state, state), (LOOP, LOOP), (recording(), recording(status='blocked')),
                              (recording(), recording('alias')), (LOOP, dict(recording(), core_sha256='f' * 64)),
                              (state, dict(stock('latency', LATENCY), frontend_sha256='f' * 64))]:
            with self.subTest(second=second):
                self.cli([first], [second], invalid=True)

    def test_reject_malformed_or_contradictory_evidence_without_partial_output(self):
        duplicate = json.dumps(LOOP).replace('{', '{"guest":"gb",')
        for bad in [None, [], [''], ['private'], [duplicate], [{}],
                    [dict(LOOP, corrections=True)], [dict(LOOP, corrected_frames=1)],
                    [dict(LOOP, matched_checksums=2)], [dict(LOOP, guest='gbc')],
                    [stock('smoke', dict(slot=1, counter_verified=True), 'gba')],
                    [stock('states', dict(map_rows=4, replay_frames=30))],
                    [stock('core-cheat', dict(handler='frontend', toggle='on/off/on'))],
                    [stock('latency', dict(LATENCY, secondary=dict(LATENCY['secondary'], speculative=8)))],
                    [dict(recording(), status='failed')], [dict(recording(), suite='shared-nes')],
                    [dict(recording(), core_sha256='x' * 64)], [recording(save_changed=1)],
                    [recording(core=PILOTS['nes'].name)], [recording(first_frame=1)],
                    [recording(content_id='')], [recording(window_frames=59)], [recording(corrected_frames=0)]]:
            with self.subTest(bad=bad):
                self.cli([recording('other', 'failed', 'nes')], bad, invalid=True)
