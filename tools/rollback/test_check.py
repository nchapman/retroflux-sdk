# SPDX-License-Identifier: MIT
"""Exercise the exchange comparator without external checkouts or toolchains."""

import io
import unittest

from tools.rollback.check import check_prediction, compare, trace


def block(data):
    return len(data).to_bytes(4, 'little') + data


class ExchangeTests(unittest.TestCase):
    def test_first_differing_step_channel_and_byte(self):
        memory = block(b'x') * 4 + block(b'')  # NES has no RTC.
        frame = memory + block(b'pixels') + block(b'stereo')
        clean = memory + frame * 12
        changed = clean.replace(b'pixels', b'pixEls', 1)
        with self.assertRaisesRegex(ValueError, 'nes native -> wasm32 step 61 pixels byte 3'):
            compare('nes native -> wasm32', trace('nes', io.BytesIO(clean), 72),
                    trace('nes', io.BytesIO(changed), 72))

    def test_video_ram_must_be_present_at_the_checkpoint(self):
        stream = io.BytesIO(block(b'state') + block(b'system') + block(b''))
        with self.assertRaisesRegex(ValueError, 'gb step 60 video_ram'):
            trace('gb', stream, 60)

    def test_a_running_counter_is_not_proof_of_input(self):
        memory = block(b'x') * 4 + block(b'')
        frames = b''.join(block(bytes([i])) * 4 + block(b'') + block(b'x') * 2 for i in range(3))
        clean = trace('nes', io.BytesIO(memory + frames), 63)
        with self.assertRaisesRegex(ValueError, 'input did not change state'):
            check_prediction('nes', clean, clean)

    def test_rejects_oversized_channel_before_reading_payload(self):
        stream = io.BytesIO((2**32 - 1).to_bytes(4, 'little') + b'x')
        with self.assertRaisesRegex(ValueError, 'gb step 60 state: oversized'):
            trace('gb', stream, 60)
        self.assertEqual(stream.tell(), 4)

    def test_truncated_or_missing_channels_do_not_match(self):
        memory = block(b'x') * 4
        for rtc in (b'', block(b''), block(b'rtc')[:-1]):
            with self.subTest(rtc=rtc), self.assertRaisesRegex(ValueError, 'gb step 60 rtc'):
                trace('gb', io.BytesIO(memory + rtc), 60)
