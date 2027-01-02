# SPDX-License-Identifier: MIT
"""Validate native measurement reports without running any guest code."""

import unittest

from tools.rollback.state_bench import CASES, COUNTERS, report


class StateBenchTests(unittest.TestCase):
    def setUp(self):
        self.timing = []
        self.allocation = []
        for case in CASES:
            common = dict(case=case, operations=20, digest='a' * 64, state_bytes=2**19)
            self.timing.append(dict(common, samples_ns=list(range(20, 0, -1))))
            self.allocation.append(dict(common, **dict.fromkeys(COUNTERS, 50)))

    def test_nearest_rank_and_summed_work(self):
        rows = report(self.timing, self.allocation, 20)
        self.assertEqual(len(rows), 8)
        row = rows[0]
        self.assertEqual((row['p50_ns'], row['p95_ns']), (10, 19))
        self.assertEqual((row['elapsed_ns'], row['mean_ns']), (210, 10.5))
        self.assertEqual(row['ops_per_second'], 20e9 / 210)
        self.assertEqual(row['mib_per_second'], 10e9 / 210)
        self.assertEqual(row['allocations_per_op'], 2.5)

    def test_rejects_mismatched_passes(self):
        for key, value in [('case', CASES[1]), ('operations', 19), ('digest', 'b' * 64),
                           ('state_bytes', 1), ('allocations', -1)]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                changed = [dict(self.allocation[0], **{key: value}), *self.allocation[1:]]
                report(self.timing, changed, 20)
        with self.assertRaises(ValueError):
            report(self.timing[:-1], self.allocation[:-1], 20)

    def test_rejects_invalid_samples(self):
        for samples in ([0] * 20, [1] * 19, [1] * 19 + [-1], [True] * 20):
            with self.subTest(samples=samples), self.assertRaisesRegex(ValueError, 'invalid samples'):
                self.timing[0]['samples_ns'] = samples
                report(self.timing, self.allocation, 20)
