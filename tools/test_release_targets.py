"""The tagged project controls both release assets and the CI build jobs."""

import itertools
import json
import unittest

import build_binaries as binaries
import package_core
import release_targets as release


class ReleaseTargets(unittest.TestCase):
    def test_default_includes_all_native_and_cross_packages(self):
        for data in (b"", b"version = 1", b"[release]\nexclude_targets=[]"):
            self.assertCountEqual(release.parse(data).values(), package_core.TARGETS)
        self.assertCountEqual(release.RUNNERS, binaries.HOSTS)
        self.assertEqual(binaries.HOSTS["aarch64-unknown-linux-gnu"], "linux-arm64")

    def test_reject_invalid_exclusions(self):
        for bad in ('release = false', 'release.exclude_target = []',
                    'release.exclude_targets = "linux-armv7"', 'release.exclude_targets = [false]',
                    'release.exclude_targets = ["Linux-arm64"]',
                    'release.exclude_targets = ["linux-armv7", "linux-armv7"]',
                    'release.exclude_targets = ' + json.dumps(list(package_core.TARGETS))):
            with self.subTest(config=bad), self.assertRaises(ValueError):
                release.parse(bad.encode())

    def test_every_nonempty_platform_selection_schedules_only_the_jobs_and_sdks_needed(self):
        for count in range(len(package_core.TARGETS)):
            for excluded in itertools.combinations(package_core.TARGETS, count):
                with self.subTest(excluded=excluded):
                    config = '[release]\nexclude_targets=' + json.dumps(excluded)
                    targets = release.parse(config.encode())
                    self.assertEqual(set(targets.values()), package_core.TARGETS.keys() - set(excluded))
                    jobs = release.matrix(targets)['include']
                    runners = {job['runner'] for job in jobs}
                    self.assertEqual(len(runners), len(jobs))
                    for host, runner in release.RUNNERS.items():
                        cross = host == binaries.LINUX and (binaries.ANDROID in targets or binaries.ARMV7 in targets)
                        self.assertEqual(runner in runners, host in targets or cross)
                    for job in jobs:
                        linux = job['runner'] == 'ubuntu-24.04'
                        self.assertEqual(job['miyoo'], linux and 'linux-armv7' not in excluded)
                        self.assertEqual(job['android'], linux and 'android-arm64' not in excluded)


if __name__ == '__main__':
    unittest.main()
