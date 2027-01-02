"""Offline acceptance tests for the diagnostic frontend's teardown records."""

from collections import Counter
import hashlib
import os
import unittest

from .netplay import Trace, controller_rom, evidence, joined
from .pilots import PILOTS


HOST = '''[RFX] CORRECTION frame=83 value=00000055
[RFX] LOCAL frame=90 value=4230D1C2
[RFX] LOCAL frame=95 value=DB2B3E5A
[RFX] LOCAL frame=100 value=CDB4344B
[RFX] corrections=1 restores=1 forced=0 failures=0 replayed=2 dropped=0
'''
CLIENT = '''[RFX] FORCED_RESTORE frame=79 value=0000004F
[RFX] RECEIVED frame=90 value=4230D1C2
[RFX] MATCH frame=90 value=4230D1C2
[RFX] RECEIVED frame=95 value=DB2B3E5A
[RFX] MATCH frame=95 value=DB2B3E5A
[RFX] RECEIVED frame=100 value=CDB4344B
[RFX] MATCH frame=100 value=CDB4344B
[RFX] corrections=0 restores=1 forced=1 failures=0 replayed=0 dropped=0
'''


HOST_LOG = """[INFO] [Netplay] You have joined as player 1
[INFO] [Netplay] client has joined as player 2 (ping: 16 ms)
"""
CLIENT_LOG = """[INFO] [Netplay] Loaded the host's state at frame 79.
[INFO] [Netplay] You have joined as player 2 (ping: 5 ms)
"""


def verify(host, client, retained=25, restores=1, replay=2):
    return evidence(host, client, 79, Counter(restore=restores, replay=replay),
                    Counter(restore=1, retained=retained))


class NetplayTests(unittest.TestCase):
    def test_controller_fixtures_match_independent_offline_input_runs(self):
        for guest, expected in {
            'nes': '4a5e5086a233c63a63819b5c11f9f83e83443a6bff35dc8e6719b078c29c08c3',
            'gb': 'a3f8d3039a330e5cfa34124b225c4b1a316809e5fc5c2454f24a9f5fa86b097a',
            'gbc': '57eb4ef2e0263ea9f8a5badb9d1d9542fc3e7bb36506ae0d3898fc389f845722',
        }.items():
            self.assertEqual(hashlib.sha256(controller_rom(PILOTS[guest])).hexdigest(), expected)

    def test_only_count_actual_corrections(self):
        self.assertEqual(verify(HOST, CLIENT), dict(corrections=1, corrected_frames=2,
                                                    matched_checksums=3))
        with self.assertRaisesRegex(RuntimeError, 'no predicted'):
            verify('[RFX] corrections=0 restores=0 forced=0 failures=0 replayed=0 dropped=0',
                   CLIENT, restores=0, replay=0)

    def test_reject_incomplete_replay_and_failed_transfers(self):
        for bad in ('', HOST * 2, HOST.replace('replayed=2', 'replayed=1'),
                    HOST.replace('dropped=0', 'dropped=1'), HOST.replace('failures=0', 'failures=1'),
                    HOST.replace('forced=0', 'forced=1'), HOST.replace('frame=83', 'frame=85')):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                verify(bad, CLIENT)

    def test_match_must_be_nonzero_received_and_checked_after_correction(self):
        for host, client in [(HOST, CLIENT.replace('MATCH', 'MISMATCH', 1)),
                             (HOST, CLIENT.replace('RECEIVED', 'LOST', 1)),
                             (HOST.replace('4230D1C2', 'FFFFFFFF'), CLIENT),
                             (HOST.replace('4230D1C2', '00000000'), CLIENT.replace('4230D1C2', '00000000')),
                             (HOST.replace('frame=90', 'frame=80'), CLIENT.replace('frame=90', 'frame=80'))]:
            with self.subTest(client=client), self.assertRaises(RuntimeError):
                verify(host, client)

    def test_reject_late_restore(self):
        restore, rest = CLIENT.split('\n', 1)
        with self.assertRaises(RuntimeError):
            verify(HOST, rest + restore + '\n')

    def test_same_frame_startup_crc_does_not_count_and_forced_replay_is_separate(self):
        host = '[RFX] LOCAL frame=80 value=01234567\n' + HOST
        client = ('[RFX] RECEIVED frame=80 value=01234567\n[RFX] MATCH frame=80 value=01234567\n'
                  + CLIENT.replace('frame=79 value=0000004F', 'frame=80 value=00000051')
                  .replace('replayed=0', 'replayed=1'))
        result = evidence(host, client, 80, Counter(restore=1, replay=2),
                          Counter(restore=1, replay=1, retained=25))
        self.assertEqual(result, dict(corrections=1, corrected_frames=2, matched_checksums=3))

    def test_reject_conflicts_and_unchecked_tail(self):
        for host, client in [
                (HOST + '[RFX] LOCAL frame=95 value=FFFFFFFF\n', CLIENT),
                (HOST, CLIENT + '[RFX] RECEIVED frame=95 value=FFFFFFFF\n'),
                (HOST + '[RFX] LOCAL frame=105 value=AAAAAAAA\n',
                 CLIENT + '[RFX] RECEIVED frame=105 value=AAAAAAAA\n'),
                (HOST.replace('frame=95', 'frame=110'), CLIENT.replace('frame=95', 'frame=110'))]:
            with self.subTest(host=host, client=client), self.assertRaises(RuntimeError):
                verify(host, client)

    def test_join_and_single_load_must_agree_with_restore(self):
        self.assertEqual(joined(HOST_LOG, CLIENT_LOG, 2), 79)
        for host, client in [(HOST_LOG, CLIENT_LOG * 2), ('', CLIENT_LOG),
                             (HOST_LOG, CLIENT_LOG.splitlines()[1]),
                             (HOST_LOG, CLIENT_LOG.replace('player 2', 'player 1')),
                             (HOST_LOG, CLIENT_LOG + CLIENT_LOG.splitlines()[0])]:
            with self.subTest(client=client), self.assertRaises(RuntimeError):
                joined(host, client, 2)
        with self.assertRaises(RuntimeError):
            verify(HOST, CLIENT.replace('frame=79', 'frame=78').replace('0000004F', '0000004E'))

    def test_tail_must_reach_client_clock_and_allow_one_in_flight_crc(self):
        verify(HOST + '[RFX] LOCAL frame=105 value=AAAAAAAA\n', CLIENT)
        with self.assertRaises(RuntimeError):
            verify(HOST, CLIENT, retained=250)

    def test_wrapper_totals_must_agree(self):
        for restores, replay in [(0, 2), (1, 1), (1, 3)]:
            with self.assertRaises(RuntimeError):
                verify(HOST, CLIENT, restores=restores, replay=replay)

    def test_final_drain_includes_split_records_and_rejects_bad_tail(self):
        for tail in [b'', b'save_failed 1 2 3\n', b'restore_failed 1 2 3\n', b'replay 1 2']:
            with self.subTest(tail=tail):
                reader, writer = os.pipe()
                self.addCleanup(os.close, reader)
                self.addCleanup(os.close, writer)
                os.set_blocking(reader, False)
                trace = Trace(reader)
                os.write(writer, b'0x1 0x2 retained 0 1 0\n0x1 0x2 re')
                trace.drain()
                os.write(writer, b'store 1 0 3\n0x1 0x2 replay 0 1 0\n')
                if tail:
                    os.write(writer, b'0x1 0x2 ' + tail)
                    with self.assertRaises(RuntimeError):
                        trace.finish()
                else:
                    self.assertEqual(trace.finish(), Counter(retained=1, restore=1, replay=1))
