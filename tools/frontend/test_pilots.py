"""Exercise the stdin protocol without a frontend, GUI or downloaded content."""

from contextlib import nullcontext, redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import __main__ as runner, checks, latency, session
from .checks import advance, mailbox, memory_map
from .pilots import PILOTS
from .session import Frontend


class PilotTests(unittest.TestCase):
    def session(self, transcript):
        read, write = os.pipe()
        with os.fdopen(write, 'wb') as writer:
            writer.write(transcript)
        reader = os.fdopen(read, 'rb', buffering=0)
        self.addCleanup(reader.close)
        return Frontend(SimpleNamespace(stdin=io.BytesIO(), stdout=reader), None)

    def test_cgb_cases_reject_dmg_map(self):
        for case in runner.CASES:
            frames = 30 if case == 'latency' else 5
            ra = self.session(f'RUN_FRAMES {frames}\nc000\t2000\te000\t0\tsystem\trw\tlittle\t\n'.encode())
            with self.subTest(case=case), patch.object(checks, 'launch', return_value=nullcontext(ra)), \
                    patch.object(latency, 'launch', return_value=nullcontext(ra)), \
                    self.assertRaisesRegex(RuntimeError, '40000'):
                runner.pilot_case(case, None, None, PILOTS['gbc'], b'tracer')

    def test_sandbox_denies_account_and_overridden_home(self):
        with patch.dict(os.environ, HOME='/alternate'), \
                patch('pwd.getpwuid', return_value=SimpleNamespace(pw_dir='/account')):
            args = session.sandbox('/work')
            self.assertIn('USER_HOME=/account', args)
            self.assertIn('ENV_HOME=/alternate', args)
            for name in ('USER_HOME', 'ENV_HOME'):
                self.assertIn(f'(subpath (param "{name}"))', args[-1])

    def test_missing_account_home_fails_closed(self):
        with patch('pwd.getpwuid', side_effect=KeyError), self.assertRaisesRegex(RuntimeError, 'account home'):
            session.sandbox('/work')

    def test_wrong_staged_nightly_never_launches(self):
        def substitute(command, **kwargs):
            exe = command[-1] / 'Contents/MacOS/RetroArch'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'other nightly')

        with tempfile.TemporaryDirectory() as tmp, patch('tempfile.TemporaryDirectory', return_value=nullcontext(tmp)), \
                patch('subprocess.run', substitute), patch('subprocess.Popen') as spawn, \
                self.assertRaisesRegex(RuntimeError, 'SHA-256'), session.start('app', b'core', None):
            self.fail('unexpected launch')
        spawn.assert_not_called()

    def test_duplicate_cases_rejected_before_codesign(self):
        errors = io.StringIO()
        with patch('sys.platform', 'darwin'), patch.object(Path, 'is_file', return_value=True), \
                patch('subprocess.run') as run, redirect_stderr(errors), self.assertRaises(SystemExit):
            runner.main(['--app', 'app', 'pilots', '--gb', 'gb', '--case', 'states', '--case', 'states'])
        self.assertIn('duplicate', errors.getvalue())
        run.assert_not_called()

    def test_gb_snapshot_shared_across_modes_and_cases(self):
        with tempfile.TemporaryDirectory() as tmp, patch('sys.platform', 'darwin'), \
                patch('subprocess.run'), patch.object(latency, 'tracer', return_value=b'tracer'), \
                redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()):
            core = Path(tmp) / 'gb'
            core.write_bytes(b'original')
            exe = Path(tmp) / 'Contents/MacOS/RetroArch'
            exe.parent.mkdir(parents=True)
            exe.touch()

            def check(case, app, snapshot, pilot, tracer):
                core.write_bytes(b'rebuilt')
                self.assertEqual(snapshot, b'original')

            with patch.object(runner, 'pilot_case', check):
                runner.main(['--app', tmp, 'pilots', '--gb', str(core), '--case', 'states', '--case', 'latency'])
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertEqual(row['core_sha256'], hashlib.sha256(b'original').hexdigest())
                if row['case'] == 'latency':
                    self.assertEqual(row['tracer_sha256'], hashlib.sha256(b'tracer').hexdigest())
                else:
                    self.assertNotIn('tracer_sha256', row)

    def test_cartridges_match_the_three_qualified_images(self):
        for guest, expected in {
            'nes': '6744afe9e64cde15c2996178dab568706fd20da238bc13c515d32ec696a35651',
            'gb': 'c275201da0475ff2cc40601cd96c73dc184a03984ce67a1a6a51667e2d333938',
            'gbc': '70412f6f2286821b613f9adc1ec5ce66ede202b2a67b1abdfd11ad0322937988',
        }.items():
            ext, data = PILOTS[guest].content()
            self.assertEqual(ext, guest)
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected)

    def test_mixed_line_and_unterminated_replies(self):
        ra = self.session(b'[INFO] verbose\nRUN_FRAMES 2\nLOAD_STATE_SLOT 1')
        ra.run(2)
        ra.slot('LOAD')
        self.assertEqual(ra.process.stdin.getvalue(), b'RUN_FRAMES 2\nLOAD_STATE_SLOT 1\n')

    def test_partial_error_and_unknown_replies_fail(self):
        for bad in (b'', b'LOAD_STATE_SLOT ', b'LOAD_STATE_SLOT ERROR rejected',
                    b'LOAD_STATE_SLOT 11', b'unrelated\n', b'x' * 100):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                self.session(bad).slot('LOAD')

    def test_map_rejects_missing_extra_or_fallback_space(self):
        first = b'0\t800\t1e000\t1800\tsystem\trw\tlittle\t\n'
        last = b'10000\t800\t1f800\t0\tvideo\trw\tlittle\tCIRAM\n'
        status = b'GET_STATUS PAUSED Retroflux NES,probe\n'
        memory_map(self.session(first + last + status), PILOTS['nes'])
        for bad in (first, first + last * 2, first + last.replace(b'CIRAM', b'core')):
            with self.assertRaises(RuntimeError):
                memory_map(self.session(bad + status), PILOTS['nes'])

    def test_rejects_host_write_without_cpu_copy(self):
        ra = self.session(b'WRITE_CORE_MEMORY 11 1\nRUN_FRAMES 3\nREAD_CORE_MEMORY 11 5A FF\n')
        with self.assertRaisesRegex(RuntimeError, 'CPU copy'):
            mailbox(ra, PILOTS['nes'], 0x5a, 0x5a)

    def test_counter_must_advance_even_across_wrap(self):
        transcript = b'READ_CORE_MEMORY 11 FF FF FE\nRUN_FRAMES 3\nREAD_CORE_MEMORY 11 FF FF '
        advance(self.session(transcript + b'01\n'), PILOTS['nes'], 3)
        with self.assertRaisesRegex(RuntimeError, 'delta'):
            advance(self.session(transcript + b'FE\n'), PILOTS['nes'], 3)

    def test_cheat_handlers_are_independent(self):
        for guest, code, offset in [('nes', '0011:5A', 17), ('gb', '015A01C1', 257),
                                    ('gbc', '015A01C1', 257)]:
            native = PILOTS[guest].cheat(True)
            ram = PILOTS[guest].cheat(False)
            self.assertIn(f'cheat0_code = "{code}"', native)
            self.assertNotIn('cheat0_address', native)
            self.assertIn(f'cheat0_address = "{offset}"', ram)
            self.assertNotIn('cheat0_code', ram)
