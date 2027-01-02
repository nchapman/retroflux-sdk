"""Synthetic rfdb pins only; no external assets, ROMs or frontend required."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from .cheat_assets import CheatAssets, UnsupportedCheatFormat, parse_entries


def sha(data):
    return hashlib.sha256(data).hexdigest()


class EntryTests(unittest.TestCase):
    def test_only_nonempty_in_range_core_codes_verbatim(self):
        raw = b'''cheats = "6"\r
# comment
cheat0_desc = "label \xff"
cheat0_code = " 01-AB+02:cd = 4 " # comment
cheat0_enable = false
cheat1_handler = "1"
cheat1_code = "frontend"
cheat2_code = ""
cheat3_code = "   "
cheat4_code = 01234567
cheat4_handler = "0"
cheat5_code = "unknown"
cheat5_handler = 2
cheat6_code = "outside count"
'''
        self.assertEqual(parse_entries(raw), {0: ' 01-AB+02:cd = 4 ', 4: '01234567'})

    def test_duplicate_code_or_handler_excludes_only_that_index(self):
        raw = b'''cheats = 3
cheat0_code = A
cheat0_code = B
cheat1_code = C
cheat1_handler = 1
cheat1_handler = 0
cheat2_code = D
'''
        self.assertEqual(parse_entries(raw), {2: 'D'})

    def test_unsupported_not_silently_empty(self):
        for raw in (b'[other format]\nR I 0', b'cheat0_code = X', b'cheats = -1',
                    b'cheats=1\ncheats=2', b'cheats=1\ncheat0_code="unterminated',
                    b'cheats=1\ncheat0_code="X\x00Y"', b'cheats=1\ncheat0_code="\xff"'):
            with self.subTest(raw=raw), self.assertRaises(UnsupportedCheatFormat):
                parse_entries(raw)


class AssetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ('snapshots', 'manifests', 'files'):
            (self.root / directory).mkdir()
        self.raw = b'cheats = 1\ncheat0_code = "01+02"\n'
        self.compressed = subprocess.check_output(['zstd', '-qc'], input=self.raw)
        self.source = dict(repository='libretro/libretro-database', revision='a' * 40, path='cht')

    def pin(self, *, manifest=None, summary=None, **changes):
        file = dict(sha256=sha(self.compressed), download_size=len(self.compressed),
                    raw_sha256=sha(self.raw), installed_size=len(self.raw))
        file.update(changes)
        self.blob = self.root / 'files' / (file['sha256'] + '.zst')
        self.blob.write_bytes(self.compressed)
        files = {f'Nintendo - {system}/Game (USA) (Rev 1).cht': file for system in
                 ('Game Boy', 'Game Boy Color', 'Nintendo Entertainment System')}
        doc = dict(schema=1, collection='cheats.libretro', notices=[], files=files, **self.source)
        doc.update(manifest or {})
        data = json.dumps(doc, indent=2).encode()
        self.manifest = self.root / 'manifests' / (sha(data) + '.json')
        self.manifest.write_bytes(data)
        info = dict(manifest_sha256=sha(data), **self.source, file_count=len(files),
                    installed_size=len(files) * file['installed_size'],
                    download_size=len(files) * file['download_size'],
                    bundle=dict(sha256='b' * 64, download_size=100))
        info.update(summary or {})
        collections = {'cheats.libretro': info, 'shaders.test': dict(info, path='café')}
        snapshot = sha(json.dumps([1, collections], separators=(',', ':'), ensure_ascii=False).encode())
        self.index = self.root / 'snapshots' / (snapshot + '.json')
        self.index.write_text(json.dumps(dict(schema=1, snapshot=snapshot, collections=collections),
                                         sort_keys=True))
        return snapshot

    def test_exact_matches_and_provenance(self):
        snapshot = self.pin()
        assets = CheatAssets(self.root, snapshot)
        self.assertEqual(assets.snapshot, snapshot)
        self.assertEqual(assets.revision, self.source['revision'])
        self.assertEqual(assets.manifest_sha256, sha(self.manifest.read_bytes()))
        for guest in ('gb', 'gbc', 'nes'):
            for suffix in ('', '.zst'):
                result = assets.lookup(guest, f'Game (USA) (Rev 1).{guest}{suffix}')
                self.assertEqual(result.sha256, sha(self.raw))
                self.assertEqual(result.entries, {0: '01+02'})
        for name in ('Game (USA).gb', 'Game (Japan) (Rev 1).gb', 'game (USA) (Rev 1).gb',
                     'Game (USA) (Rev 1).gbc.zst', '../Game (USA) (Rev 1).gb'):
            self.assertIsNone(assets.lookup('gb', name))

    def test_snapshot_and_exact_manifest_bytes_are_pinned(self):
        snapshot = self.pin()
        self.index.write_text(self.index.read_text().replace('shaders.test', 'shaders.other'))
        with self.assertRaisesRegex(ValueError, 'snapshot'):
            CheatAssets(self.root, snapshot)
        snapshot = self.pin()
        self.manifest.write_bytes(self.manifest.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'manifest'):
            CheatAssets(self.root, snapshot)

    def test_invalid_source_or_totals_even_when_repinned(self):
        for changes in (dict(manifest=dict(revision='f' * 40)), dict(summary=dict(file_count=4)),
                        dict(summary=dict(download_size=1)), dict(manifest=dict(collection='other')),
                        dict(manifest=dict(path='other'), summary=dict(path='other'))):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                CheatAssets(self.root, self.pin(**changes))

    def test_pinned_invalid_zstd_does_not_fall_back_to_plaintext(self):
        self.compressed = self.raw
        assets = CheatAssets(self.root, self.pin())
        with self.assertRaisesRegex(ValueError, 'decompression'):
            assets.lookup('gb', 'Game (USA) (Rev 1).gb')

    def test_both_sizes_and_digests_before_returning_codes(self):
        for change in (dict(sha256='0' * 64), dict(download_size=len(self.compressed) + 1),
                       dict(raw_sha256='1' * 64), dict(installed_size=len(self.raw) + 1),
                       dict(installed_size=1)):
            with self.subTest(change=change):
                assets = CheatAssets(self.root, self.pin(**change))
                with self.assertRaises(ValueError):
                    assets.lookup('gb', 'Game (USA) (Rev 1).gb')
