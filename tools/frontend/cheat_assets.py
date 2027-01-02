"""Read exact core-handler codes from a pinned local rfdb cheats.libretro collection."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import subprocess


SYSTEMS = {
    'nes': 'Nintendo - Nintendo Entertainment System',
    'gb': 'Nintendo - Game Boy',
    'gbc': 'Nintendo - Game Boy Color',
}
COLLECTION = 'cheats.libretro'
MAX_FILE = 64 << 20


@dataclass(frozen=True)
class CheatFile:
    sha256: str
    entries: dict[int, str]


class UnsupportedCheatFormat(ValueError):
    """An exact match exists but is not a supported indexed .cht file."""


def parse_entries(raw):
    # Some descriptions aren't UTF-8. Only interpret the fields we consume.
    fields = {}
    for line in raw.removeprefix(b'\xef\xbb\xbf').splitlines():
        line = line.strip()
        if not line or line.startswith(b'#'):
            continue
        key, sep, value = line.partition(b'=')
        key = re.fullmatch(rb'cheats|cheat(0|[1-9][0-9]{0,8})_([a-z_]+)', key.strip())
        if not sep or not key:
            raise UnsupportedCheatFormat('unsupported .cht syntax')
        if key[2] not in (None, b'code', b'handler'):
            continue
        match = re.fullmatch(rb'(?:"([^"\\]*)"|([^\s"#\\]*))\s*(?:#.*)?', value.strip())
        if not match:
            raise UnsupportedCheatFormat('unsupported .cht value')
        # Never guess precedence or fall back to handler zero for a duplicate.
        value = match[1] if match[1] is not None else match[2]
        fields[key[0]] = None if key[0] in fields else value

    count = fields.get(b'cheats')
    if not count or not re.fullmatch(rb'[0-9]{1,9}', count):
        raise UnsupportedCheatFormat('missing, ambiguous or invalid .cht count')
    count = int(count)
    entries = {}
    for key, code in fields.items():
        if not key.endswith(b'_code') or not code or not code.strip():
            continue
        prefix = key.removesuffix(b'_code')
        index = int(prefix.removeprefix(b'cheat'))
        if index >= count or fields.get(prefix + b'_handler', b'0') != b'0':
            continue
        if b'\0' in code:
            raise UnsupportedCheatFormat('NUL in .cht code')
        try:
            entries[index] = code.decode('utf-8')
        except UnicodeDecodeError as error:
            raise UnsupportedCheatFormat('invalid .cht code encoding') from error
    return entries


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate asset metadata key')
    return obj


def digest(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def metadata(path, expected=None):
    with path.open('rb') as source:
        raw = source.read(MAX_FILE + 1)
    require(len(raw) <= MAX_FILE, 'oversized asset metadata')
    if expected:
        require(hashlib.sha256(raw).hexdigest() == expected, 'asset manifest digest mismatch')
    obj = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    require(type(obj['schema']) is int and obj['schema'] == 1, 'unsupported asset schema')
    return obj


def snapshot_id(collections):
    # rfdb serializes a BTreeMap of Rust structs, not recursively sorted JSON.
    keys = ('manifest_sha256', 'repository', 'revision', 'path', 'file_count',
            'installed_size', 'download_size')
    wire = {}
    for name, summary in sorted(collections.items()):
        wire[name] = {key: summary[key] for key in keys}
        wire[name]['bundle'] = {key: summary['bundle'][key] for key in ('sha256', 'download_size')}
    data = json.dumps([1, wire], ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


def verify_files(files, summary):
    require(type(summary['file_count']) is int and 0 < len(files) == summary['file_count'] <= 60000,
            'asset file count mismatch')
    installed = download = 0
    for file in files.values():
        require(digest(file['sha256']) and digest(file['raw_sha256']) and
                type(file['installed_size']) is int and 0 <= file['installed_size'] <= MAX_FILE and
                type(file['download_size']) is int and 0 < file['download_size'] <= 2 * MAX_FILE,
                'invalid asset file metadata')
        installed += file['installed_size']
        download += file['download_size']
    require(type(summary['installed_size']) is int and type(summary['download_size']) is int and
            0 < installed == summary['installed_size'] <= 1 << 30 and
            0 < download == summary['download_size'] <= 2 << 30, 'asset size totals mismatch')


def decode(path, file):
    size = file['installed_size']
    with path.open('rb') as source:
        compressed = source.read(file['download_size'] + 1)
        require(len(compressed) == file['download_size'] and
                hashlib.sha256(compressed).hexdigest() == file['sha256'], 'compressed asset mismatch')
        source.seek(0)
        # Limit the decoder window and the output independently, including concatenated frames.
        with subprocess.Popen(['zstd', '-qdc', '-M64MB'], stdin=source, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            raw = process.stdout.read(size + 1)
            if len(raw) > size:
                process.kill()
            require(process.wait() == 0, 'asset decompression failed')
    require(len(raw) == size and hashlib.sha256(raw).hexdigest() == file['raw_sha256'],
            'decoded asset mismatch')
    return raw


class CheatAssets:
    def __init__(self, root: Path, snapshot: str):
        require(digest(snapshot), 'invalid asset snapshot ID')
        self.root = root
        self.snapshot = snapshot
        try:
            index = metadata(root / 'snapshots' / f'{snapshot}.json')
            require(index['snapshot'] == snapshot == snapshot_id(index['collections']),
                    'asset snapshot mismatch')
            summary = index['collections'][COLLECTION]
            self.revision = summary['revision']
            self.manifest_sha256 = summary['manifest_sha256']
            require(digest(self.manifest_sha256) and re.fullmatch('[0-9a-f]{40}', self.revision) and
                    summary['repository'] == 'libretro/libretro-database' and summary['path'] == 'cht',
                    'invalid cheat source pin')
            manifest = metadata(root / 'manifests' / f'{self.manifest_sha256}.json', self.manifest_sha256)
            require(manifest['collection'] == COLLECTION and all(
                manifest[key] == summary[key] for key in ('repository', 'revision', 'path')),
                'cheat source mismatch')
            self.files = manifest['files']
            verify_files(self.files, summary)
        except (KeyError, TypeError, AttributeError) as error:
            raise ValueError('invalid cheat asset metadata') from error

    def lookup(self, guest: str, filename: str) -> CheatFile | None:
        if guest not in SYSTEMS or '/' in filename or '\\' in filename:
            return None
        name = filename.removesuffix('.zst')
        if not name.endswith('.' + guest):
            return None
        stem = name.removesuffix('.' + guest)
        file = self.files.get(f'{SYSTEMS[guest]}/{stem}.cht')
        if file is None:
            return None
        raw = decode(self.root / 'files' / (file['sha256'] + '.zst'), file)
        return CheatFile(file['raw_sha256'], parse_entries(raw))
