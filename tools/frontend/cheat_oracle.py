"""Compare generated cheat mailboxes on a trusted export and its pinned playback oracle."""

import argparse
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from .gameplay import ROOT
from .pilots import PILOTS


# Playback pins from the ports' retroflux.toml, not hashes of source trees.
GAMBATTE = ('Gambatte', 'fd398a8f88e35a5bc6a0e1067c4650e69dfbeeb0baf7a7b08ae0de07bb14cdb1')
ORACLES = {
    'nes': ('FCEUmm', 'f6a5441013fe5a807e8ad97273e3d980660f44aa632bd6af2079dfd392521fe8'),
    'gb': GAMBATTE, 'gbc': GAMBATTE,
}


# Both guests OR three immediate operands (1, 2, 4) with two initially
# clear RAM bytes. Only the guest writes the result to SYSTEM_RAM[18].
def nes_cartridge():
    rom = bytearray(16 + 16384)
    rom[:5] = b'NES\x1a\x01'
    # $8000: also overwrite $0211 before reading it. A read substitution
    # survives the guest store; a frame-start write cannot.
    loop = bytes.fromhex('a9 01 09 02 09 04 05 10 05 11 a2 00 8e 11 02 0d 11 02 85 12 4c 00 80')
    start = bytes.fromhex('78 a9 00 85 10 85 11 4c 00 80')
    rom[16:16 + len(loop)] = loop
    rom[48:48 + len(start)] = start
    rom[-6:] = bytes.fromhex('20 80 20 80 20 80')
    return bytes(rom)


def gb_cartridge(*, color, interrupts):
    rom = bytearray(32768)
    rom[0x143] = 0xc0 if color else 0
    rom[0x14d] = (-sum(rom[0x134:0x14d]) - 25) & 255
    rom[0x40] = 0xd9  # RETI
    # Reject the wrong model at boot. Select WRAM bank 3 on Color, then
    # read $D100/1 through the CPU while the codes target their echo.
    model = 0x11 if color else 1
    start = bytes([0xf3, 0xfe, model, 0x20, 0xfe])  # DI; CP model; JR NZ, self
    start += bytes.fromhex('31 fe ff 3e 03 e0 70 af ea 00 d1 ea 01 d1 e0 0f 3e 01 ea ff ff')
    if interrupts:
        start += b'\xfb'  # EI: permit Gambatte's VBlank cheat hook
    start += bytes.fromhex('c3 50 01')
    rom[0x100:0x100 + len(start)] = start
    loop = bytes.fromhex('3e 01 f6 02 f6 04 21 00 d1 b6 23 b6 ea 12 c0 c3 50 01')
    rom[0x150:0x150 + len(loop)] = loop
    return bytes(rom)


@dataclass(frozen=True)
class Case:
    entries: tuple[str, ...]
    expected: tuple[int, ...]
    oracle: tuple[int, ...] | None = None


def cases(guest):
    # Clean, enabled, last slot alone (multiple slots only), cleared.
    # Clearing a RAM freeze does not undo writes already made to the guest.
    if guest == 'nes':
        slots = ('APAAPA', 'AZEALAZA', 'AGAAIA')
        miss = 'AZEAPAZA'
        ram = '0010:10+0011:20'
    else:
        slots = ('101-51F', '201-53F-E02', '401-55F')
        miss = '201-51F-E02'
        ram = '011000F1+012001F1'
    unchanged = (7, 7, 7)
    written = (7, 0x37, 0x37)
    checks = {
        'genie-list': Case(slots, (7, 0x70, 0x43, 7)),
        'compare-miss': Case((miss,), unchanged),
        'overlap': Case((miss + '+' + slots[0],), (7, 0x16, 7), unchanged if guest == 'nes' else None),
        'ram-group': Case((ram,), written),
    }
    if guest == 'nes':
        checks['overwrite'] = Case(('0211:40',), unchanged, (7, 0x47, 7))
        checks['mixed'] = Case(('0010:20+APAAPA',), (7, 0x36, 0x27), (7, 0x27, 0x27))
    else:
        checks['interrupts-off'] = Case((ram,), written, unchanged)
    return checks


def compare(guest, results):
    checks = cases(guest)
    if not isinstance(results, dict) or results.keys() != checks.keys():
        raise ValueError('incomplete cheat oracle evidence')
    matched, different, failed = [], [], []
    for name, case in checks.items():
        pair = results[name]
        if (not isinstance(pair, dict) or pair.keys() != {'candidate', 'oracle'}
                or any(not isinstance(v, list) or len(v) != len(case.expected)
                       or not all(type(b) is int and 0 <= b <= 255 for b in v) for v in pair.values())):
            raise ValueError('invalid cheat mailbox samples')
        if (tuple(pair['candidate']) != case.expected or tuple(pair['oracle']) != (case.oracle or case.expected)):
            failed.append(name)
        elif pair['candidate'] == pair['oracle']:
            matched.append(name)
        else:
            different.append(name)
    return matched, different, failed


def sample(lab, core, name, rom, case):
    command = [lab, 'conformance', '--core', core, '--content', rom, '--frames', '8', '--cheat-mailbox', '18']
    for entry in case.entries:
        command.extend(['--cheat-entry', entry])
    run = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True)
    report = json.loads(run.stdout)
    if report['status'] != 'passed' or report['core'] != name:
        raise ValueError('unexpected Lab result or core identity')
    return report['mailbox']


def qualify(guest, lab, candidate, reference):
    oracle_name, pin = ORACLES[guest]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        oracle = root / ('reference' + reference.suffix)
        core = root / ('candidate' + candidate.suffix)
        oracle.write_bytes(reference.read_bytes())
        if hashlib.sha256(oracle.read_bytes()).hexdigest() != pin:
            raise ValueError('playback oracle SHA-256 mismatch')
        core.write_bytes(candidate.read_bytes())
        digest = hashlib.sha256(core.read_bytes()).hexdigest()
        rom = root / ('mailbox.' + guest)
        results = {}
        for name, case in cases(guest).items():
            image = nes_cartridge() if guest == 'nes' else gb_cartridge(
                color=guest == 'gbc', interrupts=name != 'interrupts-off')
            rom.write_bytes(image)
            results[name] = dict(oracle=sample(lab, oracle, oracle_name, rom, case),
                                 candidate=sample(lab, core, PILOTS[guest].name, rom, case))
    return dict(case='cheat-oracle', guest=guest, core_sha256=digest, oracle_sha256=pin, results=results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('guest', choices=ORACLES)
    parser.add_argument('--core', type=Path, required=True, help='trusted standalone release export')
    parser.add_argument('--oracle', type=Path, required=True, help='trusted pinned reference library')
    parser.add_argument('--lab', type=Path, default=ROOT / 'target/release/retroflux-lab')
    args = parser.parse_args(argv)
    try:
        row = qualify(args.guest, args.lab, args.core, args.oracle)
        _, _, failures = compare(args.guest, row['results'])
        print(json.dumps(row))
        return int(bool(failures))
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'Cannot run cheat diagnostics: {exc}\n')


if __name__ == '__main__':
    raise SystemExit(main())
