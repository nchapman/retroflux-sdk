"""Trace validation must reject successful-looking fallback runs."""

from contextlib import nullcontext
import io
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from . import latency
from .latency import verify_frame
from .pilots import PILOTS
from .session import Frontend


class LatencyTests(unittest.TestCase):
    def test_blending_must_be_disabled_before_measurement(self):
        ra = Frontend(SimpleNamespace(stdin=io.BytesIO()), None)
        ra.buffer = (b'RUN_FRAMES 30\n40000\t8000\t78000\t0\tsystem\trw\tlittle\tWRAM\n'
                     b'48000\t4000\t7c000\t0\tvideo\trw\tlittle\tVRAM\n'
                     b'e000\t1000\t7f000\t0\tother\trw\tlittle\t\nc000\t1000\t7f000\t0\tother\trw\tlittle\t\n'
                     b'GET_STATUS PAUSED Retroflux GB,probe\nretroflux_gb_mix_frames\tEnabled\tBlend\tDisabled|Enabled\n')
        with patch.object(latency, 'launch', return_value=nullcontext(ra)), \
                self.assertRaisesRegex(RuntimeError, 'Disabled'):
            latency.measure(None, None, None, PILOTS['gbc'], 'baseline')

    def test_single_wraps_then_undoes_speculation(self):
        trace = ['a x retained 254 255 256', 'a x save 255 255 1',
                 'a x speculative 255 0 256', 'a x speculative 0 1 256',
                 'a x restore 1 255 1']
        counts = verify_frame('single', trace, {}, 254, 256, True)
        self.assertEqual(counts, {'retained': 1, 'save': 1, 'speculative': 2, 'restore': 1})
        for restore in ('restore_failed 1 255 1', 'restore 1 1 1', 'restore 1 255 0'):
            with self.subTest(restore=restore), self.assertRaises(RuntimeError):
                verify_frame('single', trace[:-1] + ['a x ' + restore], {}, 254, 256, True)

    def test_secondary_requires_distinct_code_and_ram(self):
        trace = ['a x retained 7 8 0', 'a x save 8 8 2', 'b y restore 9 8 2',
                 'b y speculative 8 9 0', 'b y speculative 9 10 0']
        instances = {}
        verify_frame('secondary', trace, instances, 7, 0, True)
        steady = ['a x retained 8 9 0', 'b y speculative 10 11 0']
        verify_frame('secondary', steady, instances, 8, 0, False)
        with self.assertRaises(RuntimeError):
            verify_frame('secondary', steady, instances, 8, 0, True)
        for identity in ('a y', 'b x'):
            shared = [line.replace('b y', identity) for line in trace]
            with self.subTest(identity=identity), self.assertRaisesRegex(RuntimeError, 'independent'):
                verify_frame('secondary', shared, {}, 7, 0, True)

    def test_preemptive_edge_must_replay_with_new_input(self):
        steady = ['a x save 1 1 1', 'a x retained 1 2 256']
        trace = ['a x restore 1 255 1', 'a x replay 255 0 256',
                 'a x save 0 0 1', 'a x replay 0 1 256'] + steady
        self.assertEqual(verify_frame('preemptive', trace, {}, 1, 256, True)['replay'], 2)
        for bad in (steady, [trace[0], 'a x replay 255 0 0', *trace[2:]]):
            with self.assertRaises(RuntimeError):
                verify_frame('preemptive', bad, {}, 1, 256, True)

    def test_no_fallback_or_unknown_phase(self):
        for mode in ('single', 'secondary', 'preemptive'):
            with self.subTest(mode=mode), self.assertRaises(RuntimeError):
                verify_frame(mode, ['a x retained 7 8 0'], {}, 7, 0, True)
        with self.assertRaises(RuntimeError):
            verify_frame('baseline', ['a x unsupported 7 8 0'], {}, 7, 0, False)
