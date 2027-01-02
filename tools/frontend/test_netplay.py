"""Offline acceptance tests for the diagnostic frontend's teardown records."""

import hashlib
import unittest

from .netplay import controller_rom, evidence
from .pilots import PILOTS


HOST = '''[RFX] CORRECTION frame=83 value=00000055
[RFX] LOCAL frame=90 value=4230D1C2
[RFX] LOCAL frame=95 value=DB2B3E5A
[RFX] LOCAL frame=100 value=CDB4344B
[RFX] corrections=1 restores=1 forced=0 failures=0 replayed=2 dropped=0
'''
CLIENT = '''[RFX] FORCED_RESTORE frame=19 value=00000013
[RFX] RECEIVED frame=90 value=4230D1C2
[RFX] MATCH frame=90 value=4230D1C2
[RFX] RECEIVED frame=95 value=DB2B3E5A
[RFX] MATCH frame=95 value=DB2B3E5A
[RFX] RECEIVED frame=100 value=CDB4344B
[RFX] MATCH frame=100 value=CDB4344B
[RFX] corrections=0 restores=1 forced=1 failures=0 replayed=0 dropped=0
'''


class NetplayTests(unittest.TestCase):
    def test_controller_fixtures_match_independent_offline_input_runs(self):
        for guest, expected in {
            'nes': '4a5e5086a233c63a63819b5c11f9f83e83443a6bff35dc8e6719b078c29c08c3',
            'gb': 'a3f8d3039a330e5cfa34124b225c4b1a316809e5fc5c2454f24a9f5fa86b097a',
            'gbc': '57eb4ef2e0263ea9f8a5badb9d1d9542fc3e7bb36506ae0d3898fc389f845722',
        }.items():
            self.assertEqual(hashlib.sha256(controller_rom(PILOTS[guest])).hexdigest(), expected)

    def test_only_count_actual_corrections(self):
        self.assertEqual(evidence(HOST, CLIENT), dict(corrections=1, corrected_frames=2,
                                                      matched_checksums=3))
        with self.assertRaisesRegex(RuntimeError, 'no predicted'):
            evidence('[RFX] corrections=0 restores=0 forced=0 failures=0 replayed=0 dropped=0', CLIENT)

    def test_reject_incomplete_replay_and_failed_transfers(self):
        for bad in ('', HOST * 2, HOST.replace('replayed=2', 'replayed=1'),
                    HOST.replace('dropped=0', 'dropped=1'), HOST.replace('failures=0', 'failures=1'),
                    HOST.replace('forced=0', 'forced=1'), HOST.replace('frame=83', 'frame=85')):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                evidence(bad, CLIENT)

    def test_match_must_be_nonzero_received_and_checked_after_correction(self):
        for host, client in [(HOST, CLIENT.replace('MATCH', 'MISMATCH', 1)),
                             (HOST, CLIENT.replace('RECEIVED', 'LOST', 1)),
                             (HOST.replace('4230D1C2', 'FFFFFFFF'), CLIENT),
                             (HOST.replace('4230D1C2', '00000000'), CLIENT.replace('4230D1C2', '00000000')),
                             (HOST.replace('frame=90', 'frame=80'), CLIENT.replace('frame=90', 'frame=80'))]:
            with self.subTest(client=client), self.assertRaises(RuntimeError):
                evidence(host, client)
