"""Exercise the stdin protocol without a frontend, GUI or downloaded content."""

import hashlib
import io
import os
from types import SimpleNamespace
import unittest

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
