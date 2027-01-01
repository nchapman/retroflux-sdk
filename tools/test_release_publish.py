import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from release_publish import missing_assets, publish, release_notes, verify


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.sha = 'a' * 40
        self.args = self.folder, 'retroflux-nes', 'v0.2.0', self.sha
        self.source('retroflux-nes-0.2.0')
        for target in ('linux-x86_64', 'linux-arm64', 'linux-armv7', 'macos-arm64', 'windows-x86_64', 'android-arm64'):
            with zipfile.ZipFile(self.folder / f'retroflux-nes-0.2.0-{target}.zip', 'w') as out:
                out.writestr('REVISION', self.sha + '\n')

    def source(self, stem, config=None, folder=None):
        files = {'REVISION': self.sha + '\n'}
        if config is not None:
            files['retroflux.toml'] = config
        with tarfile.open((folder or self.folder) / f'{stem}-source-vendored.tar.gz', 'w:gz') as archive:
            for name, text in files.items():
                entry = tarfile.TarInfo(f'{stem}/{name}')
                entry.size = len(text.encode())
                archive.addfile(entry, io.BytesIO(text.encode()))

    def test_verify_rejects_oversized_source_metadata(self):
        self.source('retroflux-nes-0.2.0', '#' * (1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, 'oversized.*retroflux.toml'):
            verify(*self.args)

    def test_verify_rejects_missing_revision_or_non_file_metadata(self):
        source = next(self.folder.glob('*.tar.gz'))
        for invalid in ('missing', 'REVISION', 'retroflux.toml'):
            with self.subTest(invalid=invalid):
                with tarfile.open(source, 'w:gz') as archive:
                    if invalid == 'retroflux.toml':
                        revision = tarfile.TarInfo('retroflux-nes-0.2.0/REVISION')
                        revision.size = len(self.sha)
                        archive.addfile(revision, io.BytesIO(self.sha.encode()))
                    entry = tarfile.TarInfo('retroflux-nes-0.2.0/' + invalid)
                    entry.type = tarfile.DIRTYPE
                    archive.addfile(entry)
                with self.assertRaisesRegex(ValueError, 'REVISION|retroflux.toml'):
                    verify(*self.args)

    def test_verify_uses_archived_platforms_not_the_files_that_happen_to_arrive(self):
        self.source('retroflux-nes-0.2.0', '[release]\nexclude_targets=["linux-armv7"]')
        with self.assertRaisesRegex(ValueError, 'unexpected.*linux-armv7'):
            verify(*self.args)
        next(self.folder.glob('*linux-armv7.zip')).unlink()
        _, hashes = verify(*self.args)
        self.assertEqual(len(hashes), 7)
        next(self.folder.glob('*linux-arm64.zip')).unlink()
        with self.assertRaisesRegex(ValueError, 'missing.*linux-arm64'):
            verify(*self.args)

    def test_create_draft_uses_remote_tag_notes_not_recipe_checkout(self):
        repo = "nchapman/retroflux-nes"
        tag_sha = "b" * 40
        notes = "NES release\n\nA second paragraph."
        drafts = []

        def gh(command, **kwargs):
            if command[1:3] == ["api", "--paginate"]:
                return ""
            if command[1:3] == ["api", f"repos/{repo}/commits/v0.2.0"]:
                return self.sha
            if command[1:3] == ["api", f"repos/{repo}/git/ref/tags/v0.2.0"]:
                return json.dumps({"object": {"type": "tag", "sha": tag_sha}})
            if command[1:3] == ["api", f"repos/{repo}/git/tags/{tag_sha}"]:
                return json.dumps({"message": notes})
            if command[1:3] == ["release", "create"]:
                self.assertNotIn("--notes-from-tag", command)
                self.assertIn("--draft", command)
                self.assertIn(repo, command)
                self.assertIn("--notes-file", command)
                drafts.append(kwargs["input"])
                return ""
            if command[1:3] == ["release", "view"]:
                raise InterruptedError("stop after draft creation")
            self.fail(command)

        with patch.dict(os.environ, GITHUB_REPOSITORY=repo), patch("subprocess.check_output", gh):
            with self.assertRaises(InterruptedError):
                publish(*self.args, *verify(*self.args))
        self.assertEqual(drafts, [notes])

    def test_p8_standalone_asset_set(self):
        for path in self.folder.iterdir():
            path.rename(path.with_name(path.name.replace('nes-0.2.0', 'p8-0.1.0')))
        self.source('retroflux-p8-0.1.0')
        source, hashes = verify(self.folder, 'retroflux-p8', 'v0.1.0', self.sha)
        self.assertEqual(source, 'retroflux-p8-0.1.0-source-vendored.tar.gz')
        self.assertEqual(len(hashes), 8)

    def test_independent_dc_and_ng_assets_and_terms(self):
        for product in ("retroflux-dc", "retroflux-ng"):
            folder = self.folder / product
            folder.mkdir()
            for path in self.folder.glob("retroflux-nes-*"):
                (folder / path.name.replace("retroflux-nes-0.2.0", product + "-0.1.0")).write_bytes(path.read_bytes())
            self.source(product + "-0.1.0", folder=folder)
            source, hashes = verify(folder, product, "v0.1.0", self.sha)
            self.assertEqual(source, product + "-0.1.0-source-vendored.tar.gz")
            self.assertEqual(len(hashes), 8)
        notes = release_notes("retroflux-ng", "Preview")
        for term in ("Non-commercial use only", "LICENSE-FBNeo", "LICENSE-Genesis-Plus-GX.txt",
                     "complete corresponding source", "donation"):
            self.assertIn(term, notes)

    def test_complete_set_binds_each_build_to_one_commit(self):
        with self.assertRaisesRegex(ValueError, 'wrong commit'):
            verify(*self.args[:-1], 'b' * 40)
        source, hashes = verify(*self.args)
        self.assertEqual(len(hashes), 8)
        self.assertIn(source, (self.folder / 'SHA256SUMS').read_text())
        self.assertEqual(verify(*self.args), (source, hashes))
        self.source('retroflux-nes-0.2.0', 'version = 1')
        with self.assertRaisesRegex(ValueError, 'changed'):
            verify(*self.args)

    def test_interrupted_manifest_write_does_not_poison_retry(self):
        write = Path.write_bytes

        def interrupt(path, data):
            write(path, data[:4])
            raise OSError('full disk')

        with patch.object(Path, 'write_bytes', interrupt), self.assertRaises(OSError):
            verify(*self.args)
        self.assertFalse((self.folder / 'SHA256SUMS').exists())
        verify(*self.args)

    def test_core_requires_arm_linux(self):
        next(self.folder.glob('*linux-armv7.zip')).unlink()
        with self.assertRaisesRegex(ValueError, 'missing artifacts'):
            verify(*self.args)

    def test_only_core_release_identities_are_accepted(self):
        for product in ('retroflux', 'retroflux-sdk'):
            with self.subTest(product=product), self.assertRaisesRegex(ValueError, 'invalid release identity'):
                verify(self.folder, product, 'v0.2.0', self.sha)

    def test_core_requires_android_and_rejects_unexpected_files(self):
        next(self.folder.glob('*android*.zip')).rename(self.folder / 'unrelated.zip')
        with self.assertRaisesRegex(ValueError, 'missing artifacts'):
            verify(*self.args)

    def test_draft_with_excluded_platform_stops_before_upload(self):
        self.source('retroflux-nes-0.2.0', '[release]\nexclude_targets=["linux-armv7"]')
        extra = next(self.folder.glob('*linux-armv7.zip'))
        extra.unlink()
        draft = dict(isDraft=True, body='', assets=[{'name': 'unrelated.zip'}, {'name': extra.name}])
        with patch.dict(os.environ, GITHUB_REPOSITORY='nchapman/retroflux-nes'), \
                patch('subprocess.check_output', side_effect=[self.sha, 'v0.2.0', json.dumps(draft)]), \
                self.assertRaisesRegex(ValueError, 'excluded.*linux-armv7'):
            publish(*self.args, *verify(*self.args))

    def test_only_resume_identical_assets(self):
        hashes = {'core.zip': 'abc', 'SHA256SUMS': 'xyz'}
        asset = dict(name='core.zip', state='uploaded', digest='sha256:abc')
        self.assertEqual(missing_assets(hashes, [asset]), ['SHA256SUMS'])
        for change in [dict(state='starter'), dict(digest='sha256:def')]:
            with self.assertRaisesRegex(ValueError, 'refusing to overwrite'):
                missing_assets(hashes, [asset | change])

    def test_preserve_release_notes_and_highlight_noncommercial_terms_once(self):
        body = 'Preview\n\nSource release only. [Build instructions](url).'
        notes = release_notes('retroflux-md', body)
        self.assertNotIn('Source release only', notes)
        self.assertIn('Preview', notes)
        self.assertIn('[Build instructions](url)', notes)
        self.assertIn('Non-commercial use only', notes)
        self.assertIn('Linux ARM 32-bit (linux-armv7)', notes)
        dc = release_notes('retroflux-dc', 'Preview', {'linux-arm64'})
        self.assertIn('linux-arm64', dc)
        self.assertNotIn('linux-armv7', dc)
        self.assertNotIn('Android', dc)
        self.assertEqual(notes.strip(), release_notes('retroflux-md', notes))


if __name__ == '__main__':
    unittest.main()
